"""Indítás: python run.py [--port 8000] [--http] [--host 127.0.0.1]

Alapból HTTPS-en indul (a telefon kamerája és a Web Bluetooth csak így működik a hálózaton), a tanúsítványt
magától létrehozza. --http: sima HTTP. Ha csak ezen a gépen használod (--host 127.0.0.1), HTTP az alap.
"""
import argparse
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn

from app.db import BASE_DIR as BASE  # telepítve: %LOCALAPPDATA%\FrostToShelf
from app.netinfo import local_ips


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # csővezetékben / régi kódlapú konzolon se haljon el az ékezetes kiírás
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Fresh Corner kiolvasztás szerver")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--https", action="store_true", help="HTTPS kényszerítése (a 0.0.0.0 címen ez az alap)")
    ap.add_argument("--http", action="store_true", help="sima HTTP (nem ajánlott: telefonon nem működik a kamera)")
    args = ap.parse_args()

    use_https = not args.http and (args.https or args.host not in ("127.0.0.1", "localhost"))
    ssl = {}
    if use_https:
        try:
            from app.certs import ensure_cert
            cert, key = ensure_cert()
            ssl = {"ssl_certfile": cert, "ssl_keyfile": key}
        except ImportError:
            print("\n  FIGYELEM: a `cryptography` csomag hiányzik, ezért HTTPS nélkül indul (pip install cryptography).")
            use_https = False

    scheme = "https" if use_https else "http"
    print("\n  Fresh Corner kiolvasztás fut:")
    print(f"    Ezen a gépen:   {scheme}://localhost:{args.port}")
    if args.host not in ("127.0.0.1", "localhost"):
        for ip in local_ips():
            print(f"    Hálózaton:      {scheme}://{ip}:{args.port}")
    if use_https:
        print("    Telefonon az első megnyitáskor a böngésző figyelmeztet: Speciális → Tovább (egyszeri).")
    print("    A telefonos címet QR-kódként a Beállítások alján találod.\n")
    frozen = getattr(sys, "frozen", False)
    if frozen:  # telepített változat: böngésző automatikus megnyitása
        threading.Timer(1.5, lambda: webbrowser.open(f"{scheme}://localhost:{args.port}")).start()
    target = "app.main:app"
    if frozen:  # PyInstallerben a szöveges import nem megbízható
        from app.main import app
        target = app
    uvicorn.run(target, host=args.host, port=args.port, **ssl)


if __name__ == "__main__":
    main()
