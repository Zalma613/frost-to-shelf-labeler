"""HTTPS-tanúsítvány kézi (újra)generálása. A run.py egyébként magától létrehozza.

A helyi CA (certs/ca.pem) csak egyszer készül; a szervertanúsítvány minden futtatáskor újra.

Használat: python make_cert.py [további IP-címek vagy nevek...]
"""
import sys

from app import certs

names = certs.wanted_names(sys.argv[1:])
certs.migrate_legacy()
if not certs.ca_is_current():
    certs.make_ca()
path = certs.make_cert(names)
print(f"Kész: {path}  (címek: {', '.join(names)})")
