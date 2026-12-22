"""FastAPI alkalmazás: REST API + statikus frontend."""
from __future__ import annotations

import asyncio
import hashlib
import re
import sqlite3
import time
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal, Optional

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import a4, db, documents, logic, netinfo, printer, vision, wordedit
from .db import BASE_DIR, RESOURCE_DIR, DATA_DIR, get_conn, get_settings, init_db, row_to_log, row_to_product

@asynccontextmanager
async def lifespan(_app):
    init_db()
    try:
        flush_pending()
    except Exception:  # noqa: BLE001 – indítást nem akadályozhatja
        pass
    yield


app = FastAPI(title="Fresh Corner kiolvasztás", version="1.0.0", lifespan=lifespan)
STATIC_DIR = RESOURCE_DIR / "static"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")


# ---------------------------------------------------------------------------
# Segédek
# ---------------------------------------------------------------------------

# Hibás PIN-próbák IP-nként (memóriában): 5 hiba után 60 s zárolás, utána duplázódva, legfeljebb 15 perc
_pin_fails: dict[str, dict] = {}
PIN_MAX_FAILS, PIN_LOCK_BASE, PIN_LOCK_MAX = 5, 60, 900


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def require_admin(request: Request, x_admin_pin: Optional[str] = Header(default=None)) -> None:
    with get_conn() as conn:
        s = get_settings(conn)
    stored = s.get("admin_pin") or ""
    if not stored:
        if s.get("pin_setup_done") != "1":
            raise HTTPException(403, "Előbb állíts be vezetői PIN-t a Beállítások fülön.")
        return
    ip, now = _client_ip(request), time.monotonic()
    st = _pin_fails.setdefault(ip, {"fails": 0, "until": 0.0, "lock": PIN_LOCK_BASE})
    if st["until"] > now:
        raise HTTPException(429, f"Túl sok hibás PIN. Próbáld újra {int(st['until'] - now) + 1} mp múlva.")
    if x_admin_pin and db.verify_pin(x_admin_pin, stored):
        _pin_fails.pop(ip, None)
        return
    if x_admin_pin:                                   # a hiányzó fejlécet nem számoljuk próbálkozásnak
        st["fails"] += 1
        if st["fails"] >= PIN_MAX_FAILS:
            st["until"], st["fails"] = now + st["lock"], 0
            st["lock"] = min(st["lock"] * 2, PIN_LOCK_MAX)
    raise HTTPException(401, "Hibás vagy hiányzó Admin PIN.")


def _seq_from_row(p: dict, mode: str, when: datetime) -> int:
    return logic.next_seq(int(p.get("seq_last") or 0), p.get("seq_period") or "", mode, when)


def _next_seq(conn, pid: int, when: datetime) -> int:
    """A termék következő kiolvasztási sorszáma (minden terméknek saját számlálója van)."""
    r = conn.execute("SELECT seq_last, seq_period FROM products WHERE id = ?", (pid,)).fetchone()
    mode = get_settings(conn).get("seq_reset") or "never"
    return _seq_from_row(dict(r), mode, when)


def _store_seq(conn, pid: int, seq: int, when: datetime) -> None:
    mode = get_settings(conn).get("seq_reset") or "never"
    conn.execute("UPDATE products SET seq_last = ?, seq_period = ? WHERE id = ?",
                 (seq, logic.seq_period(mode, when), pid))


FAVORITE_DAYS = 30


def _decorate(conn, products: list[dict]) -> list[dict]:
    mode = get_settings(conn).get("seq_reset") or "never"
    when = logic.now()
    since = (when - timedelta(days=FAVORITE_DAYS)).isoformat()
    uses = {r["product_id"]: r["n"] for r in conn.execute(
        "SELECT product_id, COUNT(*) AS n FROM thaw_logs WHERE product_id IS NOT NULL AND removed_at >= ? GROUP BY product_id",
        (since,))}
    for p in products:
        p["seq_next"] = _seq_from_row(p, mode, when)
        p["use_count"] = uses.get(p["id"], 0)     # kedvencek: az elmúlt 30 nap kiolvasztásai
    return products


def _get_product(conn: sqlite3.Connection, pid: int) -> dict:
    r = conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    if not r:
        raise HTTPException(404, "A termék nem található.")
    return _decorate(conn, [row_to_product(r)])[0]


def _all_products(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM products ORDER BY sort_order, name COLLATE NOCASE").fetchall()
    return _decorate(conn, [row_to_product(r) for r in rows])


# ---------------------------------------------------------------------------
# Modellek
# ---------------------------------------------------------------------------

class ProductIn(BaseModel):
    barcode: Optional[str] = None
    name: str = Field(min_length=1, max_length=100)
    category: str = Field("Egyéb", max_length=50)
    thaw_hours: float = Field(8, ge=0, le=240)
    shelf_life_days: int = Field(10, ge=0, le=730)
    shelf_life_hours: int = Field(0, ge=0, le=8760)
    shelf_life_base: Literal["thawed", "removed"] = "thawed"
    is_quick_button: bool = False
    require_factory_expiry: bool = False
    custom_label_text: Optional[str] = Field(None, max_length=300)
    template_name: Optional[str] = None
    sort_order: int = 0
    log_group: Optional[Literal["wrap", "kolbasz", "kifli"]] = None
    log_prefix: Optional[str] = Field(None, max_length=10)
    seq_next: Optional[int] = Field(None, ge=1, le=999999)  # a termék következő sorszáma (csak ha módosították)
    seq_next_expected: Optional[int] = Field(None, ge=1, le=999999)  # amit a szerkesztő megnyitáskor látott

    @field_validator("barcode", "custom_label_text", "template_name", "log_group", "log_prefix", mode="before")
    @classmethod
    def _empty_to_none(cls, v):
        if isinstance(v, str):
            v = v.strip()
        return v or None

    @field_validator("barcode")
    @classmethod
    def _clean_barcode(cls, v):
        if not v:
            return None
        codes = [logic.clean_barcode(c) for c in logic.split_barcodes(v)]
        return " ".join(c for c in codes if c) or None

    @field_validator("template_name")
    @classmethod
    def _safe_template(cls, v):
        if v and not SAFE_NAME.match(v):
            raise ValueError("A sablon neve csak betűt, számot, _ és - jelet tartalmazhat (kiterjesztés nélkül).")
        return v

    @field_validator("name", "category")
    @classmethod
    def _strip(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("Nem lehet üres.")
        return v


NAME_DATE_MSG = "A név nem tartalmazhat dátumot vagy időpontot."
TEMPLATE_DATE_MSG = "A matricasablonba nem írható fix dátum; használd a {fog} / {kiolv} / {kivet} / {gyari} helyőrzőket."
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def _no_date_in_name(v: Optional[str]) -> None:
    if v and logic.looks_like_date(v):
        raise HTTPException(400, NAME_DATE_MSG)


def _no_date_in_template(v: Optional[str]) -> None:
    """A helyőrzők (`{…}`) nélküli maradék szöveg ne legyen dátumszerű."""
    if v and logic.looks_like_date(_PLACEHOLDER.sub(" ", v)):
        raise HTTPException(400, TEMPLATE_DATE_MSG)


def _no_foreign_date(lines: list[str], fields: dict) -> None:
    """Mélységi védelem: a sorokban dátumszerű rész csak a kiszámolt mezőértékekből állhat."""
    vals = sorted({fields.get(k) for k in ("fog", "kiolv", "kivet", "gyari") if fields.get(k)}, key=len, reverse=True)
    for l in lines:
        rest = l
        for v in vals:
            rest = rest.replace(v, " ")
        if logic.looks_like_date(rest):
            raise HTTPException(400, "A matricára nem kerülhet a számolttól eltérő dátum.")


class BarcodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=200)


class PreviewIn(BaseModel):
    product_id: int


class ThawIn(BaseModel):
    product_id: int
    factory_expiry: Optional[date] = None
    quantity: int = Field(1, ge=1, le=99)
    name_override: Optional[str] = Field(None, max_length=100)
    label_lines: Optional[list[str]] = None
    preview_code: Optional[str] = None
    preview_fog: Optional[str] = None
    barcode: Optional[str] = None


MAX_IMAGE_CHARS = 2 * 1024 * 1024


class PrintImageIn(BaseModel):
    image: str
    quantity: int = Field(1, ge=1, le=99)


class RebuildIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")


class SettingsIn(BaseModel):
    values: dict[str, str]


PUBLIC_SETTING_KEYS = {
    "label_width_mm", "label_height_mm", "print_mode", "a4_cols", "a4_rows", "a4_next", "serial_port", "ble_name", "print_density",
    "label_rotate_180", "label_pad_to_head", "allow_learning_without_pin",
    "seq_reset", "time_rounding", "label_template", "ask_qty_on_scan",
    "label_show_code", "label_show_name", "label_show_fog", "label_show_thaw", "label_show_factory",
    "label_show_logo", "label_logo",
}
LABEL_TOGGLES = ("label_show_code", "label_show_name", "label_show_fog", "label_show_thaw", "label_show_factory", "label_show_logo")
MAX_LOGO_CHARS = 150_000


# ---------------------------------------------------------------------------
# Termékek
# ---------------------------------------------------------------------------

@app.get("/api/products")
def list_products(quick: bool = False):
    with get_conn() as conn:
        items = _all_products(conn)
    return [p for p in items if p["is_quick_button"]] if quick else items


def _save_product(conn, data: ProductIn, pid: Optional[int] = None) -> dict:
    _no_date_in_name(data.name); _no_date_in_name(data.category)
    _no_date_in_template(data.custom_label_text)
    vals = data.model_dump()
    seq_next = vals.pop("seq_next", None)
    expected = vals.pop("seq_next_expected", None)
    if seq_next and pid is not None and seq_next != _next_seq(conn, pid, logic.now()):
        cur_next = _next_seq(conn, pid, logic.now())
        if expected is None or expected != cur_next:
            raise HTTPException(409, f"Közben új kiolvasztás történt, a sorszám már #{cur_next}. Ellenőrizd és mentsd újra.")
    cols = list(vals.keys())
    try:
        if pid is None:
            cols.append("created_at"); vals["created_at"] = logic.now().isoformat()      # helyi idő (nem UTC)
            cur = conn.execute(
                f"INSERT INTO products({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [vals[c] for c in cols])
            pid = cur.lastrowid
        else:
            _get_product(conn, pid)
            conn.execute(f"UPDATE products SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                         [vals[c] for c in cols] + [pid])
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Ez a vonalkód már egy másik termékhez tartozik.")
    if seq_next and seq_next != _next_seq(conn, pid, logic.now()):
        _store_seq(conn, pid, seq_next - 1, logic.now())
    return _get_product(conn, pid)


@app.post("/api/products", status_code=201)
def create_product(data: ProductIn, request: Request, x_admin_pin: Optional[str] = Header(default=None)):
    with get_conn() as conn:
        s = get_settings(conn)
        pin_set = bool(s.get("admin_pin"))
        is_admin = not pin_set and s.get("pin_setup_done") == "1"
        if pin_set and x_admin_pin:
            require_admin(request, x_admin_pin)       # hibás PIN: 401 / zárolás
            is_admin = True
        if not is_admin:
            if s.get("allow_learning_without_pin") != "1":
                require_admin(request, x_admin_pin)
            # PIN nélkül csak az alapadatok vehetők fel: sorszám, saját matricaszöveg és sablon marad az alapértelmezett
            data = data.model_copy(update={"seq_next": None, "seq_next_expected": None,
                                           "custom_label_text": None, "template_name": None})
        return _save_product(conn, data)


@app.put("/api/products/{pid}", dependencies=[Depends(require_admin)])
def update_product(pid: int, data: ProductIn):
    with get_conn() as conn:
        return _save_product(conn, data, pid)


@app.delete("/api/products/{pid}", dependencies=[Depends(require_admin)])
def delete_product(pid: int):
    with get_conn() as conn:
        _get_product(conn, pid)
        conn.execute("DELETE FROM products WHERE id = ?", (pid,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Vonalkód + kiolvasztás
# ---------------------------------------------------------------------------

@app.post("/api/parse-barcode")
def parse_barcode(data: BarcodeIn):
    info = logic.analyze_barcode(data.code)
    with get_conn() as conn:
        product = logic.find_product(_all_products(conn), info["lookup_codes"])
    return {
        "raw": data.code,
        "code": info["gtin"] or info["lookup_codes"][0],
        "is_gs1": info["is_gs1"],
        "gtin": info["gtin"],
        "factory_expiry": info["factory_expiry"].isoformat() if info["factory_expiry"] else None,
        "expiry_uncertain": info["expiry_uncertain"],
        "batch": info["ais"].get("10"),
        "product": product,
    }


def _timed(conn, p: dict):
    """Kivétel most + a valódi idők (ezek kerülnek a naplóba) + a matricán szereplő, kerekített idők."""
    removed = logic.now()
    thawed, consume = logic.compute_times(p, removed)
    mode = get_settings(conn).get("time_rounding") or "safe"
    l_thawed, l_consume = logic.label_times(thawed, consume, mode)
    return removed, thawed, consume, l_thawed, l_consume


def _template_for(conn, p: dict) -> str:
    return p.get("custom_label_text") or logic.settings_template(get_settings(conn))


def _preview(conn, p: dict) -> dict:
    removed, thawed, consume, l_thawed, l_consume = _timed(conn, p)
    rec = {"thaw_code": str(p["seq_next"]), "product_name": p["name"], "category": p["category"],
           "removed_at": removed.isoformat(), "thawed_at": thawed.isoformat(),
           "consume_until": consume.isoformat(), "label_thawed_at": l_thawed.isoformat(),
           "label_consume_until": l_consume.isoformat(), "quantity": 1}
    return {**rec, "fog": logic.label_fields(rec)["fog"],
            "label_lines": logic.build_label_lines(rec, _template_for(conn, p)), "product": p}


@app.post("/api/thaw/preview")
def thaw_preview(data: PreviewIn):
    with get_conn() as conn:
        return _preview(conn, _get_product(conn, data.product_id))


class _Stale(Exception):
    pass


@app.post("/api/thaw", status_code=201)
def thaw(data: ThawIn):
    with get_conn() as conn:
        p = _get_product(conn, data.product_id)
        if p["require_factory_expiry"] and not data.factory_expiry:
            raise HTTPException(400, "Ennél a terméknél kötelező megadni a gyári lejáratot.")
        removed, thawed, consume, l_thawed, l_consume = _timed(conn, p)
        _no_date_in_name((data.name_override or "").strip())
        name = (data.name_override or "").strip() or p["name"]
        conn.execute("BEGIN IMMEDIATE")
        try:
            seq = _next_seq(conn, p["id"], logic.now())
            _store_seq(conn, p["id"], seq, logic.now())
            code = str(seq)
            rec = {"thaw_code": code, "product_name": name, "category": p["category"],
                   "barcode": data.barcode or p["barcode"], "template_name": p["template_name"],
                   "factory_expiry": data.factory_expiry.isoformat() if data.factory_expiry else None,
                   "removed_at": removed.isoformat(), "thawed_at": thawed.isoformat(),
                   "consume_until": consume.isoformat(), "label_thawed_at": l_thawed.isoformat(),
                   "label_consume_until": l_consume.isoformat(), "quantity": data.quantity}
            tpl = _template_for(conn, p)
            built = logic.build_label_lines(rec, tpl)
            edited = 0
            lines = built
            if data.label_lines and any(l.strip() for l in data.label_lines):
                lines = [l.strip() for l in data.label_lines if l.strip()][:4]
                if lines != built:
                    fields = logic.label_fields(rec)
                    # szerkesztett sorhoz kötelező az előnézet azonosítója (különben az elavultság nem ellenőrizhető)
                    if not data.preview_code or not data.preview_fog:
                        raise HTTPException(400, "Szerkesztett matricához hiányzik az előnézet azonosítója. Frissítsd az oldalt.")
                    # az előnézet óta változott a sorszám vagy a határidő
                    if data.preview_code != code or data.preview_fog != fields["fog"]:
                        raise _Stale()
                    # a határidőt/gyári lejáratot tartalmazó sorok szóról szóra változatlanok maradnak
                    for b in built:
                        if fields["fog"] and fields["fog"] in b and b not in lines:
                            raise HTTPException(400, "A fogyaszthatósági idő nem módosítható a matricán.")
                        if fields["gyari"] and fields["gyari"] in b and b not in lines:
                            raise HTTPException(400, "A gyári lejárat nem módosítható a matricán.")
                    # új dátum sehol sem írható be (csak ami az eredetiben is szó szerint szerepelt)
                    if any(logic.looks_like_date(l) and l not in built for l in lines):
                        raise HTTPException(400, "A matricára nem írható be új dátum.")
                    if len(lines) > max(len(built), 1):
                        raise HTTPException(400, "Új sor nem adható a matricához.")
                    edited = 1
            _no_foreign_date(lines, logic.label_fields(rec))
            cur = conn.execute(
                "INSERT INTO thaw_logs(thaw_code, product_id, product_name_snapshot, category_snapshot, barcode,"
                " template_name, factory_expiry, removed_at, thawed_at, consume_until, quantity, label_text,"
                " label_thawed_at, label_consume_until, label_edited, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (code, p["id"], name, p["category"], rec["barcode"], p["template_name"], rec["factory_expiry"],
                 rec["removed_at"], rec["thawed_at"], rec["consume_until"], data.quantity, "\n".join(lines),
                 rec["label_thawed_at"], rec["label_consume_until"], edited, logic.now().isoformat()))
            conn.execute("COMMIT")
        except _Stale:
            conn.execute("ROLLBACK")
            fresh = _preview(conn, _get_product(conn, data.product_id))
            return JSONResponse(status_code=409, content={
                "detail": "Közben változott a sorszám vagy az idő, nézd át újra a matricát.", "preview": fresh})
        except Exception:
            conn.execute("ROLLBACK")
            raise
        log = row_to_log(conn.execute("SELECT * FROM thaw_logs WHERE id = ?", (cur.lastrowid,)).fetchone())
    doc_result = documents.append_record(log)
    _track_pending(log["id"], doc_result)
    if not doc_result["errors"]:
        flush_pending()
    return {"log": log, "label_lines": lines, "documents": doc_result}


def _track_pending(log_id: int, result: dict) -> None:
    """Ha a napló írása nem sikerült (pl. nyitva a fájl), a sort megjelöljük, hogy később pótolható legyen."""
    failed = result.get("failed_formats") or []
    with get_conn() as conn:
        conn.execute("UPDATE thaw_logs SET doc_pending = ?, doc_pending_fmts = ? WHERE id = ?",
                     (1 if failed else 0, ",".join(failed) or None, log_id))


def flush_pending() -> None:
    """Pótolja a korábban nem sikerült Word/Excel sorokat. A hónap fájljait az adatbázisból építi újra,
    így a napló időrendben marad. Ha a fájl nyitva van, a sorok függőben maradnak."""
    with get_conn() as conn:
        months = sorted({r["removed_at"][:7] for r in conn.execute("SELECT removed_at FROM thaw_logs WHERE doc_pending = 1")})
    for ym in months:
        y, m = int(ym[:4]), int(ym[5:7])
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM thaw_logs WHERE removed_at LIKE ? ORDER BY removed_at, id", (f"{ym}-%",)).fetchall()
        result = documents.rebuild_month(y, m, [row_to_log(r) for r in rows])
        if not result["errors"]:
            with get_conn() as conn:
                conn.execute("UPDATE thaw_logs SET doc_pending = 0, doc_pending_fmts = NULL WHERE removed_at LIKE ?", (f"{ym}-%",))


@app.get("/api/logs/today")
def logs_today():
    return logs_for_day(logic.now().date())


def _deadline(l: dict) -> datetime:
    return datetime.fromisoformat(l.get("label_consume_until") or l["consume_until"])


@app.get("/api/logs/recent")
def logs_recent(days: int = Query(2, ge=1, le=14)):
    """Az elmúlt napok kiolvasztásai termék + darabszám szerint összevonva, a legutóbbi elöl
    (a „ugyanazt veszem ki, mint tegnap” gombokhoz)."""
    since = (logic.now() - timedelta(days=days)).isoformat()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM thaw_logs WHERE removed_at >= ? AND product_id IS NOT NULL ORDER BY id DESC",
                            (since,)).fetchall()
        existing = {r["id"] for r in conn.execute("SELECT id FROM products")}
    out: dict[tuple[int, int], dict] = {}
    for r in rows:
        if r["product_id"] not in existing:
            continue
        key = (r["product_id"], r["quantity"])
        item = out.setdefault(key, {"product_id": r["product_id"], "product_name": r["product_name_snapshot"],
                                    "quantity": r["quantity"], "count": 0, "last_at": r["removed_at"]})
        item["count"] += 1
    return list(out.values())[:12]


UNDO_WINDOW_MIN = 10


@app.post("/api/logs/{log_id}/undo")
def undo_log(log_id: int):
    """Az elrontott rögzítés visszavonása: a sor törlődik, a sorszám visszaáll (ha közben nem lett újabb),
    a havi Word/Excel napló az adatbázisból újraépül. Csak frissen rögzített tételre."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM thaw_logs WHERE id = ?", (log_id,)).fetchone()
        if not row:
            raise HTTPException(404, "A bejegyzés nem található.")
        try:
            too_old = logic.now() - datetime.fromisoformat(row["created_at"]) > timedelta(minutes=UNDO_WINDOW_MIN)
        except (TypeError, ValueError):
            too_old = True
        if too_old:
            raise HTTPException(409, "Ez a tétel már nem vonható vissza.")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM thaw_logs WHERE id = ?", (log_id,))
            pid = row["product_id"]
            if pid is not None and str(row["thaw_code"]).isdigit():
                p = conn.execute("SELECT seq_last FROM products WHERE id = ?", (pid,)).fetchone()
                if p and int(p["seq_last"] or 0) == int(row["thaw_code"]) and int(row["thaw_code"]) > 0:
                    conn.execute("UPDATE products SET seq_last = ? WHERE id = ?", (int(row["thaw_code"]) - 1, pid))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    ym = row["removed_at"][:7]
    y, m = int(ym[:4]), int(ym[5:7])
    with get_conn() as conn:
        rest = conn.execute("SELECT * FROM thaw_logs WHERE removed_at LIKE ? ORDER BY removed_at, id", (f"{ym}-%",)).fetchall()
    result = documents.rebuild_month(y, m, [row_to_log(r) for r in rest])
    if not result["errors"]:
        with get_conn() as conn:
            conn.execute("UPDATE thaw_logs SET doc_pending = 0, doc_pending_fmts = NULL WHERE removed_at LIKE ?", (f"{ym}-%",))
    return {"ok": True, "documents": result}


@app.post("/api/logs/{log_id}/reopen")
def reopen_log(log_id: int):
    """Az „Elfogyott” / „Kidobva” lezárás visszavonása: a tétel újra a pulton van."""
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM thaw_logs WHERE id = ?", (log_id,)).fetchone()
        if not row:
            raise HTTPException(404, "A bejegyzés nem található.")
        conn.execute("UPDATE thaw_logs SET status = 'open', closed_at = NULL WHERE id = ?", (log_id,))
        return row_to_log(conn.execute("SELECT * FROM thaw_logs WHERE id = ?", (log_id,)).fetchone())


@app.get("/api/logs/active")
def logs_active():
    """A pulton lévő (még le nem zárt) tételek, a legközelebbi határidővel elöl (a lejártak is)."""
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM thaw_logs WHERE status = 'open'").fetchall()
    return sorted((row_to_log(r) for r in rows), key=_deadline)


class CloseIn(BaseModel):
    status: Literal["used", "discarded"]


@app.post("/api/logs/{log_id}/close")
def close_log(log_id: int, data: CloseIn):
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM thaw_logs WHERE id = ?", (log_id,)).fetchone()
        if not row:
            raise HTTPException(404, "A bejegyzés nem található.")
        if row["status"] != "open":
            raise HTTPException(409, "Ez a tétel már le van zárva.")
        conn.execute("UPDATE thaw_logs SET status = ?, closed_at = ? WHERE id = ?",
                     (data.status, logic.now().isoformat(), log_id))
        return row_to_log(conn.execute("SELECT * FROM thaw_logs WHERE id = ?", (log_id,)).fetchone())


class CustomPrintIn(BaseModel):
    lines: list[str] = Field(min_length=1, max_length=4)
    quantity: int = Field(1, ge=1, le=99)

    @field_validator("lines")
    @classmethod
    def _lines(cls, v):
        v = [l.strip() for l in v if l and l.strip()]
        if not v:
            raise ValueError("Írj be legalább egy sort.")
        if any(len(l) > 40 for l in v):
            raise ValueError("Egy sor legfeljebb 40 karakter lehet.")
        return v


@app.post("/api/custom-print", dependencies=[Depends(require_admin)])
def custom_print(data: CustomPrintIn):
    """Egyedi (szabad szöveges) matrica: naplózva, vezetői PIN-nel. Határidős matrica csak kiolvasztásból jöhet."""
    if any(logic.looks_like_date(l) for l in data.lines):
        raise HTTPException(400, "Határidős matricát csak kiolvasztásból lehet nyomtatni.")
    now = logic.now().isoformat()
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO custom_prints(lines, quantity, printed_at, created_at) VALUES (?,?,?,?)",
                           ("\n".join(data.lines), data.quantity, now, now))
    return {"id": cur.lastrowid, "lines": data.lines, "quantity": data.quantity, "printed_at": now}


@app.get("/api/custom-prints")
def custom_prints(day: Optional[date] = None):
    day = day or logic.now().date()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM custom_prints WHERE printed_at LIKE ? ORDER BY id DESC",
                            (day.isoformat() + "%",)).fetchall()
    return [{**dict(r), "lines": r["lines"].split("\n")} for r in rows]


@app.get("/api/logs")
def logs(day: Optional[date] = None):
    return logs_for_day(day or logic.now().date())


def logs_for_day(day: date) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM thaw_logs WHERE removed_at LIKE ? ORDER BY id DESC",
                            (day.isoformat() + "%",)).fetchall()
    return [row_to_log(r) for r in rows]


@app.get("/api/summary")
def month_summary(month: str = Query(pattern=r"^\d{4}-\d{2}$")):
    """Havi összesítő: kiolvasztások, matricák, selejt és lezárások, termékenként is."""
    with get_conn() as conn:
        rows = conn.execute("SELECT product_name_snapshot AS name, quantity, waste_qty, status FROM thaw_logs WHERE removed_at LIKE ?",
                            (month + "-%",)).fetchall()
    per: dict[str, dict] = {}
    tot = {"events": 0, "labels": 0, "waste": 0, "used": 0, "discarded": 0, "open": 0}
    for r in rows:
        p = per.setdefault(r["name"], {"name": r["name"], "events": 0, "labels": 0, "waste": 0})
        p["events"] += 1; p["labels"] += r["quantity"] or 0; p["waste"] += r["waste_qty"] or 0
        tot["events"] += 1; tot["labels"] += r["quantity"] or 0; tot["waste"] += r["waste_qty"] or 0
        tot[r["status"] if r["status"] in ("used", "discarded") else "open"] += 1
    return {"month": month, **tot, "products": sorted(per.values(), key=lambda x: -x["events"])}


# ---------------------------------------------------------------------------
# Dokumentumok
# ---------------------------------------------------------------------------

def _export(fmt: str, template: Optional[str], month: Optional[str]):
    cfg = documents.load_config()
    if template and not SAFE_NAME.match(template):
        raise HTTPException(400, "Érvénytelen sablonnév.")
    if month:
        if not re.match(r"^\d{4}-\d{2}$", month):
            raise HTTPException(400, "A hónap formátuma: ÉÉÉÉ-HH.")
        y, m = map(int, month.split("-"))
    else:
        n = logic.now()
        y, m = n.year, n.month
    stem = documents.template_stem(template, cfg)
    path = documents.output_path(stem, fmt, y, m, cfg)
    if not path.exists():
        raise HTTPException(404, f"Még nincs {fmt.upper()} napló ehhez a hónaphoz ({path.name}).")
    media = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document" if fmt == "docx"
             else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return FileResponse(path, media_type=media, filename=path.name)


@app.get("/api/export-docx", dependencies=[Depends(require_admin)])
def export_docx(template: Optional[str] = None, month: Optional[str] = None):
    return _export("docx", template, month)


@app.get("/api/export-xlsx", dependencies=[Depends(require_admin)])
def export_xlsx(template: Optional[str] = None, month: Optional[str] = None):
    return _export("xlsx", template, month)


@app.get("/api/documents")
def list_documents():
    return {"files": documents.list_output_files(), "templates": documents.list_templates(),
            "formats": documents.load_config()["formats"]}


@app.get("/api/documents/file/{name}", dependencies=[Depends(require_admin)])
def download_document(name: str):
    if not re.match(r"^[A-Za-z0-9_\-]+\.(docx|xlsx)$", name):
        raise HTTPException(400, "Érvénytelen fájlnév.")
    path = documents.output_dir(documents.load_config()) / name
    if not path.exists():
        raise HTTPException(404, "Nincs ilyen fájl.")
    return FileResponse(path, filename=name)


class WasteIn(BaseModel):
    waste_qty: Optional[int] = Field(None, ge=0, le=999)


@app.post("/api/logs/{log_id}/waste")
def set_waste(log_id: int, data: WasteIn):
    """Selejt darabszám utólagos rögzítése (a papír napló „selejt db” oszlopához)."""
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM thaw_logs WHERE id = ?", (log_id,)).fetchone():
            raise HTTPException(404, "Nincs ilyen bejegyzés.")
        conn.execute("UPDATE thaw_logs SET waste_qty = ? WHERE id = ?", (data.waste_qty, log_id))
        return row_to_log(conn.execute("SELECT * FROM thaw_logs WHERE id = ?", (log_id,)).fetchone())


@app.post("/api/documents/rebuild", dependencies=[Depends(require_admin)])
def rebuild(data: RebuildIn):
    y, m = map(int, data.month.split("-"))
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM thaw_logs WHERE removed_at LIKE ? ORDER BY removed_at, id",
                            (f"{y:04d}-{m:02d}-%",)).fetchall()
    result = documents.rebuild_month(y, m, [row_to_log(r) for r in rows])
    if not result["errors"]:
        with get_conn() as conn:
            conn.execute("UPDATE thaw_logs SET doc_pending = 0, doc_pending_fmts = NULL WHERE removed_at LIKE ?",
                         (f"{y:04d}-{m:02d}-%",))
    return result


# --- Word dokumentumok megnyitása és szerkesztése a böngészőben -------------

WORD_NAME = re.compile(r"^[\w\-]+\.docx$", re.UNICODE)


def _word_path(kind: str, name: str) -> Path:
    if kind not in ("log", "paper") or not WORD_NAME.match(name):
        raise HTTPException(400, "Érvénytelen fájlnév.")
    cfg = documents.load_config()
    base = documents.output_dir(cfg) if kind == "log" else wordedit.papers_dir(cfg)
    path = base / name
    if not path.is_file():
        raise HTTPException(404, "Nincs ilyen fájl.")
    return path


@app.get("/api/word/papers", dependencies=[Depends(require_admin)])
def list_papers():
    d = wordedit.papers_dir(documents.load_config())
    files = sorted((f for f in d.glob("*.docx") if f.is_file()), key=lambda f: f.stat().st_mtime, reverse=True) if d.exists() else []
    return [{"name": f.name, "modified": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="minutes")} for f in files]


@app.post("/api/word/papers", dependencies=[Depends(require_admin)], status_code=201)
async def upload_paper(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "Csak .docx (Word) fájl tölthető fel.")
    content = await file.read()
    if len(content) > wordedit.MAX_BYTES:
        raise HTTPException(400, "Túl nagy fájl (max 10 MB).")
    d = wordedit.papers_dir(documents.load_config())
    d.mkdir(parents=True, exist_ok=True)
    name = wordedit.safe_filename(file.filename)
    path = d / name
    n = 2
    while path.exists():                                   # meglévőt nem írunk felül
        path = d / f"{Path(name).stem}_{n}.docx"
        n += 1
    tmp = d / f"{path.stem}.upload.tmp"
    tmp.write_bytes(content)
    try:
        from docx import Document
        Document(tmp)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, "Ez a fájl nem olvasható Word dokumentumként.")
    tmp.replace(path)
    return {"name": path.name}


@app.get("/api/word/paper-file/{name}", dependencies=[Depends(require_admin)])
def download_paper(name: str):
    path = _word_path("paper", name)
    return FileResponse(path, filename=path.name)


@app.get("/api/word/{kind}/{name}", dependencies=[Depends(require_admin)])
def open_word(kind: str, name: str):
    try:
        return wordedit.load(_word_path(kind, name))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "A dokumentum nem nyitható meg.")


class WordSaveIn(BaseModel):
    rev: str
    blocks: list[dict] = Field(max_length=2000)


@app.put("/api/word/{kind}/{name}", dependencies=[Depends(require_admin)])
def save_word(kind: str, name: str, data: WordSaveIn):
    path = _word_path(kind, name)
    cfg = documents.load_config()
    try:
        return wordedit.save(path, data.rev, data.blocks, documents.output_dir(cfg) / "backup")
    except wordedit.Conflict as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/word/paper/{name}", dependencies=[Depends(require_admin)])
def delete_paper(name: str):
    path = _word_path("paper", name)
    backup = documents.output_dir(documents.load_config()) / "backup"
    backup.mkdir(parents=True, exist_ok=True)
    path.replace(backup / f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}_torolt.docx")
    return {"ok": True}


@app.post("/api/templates", dependencies=[Depends(require_admin)])
async def upload_template(file: UploadFile = File(...)):
    name = file.filename or ""
    stem, _, ext = name.rpartition(".")
    if ext.lower() not in ("docx", "xlsx") or not SAFE_NAME.match(stem):
        raise HTTPException(400, "Csak .docx vagy .xlsx tölthető fel, a név csak betű/szám/_/- lehet "
                                 "(pl. haccp_sablon.docx).")
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(400, "Túl nagy fájl (max 10 MB).")
    d = documents.templates_dir(documents.load_config())
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stem}.{ext.lower()}").write_bytes(content)
    return {"ok": True, "templates": documents.list_templates()}


# ---------------------------------------------------------------------------
# Beállítások, logó, nyomtatás
# ---------------------------------------------------------------------------

@app.get("/api/settings")
def read_settings():
    with get_conn() as conn:
        s = get_settings(conn)
    out = {k: v for k, v in s.items() if k in PUBLIC_SETTING_KEYS}
    out["admin_pin_set"] = "1" if s.get("admin_pin") else "0"
    out["pin_setup_done"] = "1" if s.get("pin_setup_done") == "1" or s.get("admin_pin") else "0"
    return out


@app.put("/api/settings")
def write_settings(data: SettingsIn, request: Request, x_admin_pin: Optional[str] = Header(default=None)):
    with get_conn() as conn:
        s0 = get_settings(conn)
    if not s0.get("admin_pin") and s0.get("pin_setup_done") != "1":
        # első beállítás: csak a PIN megadása engedett
        if set(data.values) != {"admin_pin"}:
            raise HTTPException(403, "Előbb állíts be vezetői PIN-t a Beállítások fülön.")
    else:
        require_admin(request, x_admin_pin)
    allowed = PUBLIC_SETTING_KEYS | {"admin_pin"}
    vals = dict(data.values)
    clear_pin = vals.pop("admin_pin_clear", "0") == "1"
    if "admin_pin" in vals:
        if not vals["admin_pin"].strip():
            vals.pop("admin_pin")                       # üres = nem változik
        elif not re.fullmatch(r"\d{4,32}", vals["admin_pin"].strip()):
            raise HTTPException(400, "A PIN legalább 4 számjegy legyen (csak számok).")
        else:
            vals["admin_pin"] = db.hash_pin(vals["admin_pin"].strip())
    if "seq_reset" in vals and vals["seq_reset"] not in logic.SEQ_RESET_MODES:
        raise HTTPException(400, "Érvénytelen sorszám-újrakezdési mód.")
    if "time_rounding" in vals and vals["time_rounding"] not in logic.ROUNDING_MODES:
        raise HTTPException(400, "Érvénytelen kerekítési mód.")
    for k, lo, hi in (("a4_cols", 1, 8), ("a4_rows", 1, 20), ("print_density", 1, 5), ("label_width_mm", 10, 50), ("label_height_mm", 5, 100)):
        if k in vals:
            try:
                ok = lo <= int(float(vals[k])) <= hi
            except ValueError:
                ok = False
            if not ok:
                raise HTTPException(400, f"Érvénytelen érték ({k}): {lo} és {hi} közötti szám kell.")
            vals[k] = str(int(float(vals[k])))
    _no_date_in_template(vals.get("label_template"))
    if len(vals.get("label_template", "")) > 300:
        raise HTTPException(400, "A matricasablon legfeljebb 300 karakter lehet.")
    if "print_mode" in vals and vals["print_mode"] not in ("bluetooth", "usb", "ble_server", "a4", "none"):
        raise HTTPException(400, "Érvénytelen nyomtatási mód.")
    logo = vals.get("label_logo")
    if logo and not (logo.startswith("data:image/png;base64,") and len(logo) <= MAX_LOGO_CHARS
                     and re.fullmatch(r"[A-Za-z0-9+/=]+", logo[22:])):
        raise HTTPException(400, "A logó legyen kisebb PNG kép (legfeljebb ~100 KB).")
    if any(k in vals for k in LABEL_TOGGLES[:5]):
        merged = {**s0, **vals}
        if not (vals.get("label_template") or merged.get("label_template") or "").strip() and \
                not any(merged.get(k, d) == "1" for k, d in zip(LABEL_TOGGLES[:5], "11100")):
            raise HTTPException(400, "A matricán legalább egy szövegnek szerepelnie kell.")
    for k in ("label_rotate_180", "label_pad_to_head", "allow_learning_without_pin", "ask_qty_on_scan", *LABEL_TOGGLES):
        if k in vals and vals[k] not in ("0", "1"):
            raise HTTPException(400, f"Érvénytelen érték: {k}.")
    with get_conn() as conn:
        for k, v in vals.items():
            if k in allowed:
                conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, str(v).strip()))
        if clear_pin:                                   # a require_admin már ellenőrizte a jelenlegi PIN-t
            conn.execute("UPDATE settings SET value = '' WHERE key = 'admin_pin'")
        if clear_pin or "admin_pin" in vals:
            conn.execute("INSERT INTO settings(key, value) VALUES('pin_setup_done', '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'")
    return read_settings()


@app.post("/api/admin/check", dependencies=[Depends(require_admin)])
def admin_check():
    return {"ok": True}


@app.get("/api/printer/ports")
def printer_ports():
    return printer.list_serial_ports()


@app.get("/api/printer/status")
async def printer_status():
    """Gyors ellenőrzés a szerveroldali nyomtatáshoz (nyomtatás előtt látszik, ha nincs kapcsolat)."""
    with get_conn() as conn:
        s = get_settings(conn)
    return await printer.check_status(s)


@app.post("/api/print-image")
async def print_image(data: PrintImageIn):
    if len(data.image) > MAX_IMAGE_CHARS:
        raise HTTPException(400, "Túl nagy kép (legfeljebb 2 MB).")
    try:
        w, h = printer.decode_data_url(data.image).size          # csak a fejlécet olvassa, a képet nem tölti be teljesen
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "A kép nem olvasható.")
    if w > 384 or h > 800:
        raise HTTPException(400, "A kép legfeljebb 384×800 pixel lehet.")
    with get_conn() as conn:
        s = get_settings(conn)
    try:
        await printer.print_data_url(data.image, data.quantity, s)
    except printer.PrinterError as exc:
        raise HTTPException(503, str(exc))
    except ImportError as exc:
        raise HTTPException(503, f"Hiányzó Python csomag a nyomtatáshoz: {exc.name}")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"Nyomtatási hiba: {exc}")
    return {"ok": True}


class ScanIn(BaseModel):
    image: str
    mode: Literal["code", "expiry"] = "code"
    expiry: bool = False                    # vonalkód mellett a lejáratot is keresse ugyanazon a képen (teljes képkocka)
    fast: bool = False                      # gyors kérés: kevesebb változatot próbál (sűrű, kis képek)


@app.post("/api/scan")
async def scan_image(data: ScanIn):
    """A telefon képkockát küld, a vonalkódot / lejáratot a szerver olvassa ki (zxing-cpp, RapidOCR)."""
    if len(data.image) > 6 * 1024 * 1024:
        raise HTTPException(400, "Túl nagy kép.")
    try:
        img = printer.decode_data_url(data.image)
        img.load()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "A kép nem olvasható.")
    try:
        if data.mode == "code":
            t0 = time.perf_counter()
            codes = await asyncio.to_thread(vision.read_codes, img, 3.0, data.fast)
            out = {"codes": codes, "code": codes[0] if codes else None}
            if data.expiry:
                try:
                    out["date"] = (await asyncio.to_thread(vision.read_expiry, img))["date"]
                except vision.VisionUnavailable:
                    out["date"] = None
            out["ms"] = round((time.perf_counter() - t0) * 1000)
            return out
        r = await asyncio.to_thread(vision.read_expiry, img)
        return {"date": r["date"], "text": r["text"]}
    except vision.VisionUnavailable as exc:
        raise HTTPException(503, f"A szerveroldali olvasó nem érhető el: {exc}")


@app.post("/api/print-a4")
async def print_a4(data: PrintImageIn):
    """A4 matricalap: a szerver rakja össze és küldi a gép alapértelmezett nyomtatójára (nem a telefon nyomtat)."""
    if len(data.image) > MAX_IMAGE_CHARS:
        raise HTTPException(400, "Túl nagy kép (legfeljebb 2 MB).")
    with get_conn() as conn:
        s = get_settings(conn)
    cols = min(8, max(1, int(s.get("a4_cols") or 3))); rows = min(20, max(1, int(s.get("a4_rows") or 8)))
    start = int(s.get("a4_next") or 0) % (cols * rows)
    try:
        nxt = await asyncio.to_thread(a4.print_sheet, data.image, data.quantity, cols, rows, start, db.DATA_DIR / "print")
    except printer.PrinterError as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"Nyomtatási hiba: {exc}")
    with get_conn() as conn:
        conn.execute("INSERT INTO settings(key, value) VALUES ('a4_next', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(nxt),))
    return {"ok": True, "a4_next": nxt}


@app.post("/api/print-a4/reset")
def print_a4_reset():
    with get_conn() as conn:
        conn.execute("INSERT INTO settings(key, value) VALUES ('a4_next', '0') ON CONFLICT(key) DO UPDATE SET value = '0'")
    return {"ok": True, "a4_next": 0}


@app.exception_handler(ValueError)
async def _value_error(_req, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------

def compute_version() -> str:
    """Az app/ és static/ fájlok tartalmából számolt hash: a kód frissítésekor megváltozik."""
    h = hashlib.sha1()
    for root in (Path(__file__).resolve().parent, STATIC_DIR):
        for f in sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            h.update((root.name + "/" + f.relative_to(root).as_posix()).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


APP_VERSION = compute_version()


@app.get("/api/connect-info")
def connect_info(request: Request):
    """A szerver helyi hálózati címei: ezeket kódolja a Beállítások QR-kódja a telefonos megnyitáshoz."""
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    return {"urls": [f"{request.url.scheme}://{ip}:{port}" for ip in netinfo.local_ips()]}


@app.get("/api/cert")
def download_cert():
    """A (nyilvános) önaláírt tanúsítvány letöltése, hogy a telefon megbízhatónak jelölhesse. A kulcs sosem szolgálható ki."""
    p = BASE_DIR / "certs" / "cert.pem"
    if not p.exists():
        raise HTTPException(404, "Nincs tanúsítvány (a szerver HTTP-n fut).")
    return FileResponse(p, media_type="application/x-x509-ca-cert", filename="frost-to-shelf.crt")


@app.get("/api/version")
def version():
    return {"version": APP_VERSION}


@app.middleware("http")
async def static_cache_headers(request: Request, call_next):
    """A böngésző minden betöltéskor újraellenőrzi (ETag, 304) a felületet, így frissítés után nem fut a régi JS.
    A vendor/ alatti, ritkán változó könyvtárak hosszan gyorsítótárazhatók."""
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/static/vendor/"):
        response.headers["Cache-Control"] = "public, max-age=604800"
    elif path.startswith("/static/") or path == "/":
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/", include_in_schema=False)
def index():
    return RedirectResponse("/static/index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
