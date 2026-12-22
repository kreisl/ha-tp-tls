"""Exercise the config flow offline with Home Assistant entry points stubbed."""

import importlib
import ssl
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class FlowStub:
    def __init_subclass__(cls, **kwargs):
        pass


def load_flow():
    package = ModuleType("test_component")
    package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/triple_solar_modbus_tls")]
    modules = {name: MagicMock() for name in (
        "probatio", "homeassistant", "homeassistant.components.zeroconf",
        "homeassistant.config_entries", "homeassistant.const", "homeassistant.core",
        "homeassistant.helpers.service_info.zeroconf",
    )}
    modules["test_component"] = package
    modules["homeassistant"].config_entries.ConfigFlow = FlowStub
    modules["homeassistant"].config_entries.OptionsFlow = FlowStub
    modules["homeassistant.const"].CONF_HOST = "host"
    modules["homeassistant.components.zeroconf"].async_get_instance = AsyncMock()
    with patch.dict(sys.modules, modules):
        return importlib.import_module("test_component.config_flow")


flow = load_flow()


class ConfigFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entry = flow.TSConfigFlow()
        self.entry.hass = SimpleNamespace(async_add_executor_job=AsyncMock())
        self.entry.async_show_form = MagicMock(side_effect=lambda **kwargs: kwargs)
        self.entry.async_set_unique_id = AsyncMock()
        self.entry._abort_if_unique_id_configured = MagicMock()
        self.pump = flow.Service("HPCB-one.local", "192.0.2.4", 803)

    async def test_rediscovery_updates_endpoint(self):
        await self.entry._async_select_service(self.pump)
        self.entry.async_set_unique_id.assert_awaited_once_with("hpcb-one.local")
        self.entry._abort_if_unique_id_configured.assert_called_once_with(
            updates={"host": "192.0.2.4", "port": 803}
        )

    async def test_manual_discovery_excludes_other_devices(self):
        meter = flow.Service("meter.local", "192.0.2.5", 802)
        self.entry.hass.async_add_executor_job.side_effect = [[meter, self.pump], meter]
        await self.entry.async_step_user()
        self.assertEqual(self.entry._discovered, {self.pump.hostname: self.pump})
        result = await self.entry.async_step_user({"host": meter.address})
        self.assertEqual(result["errors"], {"base": "cannot_connect"})
        self.entry.async_set_unique_id.assert_not_awaited()

    async def test_only_certificate_failure_requires_new_pairing(self):
        await self.entry._async_select_service(self.pump)
        credentials = flow.Credentials(self.pump.hostname, "ca", "cert", "key")
        self.entry._credentials = credentials
        with patch.object(flow, "_LOGGER"), patch.object(
            flow, "read_snapshot", side_effect=[TimeoutError(), ssl.SSLCertVerificationError()]
        ):
            await self.entry.async_step_pair({})
            self.assertIs(self.entry._credentials, credentials)
            await self.entry.async_step_pair({})
            self.assertIsNone(self.entry._credentials)
