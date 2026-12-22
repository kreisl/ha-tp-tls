"""Read-only PVT heat pump 5 integration over Modbus TLS."""

import asyncio
import logging
import ssl

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CA,
    CONF_CERT,
    CONF_HOSTNAME,
    CONF_KEY,
    CONF_MAX_GAP,
    CONF_PORT,
    DOMAIN,
    POLL_INTERVAL,
)
from .protocol import (
    DEFAULT_MAX_GAP,
    CopAccumulator,
    ProtocolError,
    make_ssl_context,
    poll_snapshot,
)

LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor"]


class TSCoordinator(DataUpdateCoordinator[dict[str, int | float | str | None]]):
    """Poll one certificate-authenticated heat pump."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, context: ssl.SSLContext) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=POLL_INTERVAL,
        )
        self.entry = entry
        self.context = context
        self.cop_store = Store[dict[str, dict[str, float]]](hass, 1, f"{DOMAIN}_cop_{entry.entry_id}")
        self.cop = CopAccumulator()
        self.save_pending = False

    def _saved_totals(self) -> dict[str, dict[str, float]]:
        self.save_pending = False
        return self.cop.totals

    async def _async_update_data(self) -> dict[str, int | float | str | None]:
        try:
            values = await poll_snapshot(
                self.entry.data[CONF_HOST],
                self.entry.data[CONF_HOSTNAME],
                self.entry.data[CONF_PORT],
                self.context,
            )
        except (OSError, asyncio.IncompleteReadError, ProtocolError) as exc:
            self.cop.missed += 1
            raise UpdateFailed(f"Cannot read the heat pump: {exc}") from exc

        local_now = dt_util.now()
        changed = self.cop.observe(
            values, self.hass.loop.time(), POLL_INTERVAL.total_seconds(),
            self.entry.options.get(CONF_MAX_GAP, DEFAULT_MAX_GAP),
            local_now=local_now,
        )
        if self.cop.observe_cycles(values.get("compressor_starts"), local_now):
            changed = True
        values["daily_cycles"] = (
            int(self.cop.totals["daily_cycles"]["count"]) if values["compressor_starts"] is not None else None
        )
        if changed and not self.save_pending:
            self.save_pending = True
            self.cop_store.async_delay_save(self._saved_totals, 60)
        values.update(self.cop.energy())
        values.update(self.cop.values())
        values.update(self.cop.diagnostics())
        if values["electric_power"] is None:
            for key in values:
                if key.startswith("electric_energy") or "_cop" in key:
                    values[key] = None
        return values


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Load credentials, confirm connection, and create sensor entities."""
    try:
        context = await hass.async_add_executor_job(
            make_ssl_context,
            entry.data[CONF_CA],
            entry.data[CONF_CERT],
            entry.data[CONF_KEY],
        )
    except (OSError, ValueError, ssl.SSLError) as exc:
        raise ConfigEntryNotReady(f"Cannot load Triple Solar Modbus TLS credentials: {exc}") from exc

    coordinator = TSCoordinator(hass, entry, context)
    coordinator.cop = CopAccumulator(await coordinator.cop_store.async_load())
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload sensors and release the coordinator."""
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.cop_store.async_save(coordinator.cop.totals)
        return True
    return False
