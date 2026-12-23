"""HTTPS a helyi hálózathoz (kamera + Web Bluetooth telefonon, tableten).

Kétszintű, névkorlátozott megoldás:
  * helyi CA (certs/ca.pem + ca-key.pem): egyszer jön létre, 5 évig érvényes, `path_length=0`, és a NameConstraints
    miatt csak magánhálózati IP-címekre és .local / localhost nevekre állíthat ki tanúsítványt. A telefonra
    ezt kell telepíteni. IP-cím változásakor NEM készül újra.
  * szervertanúsítvány (certs/cert.pem + key.pem): `ca=False`, SERVER_AUTH, 397 nap (az iOS ennél hosszabbat nem
    fogad el). IP-váltáskor vagy lejárat előtt 30 nappal csak ez készül újra.
"""
import datetime
import ipaddress
import os
import shutil
import sys
from pathlib import Path

from .db import BASE_DIR
from .netinfo import local_ips

CERT_DIR = BASE_DIR / "certs"

CA_YEARS_DAYS = 5 * 365
SERVER_DAYS = 397
RENEW_BEFORE = datetime.timedelta(days=30)
PERMITTED_NETS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16"]
PERMITTED_DNS = ["localhost", ".local"]
OLD_CERT_MSG = "A korábbi tanúsítványt távolítsd el a telefonokról, és telepítsd az újat (Beállítások → Megnyitás telefonon)."


def _allowed(name: str) -> bool:
    """A CA névkorlátozása szerint kiállítható-e a név."""
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return name == "localhost" or name.endswith(".local")
    return any(ip in ipaddress.ip_network(n) for n in PERMITTED_NETS)


def wanted_names(extra: list[str] | None = None) -> list[str]:
    names = list(dict.fromkeys(["localhost", "127.0.0.1", *local_ips(), *(extra or [])]))
    return [n for n in names if _allowed(n)]


def _san_names(cert) -> set[str]:
    from cryptography import x509
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return set()
    return {str(i.value) for i in san}


def _load_cert(path: Path):
    from cryptography import x509
    try:
        return x509.load_pem_x509_certificate(path.read_bytes())
    except (OSError, ValueError):
        return None


def _is_unconstrained_ca(cert) -> bool:
    """A régi (1.2.x) tanúsítvány: ca=True névkorlátozás nélkül."""
    from cryptography import x509
    try:
        bc = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        return False
    try:
        cert.extensions.get_extension_for_class(x509.NameConstraints)
        return False
    except x509.ExtensionNotFound:
        return bool(bc.ca)


def _write_private(path: Path, key) -> None:
    from cryptography.hazmat.primitives import serialization
    path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    if not sys.platform.startswith("win"):
        os.chmod(path, 0o600)


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def make_ca() -> Path:
    """Új helyi CA (ca.pem + ca-key.pem). A régi szervertanúsítvány ilyenkor érvénytelenné válik."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    CERT_DIR.mkdir(exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Frost to Shelf helyi CA"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Frost to Shelf")])
    nc = x509.NameConstraints(
        permitted_subtrees=[x509.IPAddress(ipaddress.ip_network(n)) for n in PERMITTED_NETS]
        + [x509.DNSName(d) for d in PERMITTED_DNS],
        excluded_subtrees=None)
    start = _utcnow() - datetime.timedelta(hours=1)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=CA_YEARS_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                                     encipher_only=False, decipher_only=False), critical=True)
        .add_extension(nc, critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_private(CERT_DIR / "ca-key.pem", key)
    (CERT_DIR / "ca.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return CERT_DIR / "ca.pem"


def make_cert(names: list[str]) -> Path:
    """Új szervertanúsítvány a meglévő CA aláírásával (ha nincs CA, előbb az készül el)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    CERT_DIR.mkdir(exist_ok=True)
    if not ((CERT_DIR / "ca.pem").exists() and (CERT_DIR / "ca-key.pem").exists()):
        make_ca()
    ca = x509.load_pem_x509_certificate((CERT_DIR / "ca.pem").read_bytes())
    ca_key = serialization.load_pem_private_key((CERT_DIR / "ca-key.pem").read_bytes(), password=None)
    names = [n for n in names if _allowed(n)] or ["localhost"]
    alt = []
    for n in names:
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            alt.append(x509.DNSName(n))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    start = _utcnow() - datetime.timedelta(hours=1)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fresh-corner.local")]))
        .issuer_name(ca.subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=SERVER_DAYS - 1))
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                                     encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _write_private(CERT_DIR / "key.pem", key)
    (CERT_DIR / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return CERT_DIR / "cert.pem"


def ca_is_current() -> bool:
    ca = _load_cert(CERT_DIR / "ca.pem")
    return bool(ca and (CERT_DIR / "ca-key.pem").exists() and ca.not_valid_after_utc - _utcnow() > RENEW_BEFORE)


def cert_is_current(names: list[str]) -> bool:
    """Igaz, ha a szervertanúsítvány a mostani CA-tól való, nem jár le 30 napon belül, és minden mostani cím szerepel benne."""
    from cryptography import x509
    cert, ca = _load_cert(CERT_DIR / "cert.pem"), _load_cert(CERT_DIR / "ca.pem")
    if not (cert and ca and (CERT_DIR / "key.pem").exists()):
        return False
    try:
        if cert.issuer != ca.subject or cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            return False
        cert.verify_directly_issued_by(ca)
    except Exception:  # noqa: BLE001 – bármi hiba: újra kell készíteni
        return False
    left = cert.not_valid_after_utc - _utcnow()
    return left > RENEW_BEFORE and set(n for n in names if _allowed(n)) <= _san_names(cert)


def migrate_legacy() -> bool:
    """A régi, korlátlan gyökértanúsítványt (ca=True, névkorlátozás nélkül) a certs/old/ mappába teszi."""
    old = _load_cert(CERT_DIR / "cert.pem")
    if not (old and _is_unconstrained_ca(old)):
        return False
    dest = CERT_DIR / "old"
    dest.mkdir(exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    for f in ("cert.pem", "key.pem"):
        if (CERT_DIR / f).exists():
            shutil.move(str(CERT_DIR / f), dest / f"{Path(f).stem}_{stamp}.pem")
    print(f"\n  FIGYELEM: {OLD_CERT_MSG}\n")
    return True


def ensure_cert(extra: list[str] | None = None) -> tuple[str, str]:
    """Gondoskodik a CA-ról és a szervertanúsítványról. (cert, key) útvonalak a szerverhez.
    A CA csak az első indításkor (vagy a régi, korlátlan tanúsítvány cseréjekor) készül; új IP-címnél csak a szerver-tanúsítvány."""
    migrate_legacy()
    CERT_DIR.mkdir(exist_ok=True)
    if not ca_is_current():
        make_ca()
        if (CERT_DIR / "cert.pem").exists():
            print(f"\n  FIGYELEM: új helyi CA készült. {OLD_CERT_MSG}\n")
    names = wanted_names(extra)
    if not cert_is_current(names):
        make_cert(names)
    return str(CERT_DIR / "cert.pem"), str(CERT_DIR / "key.pem")
