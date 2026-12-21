"""Verified TLS connection and individual read-only register requests."""

import ssl
from pathlib import Path

from cryptography import x509
from pymodbus.client import ModbusTlsClient

from .credentials import CLIENT_CERT, CLIENT_KEY, ROOT_CA, require_credentials
from .discovery import discover, discover_at_ip

MODBUS_SERVICE = "_mbap-s._tcp.local."

# Address, scale, signed, unit. From Triple Solar's PVT heat pump 5 Modbus API.
REGISTERS = {
    "heat_pump_state": (0x0000, 1, True, None),
    "dhw_tank_temperature": (0x0025, 0.1, True, "°C"),
    "heating_supply_temperature": (0x0045, 0.1, True, "°C"),
    "compressor_frequency": (0x0422, 0.1, False, "Hz"),
    "electric_power": (0x0680, 1, False, "W"),
    "thermal_power": (0x0681, 1, True, "W"),
}

STATES = {
    -1: "fault", 0: "off", 1: "dhw_priority", 2: "dhw_no_priority",
    3: "heating_priority", 4: "heating_no_priority", 5: "cooling_priority",
    6: "cooling_no_priority", 7: "program_active", 8: "dhw_handover",
    9: "heating_handover", 10: "cooling_handover",
}


class ReadError(RuntimeError):
    pass


def decode(name: str, raw: int) -> int | float | str:
    if not 0 <= raw <= 0xFFFF:
        raise ValueError(f"Invalid 16-bit register value: {raw}")
    _, scale, signed, _ = REGISTERS[name]
    value = raw - 0x10000 if signed and raw >= 0x8000 else raw
    if name == "heat_pump_state":
        return STATES.get(value, f"unknown({value})")
    return round(value * scale, 1) if scale != 1 else value


def estimate_cop(result: dict[str, dict[str, object]], mode: str) -> float | None:
    """Estimate instantaneous COP only during the requested operating mode."""
    if result["heat_pump_state"]["value"] not in (f"{mode}_priority", f"{mode}_no_priority"):
        return None
    thermal = result["thermal_power"]["value"]
    electric = result["electric_power"]["value"]
    frequency = result["compressor_frequency"]["value"]
    if (
        not isinstance(thermal, (int, float))
        or not isinstance(electric, (int, float))
        or not isinstance(frequency, (int, float))
    ):
        return None
    if thermal <= 0 or electric <= 0 or frequency <= 0:
        return None
    return round(thermal / electric, 2)


def _verify_identity(sock: ssl.SSLSocket, expected_hostname: str) -> None:
    der = sock.getpeercert(binary_form=True)
    if not der:
        raise ReadError("TLS peer did not present a certificate")
    certificate = x509.load_der_x509_certificate(der)
    try:
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound as exc:
        raise ReadError("TLS peer certificate has no DNS Subject Alternative Name") from exc
    valid_names = {name.rstrip(".").lower() for name in names.get_values_for_type(x509.DNSName)}
    if expected_hostname.rstrip(".").lower() not in valid_names:
        raise ReadError(f"TLS peer identity does not match paired host {expected_hostname}")


def read_once(certs_dir: Path, discovery_timeout: float = 10, host: str | None = None) -> dict[str, dict[str, object]]:
    hostname = require_credentials(certs_dir)
    service = (discover_at_ip(MODBUS_SERVICE, host, discovery_timeout, expected_hostname=hostname)
               if host else discover(MODBUS_SERVICE, discovery_timeout, expected_hostname=hostname))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(certs_dir / ROOT_CA))
    # The synchronous PyModbus TLS client does not pass server_hostname to ssl.wrap_socket.
    # Verify the peer name explicitly after the CA-verified handshake.
    context.check_hostname = False
    context.load_cert_chain(str(certs_dir / CLIENT_CERT), str(certs_dir / CLIENT_KEY))
    client = ModbusTlsClient(service.address, port=service.port, sslctx=context, timeout=5)
    try:
        if not client.connect():
            raise ReadError(f"Could not connect to {service.address}:{service.port}")
        if not isinstance(client.socket, ssl.SSLSocket):
            raise ReadError("TLS connection has no secure socket")
        _verify_identity(client.socket, hostname)
        result: dict[str, dict[str, object]] = {}
        for name, (address, _, _, unit) in REGISTERS.items():
            response = client.read_input_registers(address, count=1)
            if response.isError() or len(response.registers) != 1:
                if name == "heat_pump_state":
                    raise ReadError(f"Input register 0x{address:04X} ({name}) failed: {response}")
                result[name] = {"value": None, "unit": unit, "error": "register unavailable"}
                continue
            raw = response.registers[0]
            if name != "heat_pump_state" and raw == 0xFFFF:
                result[name] = {"value": None, "unit": unit, "error": "register not implemented"}
                continue
            result[name] = {"value": decode(name, raw), "unit": unit}
        result["estimated_cop_dhw"] = {"value": estimate_cop(result, "dhw"), "unit": None}
        result["estimated_cop_heating"] = {"value": estimate_cop(result, "heating"), "unit": None}
        result["estimated_cop"] = {
            "value": result["estimated_cop_dhw"]["value"] or result["estimated_cop_heating"]["value"],
            "unit": None,
        }
        return result
    finally:
        client.close()
