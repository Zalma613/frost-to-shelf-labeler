"""Képfeldolgozás a szerveren: vonalkód-olvasás (zxing-cpp) és a csomagolásra nyomtatott lejárat kiolvasása (RapidOCR).
A telefon csak képet küld, a számítást a szerver gépe végzi. Ha a csomagok hiányoznak, a hívó hibát kap, és a
böngészőbeli (lassabb) olvasóra esik vissza."""
from __future__ import annotations

import re
import threading
import time
from datetime import date

from PIL import Image, ImageOps

MAX_SIDE = 2000
_PLAUSIBLE = re.compile(r"^[A-Za-z0-9\-_()\x1d]{4,}$")
_PRIORITY = {"EAN13": 0, "EAN8": 0, "UPCA": 0, "UPCE": 0, "Code128": 1, "ITF": 2, "Code39": 3, "DataMatrix": 4, "QRCode": 5}


class VisionUnavailable(RuntimeError):
    pass


def _prep(img: Image.Image, side: int = MAX_SIDE) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max(img.size) > side:
        k = side / max(img.size)
        img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    return img


def read_codes(img: Image.Image, budget: float = 3.0, fast: bool = False) -> list[str]:
    """Az összes elfogadható vonalkód szövege, a legvalószínűbb elöl (EAN/Code128 a QR előtt)."""
    try:
        import zxingcpp
    except ImportError as exc:
        raise VisionUnavailable("zxing-cpp nincs telepítve") from exc
    img = _prep(img)
    gray = ImageOps.autocontrast(img.convert("L"), cutoff=1)
    w, h = img.size
    variants = [img, gray]
    if fast:                                    # sűrűn érkező kis képek: kontrasztos, eredeti, majd 2× nagyított (apró kódhoz)
        variants = [gray, img]
        if max(img.size) <= 1400:
            variants.append(gray.resize((img.width * 2, img.height * 2), Image.LANCZOS))
    crops = () if fast else ((0.5, 0.5, 0.7), (0.5, 0.3, 0.8), (0.5, 0.7, 0.8), (0.3, 0.5, 0.5), (0.7, 0.5, 0.5))
    for fx, fy, fw in crops:                    # nagyított kivágások
        cw = int(w * fw); ch = int(min(h, cw))
        x0 = max(0, min(w - cw, int(w * fx - cw / 2))); y0 = max(0, min(h - ch, int(h * fy - ch / 2)))
        c = gray.crop((x0, y0, x0 + cw, y0 + ch))
        if cw < 1400:
            c = c.resize((cw * 2, ch * 2), Image.LANCZOS)
        variants.append(c)
    t0 = time.time()
    found: dict[str, int] = {}
    for v in variants:
        for b in zxingcpp.read_barcodes(v):
            t = b.text or ""
            if _PLAUSIBLE.match(t):
                found.setdefault(t, _PRIORITY.get(b.format.name, 6))
        if any(p <= 1 for p in found.values()) or time.time() - t0 > budget:
            break
    return [t for t, _ in sorted(found.items(), key=lambda kv: kv[1])]


# --- lejárat ---
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "maj": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "szep": 9, "oct": 10, "okt": 10, "nov": 11, "dec": 12}


def _valid(y: int, m: int, d: int) -> bool:
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def find_dates(text: str, today: date | None = None) -> list[str]:
    today = today or date.today()
    y0, y1 = today.year - 1, today.year + 15
    t = re.sub(r"(?<=\d)[Oo](?=\d)|(?<=[.\-/\s])[Oo](?=\d)|^[Oo](?=\d)", "0", text or "")
    out: set[str] = set()

    def add(y: int, m: int, d: int) -> None:
        if y < 100:
            y += 2000
        if y0 <= y <= y1 and _valid(y, m, d):
            out.add(f"{y:04d}-{m:02d}-{d:02d}")

    sep = r"(?:[.\-/,]\s?|\s)"
    for m in re.finditer(rf"(?<!\d)(20\d\d){sep}(\d{{1,2}}){sep}(\d{{1,2}})(?!\d)", t):
        add(int(m[1]), int(m[2]), int(m[3]))
    for m in re.finditer(rf"(?<!\d)(\d{{1,2}}){sep}(\d{{1,2}}){sep}(20\d\d|\d\d)(?!\d)", t):
        add(int(m[3]), int(m[2]), int(m[1]))
    for m in re.finditer(r"(?<!\d)(\d{2})(\d{2})(20\d\d)(?!\d)", t):          # az OCR gyakran elhagyja a pontokat: 08112027
        add(int(m[3]), int(m[2]), int(m[1]))
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s?[.\-/]?\s?([A-Za-z]{3,4})\.?\s?[.\-/]?\s?(20\d\d|\d\d)(?!\d)", t):
        mo = _MONTHS.get(m[2].lower())
        if mo:
            add(int(m[3]), mo, int(m[1]))
    if not out:
        # Pontozott nyomtatás: a pontok és az "FF/" előtag gyakran elvész ("FF/08.11.27" -> "1081127"). Csak akkor, ha másként nincs dátum.
        for m in re.finditer(r"(?<!\d)[1lI/]?(\d{2})(\d{2})(\d{2})(?!\d)", t):
            add(int(m[3]), int(m[2]), int(m[1]))
    return sorted(out)


def parse_expiry(text: str, today: date | None = None) -> str | None:
    ds = find_dates(text, today)
    return ds[-1] if ds else None


_ocr = None
_ocr_lock = threading.Lock()


def read_expiry(img: Image.Image) -> dict:
    """{"date": "YYYY-MM-DD" | None, "text": …} – a kép összes szövegéből a legkésőbbi érvényes dátum.
    Ha az álló (elforgatott) nyomtatás miatt nincs találat, 90°-kal és 270°-kal elforgatva is megpróbálja."""
    r = _read_expiry(img)
    for angle in (90, 270):
        if r["date"]:
            break
        r2 = _read_expiry(img.rotate(angle, expand=True))
        if r2["date"]:
            r = r2
    return r


def _read_expiry(img: Image.Image) -> dict:
    global _ocr
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise VisionUnavailable("rapidocr-onnxruntime nincs telepítve") from exc
    import numpy as np
    img = _prep(img, 1600)
    with _ocr_lock:
        _ocr = _ocr or RapidOCR()
        res, _ = _ocr(np.asarray(img)[:, :, ::-1])
    lines = [r[1] for r in (res or [])]
    text = "\n".join(lines)
    return {"date": parse_expiry(text), "text": text}
