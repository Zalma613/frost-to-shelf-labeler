# PyInstaller: pyinstaller installer/frost_to_shelf.spec  (a repó gyökeréből)
import os
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # SPECPATH = installer/
datas = [(ROOT + "/static", "static"), (ROOT + "/config.json", "."), (ROOT + "/templates/README.md", "templates")]
binaries, hiddenimports = [], collect_submodules("uvicorn") + collect_submodules("app")
for pkg in ("zxingcpp", "rapidocr_onnxruntime", "onnxruntime", "cryptography", "docx", "openpyxl", "tzdata", "bleak", "serial", "segno"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

mac = sys.platform == "darwin"
a = Analysis([ROOT + "/run.py"], pathex=[ROOT], datas=datas, binaries=binaries,
             hiddenimports=hiddenimports, excludes=["pytest"] + ([] if sys.platform == "darwin" else ["tkinter"]))
pyz = PYZ(a.pure)
icon = ROOT + ("/installer/app.icns" if mac else "/installer/app.ico" if sys.platform == "win32" else "/installer/app.png")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FrostToShelf",
          console=not mac, icon=icon if sys.platform != "linux" else None)
coll = COLLECT(exe, a.binaries, a.datas, name="FrostToShelf")
if mac:
    app = BUNDLE(coll, name="FrostToShelf.app", icon=icon, bundle_identifier="hu.freshcorner.frosttoshelf",
                 info_plist={"CFBundleShortVersionString": os.environ.get("APP_VERSION", "0.0.0"),
                             "NSHighResolutionCapable": True})
