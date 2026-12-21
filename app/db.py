"""SQLite adatbázis: séma, kapcsolat, alapadatok."""
from __future__ import annotations

import os
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

if getattr(sys, "frozen", False):
    # Telepített (PyInstaller) változat: a csomagolt fájlok a RESOURCE_DIR-ben vannak,
    # a felhasználói adatok (adatbázis, napló, sablonok) frissítéskor is megmaradnak.
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    BASE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "FrostToShelf"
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

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

DEFAULT_SETTINGS: dict[str, str] = {
    "seq_reset": "never",             # never | daily | monthly – mikor induljon újra 1-től a sorszám (termékenként)
    "time_rounding": "safe",          # safe | nearest | minute – időpontok kerekítése egész órára
    "label_width_mm": "40",
    "label_height_mm": "20",
    "print_mode": "bluetooth",        # bluetooth | usb | ble_server | none
    "serial_port": "",
    "ble_name": "B1",
    "print_density": "3",             # 1..5
    "label_rotate_180": "0",
    "label_pad_to_head": "0",         # keskenyebb címkénél középre igazítás a 384 px-es fejen
    "admin_pin": "",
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


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # régebbi adatbázis frissítése (termékenkénti sorszám oszlopok)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
        if "seq_last" not in cols:
            conn.execute("ALTER TABLE products ADD COLUMN seq_last INTEGER NOT NULL DEFAULT 0")
        if "seq_period" not in cols:
            conn.execute("ALTER TABLE products ADD COLUMN seq_period TEXT NOT NULL DEFAULT ''")
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
            for i, (name, cat, th, d, h, base, quick) in enumerate(SEED_PRODUCTS):
                conn.execute(
                    "INSERT INTO products(name, category, thaw_hours, shelf_life_days, shelf_life_hours,"
                    " shelf_life_base, is_quick_button, sort_order) VALUES (?,?,?,?,?,?,?,?)",
                    (name, cat, th, d, h, base, quick, i),
                )


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    data = dict(DEFAULT_SETTINGS)
    data.update({r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")})
    return data


def row_to_product(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["is_quick_button"] = bool(d["is_quick_button"])
    d["require_factory_expiry"] = bool(d["require_factory_expiry"])
    return d


def row_to_log(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["product_name"] = d.pop("product_name_snapshot")
    d["category"] = d.pop("category_snapshot")
    d["label_lines"] = (d.get("label_text") or "").split("\n") if d.get("label_text") else []
    return d
