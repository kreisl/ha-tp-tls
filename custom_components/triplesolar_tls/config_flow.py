"""Set up Triple Solar TLS and pair a new client certificate on Home Assistant."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
from urllib.error import HTTPError, URLError

import probatio
from cryptography import x509

from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.config_entries import ConfigFlowResult

from .const import CONF_CA, CONF_CERT, CONF_HOSTNAME, CONF_KEY, CONF_PORT, DOMAIN
from .pairing import Credentials, pair_at_ip
from .protocol import MODBUS_SERVICE, ProtocolError, discover_at_ip, make_ssl_context, read_snapshot


class TripleSolarConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create one read-only integration entry per heat pump."""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._hostname: str | None = None
        self._port: int = 802
        self._credentials: Credentials | None = None

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Find the device by IPv4 address before opening the pairing window."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                host = str(ipaddress.IPv4Address(user_input[CONF_HOST]))
            except ipaddress.AddressValueError:
                errors[CONF_HOST] = "invalid_host"
            else:
                try:
                    service = await self.hass.async_add_executor_job(discover_at_ip, MODBUS_SERVICE, host, 4)
                except (OSError, ProtocolError):
                    errors["base"] = "cannot_connect"
                else:
                    self._host = host
                    self._hostname = service.hostname
                    self._port = service.port
                    await self.async_set_unique_id(service.hostname.lower())
                    self._abort_if_unique_id_configured()
                    return await self.async_step_pair()

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema({probatio.Required(CONF_HOST): str}),
            errors=errors,
        )

    async def async_step_pair(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Pair during the one-minute window, then verify a read-only TLS read."""
        errors: dict[str, str] = {}
        if user_input is not None:
            assert self._host is not None and self._hostname is not None
            if self._credentials is None:
                try:
                    self._credentials = await self.hass.async_add_executor_job(
                        pair_at_ip, self._host, self._hostname
                    )
                except (OSError, HTTPError, URLError, socket.timeout, ProtocolError, ValueError, x509.ExtensionNotFound):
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
                except (OSError, ssl.SSLError, TimeoutError, asyncio.IncompleteReadError, ProtocolError):
                    errors["base"] = "cannot_read"
                else:
                    return self.async_create_entry(
                        title=f"Triple Solar {self._hostname}",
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
