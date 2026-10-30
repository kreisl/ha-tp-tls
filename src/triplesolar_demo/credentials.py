"""Store one paired device identity in a directory excluded from Git."""

from __future__ import annotations

import os
from pathlib import Path

ROOT_CA = "root_ca.pem"
CLIENT_CERT = "client_cert.pem"
CLIENT_KEY = "client_key.pem"
HOSTNAME = "device_hostname.txt"


def require_credentials(directory: Path) -> str:
    missing = [name for name in (ROOT_CA, CLIENT_CERT, CLIENT_KEY, HOSTNAME) if not (directory / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing {', '.join(missing)} in {directory}; run 'pair' first")
    hostname = (directory / HOSTNAME).read_text(encoding="utf-8").strip()
    if not hostname:
        raise ValueError("Stored heat pump hostname is empty")
    return hostname


def save_credentials(directory: Path, hostname: str, ca: bytes, cert: bytes, key: bytes) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any((directory / name).exists() for name in (ROOT_CA, CLIENT_CERT, CLIENT_KEY, HOSTNAME)):
        raise FileExistsError(f"Credentials already exist in {directory}; choose another --certs directory")
    for name, data in ((ROOT_CA, ca), (CLIENT_CERT, cert), (CLIENT_KEY, key)):
        path = directory / name
        with path.open("xb") as output:
            output.write(data)
        if os.name != "nt":
            path.chmod(0o600)
    (directory / HOSTNAME).write_text(hostname + "\n", encoding="utf-8")
