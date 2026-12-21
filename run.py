"""Indítás: python run.py [--port 8000] [--https]"""
import argparse
from pathlib import Path

import uvicorn

from app.netinfo import local_ips

BASE = Path(__file__).resolve().parent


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
    uvicorn.run("app.main:app", host=args.host, port=args.port, **ssl)


if __name__ == "__main__":
    main()
