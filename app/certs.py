"""Önaláírt HTTPS tanúsítvány a helyi hálózathoz (kamera + Web Bluetooth telefonon, tableten)."""
import datetime
import ipaddress
from pathlib import Path

from .netinfo import local_ips

CERT_DIR = Path(__file__).resolve().parent.parent / "certs"


def wanted_names(extra: list[str] | None = None) -> list[str]:
    return list(dict.fromkeys(["localhost", "127.0.0.1", *local_ips(), *(extra or [])]))


def _san_names(cert) -> set[str]:
    from cryptography import x509
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return set()
    return {str(i.value) for i in san}


def cert_is_current(names: list[str]) -> bool:
    """Igaz, ha van tanúsítvány, nem jár le egy hónapon belül, és minden mostani cím szerepel benne."""
    from cryptography import x509
    cert_p, key_p = CERT_DIR / "cert.pem", CERT_DIR / "key.pem"
    if not (cert_p.exists() and key_p.exists()):
        return False
    try:
        cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
    except ValueError:
        return False
    left = cert.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc)
    return left > datetime.timedelta(days=30) and set(names) <= _san_names(cert)


def make_cert(names: list[str]) -> Path:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    CERT_DIR.mkdir(exist_ok=True)
    alt = []
    for n in names:
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            alt.append(x509.DNSName(n))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fresh-corner.local")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    (CERT_DIR / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    (CERT_DIR / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return CERT_DIR / "cert.pem"


def ensure_cert(extra: list[str] | None = None) -> tuple[str, str]:
    """Létrehozza (vagy újra létrehozza, ha új IP-cím került a hálózatra) a tanúsítványt. (cert, key) útvonalak."""
    names = wanted_names(extra)
    if not cert_is_current(names):
        make_cert(names)
    return str(CERT_DIR / "cert.pem"), str(CERT_DIR / "key.pem")
