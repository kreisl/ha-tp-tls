"""Discover one heat pump service on the local multicast network."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Event

from zeroconf import ServiceBrowser, ServiceListener, Zeroconf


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
        addresses = info.parsed_addresses()
        if not addresses:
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
