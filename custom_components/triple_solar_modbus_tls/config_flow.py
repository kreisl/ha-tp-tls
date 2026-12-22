"""Set up Triple Solar Modbus TLS and pair a new client certificate on Home Assistant."""

import asyncio
import ipaddress
import logging
import ssl
from urllib.error import HTTPError, URLError

import probatio
from cryptography import x509
from homeassistant import config_entries
from homeassistant.components.zeroconf import async_get_instance
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_CA,
    CONF_CERT,
    CONF_HOSTNAME,
    CONF_KEY,
    CONF_MAX_GAP,
    CONF_PORT,
    DOMAIN,
)
from .pairing import Credentials, pair_at_ip
from .protocol import (
    DEFAULT_MAX_GAP,
    MODBUS_SERVICE,
    DiscoveryTimeout,
    ProtocolError,
    Service,
    advertised_pump,
    discover_all,
    discover_at_ip,
    make_ssl_context,
    read_snapshot,
)

_LOGGER = logging.getLogger(__name__)


class TSConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create one read-only integration entry per heat pump."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return TSOptionsFlow()

    def __init__(self) -> None:
        self._host: str | None = None
        self._hostname: str | None = None
        self._port: int = 802
        self._credentials: Credentials | None = None
        self._discovered: dict[str, Service] = {}

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """Offer pairing for an unconfigured heat pump advertised on the LAN."""
        service = advertised_pump(
            discovery_info.type, discovery_info.hostname, discovery_info.ip_addresses, discovery_info.port
        )
        if service is None:
            return self.async_abort(reason="not_supported")
        self.context["title_placeholders"] = {"name": service.hostname}
        return await self._async_select_service(service)

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Offer local mDNS discoveries or a manually entered IPv4 address."""
        errors: dict[str, str] = {}
        if user_input is None:
            try:
                zc = await async_get_instance(self.hass)
                services = await self.hass.async_add_executor_job(discover_all, zc)
            except OSError:
                services = []
            self._discovered = {
                service.hostname: service for service in services if service.is_pump()
            }
        if user_input is not None:
            manual_host = user_input.get(CONF_HOST)
            selected = user_input.get("discovered")
            if manual_host:
                try:
                    host = str(ipaddress.IPv4Address(manual_host))
                except ipaddress.AddressValueError:
                    errors[CONF_HOST] = "invalid_host"
                else:
                    try:
                        service = await self.hass.async_add_executor_job(discover_at_ip, MODBUS_SERVICE, host, 4)
                    except (OSError, ProtocolError):
                        errors["base"] = "cannot_connect"
                    else:
                        if service.is_pump():
                            return await self._async_select_service(service)
                        errors["base"] = "cannot_connect"
            elif selected in self._discovered:
                return await self._async_select_service(self._discovered[selected])
            else:
                errors["base"] = "select_or_enter"

        fields = {probatio.Optional(CONF_HOST): str}
        if self._discovered:
            choices = {hostname: f"{hostname} ({service.address})" for hostname, service in self._discovered.items()}
            fields[probatio.Optional("discovered")] = probatio.In(choices)
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(fields),
            errors=errors,
        )

    async def _async_select_service(self, service: Service) -> ConfigFlowResult:
        self._host = service.address
        self._hostname = service.hostname
        self._port = service.port
        await self.async_set_unique_id(service.hostname.lower())
        self._abort_if_unique_id_configured(
            updates={CONF_HOST: service.address, CONF_PORT: service.port}
        )
        return await self.async_step_pair()

    async def async_step_pair(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Pair during the one-minute window, then verify a read-only TLS read."""
        errors: dict[str, str] = {}
        if user_input is not None:
            assert self._host is not None and self._hostname is not None
            if self._credentials is None:
                try:
                    zc = await async_get_instance(self.hass)
                    self._credentials = await self.hass.async_add_executor_job(
                        pair_at_ip, self._host, self._hostname, zc
                    )
                except DiscoveryTimeout as exc:
                    _LOGGER.warning("Pairing discovery timed out: %s", exc)
                    errors["base"] = "pairing_timeout"
                except (TimeoutError, OSError, HTTPError, URLError, ProtocolError, ValueError, x509.ExtensionNotFound):
                    _LOGGER.exception("Pairing with the heat pump at %s failed", self._host)
                    errors["base"] = "cannot_pair"

            if self._credentials is not None:
                credentials = self._credentials
                try:
                    context = await self.hass.async_add_executor_job(
                        make_ssl_context,
                        credentials.root_ca,
                        credentials.client_cert,
                        credentials.client_key,
                    )
                    await read_snapshot(self._host, self._hostname, self._port, context)
                except (OSError, ValueError, asyncio.IncompleteReadError, ProtocolError) as exc:
                    if isinstance(exc, (ssl.SSLCertVerificationError, ValueError)) or (
                        isinstance(exc, ssl.SSLError)
                        and exc.reason in {
                            "KEY_VALUES_MISMATCH", "PEM_LIB", "SSLV3_ALERT_BAD_CERTIFICATE",
                            "SSLV3_ALERT_CERTIFICATE_EXPIRED", "SSLV3_ALERT_CERTIFICATE_REVOKED",
                            "SSLV3_ALERT_CERTIFICATE_UNKNOWN", "TLSV1_ALERT_UNKNOWN_CA",
                        }
                    ):
                        self._credentials = None
                    _LOGGER.exception(
                        "Secure status read from the heat pump at %s:%s failed",
                        self._host,
                        self._port,
                    )
                    errors["base"] = "cannot_read"
                else:
                    return self.async_create_entry(
                        title=f"Triple Solar Modbus TLS {self._hostname}",
                        data={
                            CONF_HOST: self._host,
                            CONF_HOSTNAME: self._hostname,
                            CONF_PORT: self._port,
                            CONF_CA: credentials.root_ca,
                            CONF_CERT: credentials.client_cert,
                            CONF_KEY: credentials.client_key,
                        },
                    )

        return self.async_show_form(step_id="pair", errors=errors)


class TSOptionsFlow(config_entries.OptionsFlow):
    """Adjust how long an interruption can be bridged."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data={CONF_MAX_GAP: int(user_input[CONF_MAX_GAP])})
        current = self.config_entry.options.get(CONF_MAX_GAP, DEFAULT_MAX_GAP)
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema({
                probatio.Required(CONF_MAX_GAP, default=str(current)): probatio.In(["20", "30", "45", "60", "90", "120"]),
            }),
        )
