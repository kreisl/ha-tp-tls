"""Offline checks for the HACS integration's self-contained wire reader."""

import importlib.util
import ipaddress
import struct
import sys
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock, patch

SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / "triple_solar_modbus_tls" / "protocol.py"
SPEC = importlib.util.spec_from_file_location("ts_ha_protocol_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
protocol = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = protocol
SPEC.loader.exec_module(protocol)


def dns_name(value: str) -> bytes:
    return b"".join(bytes((len(label),)) + label.encode() for label in value.split(".")) + b"\0"


class AnnouncementTests(unittest.TestCase):
    def test_select_ipv4_and_normalize_for_manual_unique_id(self):
        addresses = [ipaddress.ip_address("fe80::1"), ipaddress.ip_address("192.0.2.5")]
        service = protocol.advertised_pump(protocol.MODBUS_SERVICE, "HPCB-example.local.", addresses, 803)
        self.assertEqual(service, protocol.Service("HPCB-example.local", "192.0.2.5", 803))
        self.assertEqual(service.hostname.lower(), "hpcb-example.local")

    def test_ignore_unrelated_or_incomplete_advertisements(self):
        host = "hpcb-example.local."
        addresses = [ipaddress.ip_address("192.0.2.5")]
        for args in [
            (protocol.MODBUS_SERVICE, "meter.local.", addresses, 802),
            (protocol.PAIRING_SERVICE, host, addresses, 802),
            (protocol.MODBUS_SERVICE, host, addresses, None),
            (protocol.MODBUS_SERVICE, host, [ipaddress.ip_address("fe80::1")], 802),
        ]:
            with self.subTest(args=args):
                self.assertIsNone(protocol.advertised_pump(*args))


class DiscoveryRetryTests(unittest.TestCase):
    def test_pairing_browser_requires_both_address_and_hostname(self):
        host = "192.0.2.1"
        zc = MagicMock()
        with patch.object(protocol, "discover_at_ip", side_effect=protocol.DiscoveryTimeout), patch.object(
            protocol, "discover_all"
        ) as browse:
            browse.return_value = [
                protocol.Service("other.local", host, 123),
                protocol.Service("pump.local", "192.0.2.2", 123),
            ]
            with self.assertRaises(protocol.DiscoveryTimeout):
                protocol.discover_pairing(host, "pump.local", zc)
            match = protocol.Service("Pump.local", host, 456)
            browse.return_value.append(match)
            self.assertEqual(protocol.discover_pairing(host, "pump.local", zc), match)
            browse.assert_called_with(zc, protocol.PAIRING_SERVICE)

    def test_lost_first_query(self):
        host = "192.0.2.1"
        with patch.object(protocol.socket, "socket") as factory, patch.object(
            protocol, "_service_from_response"
        ) as parse:
            sock = factory.return_value.__enter__.return_value
            sock.recvfrom.side_effect = [TimeoutError(), (b"reply", (host, 5353))]
            result = protocol.discover_at_ip(protocol.PAIRING_SERVICE, host, 5)
            self.assertIs(result, parse.return_value)
            self.assertEqual(sock.sendto.call_count, 2)
            parse.assert_called_once_with(b"reply", protocol.PAIRING_SERVICE, host)

    def test_timeout_budget(self):
        with patch.object(protocol.socket, "socket") as factory, patch.object(
            protocol.time, "monotonic", side_effect=[0, 0, 1, 1.5]
        ):
            sock = factory.return_value.__enter__.return_value
            sock.recvfrom.side_effect = TimeoutError()
            with self.assertRaises(protocol.DiscoveryTimeout):
                protocol.discover_at_ip(protocol.PAIRING_SERVICE, "192.0.2.1", 1.5)
            self.assertEqual(sock.sendto.call_count, 2)
            sock.settimeout.assert_called_with(0.5)


class CycleTests(unittest.TestCase):
    def test_daily_starts(self):
        now = datetime(2026, 1, 1, 23, 59, tzinfo=UTC)
        meter = protocol.CopAccumulator()
        for counter, expected in [(65532, 0), (65535, 3), (None, 3), (1, 5)]:
            meter.observe_cycles(counter, now)
            self.assertEqual(meter.totals["daily_cycles"]["count"], expected)

        restored = protocol.CopAccumulator(meter.totals)
        self.assertFalse(restored.observe_cycles(1, now))
        self.assertEqual(restored.totals["daily_cycles"]["count"], 5)
        tomorrow = now + timedelta(minutes=1)
        for counter, expected in [(1, 0), (7, 6), (0, 6), (1, 7)]:
            restored.observe_cycles(counter, tomorrow)
            self.assertEqual(restored.totals["daily_cycles"]["count"], expected)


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


class PollTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_register_snapshot(self):
        async def read(reader, writer, address, transaction):
            if address == 0x001A:
                raise protocol.RegisterUnavailable()
            return 0xFFFF

        writer = MagicMock()
        writer.wait_closed = AsyncMock()
        with patch.object(protocol.asyncio, "open_connection", return_value=(None, writer)), patch.object(
            protocol, "_read_register", side_effect=read
        ) as reads:
            result = await protocol.read_snapshot("host", "name", 802, MagicMock())
        addresses = [call.args[2] for call in reads.await_args_list]
        self.assertIn(0x001A, addresses)
        self.assertNotIn(0x0680, addresses)
        self.assertIn(0x0683, addresses)
        self.assertIsNone(result["electric_power"])
        self.assertEqual(result["thermal_power"], -1)
        self.assertEqual(result["compressor_starts"], 65535)
        self.assertEqual(result["heat_pump_state"], "fault")

    async def test_retry_once(self):
        for result in ({"electric_power": 100}, protocol.ProtocolError("failed")):
            with (
                patch.object(protocol, "read_snapshot", side_effect=[TimeoutError(), result]) as read,
                patch.object(protocol.asyncio, "sleep") as sleep,
            ):
                if isinstance(result, Exception):
                    with self.assertRaises(protocol.ProtocolError):
                        await protocol.poll_snapshot("host", "name", 502, MagicMock())
                else:
                    self.assertEqual(await protocol.poll_snapshot("host", "name", 502, MagicMock()), result)
                sleep.assert_awaited_once_with(2)
                self.assertEqual(read.await_count, 2)


class ProtocolTests(unittest.TestCase):
    def test_startup_and_missing_heat(self):
        now = datetime(2026, 1, 1, 12, tzinfo=UTC)
        meter = protocol.CopAccumulator()
        sample = {"heat_pump_state": "heating_priority", "electric_power": 900,
                      "thermal_power": 0, "compressor_frequency": 0}
        meter.observe(sample, 0, 10, local_now=now)
        meter.observe(sample | {"thermal_power": 3600, "compressor_frequency": 40}, 10, 10, local_now=now)
        meter.observe(sample | {"thermal_power": None}, 20, 10, local_now=now)
        meter.observe(sample, 50, 10, local_now=now)
        self.assertAlmostEqual(meter.energy()["electric_energy_heating"], 0.0125)
        self.assertAlmostEqual(meter.energy()["thermal_energy_heating"], 0.01)
        for period in ("estimated", *protocol.COP_PERIODS):
            self.assertEqual(meter.values()[period + "_cop_heating"], 2)

    def test_upgrade_preserves_energy_only(self):
        old = {"dhw": {"electric": 360000, "thermal": 720000},
               "heating": {"electric": 0, "thermal": 0}}
        meter = protocol.CopAccumulator(old)
        self.assertEqual(meter.energy()["electric_energy_dhw"], 1)
        self.assertIsNone(meter.values()["estimated_cop"])

    def test_gap_boundaries_and_coverage(self):
        cop = protocol.CopAccumulator()
        first = {"heat_pump_state": "dhw_priority", "electric_power": 1000,
                 "thermal_power": 4000, "compressor_frequency": 40}
        last = first | {"electric_power": 2000, "thermal_power": 6000}
        cop.observe(first, 0, 10)
        self.assertTrue(cop.observe(last, 20, 10))
        self.assertTrue(cop.observe(first, 80, 10))
        self.assertAlmostEqual(cop.energy()["electric_energy"], 110 / 3600)
        self.assertAlmostEqual(cop.energy()["thermal_energy_dhw"], 380 / 3600)
        self.assertEqual(cop.values()["estimated_cop"], 3.45)
        self.assertFalse(cop.observe(last, 141, 10))
        self.assertFalse(cop.observe(first, 172, 10, max_gap=30))
        self.assertEqual(cop.diagnostics()["estimated_duration"], 60)
        self.assertEqual(cop.diagnostics()["data_coverage"], round(8000 / 172, 2))

    def test_incompatible_gap_restarts_from_latest_sample(self):
        hot = {"heat_pump_state": "dhw_priority", "electric_power": 1000,
               "thermal_power": 4000, "compressor_frequency": 40}
        for change in ({"heat_pump_state": "heating_priority"}, {"compressor_frequency": 0},
                       {"compressor_frequency": None}):
            cop = protocol.CopAccumulator()
            cop.observe(hot, 0, 10)
            self.assertFalse(cop.observe(hot | change, 30, 10))
            self.assertTrue(cop.observe(hot, 40, 10))
            self.assertAlmostEqual(cop.energy()["electric_energy"], 10 / 3600)
            self.assertEqual(cop.diagnostics()["data_coverage"], 25)


    def test_multicast_browse_collects_advertised_devices(self):
        info = MagicMock()
        info.server = "hpcb-example.local."
        info.port = 802
        info.parsed_addresses.return_value = ["192.0.2.5"]
        zeroconf = MagicMock()
        with (patch.object(protocol, "ServiceBrowser") as browser,
              patch.object(protocol, "Event") as event):
            zeroconf.get_service_info.return_value = info
            browser_instance = MagicMock()
            browser.side_effect = lambda zc, type_, listener: (
                listener.add_service(zc, type_, "hpcb-example." + type_)
                or browser_instance
            )

            services = protocol.discover_all(zeroconf, timeout=0)

            self.assertEqual(services, [protocol.Service("hpcb-example.local", "192.0.2.5", 802)])
            info.parsed_addresses.assert_called_once_with(protocol.IPVersion.V4Only)
            event.return_value.wait.assert_called_once_with(0)
            browser.assert_called_once_with(zeroconf, protocol.MODBUS_SERVICE, ANY)
            browser_instance.cancel.assert_called_once()
            zeroconf.close.assert_not_called()

    def test_multicast_browse_skips_service_without_port(self):
        info = MagicMock()
        info.server = "hpcb-example.local."
        info.port = None
        info.parsed_addresses.return_value = ["192.0.2.5"]
        zeroconf = MagicMock()
        with (patch.object(protocol, "ServiceBrowser") as browser,
              patch.object(protocol, "Event")):
            zeroconf.get_service_info.return_value = info
            browser.side_effect = lambda zc, type_, listener: (
                listener.add_service(zc, type_, "hpcb-example." + type_)
                or MagicMock()
            )

            self.assertEqual(protocol.discover_all(zeroconf, timeout=0), [])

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

    def test_other_unsupported_request_exceptions_are_optional_register_errors(self):
        for code in (1, 3, 4):
            with self.subTest(code=code):
                reader = FakeReader(struct.pack("!HHHB", 7, 0, 3, 1) + bytes((0x84, code)))
                with self.assertRaisesRegex(protocol.RegisterUnavailable, f"exception 0x{code:02X}"):
                    run_immediate(protocol._read_register(reader, FakeWriter(), 0x0045, 7))

    def test_busy_exception_remains_an_error(self):
        reader = FakeReader(struct.pack("!HHHB", 7, 0, 3, 1) + b"\x84\x06")
        with self.assertRaisesRegex(protocol.ProtocolError, "exception 0x06"):
            run_immediate(protocol._read_register(reader, FakeWriter(), 0x0045, 7))

    def test_invalid_reply_includes_pdu_for_diagnosis(self):
        reader = FakeReader(struct.pack("!HHHB", 7, 0, 3, 1) + b"\x04\x00")
        with self.assertRaisesRegex(protocol.ProtocolError, "PDU 04 00"):
            run_immediate(protocol._read_register(reader, FakeWriter(), 0x0045, 7))

    def test_outdoor_temperature(self):
        self.assertEqual(protocol.REGISTERS["outdoor_temperature"][0], 0x0121)
        self.assertEqual(protocol.decode("outdoor_temperature", 73), 7.3)
        self.assertEqual(protocol.decode("outdoor_temperature", 0xFFFF), -0.1)

    def test_signed_cooling_power(self):
        self.assertEqual(protocol.decode("thermal_power", 0xFC18), -1000)

    def test_estimated_cop_follows_operating_mode(self):
        values = {"heat_pump_state": "dhw_priority", "thermal_power": 2437,
                  "electric_power": 502, "compressor_frequency": 42.4}
        for mode in ("dhw", "heating"):
            for priority in ("priority", "no_priority"):
                with self.subTest(mode=mode, priority=priority):
                    active = values | {"heat_pump_state": f"{mode}_{priority}"}
                    self.assertEqual(protocol.estimate_cop(active, mode), 4.85)
                    self.assertIsNone(protocol.estimate_cop(active, "heating" if mode == "dhw" else "dhw"))
        for state in ("off", "cooling_priority", "dhw_handover", "heating_handover", "program_active"):
            with self.subTest(state=state):
                self.assertIsNone(protocol.estimate_cop(values | {"heat_pump_state": state}, "dhw"))
                self.assertIsNone(protocol.estimate_cop(values | {"heat_pump_state": state}, "heating"))
        for overrides in (
            {"thermal_power": -1000},
            {"electric_power": 0},
            {"compressor_frequency": 0},
            {"thermal_power": None},
        ):
            with self.subTest(overrides=overrides):
                self.assertIsNone(protocol.estimate_cop(values | overrides, "dhw"))

    def test_calendar_cop_crossing_monday_and_restart(self):
        hot = {"heat_pump_state": "dhw_priority", "electric_power": 1000,
               "thermal_power": 4000, "compressor_frequency": 40}
        heat = hot | {"heat_pump_state": "heating_priority", "thermal_power": 2000}
        midnight = datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=1)))
        cop = protocol.CopAccumulator()
        cop.observe(hot, 0, 10, local_now=midnight - timedelta(seconds=5))
        self.assertIsNone(cop.values()["daily_cop"])
        cop.observe(heat, 10, 10, local_now=midnight + timedelta(seconds=5))
        self.assertEqual(cop.values()["instantaneous_cop"], 2)
        self.assertIsNone(cop.values()["instantaneous_cop_dhw"])
        cop.observe({}, 20, 10, local_now=midnight + timedelta(seconds=15))
        self.assertIsNone(cop.values()["instantaneous_cop"])
        self.assertEqual(cop.values()["estimated_cop"], 3)
        restored = protocol.CopAccumulator(cop.totals)
        restored.observe({}, 30, 10, local_now=midnight + timedelta(seconds=25))
        for period in protocol.COP_PERIODS:
            self.assertEqual(restored.values()[period + "_cop"], 2.67)
            self.assertEqual(restored.values()[period + "_cop_dhw"], 4)
            self.assertEqual(restored.values()[period + "_cop_heating"], 2)
        for days, expired in [(1, 1), (7, 2), (31, 3), (366, 4)]:
            restored.observe(hot, days * 86400, 10, local_now=midnight + timedelta(days=days))
            for index, period in enumerate(protocol.COP_PERIODS):
                self.assertEqual(restored.values()[period + "_cop"], None if index < expired else 2.67)

    def test_energy_tracks_elapsed_time_and_excludes_gaps(self):
        cop = protocol.CopAccumulator()
        hot = {"heat_pump_state": "dhw_priority", "electric_power": 1000,
               "thermal_power": 4000, "compressor_frequency": 40}
        heat = hot | {"heat_pump_state": "heating_priority", "thermal_power": 2000}
        idle = {"electric_power": 100}
        self.assertFalse(cop.observe(hot, 0, 10))
        self.assertTrue(cop.observe(heat, 12, 10))
        self.assertTrue(cop.observe(idle, 20, 10))
        self.assertTrue(cop.observe(idle, 30, 10))
        self.assertFalse(cop.observe(hot, 90, 10))
        energy = cop.energy()
        self.assertAlmostEqual(energy["electric_energy"], 21 / 3600)
        self.assertAlmostEqual(energy["electric_energy_combined"], 20 / 3600)
        self.assertAlmostEqual(energy["thermal_energy_dhw"], 48 / 3600)
        self.assertAlmostEqual(energy["thermal_energy_heating"], 16 / 3600)
        self.assertEqual(cop.values()["estimated_cop"], 3.2)
        restored = protocol.CopAccumulator(cop.totals)
        self.assertFalse(restored.observe(hot, 100, 10))
        self.assertEqual(restored.energy(), energy)

    def test_cop_accumulator_retains_mode_averages_and_weights_combined_value(self):
        cop = protocol.CopAccumulator()
        dhw = {"heat_pump_state": "dhw_priority", "thermal_power": 4000,
               "electric_power": 1000, "compressor_frequency": 40}
        heating = dhw | {"heat_pump_state": "heating_no_priority",
                         "thermal_power": 2000, "electric_power": 1000}
        self.assertEqual(cop.values(), {"estimated_cop_dhw": None,
                                        "estimated_cop_heating": None, "estimated_cop": None})
        self.assertTrue(cop.add(dhw))
        self.assertEqual(cop.values()["estimated_cop_dhw"], 4.0)
        self.assertTrue(cop.add(heating))
        self.assertEqual(cop.values(), {"estimated_cop_dhw": 4.0,
                                        "estimated_cop_heating": 2.0, "estimated_cop": 3.0})
        self.assertFalse(cop.add(dhw | {"heat_pump_state": "off"}))
        self.assertTrue(cop.add(dhw | {"electric_power": None}))
        self.assertEqual(cop.values()["estimated_cop"], 3.0)
        self.assertEqual(protocol.CopAccumulator(cop.totals).values(), cop.values())


if __name__ == "__main__":
    unittest.main()
