"""Füsttesz a csomagolt programon: python installer/smoke_test.py <futtatható> [port]

Elindítja a csomagolt appot, megvárja a /api/version választ, majd kipróbálja a szerveroldali
vonalkód- és OCR-olvasót. Minden operációs rendszeren ugyanígy fut."""
import base64
import json
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

exe = sys.argv[1]
port = sys.argv[2] if len(sys.argv) > 2 else "8765"
base = f"https://127.0.0.1:{port}"
ctx = ssl._create_unverified_context()  # önaláírt tanúsítvány


def call(path, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
        return json.loads(r.read())


proc = subprocess.Popen([exe, "--port", port, "--no-gui"])
try:
    for _ in range(40):
        time.sleep(1)
        try:
            print("verzió:", call("/api/version"))
            break
        except Exception:  # noqa: BLE001
            if proc.poll() is not None:
                sys.exit("A csomagolt alkalmazás kilépett indulás közben")
    else:
        sys.exit("A csomagolt alkalmazás nem indult el")
    img = "data:image/jpeg;base64," + base64.b64encode(Path("tests/scan/gs1_screen_photo.jpg").read_bytes()).decode()
    r = call("/api/scan", {"image": img, "mode": "code"})
    print("vonalkód:", ascii(r.get("code")))
    if not r.get("code"):
        sys.exit("A csomagolt vonalkód-olvasó nem talált kódot")
    print("OCR szöveg:", ascii(call("/api/scan", {"image": img, "mode": "expiry"}).get("text")))
finally:
    proc.kill()
