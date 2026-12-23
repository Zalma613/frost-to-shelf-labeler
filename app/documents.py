"""Word (.docx) és Excel (.xlsx) HACCP-napló kitöltése havi munkafájlokba."""
from __future__ import annotations

import copy
import filecmp
import json
import os
import re
import shutil
import tempfile
import threading
from datetime import date, datetime, timedelta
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
    "waste_qty": "Selejt (db)",
    "log_prefix": "Jel",
    "status": "Állapot",
}
STATUS_TITLES = {"open": "Pulton", "used": "Elfogyott", "discarded": "Kidobva"}
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")   # ezeket a Word/Excel nem tudja tárolni
DATETIME_KEYS = {"removed_at", "thawed_at", "consume_until"}

DEFAULT_CONFIG = {
    "formats": ["docx", "xlsx"],
    "templates_dir": "templates",
    "output_dir": "output",
    "default_template": "haccp_sablon",
    "document_per_log_group": False,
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


def group_slug(group: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "_", (group or "").strip()).strip("_")


def output_path(stem: str, fmt: str, year: int, month: int, cfg: dict, group: str | None = None) -> Path:
    """Havi fájl. `document_per_log_group`: a napló-csoport is a fájlnév része (haccp_wrap_2026_12.docx)."""
    g = group_slug(group) if cfg.get("document_per_log_group") else ""
    base = output_base(stem) + (f"_{g}" if g else "")
    return output_dir(cfg) / f"{base}_{year:04d}_{month:02d}.{fmt}"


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


def ensure_month_file(stem: str, fmt: str, year: int, month: int, cfg: dict, group: str | None = None) -> Path:
    out = output_path(stem, fmt, year, month, cfg, group)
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
        why = f" ({rec['void_reason']})" if rec.get("void_reason") else ""
        parts.append(f"VISSZAVONVA {datetime.fromisoformat(rec['voided_at']):%Y.%m.%d. %H:%M}{why}")
    if rec.get("note"):
        parts.append(rec["note"])
    return "; ".join(parts)


def _value(key: str | None, rec: dict, cfg: dict, as_text: bool = True):
    if not key:
        return None
    if key == "note":
        return _NOT_XML.sub("", _remark(rec))
    if key == "status":
        return "Visszavonva" if rec.get("voided_at") else STATUS_TITLES.get(rec.get("status"), "")
    if key in ("quantity", "waste_qty") and rec.get("voided_at"):
        return ""                                          # a visszavont tétel ne számítson bele az összegbe
    if key == "product_name" and "note" not in cfg["columns"]:
        # nincs külön megjegyzés oszlop: a név mellé kerül, hogy a naplóból kiderüljön
        return _NOT_XML.sub("", " – ".join(x for x in (rec.get("product_name") or "", _remark(rec)) if x))
    v = rec.get("log_prefix_snapshot" if key == "log_prefix" else key)
    if v in (None, ""):
        return ""
    if key == "factory_expiry":
        d = date.fromisoformat(v) if isinstance(v, str) else v
        return d.strftime(cfg["date_format"]) if as_text else d
    if key in DATETIME_KEYS:
        dt = datetime.fromisoformat(v) if isinstance(v, str) else v
        return dt.strftime(cfg["datetime_format"]) if as_text else dt.replace(tzinfo=None)
    if isinstance(v, str):
        return _NOT_XML.sub("", v)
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
            if key in ("thaw_code", "quantity", "waste_qty") and isinstance(value, str) and value.isdigit():
                value = int(value)
            cell.value = value
            if use_real and cell.value != "":
                cell.number_format = "yyyy.mm.dd." if key == "factory_expiry" else "yyyy.mm.dd. hh:mm"
    wb.save(path)


# ---------------------------------------------------------------------------
# Meglévő sor selejt / állapot oszlopának frissítése (ha a config.json bekapcsolja ezeket az oszlopokat)
# ---------------------------------------------------------------------------

IDENTITY_KEYS = ("thaw_code", "product_name", "removed_at")


def _norm_cell(v, cfg: dict) -> str:
    if isinstance(v, datetime):
        return v.strftime(cfg["datetime_format"])
    if isinstance(v, date):
        return v.strftime(cfg["date_format"])
    return "" if v is None else str(v).strip()


def _identity(rec: dict, cfg: dict) -> dict[str, str]:
    return {k: _norm_cell(_value(k, rec, cfg), cfg) for k in IDENTITY_KEYS if k in cfg["columns"]}


def _update_docx(path: Path, rec: dict, keys: set[str], cfg: dict) -> bool:
    doc = Document(path)
    if not doc.tables:
        return False
    dcfg = cfg["docx"]
    table = doc.tables[dcfg.get("table_index", 0)]
    columns = cfg["columns"]
    ident = _identity(rec, cfg)
    if len(ident) < 2:
        return False
    for row in table.rows[int(dcfg.get("header_rows", 1)):]:
        cells = row.cells
        got = {k: _norm_cell(cells[i].text, cfg) for i, k in enumerate(columns) if k in ident and i < len(cells)}
        if got == ident:
            for i, key in enumerate(columns):
                if key in keys and i < len(cells):
                    _set_cell_text(cells[i], _value(key, rec, cfg))
            doc.save(path)
            return True
    return False


def _update_xlsx(path: Path, rec: dict, keys: set[str], cfg: dict) -> bool:
    wb = load_workbook(path)
    xcfg = cfg["xlsx"]
    columns = cfg["columns"]
    letters = xcfg.get("column_letters")
    if not letters:
        first = column_index_from_string(xcfg.get("first_column", "A"))
        letters = [get_column_letter(first + i) for i in range(len(columns))]
    ident = _identity(rec, cfg)
    if len(ident) < 2:
        return False
    ws = _pick_sheet(wb, rec.get("category"), xcfg)
    cols = {k: column_index_from_string(letters[i]) for i, k in enumerate(columns) if i < len(letters) and letters[i]}
    for row in range(int(xcfg.get("start_row", 2)), ws.max_row + 1):
        if all(_norm_cell(ws.cell(row=row, column=cols[k]).value, cfg) == v for k, v in ident.items() if k in cols):
            for key in keys & set(cols):
                cell = ws.cell(row=row, column=cols[key])
                value = _value(key, rec, cfg)
                if key in ("thaw_code", "quantity", "waste_qty") and isinstance(value, str) and value.isdigit():
                    value = int(value)
                cell.value = value
            wb.save(path)
            return True
    return False


def update_row(rec: dict, keys: set[str]) -> dict:
    """Egy már beírt naplósor megadott oszlopait írja át a havi fájlban (nem épít újra).
    Ha a sor nem található (pl. kézzel átírták), a hibás formátum a `failed_formats`-ban jön vissza."""
    cfg = load_config()
    if not keys & set(cfg["columns"]):
        return {"written": [], "errors": [], "failed_formats": []}
    written, errors, failed = [], [], []
    dt = datetime.fromisoformat(rec["removed_at"])
    stem = template_stem(rec.get("template_name"), cfg)
    with _lock:
        for fmt in cfg["formats"]:
            path = output_path(stem, fmt, dt.year, dt.month, cfg, rec.get("log_group_snapshot"))
            if not path.exists():
                continue                                   # a fájl még nem létezik: majd az újraépítés beírja
            tmp = path.with_suffix(".tmp" + path.suffix)
            try:
                shutil.copyfile(path, tmp)
                ok = (_update_docx if fmt == "docx" else _update_xlsx)(tmp, rec, keys, cfg)
                if not ok:
                    failed.append(fmt)
                    errors.append(f"{path.name}: a sor nem található a fájlban.")
                    continue
                os.replace(tmp, path)
                written.append(path.name)
            except PermissionError:
                failed.append(fmt)
                errors.append(f"{path.name}: a fájl nyitva van (pl. Wordben/Excelben).")
            except Exception as exc:  # noqa: BLE001
                failed.append(fmt)
                errors.append(f"{path.name}: {exc}")
            finally:
                tmp.unlink(missing_ok=True)
    return {"written": written, "errors": errors, "failed_formats": sorted(set(failed))}


# ---------------------------------------------------------------------------
# Nyilvános API
# ---------------------------------------------------------------------------

def _group(records: list[dict], cfg: dict) -> dict[tuple[str, str, int, int], list[dict]]:
    groups: dict[tuple[str, str, int, int], list[dict]] = {}
    for rec in records:
        dt = datetime.fromisoformat(rec["removed_at"])
        # a csoport csak akkor bont, ha külön fájl jár neki; különben minden sor egy fájlba, időrendben kerül
        group = group_slug(rec.get("log_group_snapshot")) if cfg.get("document_per_log_group") else ""
        key = (template_stem(rec.get("template_name"), cfg), group, dt.year, dt.month)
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
    for (stem, group, year, month), recs in _group(records, cfg).items():
        for fmt in (formats or cfg["formats"]):
            path = output_path(stem, fmt, year, month, cfg, group)
            try:
                path = ensure_month_file(stem, fmt, year, month, cfg, group)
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
    (stem, group, year, month), _ = next(iter(_group([rec], cfg).items()))
    return any(not output_path(stem, fmt, year, month, cfg, group).exists() for fmt in cfg["formats"])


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
                for (stem, group, y, m), recs in _group(records, cfg).items():
                    for fmt in cfg["formats"]:
                        target = output_path(stem, fmt, y, m, cfg, group)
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
            cleanup_backup(out / "backup")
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


BACKUP_KEEP = 30
BACKUP_MAX_AGE_DAYS = 90
_STAMP = re.compile(r"_(\d{8}_\d{6})(?:_\d+)?(?=(_[a-z]+)?$)")


def cleanup_backup(backup: Path, now: datetime | None = None) -> list[str]:
    """Fájlnevenként a legutóbbi 30 mentés marad, a 90 napnál régebbiek törlődnek. A `_torolt` (törölt papír)
    fájlokhoz nem nyúl. Visszaadja a törölt fájlok nevét."""
    now = now or datetime.now()
    if not backup.is_dir():
        return []
    groups: dict[str, list[tuple[datetime, str, Path]]] = {}
    for f in backup.iterdir():
        m = _STAMP.search(f.stem)
        if not m or f.stem.endswith("_torolt") or not f.is_file():
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y%m%d_%H%M%S")
        except ValueError:
            continue
        groups.setdefault(_STAMP.sub("", f.stem) + f.suffix, []).append((ts, f.name, f))
    removed = []
    for items in groups.values():
        for i, (ts, name, f) in enumerate(sorted(items, reverse=True)):
            if i >= BACKUP_KEEP or now - ts > timedelta(days=BACKUP_MAX_AGE_DAYS):
                try:
                    f.unlink(missing_ok=True)
                    removed.append(name)
                except OSError:                            # megnyitott mentés: majd legközelebb
                    pass
    return removed


def list_output_files() -> list[dict]:
    cfg = load_config()
    d = output_dir(cfg)
    if not d.exists():
        return []
    files = [f for f in d.iterdir() if f.is_file() and f.suffix in (".docx", ".xlsx") and ".tmp" not in f.name]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return [{"name": f.name, "size": f.stat().st_size,
             "modified": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="minutes")} for f in files]


def list_templates() -> list[str]:
    cfg = load_config()
    d = templates_dir(cfg)
    if not d.exists():
        return []
    return sorted(f.name for f in d.iterdir() if f.suffix in (".docx", ".xlsx"))
