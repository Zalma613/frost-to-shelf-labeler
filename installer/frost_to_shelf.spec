# PyInstaller: pyinstaller installer/frost_to_shelf.spec  (a repó gyökeréből)
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [("static", "static"), ("config.json", "."), ("templates/README.md", "templates")]
binaries, hiddenimports = [], collect_submodules("uvicorn") + collect_submodules("app")
for pkg in ("docx", "openpyxl", "tzdata", "bleak", "serial"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

a = Analysis(["run.py"], pathex=["."], datas=datas, binaries=binaries,
             hiddenimports=hiddenimports, excludes=["pytest", "tkinter"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FrostToShelf",
          console=True, icon="installer/app.ico")
coll = COLLECT(exe, a.binaries, a.datas, name="FrostToShelf")
