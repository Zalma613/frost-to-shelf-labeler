"""Önaláírt HTTPS tanúsítvány a helyi hálózathoz (kamera + Web Bluetooth tableten).

Használat: python make_cert.py [további IP-címek vagy nevek...]
"""
import datetime
import ipaddress
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from run import local_ips

out = Path(__file__).resolve().parent / "certs"
out.mkdir(exist_ok=True)

names = ["localhost", "127.0.0.1", *local_ips(), *sys.argv[1:]]
alt = []
for n in dict.fromkeys(names):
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
(out / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                                serialization.NoEncryption()))
(out / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
print(f"Kész: {out / 'cert.pem'}  (címek: {', '.join(dict.fromkeys(names))})")
