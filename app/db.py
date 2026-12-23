"""SQLite adatbázis: séma, kapcsolat, alapadatok."""
from __future__ import annotations

import os
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

from . import logic

if getattr(sys, "frozen", False):
    # Telepített (PyInstaller) változat: a csomagolt fájlok a RESOURCE_DIR-ben vannak,
    # a felhasználói adatok (adatbázis, napló, sablonok) frissítéskor is megmaradnak.
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    if sys.platform == "win32":
        _data_root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    elif sys.platform == "darwin":
        _data_root = Path.home() / "Library" / "Application Support"
    else:
        _data_root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    BASE_DIR = _data_root / "FrostToShelf"
    BASE_DIR.mkdir(parents=True, exist_ok=True)
else:
    BASE_DIR = RESOURCE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "fresh_corner.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode                TEXT UNIQUE,
    name                   TEXT NOT NULL,
    category               TEXT NOT NULL DEFAULT 'Egyéb',
    thaw_hours             REAL NOT NULL DEFAULT 8,
    shelf_life_days        INTEGER NOT NULL DEFAULT 10,
    shelf_life_hours       INTEGER NOT NULL DEFAULT 0,
    shelf_life_base        TEXT NOT NULL DEFAULT 'thawed' CHECK (shelf_life_base IN ('thawed','removed')),
    is_quick_button        INTEGER NOT NULL DEFAULT 0,
    require_factory_expiry INTEGER NOT NULL DEFAULT 0,
    custom_label_text      TEXT,
    template_name          TEXT,
    sort_order             INTEGER NOT NULL DEFAULT 0,
    seq_last               INTEGER NOT NULL DEFAULT 0,
    seq_period             TEXT NOT NULL DEFAULT '',
    created_at             TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS thaw_logs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    thaw_code             TEXT NOT NULL,
    product_id            INTEGER REFERENCES products(id) ON DELETE SET NULL,
    product_name_snapshot TEXT NOT NULL,
    category_snapshot     TEXT,
    barcode               TEXT,
    template_name         TEXT,
    factory_expiry        TEXT,
    removed_at            TEXT NOT NULL,
    thawed_at             TEXT NOT NULL,
    consume_until         TEXT NOT NULL,
    quantity              INTEGER NOT NULL DEFAULT 1,
    label_text            TEXT,
    created_at            TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_logs_removed ON thaw_logs(removed_at);

CREATE TABLE IF NOT EXISTS custom_prints (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lines      TEXT NOT NULL,
    quantity   INTEGER NOT NULL DEFAULT 1,
    printed_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_custom_printed ON custom_prints(printed_at);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Egy vonalkód csak egy termékhez tartozhat (normalizált kód; a products.barcode mezőből töltődik)
CREATE TABLE IF NOT EXISTS product_barcodes (
    code       TEXT PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_barcodes_product ON product_barcodes(product_id);

-- Módosítási napló: csak bővíthető, a sorai nem írhatók át és nem törölhetők
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    client     TEXT,
    action     TEXT NOT NULL,
    log_id     INTEGER,
    product_id INTEGER,
    detail     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(at);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'A módosítási napló nem írható át.'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'A módosítási napló nem törölhető.'); END;
"""

DEFAULT_SETTINGS: dict[str, str] = {
    "seq_reset": "never",             # never | daily | monthly – mikor induljon újra 1-től a sorszám (termékenként)
    "time_rounding": "safe",          # safe | minute – a matricán szereplő idők kerekítése egész órára
    "label_template": "",             # üres = alapsablon; a termék saját matricaszövege ezt felülírja
    "ask_qty_on_scan": "0",           # 0|1 – beolvasás után kérdezze meg a darabszámot (alapból ki)
    "label_width_mm": "40",
    "label_height_mm": "20",
    "print_mode": "bluetooth",        # bluetooth | usb | ble_server | a4 | none
    "a4_next": "0",                   # A4 matricalap: a következő szabad hely (0-tól), a szerver tárolja
    "a4_cols": "3",                   # A4 matricalap: oszlopok száma (csak A4 módban)
    "a4_rows": "8",                   # A4 matricalap: sorok száma
    "serial_port": "",
    "ble_name": "B1",
    "print_density": "3",             # 1..5
    "label_rotate_180": "0",
    "label_pad_to_head": "0",         # keskenyebb címkénél középre igazítás a 384 px-es fejen
    "admin_pin": "",
    "pin_setup_done": "0",            # 1 = a PIN-t már beállították (vagy tudatosan kikapcsolták): nincs kötelező beállítás
    "allow_learning_without_pin": "1",
}

SEED_PRODUCTS = [
    # name, category, thaw_h, days, hours, base, quick
    ("Hotdog kifli", "Kifli", 8, 10, 0, "thawed", 1),
    ("Virsli / Hotdog", "Hotdog", 12, 3, 0, "thawed", 1),
    ("Wrap", "Wrap", 4, 0, 48, "thawed", 1),
]


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_conn():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def tx(conn: sqlite3.Connection):
    """Írási tranzakció: minden vagy semmi."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # régebbi adatbázis frissítése (termékenkénti sorszám oszlopok)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
        if "seq_last" not in cols:
            conn.execute("ALTER TABLE products ADD COLUMN seq_last INTEGER NOT NULL DEFAULT 0")
        if "seq_period" not in cols:
            conn.execute("ALTER TABLE products ADD COLUMN seq_period TEXT NOT NULL DEFAULT ''")
        _migrate(conn)
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
            for i, (name, cat, th, d, h, base, quick) in enumerate(SEED_PRODUCTS):
                conn.execute(
                    "INSERT INTO products(name, category, thaw_hours, shelf_life_days, shelf_life_hours,"
                    " shelf_life_base, is_quick_button, sort_order) VALUES (?,?,?,?,?,?,?,?)",
                    (name, cat, th, d, h, base, quick, i),
                )
        _rebuild_barcodes(conn)


class BarcodeTaken(Exception):
    """A vonalkód már egy másik termékhez tartozik."""

    def __init__(self, code: str, product: str):
        super().__init__(f"Ez a vonalkód ({code}) már ehhez a termékhez tartozik: {product}.")


def set_barcodes(conn: sqlite3.Connection, pid: int, barcode: str | None) -> None:
    """A termék vonalkódjainak bejegyzése. BarcodeTaken, ha valamelyik már egy másik terméké."""
    conn.execute("DELETE FROM product_barcodes WHERE product_id = ?", (pid,))
    for raw in logic.split_barcodes(barcode):
        code = logic.normalize_barcode(raw)
        owner = conn.execute("SELECT b.product_id, p.name FROM product_barcodes b JOIN products p ON p.id = b.product_id"
                             " WHERE b.code = ?", (code,)).fetchone()
        if owner is None:
            conn.execute("INSERT INTO product_barcodes(code, product_id) VALUES (?, ?)", (code, pid))
        elif owner["product_id"] != pid:
            raise BarcodeTaken(raw, owner["name"])


def product_id_by_barcode(conn: sqlite3.Connection, lookup_codes: list[str]) -> int | None:
    """A beolvasott kódhoz tartozó termék; a kódok sorrendje számít (GS1-nél a GTIN az első)."""
    for c in lookup_codes:
        r = conn.execute("SELECT product_id FROM product_barcodes WHERE code = ?", (logic.normalize_barcode(c),)).fetchone() if c else None
        if r:
            return r["product_id"]
    return None


def _rebuild_barcodes(conn: sqlite3.Connection) -> None:
    """Induláskor a termékek vonalkód mezőjéből. Régi adatbázisban előforduló ütközésnél a régebbi terméké a kód."""
    with tx(conn):
        conn.execute("DELETE FROM product_barcodes")
        for p in conn.execute("SELECT id, barcode FROM products WHERE barcode IS NOT NULL ORDER BY id").fetchall():
            for raw in logic.split_barcodes(p["barcode"]):
                conn.execute("INSERT OR IGNORE INTO product_barcodes(code, product_id) VALUES (?, ?)",
                             (logic.normalize_barcode(raw), p["id"]))


def audit(conn: sqlite3.Connection, action: str, detail: str, *, actor: str = "pult", client: str | None = None,
          log_id: int | None = None, product_id: int | None = None) -> None:
    """Bejegyzés a módosítási naplóba. A módosítással azonos tranzakcióban hívandó."""
    conn.execute("INSERT INTO audit_log(at, actor, client, action, log_id, product_id, detail) VALUES (?,?,?,?,?,?,?)",
                 (logic.now().isoformat(), actor, client, action, log_id, product_id, detail))


# Új oszlopok a thaw_logs táblában (régi sorok változatlanok maradnak)
LOG_COLUMNS = {
    "label_thawed_at": "TEXT",
    "label_consume_until": "TEXT",
    "label_edited": "INTEGER NOT NULL DEFAULT 0",
    "status": "TEXT NOT NULL DEFAULT 'open'",
    "closed_at": "TEXT",
    "doc_pending": "INTEGER NOT NULL DEFAULT 0",       # a Word/Excel írás nem sikerült: pótolandó
    "doc_pending_fmts": "TEXT",
    "waste_qty": "INTEGER",                                # selejt db (papír napló), utólag adható meg
    "voided_at": "TEXT",                                   # visszavont rögzítés: a sor megmarad, de nem számít
    "note": "TEXT",                                        # utólagos megjegyzés / javítás (vezető)
    "void_reason": "TEXT",                                 # a visszavonás oka
    "undo_token_hash": "TEXT",                             # a rögzítő eszköz visszavonási kódjának hash-e
    "capped_by_factory": "INTEGER NOT NULL DEFAULT 0",     # 1: a gyári lejárat rövidítette le a határidőt
    "log_prefix_snapshot": "TEXT",                         # a termék betűjele a rögzítéskor
    "log_group_snapshot": "TEXT",                          # a termék napló-csoportja a rögzítéskor
}

PRODUCT_COLUMNS = {
    "log_group": "TEXT",                                   # papír napló csoportja (szabad szöveg, pl. wrap, kolbasz, kifli)
    "log_prefix": "TEXT",                                  # sorszám betűjele a naplóban (K, S, XXL M, F …)
    "approved": "INTEGER NOT NULL DEFAULT 1",              # 0 = PIN nélkül vették fel, vezetői jóváhagyásra vár
}


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(thaw_logs)")}
    for name, ddl in LOG_COLUMNS.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE thaw_logs ADD COLUMN {name} {ddl}")
    pcols = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
    for name, ddl in PRODUCT_COLUMNS.items():
        if name not in pcols:
            conn.execute(f"ALTER TABLE products ADD COLUMN {name} {ddl}")
    _hash_plain_pin(conn)
    # a „nearest” kerekítés megszűnt (a fogyaszthatóságot felfelé is kerekítette)
    conn.execute("UPDATE settings SET value = 'safe' WHERE key = 'time_rounding' AND value = 'nearest'")


PIN_ITERATIONS = 200_000


def hash_pin(pin: str, salt: bytes | None = None) -> str:
    import hashlib, os
    salt = salt or os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, PIN_ITERATIONS)
    return f"pbkdf2${PIN_ITERATIONS}${salt.hex()}${h.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    import hashlib, hmac
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc, bytes.fromhex(h))
    except (ValueError, TypeError):
        return False


def _hash_plain_pin(conn: sqlite3.Connection) -> None:
    """A régi, nyers PIN-t egyszer hash-re cseréli."""
    r = conn.execute("SELECT value FROM settings WHERE key = 'admin_pin'").fetchone()
    if r and r["value"] and not r["value"].startswith("pbkdf2$"):
        conn.execute("UPDATE settings SET value = ? WHERE key = 'admin_pin'", (hash_pin(r["value"]),))


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    data = dict(DEFAULT_SETTINGS)
    data.update({r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")})
    return data


def row_to_product(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["is_quick_button"] = bool(d["is_quick_button"])
    d["require_factory_expiry"] = bool(d["require_factory_expiry"])
    d["approved"] = bool(d["approved"])
    return d


def row_to_log(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["product_name"] = d.pop("product_name_snapshot")
    d["category"] = d.pop("category_snapshot")
    d.pop("undo_token_hash", None)                 # sosem kerül ki az API-ba
    d["label_lines"] = (d.get("label_text") or "").split("\n") if d.get("label_text") else []
    return d
