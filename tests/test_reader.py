import ssl
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from triplesolar_demo.reader import REGISTERS, ReadError, decode, estimate_cop, read_once


class RegisterDecodingTests(unittest.TestCase):
    def test_fault_state_uses_signed_16_bit_value(self):
        self.assertEqual(decode("heat_pump_state", 0xFFFF), "fault")

    def test_temperature_is_scaled_and_signed(self):
        self.assertEqual(decode("dhw_tank_temperature", 0xFF9C), -10.0)
        self.assertEqual(decode("dhw_tank_temperature", 0x0208), 52.0)

    def test_cooling_thermal_power_can_be_negative(self):
        self.assertEqual(decode("thermal_power", 0xFC18), -1000)

    def test_unknown_state_remains_visible(self):
        self.assertEqual(decode("heat_pump_state", 99), "unknown(99)")

    def test_bad_register_word_is_rejected(self):
        with self.assertRaises(ValueError):
            decode("electric_power", 0x10000)

    def test_cop_is_reported_only_for_matching_mode(self):
        result: dict[str, dict[str, object]] = {"heat_pump_state": {"value": "dhw_no_priority"},
                  "thermal_power": {"value": 2437}, "electric_power": {"value": 502},
                  "compressor_frequency": {"value": 42.4}}
        self.assertEqual(estimate_cop(result, "dhw"), 4.85)
        self.assertIsNone(estimate_cop(result, "heating"))
        result["heat_pump_state"]["value"] = "heating_no_priority"
        self.assertIsNone(estimate_cop(result, "dhw"))
        self.assertEqual(estimate_cop(result, "heating"), 4.85)

    @patch("triplesolar_demo.reader.ModbusTlsClient")
    @patch("triplesolar_demo.reader._verify_identity")
    @patch("triplesolar_demo.reader.ssl.SSLContext")
    @patch("triplesolar_demo.reader.discover")
    @patch("triplesolar_demo.reader.require_credentials", return_value="hpcb-test.local")
    def test_read_once_only_reads_input_registers_and_marks_missing_optional_value(
        self, _credentials, discovery, _context, _identity, client_class
    ):
        discovery.return_value = SimpleNamespace(address="192.0.2.10", port=802)
        client = client_class.return_value
        client.connect.return_value = True
        client.socket = MagicMock(spec=ssl.SSLSocket)
        words = [3, 0xFFFF, 370, 515, 1800, 4300]
        client.read_input_registers.side_effect = [
            SimpleNamespace(isError=lambda: False, registers=[word]) for word in words
        ]

        result = read_once(Path("certs"))

        self.assertEqual(result["heat_pump_state"]["value"], "heating_priority")
        self.assertIsNone(result["dhw_tank_temperature"]["value"])
        self.assertEqual(result["electric_power"]["value"], 1800)
        self.assertIsNone(result["estimated_cop_dhw"]["value"])
        self.assertEqual(result["estimated_cop_heating"]["value"], 2.39)
        self.assertEqual(result["estimated_cop"]["value"], 2.39)
        self.assertEqual(client.read_input_registers.call_count, len(REGISTERS))
        self.assertEqual(client.method_calls[-1][0], "close")

    @patch("triplesolar_demo.reader.ModbusTlsClient")
    @patch("triplesolar_demo.reader._verify_identity")
    @patch("triplesolar_demo.reader.ssl.SSLContext")
    @patch("triplesolar_demo.reader.discover")
    @patch("triplesolar_demo.reader.require_credentials", return_value="hpcb-test.local")
    def test_read_once_rejects_plain_socket(
        self, _credentials, discovery, _context, identity, client_class
    ):
        discovery.return_value = SimpleNamespace(address="192.0.2.10", port=802)
        client = client_class.return_value
        client.connect.return_value = True
        client.socket = MagicMock()

        with self.assertRaisesRegex(ReadError, "secure socket"):
            read_once(Path("certs"))

        identity.assert_not_called()
        client.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
