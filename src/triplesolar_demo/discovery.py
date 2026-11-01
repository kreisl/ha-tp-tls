"""Discover one heat pump service on the local multicast network."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Event
import ipaddress
import socket
import struct

from zeroconf import IPVersion, ServiceBrowser, ServiceListener, Zeroconf


class DiscoveryError(RuntimeError):
    pass


@dataclass(frozen=True)
class Service:
    hostname: str
    address: str
    port: int


class _Listener(ServiceListener):
    def __init__(self, expected_hostname: str | None):
        self.expected = expected_hostname.rstrip(".").lower() if expected_hostname else None
        self.found = Event()
        self.service: Service | None = None

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if info is None or not info.server:
            return
        hostname = info.server.rstrip(".")
        if self.expected and hostname.lower() != self.expected:
            return
        addresses = info.parsed_addresses(IPVersion.V4Only)
        if not addresses or not info.port:
            return
        self.service = Service(hostname, addresses[0], info.port)
        self.found.set()

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.add_service(zc, type_, name)

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        pass


def discover(service_type: str, timeout: float, expected_hostname: str | None = None) -> Service:
    listener = _Listener(expected_hostname)
    zc = Zeroconf()
    browser = ServiceBrowser(zc, service_type, listener)
    try:
        if not listener.found.wait(timeout) or listener.service is None:
            target = f" for {expected_hostname}" if expected_hostname else ""
            raise DiscoveryError(f"No {service_type} service{target} found within {timeout:g}s")
        return listener.service
    finally:
        browser.cancel()
        zc.close()


def _read_dns_name(packet: bytes, offset: int) -> tuple[str, int]:
    labels = []
    next_offset = None
    for _ in range(32):
        if offset >= len(packet):
            raise DiscoveryError("Truncated mDNS response")
        size = packet[offset]
        if size & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise DiscoveryError("Truncated mDNS name pointer")
            pointer = ((size & 0x3F) << 8) | packet[offset + 1]
            if pointer >= offset:
                raise DiscoveryError("Invalid mDNS name pointer")
            if next_offset is None:
                next_offset = offset + 2
            offset = pointer
            continue
        if size & 0xC0:
            raise DiscoveryError("Invalid mDNS label")
        offset += 1
        if size == 0:
            return ".".join(labels), next_offset if next_offset is not None else offset
        if offset + size > len(packet):
            raise DiscoveryError("Truncated mDNS label")
        labels.append(packet[offset:offset + size].decode("ascii"))
        offset += size
    raise DiscoveryError("mDNS name contains too many labels")


def _srv_from_response(packet: bytes, service_type: str, address: str) -> Service:
    if len(packet) < 12:
        raise DiscoveryError("Truncated mDNS response")
    _, flags, questions, answers, authorities, additional = struct.unpack_from("!HHHHHH", packet)
    if not flags & 0x8000:
        raise DiscoveryError("Received an mDNS query instead of a response")
    offset = 12
    for _ in range(questions):
        _, offset = _read_dns_name(packet, offset)
        offset += 4
    for _ in range(answers + authorities + additional):
        name, offset = _read_dns_name(packet, offset)
        if offset + 10 > len(packet):
            raise DiscoveryError("Truncated mDNS record")
        record_type, _, _, length = struct.unpack_from("!HHIH", packet, offset)
        offset += 10
        end = offset + length
        if end > len(packet):
            raise DiscoveryError("Truncated mDNS record data")
        if record_type == 33 and name.lower().endswith("." + service_type.rstrip(".").lower()):
            if length < 7:
                raise DiscoveryError("Truncated mDNS SRV record")
            port = struct.unpack_from("!H", packet, offset + 4)[0]
            hostname, _ = _read_dns_name(packet, offset + 6)
            return Service(hostname, address, port)
        offset = end
    raise DiscoveryError(f"No SRV record for {service_type} in heat pump response")


def discover_at_ip(service_type: str, address: str, timeout: float, expected_hostname: str | None = None) -> Service:
    """Query one device directly when multicast service browsing is unavailable."""
    try:
        address = str(ipaddress.IPv4Address(address))
    except ipaddress.AddressValueError as exc:
        raise DiscoveryError("--host must be the heat pump's IPv4 address") from exc
    labels = service_type.rstrip(".").split(".")
    question = b"".join(bytes((len(label),)) + label.encode("ascii") for label in labels) + b"\0"
    packet = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + question + struct.pack("!HH", 12, 0x8001)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(packet, (address, 5353))
        try:
            response, peer = sock.recvfrom(4096)
        except socket.timeout as exc:
            raise DiscoveryError(f"No {service_type} response from {address}") from exc
    if peer[0] != address:
        raise DiscoveryError("mDNS response came from a different device")
    service = _srv_from_response(response, service_type, address)
    if expected_hostname and service.hostname.rstrip(".").lower() != expected_hostname.rstrip(".").lower():
        raise DiscoveryError(f"Service at {address} belongs to {service.hostname}, not {expected_hostname}")
    return service
