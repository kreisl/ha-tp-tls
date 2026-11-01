"""Offline checks for the HACS integration's self-contained wire reader."""

import importlib.util
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import MagicMock, patch


SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / "triplesolar_tls" / "protocol.py"
SPEC = importlib.util.spec_from_file_location("triplesolar_ha_protocol_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
protocol = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = protocol
SPEC.loader.exec_module(protocol)


def dns_name(value: str) -> bytes:
    return b"".join(bytes((len(label),)) + label.encode() for label in value.split(".")) + b"\0"


class FakeWriter:
    def __init__(self):
        self.request = b""

    def write(self, payload):
        self.request += payload

    async def drain(self):
        pass


class FakeReader:
    def __init__(self, payload):
        self.payload = payload

    async def readexactly(self, count):
        result, self.payload = self.payload[:count], self.payload[count:]
        if len(result) != count:
            raise EOFError("Incomplete fake reply")
        return result


def run_immediate(coroutine):
    """Drive a fake-I/O coroutine without opening a Windows event-loop socket."""
    try:
        coroutine.send(None)
    except StopIteration as finished:
        return finished.value
    raise AssertionError("Fake I/O unexpectedly suspended")


class ProtocolTests(unittest.TestCase):
    def test_multicast_browse_collects_advertised_devices(self):
        info = MagicMock()
        info.server = "hpcb-example.local."
        info.port = 802
        info.parsed_addresses.return_value = ["192.0.2.5"]
        with (patch.object(protocol, "Zeroconf") as zeroconf,
              patch.object(protocol, "ServiceBrowser") as browser,
              patch.object(protocol, "Event") as event):
            zeroconf.return_value.get_service_info.return_value = info
            browser.side_effect = lambda zc, type_, listener: (
                listener.add_service(zc, type_, "hpcb-example." + type_)
                or MagicMock()
            )

            services = protocol.discover_all(timeout=0)

            self.assertEqual(services, [protocol.Service("hpcb-example.local", "192.0.2.5", 802)])
            info.parsed_addresses.assert_called_once_with(protocol.IPVersion.V4Only)
            event.return_value.wait.assert_called_once_with(0)
            zeroconf.return_value.close.assert_called_once()

    def test_multicast_browse_skips_service_without_port(self):
        info = MagicMock()
        info.server = "hpcb-example.local."
        info.port = None
        info.parsed_addresses.return_value = ["192.0.2.5"]
        with (patch.object(protocol, "Zeroconf") as zeroconf,
              patch.object(protocol, "ServiceBrowser") as browser,
              patch.object(protocol, "Event")):
            zeroconf.return_value.get_service_info.return_value = info
            browser.side_effect = lambda zc, type_, listener: (
                listener.add_service(zc, type_, "hpcb-example." + type_)
                or MagicMock()
            )

            self.assertEqual(protocol.discover_all(timeout=0), [])

    def test_direct_discovery_parses_service_port(self):
        service = "_mbap-s._tcp.local"
        question = dns_name(service) + struct.pack("!HH", 12, 0x8001)
        data = struct.pack("!HHH", 0, 0, 802) + dns_name("hpcb-example.local")
        answer = dns_name("hpcb-example." + service) + struct.pack("!HHIH", 33, 1, 10, len(data)) + data
        packet = struct.pack("!HHHHHH", 0, 0x8400, 1, 1, 0, 0) + question + answer

        resolved = protocol._service_from_response(packet, service + ".", "192.0.2.5")

        self.assertEqual((resolved.hostname, resolved.address, resolved.port),
                         ("hpcb-example.local", "192.0.2.5", 802))

    def test_read_register_uses_only_function_four(self):
        writer = FakeWriter()
        reader = FakeReader(struct.pack("!HHHB", 7, 0, 5, 1) + b"\x04\x02\x01\x2c")

        value = run_immediate(protocol._read_register(reader, writer, 0x0025, 7))

        self.assertEqual(value, 300)
        self.assertEqual(writer.request, struct.pack("!HHHBBHH", 7, 0, 6, 1, 4, 0x0025, 1))

    def test_illegal_address_is_optional_register_error(self):
        reader = FakeReader(struct.pack("!HHHB", 7, 0, 3, 1) + b"\x84\x02")

        with self.assertRaises(protocol.RegisterUnavailable):
            run_immediate(protocol._read_register(reader, FakeWriter(), 0x0025, 7))

    def test_signed_cooling_power(self):
        self.assertEqual(protocol.decode("thermal_power", 0xFC18), -1000)

    def test_estimated_cop_only_while_heating(self):
        values = {"thermal_power": 2437, "electric_power": 502, "compressor_frequency": 42.4}
        self.assertEqual(protocol.estimate_cop(values), 4.85)
        for overrides in (
            {"thermal_power": -1000},
            {"electric_power": 0},
            {"compressor_frequency": 0},
            {"thermal_power": None},
        ):
            with self.subTest(overrides=overrides):
                self.assertIsNone(protocol.estimate_cop(values | overrides))


if __name__ == "__main__":
    unittest.main()
