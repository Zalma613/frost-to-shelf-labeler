"""A4 matricalap nyomtatása a szerver gépéről: a lapot a szerver állítja össze (PDF), és az operációs rendszer
alapértelmezett nyomtatójára küldi. A telefon csak a kész matrica képét küldi fel."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image

from .printer import PrinterError, decode_data_url

DPI = 300
PAGE_W, PAGE_H = round(210 / 25.4 * DPI), round(297 / 25.4 * DPI)


def compose_pages(label: Image.Image, qty: int, cols: int, rows: int, start: int) -> list[Image.Image]:
    """A matricát `qty` példányban a rács `start` (0-tól) számú helyétől kezdve rakja le; lapok listáját adja."""
    per = cols * rows
    total = start + qty
    cw, ch = PAGE_W // cols, PAGE_H // rows
    pad = round(2 / 25.4 * DPI)
    k = min((cw - 2 * pad) / label.width, (ch - 2 * pad) / label.height)
    k = max(1, int(k)) if k >= 1 else k                      # egész nagyítás: a 1 bites kép éles marad
    img = label.convert("L").resize((max(1, round(label.width * k)), max(1, round(label.height * k))),
                                    Image.NEAREST if k >= 1 else Image.LANCZOS)
    pages = []
    for p in range(-(-total // per)):
        page = Image.new("L", (PAGE_W, PAGE_H), 255)
        for i in range(per):
            n = p * per + i
            if start <= n < total:
                r, c = divmod(i, cols)
                page.paste(img, (c * cw + (cw - img.width) // 2, r * ch + (ch - img.height) // 2))
        pages.append(page)
    return pages


def send_to_os(path: Path) -> None:
    """A PDF-et az alapértelmezett nyomtatóra küldi (Windows: ShellExecute „print”; Linux/macOS: lp)."""
    if sys.platform.startswith("win"):
        os.startfile(str(path), "print")                      # type: ignore[attr-defined]
        return
    cmd = shutil.which("lp") or shutil.which("lpr")
    if not cmd:
        raise PrinterError("A gépen nincs nyomtató-parancs (lp). A lap PDF-ként elmentve: " + str(path))
    r = subprocess.run([cmd, str(path)], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise PrinterError("A nyomtatás nem indult el: " + (r.stderr.strip() or "ismeretlen hiba"))


def print_sheet(data_url: str, qty: int, cols: int, rows: int, start: int, out_dir: Path) -> int:
    """Összeállítja és kinyomtatja a lapot; az új „következő szabad hely” (0-tól) értékkel tér vissza."""
    label = decode_data_url(data_url)
    pages = compose_pages(label, qty, cols, rows, start)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in sorted(out_dir.glob("matricalap_*.pdf"))[:-20]:   # a régieket takarítjuk
        old.unlink(missing_ok=True)
    path = out_dir / f"matricalap_{datetime.now():%Y%m%d_%H%M%S}.pdf"
    pages[0].save(path, "PDF", resolution=DPI, save_all=True, append_images=pages[1:])
    send_to_os(path)
    return (start + qty) % (cols * rows)
