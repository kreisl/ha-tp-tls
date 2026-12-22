"""Small, read-only Modbus TLS client for the PVT heat pump 5.

The integration only needs function 0x04, so it carries no external Modbus
dependency. Each poll uses one CA-verified TLS connection and individual register reads.
"""

import asyncio
import ipaddress
import socket
import ssl
import struct
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event

from zeroconf import IPVersion, ServiceBrowser, ServiceListener, Zeroconf

DEFAULT_MAX_GAP = 60
MODBUS_SERVICE = "_mbap-s._tcp.local."
PAIRING_SERVICE = "_ts-csr._tcp.local."


class ProtocolError(Exception):
    """An invalid Modbus or mDNS reply."""


class DiscoveryTimeout(ProtocolError):
    """The device did not answer a service query."""


class RegisterUnavailable(ProtocolError):
    """The device does not implement an optional register."""


@dataclass(frozen=True)
class Service:
    hostname: str
    address: str
    port: int

    def is_pump(self) -> bool:
        return bool(self.port) and self.hostname.lower().startswith("hpcb-")


def advertised_pump(
    service_type: str, hostname: str, addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address],
    port: int | None,
) -> Service | None:
    """Filter generic Modbus TLS announcements before offering setup."""
    hostname = hostname.rstrip(".")
    if service_type != MODBUS_SERVICE or not port:
        return None
    for address in addresses:
        if isinstance(address, ipaddress.IPv4Address):
            service = Service(hostname, str(address), port)
            return service if service.is_pump() else None
    return None


class _DiscoveryListener(ServiceListener):
    """Collect heat pumps advertised on the local network."""

    def __init__(self) -> None:
        self.services: dict[str, Service] = {}

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if info is None or not info.server:
            return
        addresses = info.parsed_addresses(IPVersion.V4Only)
        if addresses and info.port:
            self.services[name] = Service(info.server.rstrip("."), addresses[0], info.port)

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.add_service(zc, type_, name)

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.services.pop(name, None)


def discover_all(zc: Zeroconf, service_type: str = MODBUS_SERVICE, timeout: float = 4) -> list[Service]:
    """Browse for heat pumps using Home Assistant's shared Zeroconf instance."""
    listener = _DiscoveryListener()
    browser = ServiceBrowser(zc, service_type, listener)
    try:
        Event().wait(timeout)
        return list(listener.services.values())
    finally:
        browser.cancel()


def _dns_name(packet: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    next_offset: int | None = None
    for _ in range(32):
        if offset >= len(packet):
            raise ProtocolError("Truncated mDNS name")
        size = packet[offset]
        if size & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise ProtocolError("Truncated mDNS pointer")
            pointer = ((size & 0x3F) << 8) | packet[offset + 1]
            if pointer >= offset:
                raise ProtocolError("Invalid mDNS pointer")
            if next_offset is None:
                next_offset = offset + 2
            offset = pointer
            continue
        if size & 0xC0:
            raise ProtocolError("Invalid mDNS label")
        offset += 1
        if size == 0:
            return ".".join(labels), next_offset if next_offset is not None else offset
        if offset + size > len(packet):
            raise ProtocolError("Truncated mDNS label")
        labels.append(packet[offset:offset + size].decode("ascii"))
        offset += size
    raise ProtocolError("mDNS name is too long")


def _service_from_response(packet: bytes, service_type: str, address: str) -> Service:
    if len(packet) < 12:
        raise ProtocolError("Truncated mDNS response")
    _, flags, questions, answers, authorities, additional = struct.unpack_from("!HHHHHH", packet)
    if not flags & 0x8000:
        raise ProtocolError("Received an mDNS query")
    offset = 12
    for _ in range(questions):
        _, offset = _dns_name(packet, offset)
        offset += 4
    for _ in range(answers + authorities + additional):
        name, offset = _dns_name(packet, offset)
        if offset + 10 > len(packet):
            raise ProtocolError("Truncated mDNS record")
        record_type, _, _, length = struct.unpack_from("!HHIH", packet, offset)
        offset += 10
        end = offset + length
        if end > len(packet):
            raise ProtocolError("Truncated mDNS record data")
        if record_type == 33 and name.lower().endswith("." + service_type.rstrip(".").lower()):
            if length < 7:
                raise ProtocolError("Truncated mDNS SRV record")
            port = struct.unpack_from("!H", packet, offset + 4)[0]
            hostname, _ = _dns_name(packet, offset + 6)
            return Service(hostname, address, port)
        offset = end
    raise ProtocolError(f"No {service_type} service at {address}")


def discover_at_ip(service_type: str, address: str, timeout: float = 3) -> Service:
    """Ask one heat pump directly for its advertised service and port."""
    address = str(ipaddress.IPv4Address(address))
    question = b"".join(
        bytes((len(label),)) + label.encode("ascii")
        for label in service_type.rstrip(".").split(".")
    ) + b"\0"
    query = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + question + struct.pack("!HH", 12, 0x8001)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        deadline = time.monotonic() + timeout
        # Retry lost datagrams while the pairing service starts up.
        while (remaining := deadline - time.monotonic()) > 0:
            sock.settimeout(min(1.0, remaining))
            sock.sendto(query, (address, 5353))
            try:
                packet, peer = sock.recvfrom(4096)
                break
            except TimeoutError:
                continue
        else:
            raise DiscoveryTimeout(f"No {service_type} reply from {address}")
    if peer[0] != address:
        raise ProtocolError("mDNS reply came from another device")
    return _service_from_response(packet, service_type, address)


def discover_pairing(host: str, expected_hostname: str, zc: Zeroconf) -> Service:
    """Try direct discovery, then browse the LAN for the selected pump."""
    try:
        service = discover_at_ip(PAIRING_SERVICE, host, timeout=5)
    except DiscoveryTimeout:
        for candidate in discover_all(zc, PAIRING_SERVICE):
            if candidate.address == host and candidate.hostname.lower() == expected_hostname.lower():
                return candidate
        raise
    if service.hostname.lower() != expected_hostname.lower():
        raise ProtocolError("Pairing service does not belong to the selected heat pump")
    return service


def make_ssl_context(root_ca: str, client_cert: str, client_key: str) -> ssl.SSLContext:
    """Load the client key into an SSL context without retaining a second copy."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=root_ca)
    with tempfile.TemporaryDirectory(prefix="triple_solar_modbus_tls_") as directory:
        cert_path = Path(directory) / "client.pem"
        key_path = Path(directory) / "client.key"
        cert_path.write_text(client_cert, encoding="ascii")
        key_path.write_text(client_key, encoding="ascii")
        key_path.chmod(0o600)
        context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return context


REGISTERS = {
    "heat_pump_state": (0x0000, 1, True),
    "dhw_tank_temperature": (0x0025, 0.1, True),
    "heating_supply_temperature": (0x0045, 0.1, True),
    "outdoor_temperature": (0x0121, 0.1, True),
    "compressor_frequency": (0x0422, 0.1, False),
    "compressor_starts": (0x0683, 1, False),
    "electric_power": (0x001A, 1, False),
    "thermal_power": (0x0681, 1, True),
}

STATES = {
    -1: "fault", 0: "off", 1: "dhw_priority", 2: "dhw_no_priority",
    3: "heating_priority", 4: "heating_no_priority", 5: "cooling_priority",
    6: "cooling_no_priority", 7: "program_active", 8: "dhw_handover",
    9: "heating_handover", 10: "cooling_handover",
}


def decode(name: str, raw: int) -> int | float | str:
    _, scale, signed = REGISTERS[name]
    value = raw - 0x10000 if signed and raw >= 0x8000 else raw
    if name == "heat_pump_state":
        return STATES.get(value, f"unknown({value})")
    return round(value * scale, 1) if scale != 1 else value


async def _read_register(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, address: int, transaction: int) -> int:
    # MBAP: transaction, protocol 0, length 6, unit 1; PDU: function 4, address, count 1.
    writer.write(struct.pack("!HHHBBHH", transaction, 0, 6, 1, 4, address, 1))
    await writer.drain()
    header = await reader.readexactly(7)
    response_id, protocol, length, unit = struct.unpack("!HHHB", header)
    if response_id != transaction or protocol != 0 or unit != 1 or not 2 <= length <= 253:
        raise ProtocolError("Invalid Modbus TLS response header")
    pdu = await reader.readexactly(length - 1)
    if len(pdu) == 2 and pdu[0] == 0x84:
        if pdu[1] in (1, 2, 3, 4):
            raise RegisterUnavailable(
                f"Input register 0x{address:04X} was rejected with Modbus exception 0x{pdu[1]:02X}"
            )
        raise ProtocolError(
            f"Input register 0x{address:04X} failed with Modbus exception 0x{pdu[1]:02X}"
        )
    if len(pdu) != 4 or pdu[:2] != b"\x04\x02":
        raise ProtocolError(f"Invalid Modbus response for input register 0x{address:04X}: PDU {pdu.hex(' ')}")
    return struct.unpack_from("!H", pdu, 2)[0]


def estimate_cop(values: dict[str, int | float | str | None], mode: str) -> float | None:
    """Estimate instantaneous COP only during the requested operating mode."""
    if values.get("heat_pump_state") not in (f"{mode}_priority", f"{mode}_no_priority"):
        return None
    thermal = values.get("thermal_power")
    electric = values.get("electric_power")
    frequency = values.get("compressor_frequency")
    if (
        not isinstance(thermal, (int, float))
        or not isinstance(electric, (int, float))
        or not isinstance(frequency, (int, float))
    ):
        return None
    if thermal < 0 or electric <= 0 or frequency <= 0:
        return None
    return round(thermal / electric, 2)


COP_PERIODS = ("daily", "weekly", "monthly", "yearly")


class CopAccumulator:
    """Track the ratio of accumulated thermal and electrical power samples."""

    def __init__(self, totals: dict[str, dict[str, float]] | None = None) -> None:
        self.totals = totals or {
            "dhw": {"thermal": 0.0, "electric": 0.0},
            "heating": {"thermal": 0.0, "electric": 0.0},
        }

        # Keep energy meter continuity, but never mix module and system COP.
        for mode in ("dhw", "heating"):
            self.totals.setdefault("system_" + mode, {"thermal": 0.0, "electric": 0.0})

        self.previous: tuple[float, dict[str, int | float | str | None]] | None = None

        self.period_seconds: dict[str, float] = {}
        self.elapsed = 0.0
        self.covered = 0.0
        self.estimated = 0.0
        self.missed = 0

    def observe_cycles(self, counter: float | str | None, local_now: datetime) -> bool:
        """Credit hardware counter changes to the day they are observed."""
        if not isinstance(counter, int):
            return False
        cycles = self.totals.setdefault("daily_cycles", {})
        day = local_now.date().toordinal()
        previous = cycles.get("counter")
        changed = cycles.get("day") != day
        if changed:
            cycles.update(day=day, count=0)
        if previous is not None:
            delta = counter - previous
            # Only infer a 16-bit wrap close to the boundary. Rebase other resets.
            if previous >= 0xFF00 and counter < 0x100:
                delta += 0x10000
            cycles["count"] += max(0, delta)
        cycles["counter"] = counter
        return changed or previous != counter

    def diagnostics(self) -> dict[str, float | None]:
        """Report session coverage between successful polls."""
        return {
            "missed_readings": self.missed,
            "estimated_duration": round(self.estimated, 1),
            "data_coverage": round(100 * self.covered / self.elapsed, 2) if self.elapsed else None,
        }

    def _refresh_periods(self, now: datetime) -> None:
        """Keep current calendar buckets and clip crossing intervals at local midnight."""
        today = now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        starts = {
            "daily": today,
            "weekly": today - timedelta(days=today.weekday()),
            "monthly": today.replace(day=1),
            "yearly": today.replace(month=1, day=1),
        }
        for period, start in starts.items():
            stamp = start.timestamp()
            self.period_seconds[period] = now.timestamp() - stamp
            for mode in ("dhw", "heating"):
                key = f"system_{period}_{mode}"
                if self.totals.get(key, {}).get("start") != stamp:
                    self.totals[key] = {"start": stamp, "thermal": 0.0, "electric": 0.0}

    def observe(
        self, values: dict[str, int | float | str | None], now: float,
        interval: float, max_gap: float = DEFAULT_MAX_GAP,
        *, local_now: datetime | None = None,
    ) -> bool:
        """Hold the last reading for short intervals and average compatible endpoints across gaps."""
        if local_now is not None:
            self._refresh_periods(local_now)
        previous = self.previous
        self.previous = (now, values.copy())
        if previous is None:
            return False
        start, sample = previous
        seconds = now - start
        if seconds <= 0:
            return False
        self.elapsed += seconds
        if seconds > max_gap:
            return False
        if seconds > interval * 2:
            state = sample.get("heat_pump_state")
            before = sample.get("compressor_frequency")
            after = values.get("compressor_frequency")
            if (
                state not in ("dhw_priority", "dhw_no_priority", "heating_priority", "heating_no_priority",
                              "cooling_priority", "cooling_no_priority", "off")
                or state != values.get("heat_pump_state")
                or not isinstance(before, (int, float))
                or not isinstance(after, (int, float))
                or (before > 0) != (after > 0)
            ):
                return False
            for key in ("electric_power", "thermal_power"):
                left, right = sample.get(key), values.get(key)
                if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                    sample[key] = (left + right) / 2
                else:
                    sample[key] = None
            if isinstance(sample.get("electric_power"), (int, float)):
                self.estimated += seconds
        if isinstance(sample.get("electric_power"), (int, float)):
            self.covered += seconds
        # Existing stored sums use one ten-second sample as their unit.
        changed = self.add(sample, seconds / 10)
        watts = sample.get("electric_power")
        if isinstance(watts, (int, float)) and watts > 0:
            meter = self.totals.setdefault("all", {"electric": 0.0})
            meter["electric"] += watts * seconds / 10
            changed = True
        return changed

    def energy(self) -> dict[str, float]:
        """Convert ten-second watt samples into kWh."""
        result = {"electric_energy": self.totals.get("all", {}).get("electric", 0.0) / 360_000}
        for kind in ("thermal", "electric"):
            for mode in ("dhw", "heating"):
                result[f"{kind}_energy_{mode}"] = self.totals[mode][kind] / 360_000
            result[f"{kind}_energy_combined"] = (
                result[f"{kind}_energy_dhw"] + result[f"{kind}_energy_heating"]
            )
        return result

    def add(self, values: dict[str, int | float | str | None], weight: float = 1.0) -> bool:
        """Meter each power independently and use paired samples for COP."""
        state = values.get("heat_pump_state")
        for mode in ("dhw", "heating"):
            if state not in (f"{mode}_priority", f"{mode}_no_priority"):
                continue
            electric = values.get("electric_power")
            thermal = values.get("thermal_power")
            changed = False
            for kind, watts in (("electric", electric), ("thermal", thermal)):
                if isinstance(watts, (int, float)) and watts > 0:
                    self.totals[mode][kind] += watts * weight
                    changed = True
            if isinstance(electric, (int, float)) and isinstance(thermal, (int, float)):
                # Zero useful heat still costs electricity during startup.
                for period in ("", *self.period_seconds):
                    prefix = f"{period}_" if period else ""
                    bucket = self.totals[f"system_{prefix}{mode}"]
                    portion = min(weight, self.period_seconds[period] / 10) if period else weight
                    bucket["thermal"] += max(0, thermal) * portion
                    bucket["electric"] += electric * portion
            return changed
        return False

    def values(self) -> dict[str, float | None]:
        """Return mode averages and the weighted combined average."""
        def ratio(thermal: float, electric: float) -> float | None:
            return round(thermal / electric, 2) if electric > 0 else None

        result = {}
        for period in ("", *self.period_seconds):
            prefix = f"{period}_" if period else ""
            key = f"{prefix}cop" if period else "estimated_cop"
            dhw = self.totals["system_" + prefix + "dhw"]
            heating = self.totals["system_" + prefix + "heating"]
            result[key + "_dhw"] = ratio(dhw["thermal"], dhw["electric"])
            result[key + "_heating"] = ratio(heating["thermal"], heating["electric"])
            result[key] = ratio(dhw["thermal"] + heating["thermal"],
                                dhw["electric"] + heating["electric"])
        if self.previous is not None:
            current = self.previous[1]
            hot = estimate_cop(current, "dhw")
            heat = estimate_cop(current, "heating")
            result["instantaneous_cop_dhw"] = hot
            result["instantaneous_cop_heating"] = heat
            result["instantaneous_cop"] = hot if hot is not None else heat
        return result


async def read_snapshot(host: str, hostname: str, port: int, context: ssl.SSLContext) -> dict[str, int | float | str | None]:
    """Read one snapshot over certificate- and hostname-verified TLS."""
    async with asyncio.timeout(15):
        reader, writer = await asyncio.open_connection(host, port, ssl=context, server_hostname=hostname)
        try:
            values: dict[str, int | float | str | None] = {}
            for transaction, (name, (address, _, _)) in enumerate(REGISTERS.items(), start=1):
                try:
                    raw = await _read_register(reader, writer, address, transaction)
                except RegisterUnavailable:
                    if name == "heat_pump_state":
                        raise
                    values[name] = None
                    continue
                # Single-register reads signal unsupported addresses by exception.
                values[name] = decode(name, raw)
            return values
        finally:
            writer.close()
            await writer.wait_closed()


async def poll_snapshot(host: str, hostname: str, port: int, context: ssl.SSLContext):
    """Retry a failed polling snapshot once, leaving pairing reads unchanged."""
    try:
        return await read_snapshot(host, hostname, port, context)
    except (OSError, asyncio.IncompleteReadError, ProtocolError):
        await asyncio.sleep(2)
        return await read_snapshot(host, hostname, port, context)
