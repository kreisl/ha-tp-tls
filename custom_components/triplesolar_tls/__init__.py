"""Read-only Triple Solar PVT heat pump 5 integration over Modbus TLS."""

from __future__ import annotations

import asyncio
import logging
import ssl

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_CA, CONF_CERT, CONF_HOSTNAME, CONF_KEY, CONF_PORT, DOMAIN, POLL_INTERVAL
from .protocol import ProtocolError, make_ssl_context, read_snapshot

LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor"]


class TripleSolarCoordinator(DataUpdateCoordinator[dict[str, int | float | str | None]]):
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

    async def _async_update_data(self) -> dict[str, int | float | str | None]:
        try:
            return await read_snapshot(
                self.entry.data[CONF_HOST],
                self.entry.data[CONF_HOSTNAME],
                self.entry.data[CONF_PORT],
                self.context,
            )
        except (OSError, TimeoutError, asyncio.IncompleteReadError, ProtocolError) as exc:
            raise UpdateFailed(f"Cannot read Triple Solar heat pump: {exc}") from exc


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
        raise ConfigEntryNotReady(f"Cannot load Triple Solar TLS credentials: {exc}") from exc

    coordinator = TripleSolarCoordinator(hass, entry, context)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload sensors and release the coordinator."""
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
        return True
    return False
