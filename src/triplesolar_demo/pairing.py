"""One-time CSR exchange with the heat pump's short-lived pairing service."""

from __future__ import annotations

import hashlib
import ipaddress
import ssl
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .credentials import save_credentials
from .discovery import discover, discover_at_ip

PAIRING_SERVICE = "_ts-csr._tcp.local."


class PairingError(RuntimeError):
    pass


def pair(certs_dir: Path, discovery_timeout: float = 15, request_timeout: float = 10, host: str | None = None) -> tuple[str, str]:
    """Return the paired hostname and root CA fingerprint."""
    service = discover_at_ip(PAIRING_SERVICE, host, discovery_timeout) if host else discover(PAIRING_SERVICE, discovery_timeout)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "triplesolar-local-demo")])
    csr = x509.CertificateSigningRequestBuilder().subject_name(subject).sign(key, hashes.SHA256())
    csr_pem = csr.public_bytes(serialization.Encoding.PEM)

    # Pairing is trust-on-first-use: no CA exists until this single-use exchange.
    # A direct connection with proxies disabled avoids sending the CSR elsewhere.
    context = ssl._create_unverified_context()
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    address = service.address
    if ipaddress.ip_address(address).version == 6:
        address = f"[{address}]"
    url = f"https://{address}:{service.port}/csr"
    request = Request(url, data=csr_pem, method="POST")
    try:
        with opener.open(request, timeout=request_timeout) as response:
            bundle = response.read()
    except (HTTPError, URLError, TimeoutError) as exc:
        raise PairingError(f"CSR exchange at {url} failed: {exc}") from exc

    try:
        certificates = x509.load_pem_x509_certificates(bundle)
    except ValueError as exc:
        raise PairingError("Pairing response did not contain valid PEM certificates") from exc
    if len(certificates) != 2:
        raise PairingError(f"Expected client and root CA certificates; received {len(certificates)}")
    client_cert, root_ca = certificates
    if client_cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ) != key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ):
        raise PairingError("Returned client certificate does not match the generated key")
    try:
        constraints = root_ca.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound as exc:
        raise PairingError("Returned root certificate has no CA constraint") from exc
    if not constraints.ca:
        raise PairingError("Returned root certificate is not a CA")

    ca_pem = root_ca.public_bytes(serialization.Encoding.PEM)
    cert_pem = client_cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    save_credentials(certs_dir, service.hostname, ca_pem, cert_pem, key_pem)
    return service.hostname, hashlib.sha256(root_ca.public_bytes(serialization.Encoding.DER)).hexdigest()
