"""A papír „Felengedési napló” szerinti termékek felvétele (egyszer futtatható, semmit nem ír felül).

Használat:  python seed_real_products.py
Mi történik: a data/ mappában biztonsági másolat készül az adatbázisról, majd a lent felsorolt termékek közül
azok kerülnek be, amelyek név szerint még nincsenek meg. A már meglévő termékekhez nem nyúl.
"""
import shutil
from datetime import datetime

from app import db

# (név, kategória, felengedés órában, fogyaszthatóság napban, órában, vonalkód)
PRODUCTS = [
    ("Szalámis-sajtos pizza wrap", "Pizza wrap", 8, 10, 0, None),
    ("Sonkás-sajtos pizza wrap", "Pizza wrap", 8, 10, 0, None),
    ("Mozzarellás-szárított paradicsomos pizza wrap", "Pizza wrap", 8, 10, 0, "5995197000436 8594010436918"),  # darab + karton
    ("Klasszikus grillkolbász", "Grillkolbász", 12, 4, 0, None),
    ("Sajtos grillkolbász", "Grillkolbász", 12, 4, 0, None),
    ("XXL magyaros csípős grillkolbász", "Grillkolbász", 12, 4, 0, None),
    ("XXL cheddaros grillkolbász", "Grillkolbász", 12, 4, 0, "05998003167132"),
    ("XXL cheddar jalapenos grillkolbász", "Grillkolbász", 12, 4, 0, None),
    ("Hot dog kifli sima", "Kifli", 1, 0, 48, None),
    ("XXL hot dog kifli", "Kifli", 1, 0, 48, None),
    ("Grill csíkos panini", "Kifli", 1, 0, 48, None),
]


def main() -> None:
    db.init_db()
    if db.DB_PATH.exists():
        backup = db.DATA_DIR / f"fresh_corner_backup_{datetime.now():%Y%m%d_%H%M%S}.db"
        shutil.copy2(db.DB_PATH, backup)
        print(f"Biztonsági másolat: {backup}")
    added = 0
    with db.get_conn() as conn:
        have = {r["name"].lower() for r in conn.execute("SELECT name FROM products")}
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM products").fetchone()[0]
        for name, cat, th, days, hours, code in PRODUCTS:
            if name.lower() in have:
                print(f"  megvan: {name}")
                continue
            order += 1
            if code and conn.execute("SELECT 1 FROM products WHERE barcode = ?", (code,)).fetchone():
                code = None                       # ez a vonalkód már másik terméknél van
            conn.execute(
                "INSERT INTO products(name, category, thaw_hours, shelf_life_days, shelf_life_hours, shelf_life_base,"
                " is_quick_button, require_factory_expiry, barcode, sort_order) VALUES (?,?,?,?,?,'thawed',1,1,?,?)",
                (name, cat, th, days, hours, code, order))
            added += 1
            print(f"  új: {name}")
    print(f"Kész, {added} termék került be.")


if __name__ == "__main__":
    main()
