# PyInstaller: pyinstaller installer/frost_to_shelf.spec  (a repó gyökeréből)
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # SPECPATH = installer/
datas = [(ROOT + "/static", "static"), (ROOT + "/config.json", "."), (ROOT + "/templates/README.md", "templates")]
binaries, hiddenimports = [], collect_submodules("uvicorn") + collect_submodules("app")
for pkg in ("zxingcpp", "rapidocr_onnxruntime", "onnxruntime", "cryptography", "docx", "openpyxl", "tzdata", "bleak", "serial"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

a = Analysis([ROOT + "/run.py"], pathex=[ROOT], datas=datas, binaries=binaries,
             hiddenimports=hiddenimports, excludes=["pytest", "tkinter"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FrostToShelf",
          console=True, icon=ROOT + "/installer/app.ico")
coll = COLLECT(exe, a.binaries, a.datas, name="FrostToShelf")
