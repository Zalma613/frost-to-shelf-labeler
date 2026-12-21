"""Önaláírt HTTPS tanúsítvány kézi (újra)generálása. A run.py egyébként magától létrehozza.

Használat: python make_cert.py [további IP-címek vagy nevek...]
"""
import sys

from app import certs

names = certs.wanted_names(sys.argv[1:])
path = certs.make_cert(names)
print(f"Kész: {path}  (címek: {', '.join(names)})")
