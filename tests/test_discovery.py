import struct
import unittest

from triplesolar_demo.discovery import DiscoveryError, _srv_from_response


def name(value: str) -> bytes:
    return b"".join(bytes((len(label),)) + label.encode("ascii") for label in value.split(".")) + b"\0"


class TargetedDiscoveryTests(unittest.TestCase):
    def test_extracts_advertised_port_and_hostname(self):
        service_type = "_mbap-s._tcp.local."
        question = name(service_type.rstrip(".")) + struct.pack("!HH", 12, 0x8001)
        target = name("hpcb-example.local")
        data = struct.pack("!HHH", 0, 0, 802) + target
        answer = (name("hpcb-example._mbap-s._tcp.local")
                  + struct.pack("!HHIH", 33, 1, 10, len(data)) + data)
        packet = struct.pack("!HHHHHH", 0, 0x8400, 1, 1, 0, 0) + question + answer

        service = _srv_from_response(packet, service_type, "192.0.2.10")

        self.assertEqual(service.hostname, "hpcb-example.local")
        self.assertEqual(service.address, "192.0.2.10")
        self.assertEqual(service.port, 802)

    def test_rejects_truncated_response(self):
        with self.assertRaises(DiscoveryError):
            _srv_from_response(b"\x00", "_mbap-s._tcp.local.", "192.0.2.10")


if __name__ == "__main__":
    unittest.main()
