"""Indítás: python run.py [--port 8000] [--https]"""
import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn

from app.db import BASE_DIR as BASE  # telepítve: %LOCALAPPDATA%\FrostToShelf


def local_ips() -> list[str]:
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ips)


def main() -> None:
    ap = argparse.ArgumentParser(description="Fresh Corner kiolvasztás szerver")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--https", action="store_true", help="HTTPS a certs/ mappa tanúsítványával (make_cert.py)")
    args = ap.parse_args()

    ssl = {}
    if args.https:
        cert, key = BASE / "certs" / "cert.pem", BASE / "certs" / "key.pem"
        if not cert.exists():
            raise SystemExit("Nincs tanúsítvány. Futtasd előbb: python make_cert.py")
        ssl = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}

    scheme = "https" if args.https else "http"
    print("\n  Fresh Corner kiolvasztás fut:")
    print(f"    Ezen a gépen:   {scheme}://localhost:{args.port}")
    for ip in local_ips():
        print(f"    Hálózaton:      {scheme}://{ip}:{args.port}")
    print()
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
