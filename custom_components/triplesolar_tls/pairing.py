"""One-time pairing with the Triple Solar CSR service."""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .protocol import PAIRING_SERVICE, ProtocolError, discover_at_ip


@dataclass(frozen=True)
class Credentials:
    hostname: str
    root_ca: str
    client_cert: str
    client_key: str


def pair_at_ip(host: str, expected_hostname: str) -> Credentials:
    """Exchange a new key's CSR during the heat pump's one-minute window."""
    service = discover_at_ip(PAIRING_SERVICE, host, timeout=5)
    if service.hostname.lower() != expected_hostname.lower():
        raise ProtocolError("Pairing service does not belong to the selected heat pump")

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "home-assistant-triplesolar")])
    csr = x509.CertificateSigningRequestBuilder().subject_name(name).sign(key, hashes.SHA256())

    # The one-time HTTPS endpoint has no established trust anchor yet.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    request = Request(
        f"https://{service.address}:{service.port}/csr",
        data=csr.public_bytes(serialization.Encoding.PEM),
        method="POST",
    )
    with opener.open(request, timeout=10) as response:
        bundle = response.read(65536)

    certificates = x509.load_pem_x509_certificates(bundle)
    if len(certificates) != 2:
        raise ProtocolError(f"Expected two pairing certificates, received {len(certificates)}")
    leaf, root = certificates
    leaf_key = leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    our_key = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if leaf_key != our_key:
        raise ProtocolError("Pairing certificate does not match the generated key")
    try:
        is_ca = root.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound as exc:
        raise ProtocolError("Pairing response has no root CA constraint") from exc
    if not is_ca:
        raise ProtocolError("Pairing response root certificate is not a CA")

    return Credentials(
        hostname=service.hostname,
        root_ca=root.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        client_cert=leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        client_key=key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii"),
    )
