"""Word (.docx) és Excel (.xlsx) HACCP-napló kitöltése havi munkafájlokba."""
from __future__ import annotations

import copy
import filecmp
import json
import os
import shutil
import tempfile
import threading
from datetime import date, datetime
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter

from .db import BASE_DIR, RESOURCE_DIR

CONFIG_PATH = BASE_DIR / "config.json" if (BASE_DIR / "config.json").exists() else RESOURCE_DIR / "config.json"
_lock = threading.RLock()

COLUMN_TITLES = {
    "thaw_code": "Azonosító",
    "product_name": "Termék neve",
    "category": "Kategória",
    "barcode": "Vonalkód",
    "factory_expiry": "Gyári lejárat",
    "removed_at": "Kivétel ideje",
    "thawed_at": "Kiolvadás ideje",
    "consume_until": "Fogyasztható",
    "quantity": "Mennyiség (db)",
    "note": "Megjegyzés",
}
DATETIME_KEYS = {"removed_at", "thawed_at", "consume_until"}

DEFAULT_CONFIG = {
    "formats": ["docx", "xlsx"],
    "templates_dir": "templates",
    "output_dir": "output",
    "default_template": "haccp_sablon",
    "date_format": "%Y.%m.%d.",
    "datetime_format": "%Y.%m.%d. %H:%M",
    "columns": ["thaw_code", "product_name", "factory_expiry", "removed_at", "thawed_at", "consume_until"],
    "docx": {"table_index": 0, "header_rows": 1, "fill_empty_rows": True},
    "xlsx": {"sheet": None, "sheet_by_category": True, "start_row": 2, "first_column": "A",
             "column_letters": None, "real_dates": True},
}


def load_config() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("documents", {})
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def templates_dir(cfg: dict) -> Path:
    return BASE_DIR / cfg["templates_dir"]


def output_dir(cfg: dict) -> Path:
    return BASE_DIR / cfg["output_dir"]


def template_stem(name: str | None, cfg: dict) -> str:
    return (name or "").strip() or cfg["default_template"]


def output_base(stem: str) -> str:
    return stem[: -len("_sablon")] if stem.endswith("_sablon") else stem


def output_path(stem: str, fmt: str, year: int, month: int, cfg: dict) -> Path:
    return output_dir(cfg) / f"{output_base(stem)}_{year:04d}_{month:02d}.{fmt}"


# ---------------------------------------------------------------------------
# Alapértelmezett sablonok (ha még nincs saját)
# ---------------------------------------------------------------------------

def _create_default_docx(path: Path, cfg: dict) -> None:
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(1.5))
    doc.add_heading("Kiolvasztási napló (HACCP)", level=1)
    doc.add_paragraph("Egység: ______________________        Hónap: ____________        Felelős: ______________________")
    cols = [c for c in cfg["columns"]]
    table = doc.add_table(rows=1, cols=len(cols))
    table.style = "Table Grid"
    for i, key in enumerate(cols):
        cell = table.rows[0].cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(COLUMN_TITLES.get(key, key or ""))
        run.bold = True
        run.font.size = Pt(10)
    # fejléc ismétlése minden oldalon
    trPr = table.rows[0]._tr.get_or_add_trPr()
    el = trPr.makeelement(qn("w:tblHeader"), {})
    trPr.append(el)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def _create_default_xlsx(path: Path, cfg: dict) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Napló"
    thin = Side(style="thin", color="999999")
    for i, key in enumerate(cfg["columns"], start=1):
        c = ws.cell(row=1, column=i, value=COLUMN_TITLES.get(key, key or ""))
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        ws.column_dimensions[get_column_letter(i)].width = 20 if key in DATETIME_KEYS else 16
    ws.column_dimensions["B"].width = 26
    ws.freeze_panes = "A2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def ensure_template(stem: str, fmt: str, cfg: dict) -> Path:
    tpl = templates_dir(cfg) / f"{stem}.{fmt}"
    if tpl.exists():
        return tpl
    default = templates_dir(cfg) / f"{cfg['default_template']}.{fmt}"
    if not default.exists():
        (_create_default_docx if fmt == "docx" else _create_default_xlsx)(default, cfg)
    return default


def ensure_month_file(stem: str, fmt: str, year: int, month: int, cfg: dict) -> Path:
    out = output_path(stem, fmt, year, month, cfg)
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ensure_template(stem, fmt, cfg), out)
    return out


# ---------------------------------------------------------------------------
# Értékek
# ---------------------------------------------------------------------------

def _remark(rec: dict) -> str:
    """A tétel megjegyzése a naplóban: visszavonás és utólagos javítás."""
    parts = []
    if rec.get("voided_at"):
        parts.append(f"VISSZAVONVA {datetime.fromisoformat(rec['voided_at']):%Y.%m.%d. %H:%M}")
    if rec.get("note"):
        parts.append(rec["note"])
    return "; ".join(parts)


def _value(key: str | None, rec: dict, cfg: dict, as_text: bool = True):
    if not key:
        return None
    if key == "note":
        return _remark(rec)
    if key == "quantity" and rec.get("voided_at"):
        return ""                                          # a visszavont tétel ne számítson bele az összegbe
    if key == "product_name" and "note" not in cfg["columns"]:
        # nincs külön megjegyzés oszlop: a név mellé kerül, hogy a naplóból kiderüljön
        return " – ".join(x for x in (rec.get("product_name") or "", _remark(rec)) if x)
    v = rec.get(key)
    if v in (None, ""):
        return ""
    if key == "factory_expiry":
        d = date.fromisoformat(v) if isinstance(v, str) else v
        return d.strftime(cfg["date_format"]) if as_text else d
    if key in DATETIME_KEYS:
        dt = datetime.fromisoformat(v) if isinstance(v, str) else v
        return dt.strftime(cfg["datetime_format"]) if as_text else dt.replace(tzinfo=None)
    return str(v) if as_text else v


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------

def _set_cell_text(cell, text: str) -> None:
    paras = cell.paragraphs
    p = paras[0]
    runs = p.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r.text = ""
    else:
        p.add_run(text)
    for extra in paras[1:]:
        extra._element.getparent().remove(extra._element)


def _append_docx(path: Path, records: list[dict], cfg: dict) -> None:
    doc = Document(path)
    if not doc.tables:
        raise ValueError("A Word sablonban nincs táblázat.")
    dcfg = cfg["docx"]
    table = doc.tables[dcfg.get("table_index", 0)]
    header_rows = int(dcfg.get("header_rows", 1))
    columns = cfg["columns"]

    for rec in records:
        target = None
        if dcfg.get("fill_empty_rows", True):
            for row in table.rows[header_rows:]:
                if all(not c.text.strip() for c in row.cells):
                    target = row
                    break
        if target is None:
            last_tr = table.rows[-1]._tr
            new_tr = copy.deepcopy(last_tr)
            for hdr in new_tr.iter(qn("w:tblHeader")):
                hdr.getparent().remove(hdr)
            last_tr.addnext(new_tr)
            target = table.rows[-1]
            for cell in target.cells:
                _set_cell_text(cell, "")
        cells = target.cells
        for i, key in enumerate(columns):
            if key and i < len(cells):
                _set_cell_text(cells[i], _value(key, rec, cfg))
    doc.save(path)


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

def _pick_sheet(wb, category: str | None, xcfg: dict):
    if xcfg.get("sheet_by_category") and category and category in wb.sheetnames:
        return wb[category]
    if xcfg.get("sheet") and xcfg["sheet"] in wb.sheetnames:
        return wb[xcfg["sheet"]]
    return wb.worksheets[0]


def _append_xlsx(path: Path, records: list[dict], cfg: dict) -> None:
    wb = load_workbook(path)
    xcfg = cfg["xlsx"]
    columns = cfg["columns"]
    letters = xcfg.get("column_letters")
    if not letters:
        first = column_index_from_string(xcfg.get("first_column", "A"))
        letters = [get_column_letter(first + i) for i in range(len(columns))]
    start = int(xcfg.get("start_row", 2))
    real_dates = bool(xcfg.get("real_dates", True))

    for rec in records:
        ws = _pick_sheet(wb, rec.get("category"), xcfg)
        targets = [(column_index_from_string(letters[i]), key)
                   for i, key in enumerate(columns) if key and i < len(letters) and letters[i]]
        row = start
        while any(ws.cell(row=row, column=c).value not in (None, "") for c, _ in targets):
            row += 1
        for c, key in targets:
            cell = ws.cell(row=row, column=c)
            if row > start and not cell.has_style:
                above = ws.cell(row=row - 1, column=c)
                if above.has_style:
                    cell._style = copy.copy(above._style)
            use_real = real_dates and (key in DATETIME_KEYS or key == "factory_expiry")
            value = _value(key, rec, cfg, as_text=not use_real)
            if key in ("thaw_code", "quantity") and isinstance(value, str) and value.isdigit():
                value = int(value)
            cell.value = value
            if use_real and cell.value != "":
                cell.number_format = "yyyy.mm.dd." if key == "factory_expiry" else "yyyy.mm.dd. hh:mm"
    wb.save(path)


# ---------------------------------------------------------------------------
# Nyilvános API
# ---------------------------------------------------------------------------

def _group(records: list[dict], cfg: dict) -> dict[tuple[str, int, int], list[dict]]:
    groups: dict[tuple[str, int, int], list[dict]] = {}
    for rec in records:
        dt = datetime.fromisoformat(rec["removed_at"])
        key = (template_stem(rec.get("template_name"), cfg), dt.year, dt.month)
        groups.setdefault(key, []).append(rec)
    return groups


def _atomic_append(path: Path, fmt: str, recs: list[dict], cfg: dict) -> None:
    """Ideiglenes másolatba ír, majd os.replace-szel cseréli: félbeszakadt mentés sem rongálja a naplót."""
    tmp = path.with_suffix(".tmp" + path.suffix)
    try:
        shutil.copyfile(path, tmp)
        (_append_docx if fmt == "docx" else _append_xlsx)(tmp, recs, cfg)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write(records: list[dict], cfg: dict, formats: list[str] | None = None) -> dict:
    written, errors, failed = [], [], []
    for (stem, year, month), recs in _group(records, cfg).items():
        for fmt in (formats or cfg["formats"]):
            path = output_path(stem, fmt, year, month, cfg)
            try:
                path = ensure_month_file(stem, fmt, year, month, cfg)
                _atomic_append(path, fmt, recs, cfg)
                written.append(path.name)
            except PermissionError:
                failed.append(fmt)
                errors.append(f"{path.name}: a fájl nyitva van (pl. Wordben/Excelben). "
                              "Zárd be, majd a Napló fülön nyomd meg a „Havi napló újraépítése” gombot.")
            except Exception as exc:  # noqa: BLE001 – a kiolvasztás mentése ettől még sikeres
                failed.append(fmt)
                errors.append(f"{path.name}: {exc}")
    return {"written": written, "errors": errors, "failed_formats": sorted(set(failed))}


def append_record(rec: dict, formats: list[str] | None = None) -> dict:
    with _lock:
        return _write([rec], load_config(), formats)


def missing_month_file(rec: dict) -> bool:
    """Hiányzik-e a tétel hónapjának valamelyik fájlja (ilyenkor nem elég hozzáfűzni, a hónapot kell felépíteni)."""
    cfg = load_config()
    (stem, year, month), _ = next(iter(_group([rec], cfg).items()))
    return any(not output_path(stem, fmt, year, month, cfg).exists() for fmt in cfg["formats"])


def _check_not_open(path: Path) -> None:
    """PermissionError, ha a fájlt egy másik program (Word, Excel) fogja, és ezért nem cserélhető."""
    with open(path, "r+b"):
        pass


def _backup(path: Path, stamp: str) -> Path:
    """Másolat az output/backup mappába; korábbi mentést nem ír felül."""
    d = path.parent / "backup"
    d.mkdir(parents=True, exist_ok=True)
    out, n = d / f"{path.stem}_{stamp}{path.suffix}", 2
    while out.exists():
        out = d / f"{path.stem}_{stamp}_{n}{path.suffix}"
        n += 1
    shutil.copyfile(path, out)
    return out


def _keep_text(old: Path, new: Path) -> None:
    """A táblázaton kívüli, kézzel kitöltött szöveg (egység, hónap, felelős …) átvétele a régi Word-fájlból."""
    from . import wordedit
    try:
        src = Document(old)
    except Exception:  # noqa: BLE001 – sérült régi fájl nem akadályozhatja az újraépítést (a másolata megmarad)
        return
    dst = Document(new)
    a, b = list(wordedit._body_items(src)), list(wordedit._body_items(dst))
    if [k for k, _ in a] != [k for k, _ in b]:
        return                                             # más a sablon szerkezete: nincs mihez illeszteni
    for (kind, x), (_, y) in zip(a, b):
        if kind == "p":
            wordedit._set_para_text(y, x.text)
    dst.save(new)


def rebuild_month(year: int, month: int, records: list[dict], keep_text: bool = False) -> dict:
    """A hónap munkafájljait újra létrehozza a sablonból és beírja az összes rekordot.
    Mindent vagy semmit: az új fájlok egy ideiglenes mappában készülnek el, és csak akkor kerülnek a régiek helyére,
    ha mindegyik cserélhető. Hibánál (pl. nyitott Excel) minden fájl a régi marad. A régiek másolata: output/backup."""
    cfg = load_config()
    out = output_dir(cfg)

    def failed(msg: str) -> dict:
        return {"written": [], "errors": [msg], "failed_formats": sorted(cfg["formats"])}

    with _lock:
        out.mkdir(parents=True, exist_ok=True)
        suffix = f"_{year:04d}_{month:02d}."
        old = [f for f in out.iterdir() if f.is_file() and suffix in f.name and f.suffix in (".docx", ".xlsx")
               and not f.name.startswith("~$")]            # ~$…: a megnyitott Word/Excel saját zárfájlja
        stage = Path(tempfile.mkdtemp(prefix=".rebuild_", dir=out))
        try:
            name = ""
            new: dict[Path, Path] = {}
            try:
                for f in old:
                    name = f.name
                    _check_not_open(f)
                for (stem, y, m), recs in _group(records, cfg).items():
                    for fmt in cfg["formats"]:
                        target = output_path(stem, fmt, y, m, cfg)
                        name, tmp = target.name, stage / target.name
                        if target not in new:              # két sablonnév ugyanarra a fájlra is mutathat
                            shutil.copyfile(ensure_template(stem, fmt, cfg), tmp)
                            if keep_text and fmt == "docx" and target.exists():
                                _keep_text(target, tmp)
                            new[target] = tmp
                        (_append_docx if fmt == "docx" else _append_xlsx)(tmp, recs, cfg)
                _swap(new, old)
            except PermissionError as exc:
                name = Path(exc.filename2 or exc.filename or name).name
                return failed(f"{name}: a fájl nyitva van, zárd be és próbáld újra.")
            except Exception as exc:  # noqa: BLE001 – a napló régi fájljai ilyenkor érintetlenek
                return failed(f"{name}: {exc}")
            return {"written": [t.name for t in new], "errors": [], "failed_formats": []}
        finally:
            shutil.rmtree(stage, ignore_errors=True)


def _swap(new: dict[Path, Path], old: list[Path]) -> None:
    """Az elkészült fájlok a régiek helyére. Ha bármelyik csere elakad, mindet visszaállítja és továbbadja a hibát."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backups = {f: _backup(f, stamp) for f in old}
    try:
        for target, tmp in new.items():
            os.replace(tmp, target)
        for f in old:
            if f not in new:
                f.unlink()
    except OSError:
        for target in new:
            if target not in backups:
                target.unlink(missing_ok=True)
        for f, b in backups.items():
            if not f.exists() or not filecmp.cmp(f, b, shallow=False):
                shutil.copyfile(b, f)
            b.unlink()
        raise


def list_output_files() -> list[dict]:
    cfg = load_config()
    d = output_dir(cfg)
    if not d.exists():
        return []
    files = [f for f in d.iterdir() if f.is_file() and f.suffix in (".docx", ".xlsx")]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return [{"name": f.name, "size": f.stat().st_size,
             "modified": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="minutes")} for f in files]


def list_templates() -> list[str]:
    cfg = load_config()
    d = templates_dir(cfg)
    if not d.exists():
        return []
    return sorted(f.name for f in d.iterdir() if f.suffix in (".docx", ".xlsx"))
