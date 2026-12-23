from datetime import date, datetime, timedelta, timezone

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from app import db, documents, logic, printer
from app.logic import TZ


# ---------------------------------------------------------------- logika

def test_compute_times_rules():
    removed = datetime(2026, 12, 21, 7, 20, tzinfo=TZ)
    kifli = {"thaw_hours": 8, "shelf_life_days": 10, "shelf_life_hours": 0, "shelf_life_base": "thawed"}
    t, c = logic.compute_times(kifli, removed)
    assert t == datetime(2026, 12, 21, 15, 20, tzinfo=TZ)
    assert c == datetime(2026, 12, 31, 15, 20, tzinfo=TZ)

    wrap = {"thaw_hours": 4, "shelf_life_days": 0, "shelf_life_hours": 48, "shelf_life_base": "thawed"}
    _, c = logic.compute_times(wrap, removed)
    assert c == datetime(2026, 12, 23, 11, 20, tzinfo=TZ)

    from_removed = {**kifli, "shelf_life_base": "removed"}
    _, c = logic.compute_times(from_removed, removed)
    assert c == datetime(2026, 12, 31, 7, 20, tzinfo=TZ)


def test_dst_uses_real_hours():
    # 2027.03.28. 02:00 -> 03:00 (óraátállítás): 8 valódi óra után 09:00 helyett 10:00 a falióra
    removed = datetime(2027, 3, 28, 1, 0, tzinfo=TZ)
    t, _ = logic.compute_times({"thaw_hours": 8, "shelf_life_base": "thawed"}, removed)
    assert (t.hour, t.minute) == (10, 0)


def test_label_times_guarantee():
    for minute in range(0, 60):
        thawed = datetime(2026, 12, 21, 17, minute, tzinfo=TZ)
        consume = datetime(2026, 12, 31, 17, (minute * 7) % 60, tzinfo=TZ)
        lt, lc = logic.label_times(thawed, consume, "safe")
        assert lc <= consume and lt >= thawed
        assert lt.minute == 0 and lc.minute == 0
        assert logic.label_times(thawed, consume, "minute") == (thawed, consume)


def test_label_times_dst_day():
    # 2026.10.25. 03:00 -> 02:00 (óraátállítás ősszel): a garancia ilyenkor is teljesül
    start = datetime(2026, 10, 25, 0, 40, tzinfo=TZ)
    for hours in range(0, 6):
        c = logic.add_real_time(start, timedelta(hours=hours, minutes=25))
        t = logic.add_real_time(start, timedelta(hours=hours, minutes=5))
        lt, lc = logic.label_times(t, c, "safe")
        utc = timezone.utc  # azonos tzinfo esetén a Python falióra szerint hasonlítana
        assert lc.astimezone(utc) <= c.astimezone(utc) and lt.astimezone(utc) >= t.astimezone(utc)


def test_next_seq():
    now = datetime(2026, 12, 21, 9, 0, tzinfo=TZ)
    assert logic.next_seq(3, "all", "never", now) == 4
    assert logic.next_seq(0, "", "never", now) == 1
    assert logic.next_seq(7, "2026-12-21", "daily", now) == 8
    assert logic.next_seq(7, "2026-12-20", "daily", now) == 1
    assert logic.next_seq(7, "2026-11", "monthly", now) == 1


@pytest.mark.parametrize("raw", [
    "(01)05998765432103(17)261231(10)ABC12",
    "0105998765432103172612311" + "0ABC12",
    "]C10105998765432103\x1d10ABC12\x1d17261231",
])
def test_gs1(raw):
    info = logic.analyze_barcode(raw)
    assert info["is_gs1"]
    assert info["gtin"] == "05998765432103"
    assert info["factory_expiry"] == date(2026, 12, 31)


def test_gs1_day_zero_and_plain_ean():
    assert logic.gs1_date("270200") == date(2027, 2, 28)
    info = logic.analyze_barcode("5998765432103")
    assert not info["is_gs1"] and info["lookup_codes"] == ["5998765432103"]


def test_gtin_matches_ean13(client):
    a = client.post("/api/products", json={"name": "Egy", "barcode": "5998765432103"}).json()["id"]
    b = client.post("/api/products", json={"name": "Kettő", "barcode": "ABC-1"}).json()["id"]
    found = lambda code: (client.post("/api/parse-barcode", json={"code": code}).json()["product"] or {}).get("id")
    assert (found("05998765432103"), found("abc-1"), found("123")) == (a, b, None)


def test_label_lines():
    rec = {"thaw_code": "4", "consume_until": "2026-12-31T15:20:00+01:00", "product_name": "Wrap"}
    assert logic.build_label_lines(rec, None) == ["#4 Wrap", "Fogyasztható / Consume by", "2026.12.31. 15:20"]
    assert logic.build_label_lines(rec, "{nev} | #{kod} | {ismeretlen}") == ["Wrap", "#4", "{ismeretlen}"]


# ---------------------------------------------------------------- nyomtató protokoll

def test_packet_roundtrip():
    pkt = printer.build_packet(0x21, b"\x03")
    assert pkt == bytes([0x55, 0x55, 0x21, 0x01, 0x03, 0x21 ^ 1 ^ 3, 0xAA, 0xAA])
    r = printer.PacketReader()
    assert r.feed(b"\x00" + pkt[:3]) == []
    assert r.feed(pkt[3:]) == [(0x21, b"\x03")]


def test_bitmap_rows():
    img = Image.new("L", (20, 3), 255)
    img.putpixel((0, 0), 0)
    w, h, rows = printer.to_print_bitmap(img)
    assert (w, h) == (24, 3)
    assert rows[0][0] == 0x80 and rows[1] == b"\x00\x00\x00"


# ---------------------------------------------------------------- API + dokumentumok

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "data" / "t.db")
    monkeypatch.setattr(documents, "BASE_DIR", tmp_path)
    from app import main
    main._pin_fails.clear()
    with TestClient(main.app) as c:
        with db.get_conn() as conn:        # a legtöbb teszt a „PIN már beállítva/eldöntve” állapotból indul
            conn.execute("UPDATE settings SET value = '1' WHERE key = 'pin_setup_done'")
        yield c


@pytest.fixture()
def fresh_client(tmp_path, monkeypatch):
    """Friss adatbázis: a PIN-t még nem állították be."""
    monkeypatch.setattr(db, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "data" / "fresh.db")
    monkeypatch.setattr(documents, "BASE_DIR", tmp_path)
    from app import main
    main._pin_fails.clear()
    with TestClient(main.app) as c:
        yield c


def test_full_flow(client, tmp_path):
    products = client.get("/api/products").json()
    assert {p["name"] for p in products} >= {"Hotdog kifli", "Wrap"}

    r = client.post("/api/products", json={"name": "Csirkés wrap", "category": "Wrap", "barcode": "5998765432103",
                                           "thaw_hours": 4, "shelf_life_days": 0, "shelf_life_hours": 48})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert client.post("/api/products", json={"name": "Dupla", "barcode": "5998765432103"}).status_code == 409

    parsed = client.post("/api/parse-barcode", json={"code": "(01)05998765432103(17)270115"}).json()
    assert parsed["product"]["id"] == pid and parsed["factory_expiry"] == "2027-01-15"
    assert client.post("/api/parse-barcode", json={"code": "111"}).json()["product"] is None

    # a sorszámot a vezető a jelenlegi papíros számozás folytatásaként 4-re állítja (csak ennél a terméknél)
    body = {**r.json(), "seq_next": 4, "seq_next_expected": 1}
    assert client.put(f"/api/products/{pid}", json=body).json()["seq_next"] == 4

    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    assert prev["thaw_code"] == "4"
    assert prev["label_lines"][0] == "#4 Csirkés wrap" and prev["label_lines"][2][:4] == prev["consume_until"][:4]
    # közben valaki más kiolvaszt, így a következő kód 5
    t0 = client.post("/api/thaw", json={"product_id": pid}).json()
    fog = prev["fog"]
    exp = logic.now().date() + timedelta(days=60)         # a gyári lejárat jóval a számított határidő után van
    t1 = client.post("/api/thaw", json={"product_id": pid, "factory_expiry": exp.isoformat(), "quantity": 2,
                                        "label_lines": ["#5 Csirkés wrap", "Fogyasztható / Consume by", fog],
                                        "preview_code": "5", "preview_fog": fog}).json()
    t2 = client.post("/api/thaw", json={"product_id": pid}).json()
    assert t1["documents"]["errors"] == []
    assert [t0["log"]["thaw_code"], t1["log"]["thaw_code"], t2["log"]["thaw_code"]] == ["4", "5", "6"]
    assert t1["label_lines"] == ["#5 Csirkés wrap", "Fogyasztható / Consume by", fog]
    assert t1["log"]["label_edited"] == 0
    assert len(client.get("/api/logs/today").json()) == 3
    products = {p["id"]: p for p in client.get("/api/products").json()}
    assert products[pid]["seq_next"] == 7
    # a többi termék sorszáma független
    other = next(p for p in products.values() if p["id"] != pid)
    assert other["seq_next"] == 1
    assert client.post("/api/thaw", json={"product_id": other["id"]}).json()["log"]["thaw_code"] == "1"
    # a matricán egész órás idők, a naplóban a valódi (nem kerekített) idők
    for key in ("label_thawed_at", "label_consume_until"):
        assert datetime.fromisoformat(t1["log"][key]).minute == 0
    assert datetime.fromisoformat(t1["log"]["consume_until"]) >= datetime.fromisoformat(t1["log"]["label_consume_until"])

    now = logic.now()
    xlsx = tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.xlsx"
    docx = tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.docx"
    ws = load_workbook(xlsx).worksheets[0]
    assert ws["A3"].value == 5 and ws["B3"].value == "Csirkés wrap"
    assert ws["A4"].value == 6
    table = Document(docx).tables[0]
    assert len(table.rows) == 5 and table.rows[3].cells[0].text == "6"
    assert table.rows[2].cells[2].text == f"{exp:%Y.%m.%d.}"

    assert client.get("/api/export-xlsx").status_code == 200
    r = client.post("/api/documents/rebuild", json={"month": f"{now.year}-{now.month:02d}"}).json()
    assert r["errors"] == [] and len(Document(docx).tables[0].rows) == 5


def test_admin_pin(client):
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    assert client.put("/api/products/1", json={"name": "X"}).status_code == 401
    assert client.put("/api/products/1", json={"name": "X"}, headers={"X-Admin-Pin": "1234"}).status_code == 200
    assert client.get("/api/settings").json()["admin_pin_set"] == "1"
    assert "admin_pin" not in client.get("/api/settings").json()


def test_require_factory_expiry(client):
    pid = client.post("/api/products", json={"name": "Süti", "require_factory_expiry": True}).json()["id"]
    assert client.post("/api/thaw", json={"product_id": pid}).status_code == 400


def test_global_label_template(client):
    client.put("/api/settings", json={"values": {"label_template": "#{kod}\n{nev}\n{fog}"}})
    pid = client.get("/api/products").json()[0]["id"]
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    assert len(prev["label_lines"]) == 3 and prev["label_lines"][1] == client.get("/api/products").json()[0]["name"]
    client.put("/api/settings", json={"values": {"label_template": ""}})


def test_settings_validation(client):
    r = client.put("/api/settings", json={"values": {"print_density": "9"}})
    assert r.status_code == 400
    r = client.put("/api/settings", json={"values": {"label_width_mm": "abc"}})
    assert r.status_code == 400
    r = client.put("/api/settings", json={"values": {"print_mode": "fax"}})
    assert r.status_code == 400
    r = client.put("/api/settings", json={"values": {"print_density": "4", "label_width_mm": "40"}})
    assert r.status_code == 200 and r.json()["print_density"] == "4"


def test_nearest_rounding_removed(client):
    assert client.put("/api/settings", json={"values": {"time_rounding": "nearest"}}).status_code == 400


def test_real_times_in_log_label_rounded(client, monkeypatch):
    monkeypatch.setattr(logic, "now", lambda: datetime(2026, 12, 21, 7, 40, tzinfo=TZ))
    pid = next(p["id"] for p in client.get("/api/products").json() if p["name"] == "Hotdog kifli")
    log = client.post("/api/thaw", json={"product_id": pid}).json()
    l = log["log"]
    assert datetime.fromisoformat(l["removed_at"]).strftime("%H:%M") == "07:40"
    assert datetime.fromisoformat(l["thawed_at"]).strftime("%H:%M") == "15:40"
    assert datetime.fromisoformat(l["label_consume_until"]) <= datetime.fromisoformat(l["consume_until"])
    assert "2026.12.31. 15:00" in log["label_lines"][-1]


def test_old_db_migration(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "old.db")
    c = sqlite3.connect(tmp_path / "old.db")
    c.executescript(db.SCHEMA)
    c.execute("INSERT INTO thaw_logs(thaw_code, product_name_snapshot, removed_at, thawed_at, consume_until)"
              " VALUES ('1','Régi','2026-01-01T08:00:00+01:00','2026-01-01T16:00:00+01:00','2026-01-11T16:00:00+01:00')")
    c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT INTO settings VALUES ('time_rounding','nearest')")
    c.commit(); c.close()
    db.init_db()
    with db.get_conn() as conn:
        row = dict(conn.execute("SELECT * FROM thaw_logs").fetchone())
        assert row["status"] == "open" and row["label_edited"] == 0 and row["product_name_snapshot"] == "Régi"
        assert db.get_settings(conn)["time_rounding"] == "safe"


def test_product_edit_keeps_sequence(client):
    pid = next(p["id"] for p in client.get("/api/products").json() if p["name"] == "Wrap")
    form = {k: v for k, v in client.get("/api/products").json()[2].items() if k in
            ("name", "category", "thaw_hours", "shelf_life_days", "shelf_life_hours", "shelf_life_base")}
    for _ in range(3):
        client.post("/api/thaw", json={"product_id": pid})
    # szerkesztés a régi (nem módosított) sorszám nélkül: a számláló marad
    assert client.put(f"/api/products/{pid}", json=form).json()["seq_next"] == 4
    # szerkesztő régi állapotból: 409
    r = client.put(f"/api/products/{pid}", json={**form, "seq_next": 10, "seq_next_expected": 1})
    assert r.status_code == 409 and "#4" in r.json()["detail"]
    # várt érték nélkül sem módosítható
    assert client.put(f"/api/products/{pid}", json={**form, "seq_next": 10}).status_code == 409
    assert client.put(f"/api/products/{pid}", json={**form, "seq_next": 10, "seq_next_expected": 4}).json()["seq_next"] == 10


def _prod(client, name="Hotdog kifli"):
    return next(p["id"] for p in client.get("/api/products").json() if p["name"] == name)


def test_edited_label_cannot_change_deadline(client):
    pid = _prod(client)
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    bad = client.post("/api/thaw", json={"product_id": pid, "preview_code": prev["thaw_code"], "preview_fog": prev["fog"],
                                         "label_lines": ["#1", "Fogyasztható", "2099.01.01. 00:00"]})
    assert bad.status_code == 400 and "nem módosítható" in bad.json()["detail"]
    ok = client.post("/api/thaw", json={"product_id": pid, "preview_code": prev["thaw_code"], "preview_fog": prev["fog"],
                                        "label_lines": ["#1 Saját név", "Lejár", prev["fog"]]})
    assert ok.status_code == 201 and ok.json()["log"]["label_edited"] == 1
    # a sikertelen próba nem emelte a sorszámot
    assert ok.json()["log"]["thaw_code"] == "1"


def test_edited_label_gyari_locked(client):
    pid = _prod(client)
    client.put("/api/settings", json={"values": {"label_template": "#{kod}\n{fog}\n{gyari}"}})
    exp = (logic.now().date() + timedelta(days=60)).isoformat()
    prev = client.post("/api/thaw/preview", json={"product_id": pid, "factory_expiry": exp}).json()
    r = client.post("/api/thaw", json={"product_id": pid, "factory_expiry": exp, "preview_code": prev["thaw_code"],
                                       "preview_fog": prev["fog"], "label_lines": ["#1", prev["fog"], "2030.01.01."]})
    assert r.status_code == 400 and "gyári lejárat nem módosítható" in r.json()["detail"]


def test_stale_preview_returns_409(client):
    pid = _prod(client)
    client.put("/api/settings", json={"values": {"label_template": "Kód {kod}\n{fog}"}})
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    client.post("/api/thaw", json={"product_id": pid})            # közben valaki más kiolvaszt
    r = client.post("/api/thaw", json={"product_id": pid, "preview_code": prev["thaw_code"], "preview_fog": prev["fog"],
                                       "label_lines": ["Kód 1 (szerk.)", prev["fog"]]})
    assert r.status_code == 409 and r.json()["preview"]["thaw_code"] == "2"
    # szerkesztés nélkül a végleges kód kerül a matricára
    r = client.post("/api/thaw", json={"product_id": pid})
    assert r.status_code == 201 and r.json()["label_lines"][0] == f"Kód {r.json()['log']['thaw_code']}"


def test_default_template_has_product_name():
    rec = {"thaw_code": "4", "consume_until": "2026-12-31T15:20:00+01:00", "product_name": "Virsli / Hotdog"}
    assert logic.build_label_lines(rec, None)[0] == "#4 Virsli / Hotdog"


def test_label_logo_settings_removed(client):
    s = client.get("/api/settings").json()
    assert "label_watermark" not in s and "label_brand_mark" not in s



def test_active_list_and_close(client):
    pid = _prod(client)
    ids = [client.post("/api/thaw", json={"product_id": pid}).json()["log"]["id"] for _ in range(2)]
    # az egyik tétel tegnapi, a másiknál lejárt a határidő
    old = (logic.now() - timedelta(days=9)).isoformat()
    soon = (logic.now() + timedelta(hours=2)).isoformat()
    with db.get_conn() as conn:
        conn.execute("UPDATE thaw_logs SET removed_at=?, label_consume_until=?, consume_until=? WHERE id=?", (old, soon, soon, ids[0]))
    act = client.get("/api/logs/active").json()
    assert [l["id"] for l in act][0] == ids[0] and len(act) == 2        # a tegnapi tétel is látszik, határidő szerint rendezve
    r = client.post(f"/api/logs/{ids[0]}/close", json={"status": "discarded"}).json()
    assert r["status"] == "discarded" and r["closed_at"]
    assert [l["id"] for l in client.get("/api/logs/active").json()] == [ids[1]]
    assert client.post(f"/api/logs/{ids[0]}/close", json={"status": "used"}).status_code == 409
    assert client.post(f"/api/logs/{ids[1]}/close", json={"status": "bad"}).status_code == 422


def test_custom_print_logged_and_protected(client):
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    body = {"lines": ["Allergén: tej", "Nyitva: ma"], "quantity": 2}
    assert client.post("/api/custom-print", json=body).status_code == 401
    h = {"X-Admin-Pin": "1234"}
    assert client.post("/api/custom-print", json={"lines": ["Fogyasztható", "2099.01.01. 00:00"]}, headers=h).status_code == 400
    assert client.post("/api/custom-print", json={"lines": ["x" * 41]}, headers=h).status_code == 422
    r = client.post("/api/custom-print", json=body, headers=h)
    assert r.status_code == 200
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM custom_prints").fetchone()
    assert row["lines"] == "Allergén: tej\nNyitva: ma" and row["quantity"] == 2
    assert client.get("/api/custom-prints").json()[0]["lines"] == ["Allergén: tej", "Nyitva: ma"]


def test_gs1_without_fnc1_keeps_expiry():
    g = "0105995327000015"
    a = logic.analyze_barcode(g + "10ABC123" + "17271231")             # kézi olvasó, GS nélkül
    assert a["factory_expiry"] == date(2027, 12, 31) and a["ais"]["10"] == "ABC123" and a["expiry_uncertain"] is True
    b = logic.analyze_barcode(g + "10ABC123" + "\x1d" + "17271231")     # rendes FNC1-gyel
    assert b["factory_expiry"] == date(2027, 12, 31) and b["expiry_uncertain"] is False
    c = logic.analyze_barcode(g + "10ABC123")                           # lejárat nélküli GS1 kód
    assert c["factory_expiry"] is None and c["expiry_uncertain"] is True
    assert logic.analyze_barcode("5998765432103")["expiry_uncertain"] is False


# ---------------------------------------------------------------- nyomtató igazolás

class _FakeTransport:
    """Ál-nyomtató: minden parancsra válaszol, de a nyomtatási státusz mindig 0 oldalt mutat."""
    packet_delay = 0.0

    def __init__(self, pages=0):
        self.out, self.pages = [], pages

    async def write(self, data):
        cmd = data[2]
        if cmd == printer.Cmd.IMAGE_ROW:
            return
        if cmd == printer.Cmd.GET_PRINT_STATUS:
            self.out.append(printer.build_packet((cmd + 16) & 0xFF, bytes([0, self.pages, 0, 0])))
        elif cmd in (printer.Cmd.SET_LABEL_DENSITY, printer.Cmd.SET_LABEL_TYPE):
            self.out.append(printer.build_packet((cmd + 16) & 0xFF, b"\x01"))
        else:
            self.out.append(printer.build_packet((cmd + 1) & 0xFF, b"\x01"))

    async def read(self, timeout):
        import asyncio
        if self.out:
            return self.out.pop(0)
        await asyncio.sleep(min(timeout, 0.01))
        return b""


def test_print_without_confirmation_raises():
    import asyncio
    rows = [b"\x00" * 6] * 4
    with pytest.raises(printer.PrinterError, match="nem igazolta"):
        asyncio.run(printer.NiimbotB1(_FakeTransport(pages=0)).print_rows(48, 4, rows, 1, status_timeout=0.2, end_tries=2))
    # igazolt nyomtatás hibátlan
    asyncio.run(printer.NiimbotB1(_FakeTransport(pages=1)).print_rows(48, 4, rows, 1, status_timeout=0.5, end_tries=2))


def test_pin_hashed_and_validated(client):
    assert client.put("/api/settings", json={"values": {"admin_pin": "12"}}).status_code == 400
    assert client.put("/api/settings", json={"values": {"admin_pin": "abcd"}}).status_code == 400
    assert client.put("/api/settings", json={"values": {"admin_pin": "4321"}}).status_code == 200
    with db.get_conn() as conn:
        stored = conn.execute("SELECT value FROM settings WHERE key='admin_pin'").fetchone()[0]
    assert stored.startswith("pbkdf2$") and "4321" not in stored
    assert client.post("/api/admin/check", headers={"X-Admin-Pin": "4321"}).status_code == 200
    # a PIN kikapcsolható, de csak a jelenlegi PIN-nel
    assert client.put("/api/settings", json={"values": {"admin_pin_clear": "1"}}).status_code == 401
    r = client.put("/api/settings", json={"values": {"admin_pin_clear": "1"}}, headers={"X-Admin-Pin": "4321"})
    assert r.status_code == 200 and r.json()["admin_pin_set"] == "0" and r.json()["pin_setup_done"] == "1"


def test_pin_bruteforce_lockout(client):
    client.put("/api/settings", json={"values": {"admin_pin": "4321"}})
    for _ in range(5):
        assert client.post("/api/admin/check", headers={"X-Admin-Pin": "0000"}).status_code == 401
    r = client.post("/api/admin/check", headers={"X-Admin-Pin": "4321"})     # zárolás alatt a helyes PIN sem jó
    assert r.status_code == 429 and "mp" in r.json()["detail"]


def test_plain_pin_migrated_to_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "p.db")
    db.init_db()
    with db.get_conn() as conn:
        conn.execute("UPDATE settings SET value='9876' WHERE key='admin_pin'")
    db.init_db()
    with db.get_conn() as conn:
        stored = conn.execute("SELECT value FROM settings WHERE key='admin_pin'").fetchone()[0]
    assert stored.startswith("pbkdf2$") and db.verify_pin("9876", stored) and not db.verify_pin("1111", stored)


def test_exports_need_pin_and_learning_is_limited(client):
    client.put("/api/settings", json={"values": {"admin_pin": "4321"}})
    assert client.get("/api/export-xlsx").status_code == 401
    assert client.get("/api/export-docx").status_code == 401
    assert client.get("/api/documents/file/x.docx").status_code == 401
    r = client.post("/api/products", json={"name": "Új", "seq_next": 500, "custom_label_text": "hack", "template_name": "x"})
    assert r.status_code == 201
    assert r.json()["seq_next"] == 1 and r.json()["custom_label_text"] is None and r.json()["template_name"] is None


def test_print_image_limits(client):
    import base64, io
    big = Image.new("L", (400, 20), 255)
    buf = io.BytesIO(); big.save(buf, "PNG")
    lid = client.post("/api/thaw", json={"product_id": _wrap(client)["id"]}).json()["log"]["id"]
    r = client.post("/api/print-image", json={"image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), "log_id": lid})
    assert r.status_code == 400 and "384" in r.json()["detail"]
    assert client.post("/api/print-image", json={"image": "A" * (2 * 1024 * 1024 + 1), "log_id": lid}).status_code == 400


def test_doc_write_failure_is_retried_without_duplicates(client, tmp_path, monkeypatch):
    from app import main
    real_replace = documents.os.replace

    def locked(src, dst):
        if str(dst).endswith(".xlsx"):
            raise PermissionError("nyitva")
        return real_replace(src, dst)

    pid = _prod(client)
    monkeypatch.setattr(documents.os, "replace", locked)
    res = client.post("/api/thaw", json={"product_id": pid}).json()
    assert res["documents"]["errors"] and res["documents"]["failed_formats"] == ["xlsx"]
    assert list((tmp_path / "output").glob("*.tmp*")) == []                # nem marad ideiglenes fájl
    with db.get_conn() as conn:
        row = conn.execute("SELECT doc_pending, doc_pending_fmts FROM thaw_logs").fetchone()
    assert (row["doc_pending"], row["doc_pending_fmts"]) == (1, "xlsx")

    monkeypatch.setattr(documents.os, "replace", real_replace)
    main.flush_pending()
    with db.get_conn() as conn:
        assert conn.execute("SELECT doc_pending FROM thaw_logs").fetchone()[0] == 0
    now = logic.now()
    ws = load_workbook(tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.xlsx").worksheets[0]
    assert ws["A2"].value == int(res["log"]["thaw_code"])
    assert len(Document(tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.docx").tables[0].rows) == 2   # fejléc + 1 sor: a docx nem duplázódott


def test_created_at_is_local_time(client):
    pid = _prod(client)
    log = client.post("/api/thaw", json={"product_id": pid}).json()["log"]
    assert "+0" in log["created_at"] or "+1" in log["created_at"] or "+02" in log["created_at"]


def test_name_override_on_label_and_log(client):
    pid = _prod(client)
    res = client.post("/api/thaw", json={"product_id": pid, "name_override": "Teszt kifli"}).json()
    assert res["log"]["product_name"] == "Teszt kifli"
    assert "Teszt kifli" in res["label_lines"][0]


@pytest.mark.parametrize("text", [
    "Fogy 2099-01-01 12:00", "Fogy 12.31. 15:00", "2026.12.31.", "2026. 12. 31", "2026/12/31", "31.12.2026",
    "12/31", "Lejár 15:00", "dec 31", "31 dec", "szept. 5", "5. szeptember", "January 5", "Mar 3", "márc. 3", "okt 12",
    "2099.01.01.", "2099-01-01 12:00", "12.31. 15:00", "31.12.2099", "31/12", "dec. 31.", "Szeptember 5", "május 1.",
    "15:00", "januári 5", "jan.",
    "Lejár 2099 12 31", "2099 1 5", "31 12 2099", "Fogy 20991231", "20270105",
])
def test_looks_like_date_positive(text, client):
    assert logic.looks_like_date(text)
    r = client.post("/api/custom-print", json={"lines": [text]})
    assert r.status_code == 400 and "Határidős" in r.json()["detail"]


@pytest.mark.parametrize("text", [
    "Tálca 3", "Allergén: glutén", "#12", "40x20", "Fogyasztható / Consume by",
    "#3 Marhás wrap", "Marhás 2 db", "2 májas hurka", "Májas 3", "Decens 4", "1/2 adag", "3/4 tálca", "0/5 db",
    "Junior menü 2", "Augusztusi akció 3", "Ár: 1.5 kg",
    "Tálca 2 3 4", "Pizza 32 cm", "Rendelés 12345678", "Rendelés 20125678", "Cikkszám 19991231", "1000 2 3",
    "2099 13 01", "2099 12 32",
])
def test_looks_like_date_negative(text, client):
    assert not logic.looks_like_date(text)
    assert client.post("/api/custom-print", json={"lines": [text]}).status_code == 200


def _edit(client, pid, lines, prev, **extra):
    return client.post("/api/thaw", json={"product_id": pid, "preview_code": prev["thaw_code"], "preview_fog": prev["fog"],
                                          "label_lines": lines, **extra})


def test_deadline_protection_cannot_be_bypassed(client):
    pid = _prod(client)
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    name_line, caption, fog = prev["label_lines"]
    assert _edit(client, pid, [name_line, caption, fog + " 2099.01.01."], prev).status_code == 400   # hozzáfűzött dátum
    assert _edit(client, pid, [name_line, caption, fog, "Fogy: 2099.01.01. 00:00"], prev).status_code == 400  # plusz sor
    assert _edit(client, pid, [name_line, "Lejár: 2099.01.01.", fog], prev).status_code == 400           # új dátum másik sorban
    ok = _edit(client, pid, [name_line + " (fél adag)", caption, fog], prev)
    assert ok.status_code == 201 and ok.json()["log"]["label_edited"] == 1


def test_date_in_template_without_fog_placeholder(client):
    pid = _prod(client)
    client.put("/api/settings", json={"values": {"label_template": "#{kod} {nev}|Lejár: {kiolv}"}})
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    assert _edit(client, pid, [prev["label_lines"][0], "Lejár: 2099.01.01."], prev).status_code == 400


def test_edited_label_requires_preview_ids(client):
    pid = _prod(client)
    client.put("/api/settings", json={"values": {"label_template": "Kód {kod}|{fog}"}})
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    client.post("/api/thaw", json={"product_id": pid})
    client.post("/api/thaw", json={"product_id": pid})
    r = client.post("/api/thaw", json={"product_id": pid, "label_lines": ["Kód 1 x", prev["fog"]]})   # azonosító nélkül
    assert r.status_code == 400 and "előnézet" in r.json()["detail"]
    r = _edit(client, pid, ["Kód 1 x", prev["fog"]], prev)                                            # elavult azonosítóval
    assert r.status_code == 409


def test_static_cache_headers_and_version(client, tmp_path, monkeypatch):
    r = client.get("/static/js/app.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert client.get("/static/vendor/html5-qrcode.min.js").headers["cache-control"] == "public, max-age=604800"
    v1 = client.get("/api/version").json()["version"]
    assert v1 == client.get("/api/version").json()["version"]                     # stabil két hívás között
    from app import main
    assert main.compute_version() == v1
    fake = tmp_path / "static"
    fake.mkdir()
    (fake / "a.js").write_text("1")
    monkeypatch.setattr(main, "STATIC_DIR", fake)
    changed = main.compute_version()
    (fake / "a.js").write_text("2")
    assert changed != main.compute_version() != v1


def test_pin_required_on_server_for_fresh_db(fresh_client):
    c = fresh_client
    assert c.put("/api/products/1", json={"name": "X"}).status_code == 403
    assert c.put("/api/settings", json={"values": {"print_mode": "none"}}).status_code == 403   # csak a PIN adható meg
    assert c.get("/api/export-xlsx").status_code == 403
    assert c.put("/api/settings", json={"values": {"admin_pin": "1234"}}).status_code == 200
    assert c.put("/api/products/1", json={"name": "X"}, headers={"X-Admin-Pin": "1234"}).status_code == 200
    assert c.put("/api/products/1", json={"name": "Y"}).status_code == 401


def test_ask_qty_on_scan_setting(client):
    assert client.get("/api/settings").json()["ask_qty_on_scan"] == "0"
    assert client.put("/api/settings", json={"values": {"ask_qty_on_scan": "x"}}).status_code == 400
    assert client.put("/api/settings", json={"values": {"ask_qty_on_scan": "1"}}).json()["ask_qty_on_scan"] == "1"


def test_failed_print_still_sends_end_print():
    import asyncio
    t = _FakeTransport(pages=0)
    sent = []
    orig = t.write

    async def spy(data):
        sent.append(data[2])
        await orig(data)

    t.write = spy
    with pytest.raises(printer.PrinterError, match="nem igazolta"):
        asyncio.run(printer.NiimbotB1(t).print_rows(48, 4, [b"\x00" * 6] * 4, 1, status_timeout=0.2, end_tries=20))
    assert printer.Cmd.END_PRINT in sent                       # a hiba ellenére lezárta a nyomtatót


def test_pending_rows_are_rebuilt_in_order(client, tmp_path, monkeypatch):
    pid = _prod(client)
    real = documents._atomic_append
    state = {"fail": False}

    def flaky(path, fmt, recs, cfg):
        if state["fail"] and fmt == "xlsx":
            raise PermissionError("nyitva")
        return real(path, fmt, recs, cfg)

    monkeypatch.setattr(documents, "_atomic_append", flaky)
    client.post("/api/thaw", json={"product_id": pid})
    state["fail"] = True
    client.post("/api/thaw", json={"product_id": pid})
    state["fail"] = False
    client.post("/api/thaw", json={"product_id": pid})            # sikeres írás: a függő sor időrendben pótlódik
    now = logic.now()
    ws = load_workbook(tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.xlsx").worksheets[0]
    assert [ws[f"A{r}"].value for r in (2, 3, 4)] == [1, 2, 3]
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM thaw_logs WHERE doc_pending = 1").fetchone()[0] == 0


# ---------------------------------------------------------------- 3. kör: név és termékadatok nem vihetnek dátumot a matricára

PIN_H = {"X-Admin-Pin": "1234"}


def test_name_with_month_prefix_is_editable_and_printable(client):
    r = client.post("/api/products", json={"name": "Marhás wrap"})
    assert r.status_code == 201
    pid = r.json()["id"]
    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    ok = _edit(client, pid, [prev["label_lines"][0] + " (fél)"] + prev["label_lines"][1:], prev)
    assert ok.status_code == 201 and ok.json()["log"]["label_edited"] == 1
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    assert client.post("/api/custom-print", json={"lines": ["1/2 adag"]}, headers=PIN_H).status_code == 200


@pytest.mark.parametrize("name", ["Fogy: 2099.01.01. 00:00", "Kifli 15:00", "2099.01.01.", "dec. 31."])
def test_name_override_with_date_rejected(client, name):
    pid = _prod(client)
    r = client.post("/api/thaw", json={"product_id": pid, "name_override": name})
    assert r.status_code == 400 and "dátumot" in r.json()["detail"]
    assert client.get("/api/logs/today").json() == []


def test_name_override_ok(client):
    pid = _prod(client)
    r = client.post("/api/thaw", json={"product_id": pid, "name_override": "Marhás wrap (fél adag)"})
    assert r.status_code == 201 and "Marhás wrap (fél adag)" in r.json()["label_lines"][0]


@pytest.mark.parametrize("body", [{"name": "2099.01.01."}, {"name": "Kifli", "category": "dec. 31."}])
def test_product_create_with_date_rejected(client, body):
    r = client.post("/api/products", json=body)
    assert r.status_code == 400 and "dátumot" in r.json()["detail"]


def test_product_template_and_setting_with_fixed_date_rejected(client):
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    pid = _prod(client)
    base = client.get("/api/products").json()
    prod = next(p for p in base if p["id"] == pid)
    body = {k: prod[k] for k in ("name", "category", "thaw_hours", "shelf_life_days", "shelf_life_hours", "shelf_life_base")}
    r = client.put(f"/api/products/{pid}", json={**body, "custom_label_text": "#{kod}|Fogy: 2099.01.01."}, headers=PIN_H)
    assert r.status_code == 400 and "helyőrző" in r.json()["detail"]
    r = client.put("/api/settings", json={"values": {"label_template": "#{kod}|2099.01.01."}}, headers=PIN_H)
    assert r.status_code == 400 and "helyőrző" in r.json()["detail"]
    ok = client.put(f"/api/products/{pid}", json={**body, "custom_label_text": "#{kod} {nev}|Fogy: {fog}"}, headers=PIN_H)
    assert ok.status_code == 200


def test_thaw_defense_in_depth_blocks_date_in_stored_name(client):
    pid = _prod(client)
    with db.get_conn() as conn:       # a validátort megkerülve kerül dátum a termék nevébe
        conn.execute("UPDATE products SET name = ? WHERE id = ?", ("Kifli 2099.01.01.", pid))
    r = client.post("/api/thaw", json={"product_id": pid})
    assert r.status_code == 400 and "számolttól" in r.json()["detail"]
    assert client.get("/api/logs/today").json() == []


@pytest.mark.parametrize("name", ["Lejár 2099 12 31", "Fogy 20991231"])
def test_name_override_spaced_or_compact_date_rejected(client, name):
    pid = _prod(client)
    r = client.post("/api/thaw", json={"product_id": pid, "name_override": name})
    assert r.status_code == 400 and "dátumot" in r.json()["detail"]


def test_name_override_with_count_still_ok(client):
    pid = _prod(client)
    assert client.post("/api/thaw", json={"product_id": pid, "name_override": "Marhás wrap 2 db"}).status_code == 201


def test_a4_print_mode_settings(client):
    assert client.put("/api/settings", json={"values": {"print_mode": "a4", "a4_cols": "3", "a4_rows": "8"}}).status_code == 200
    s = client.get("/api/settings").json()
    assert s["print_mode"] == "a4" and s["a4_cols"] == "3" and s["a4_rows"] == "8"
    assert client.put("/api/settings", json={"values": {"a4_cols": "0"}}).status_code == 400
    assert client.put("/api/settings", json={"values": {"a4_rows": "99"}}).status_code == 400
    assert client.put("/api/settings", json={"values": {"print_mode": "nope"}}).status_code == 400


def test_connect_info_lists_lan_urls(client, monkeypatch):
    from app import netinfo
    monkeypatch.setattr(netinfo, "local_ips", lambda: ["192.168.1.20"])
    r = client.get("/api/connect-info")
    assert r.status_code == 200
    assert r.json()["urls"] == ["http://192.168.1.20:80"] or r.json()["urls"][0].startswith("http://192.168.1.20:")
    assert (BASE_STATIC := __import__("pathlib").Path(__file__).resolve().parent.parent / "static" / "vendor" / "qrcode.mjs").exists()


def test_ensure_cert_generates_and_regenerates_on_new_ip(tmp_path, monkeypatch):
    from app import certs
    monkeypatch.setattr(certs, "CERT_DIR", tmp_path / "certs")
    monkeypatch.setattr(certs, "local_ips", lambda: ["192.168.1.20"])
    cert, key = certs.ensure_cert()
    first = open(cert, "rb").read()
    assert b"BEGIN CERTIFICATE" in first and b"PRIVATE KEY" in open(key, "rb").read()
    certs.ensure_cert()
    assert open(cert, "rb").read() == first                      # változatlan címeknél marad
    monkeypatch.setattr(certs, "local_ips", lambda: ["192.168.1.20", "10.0.0.5"])
    certs.ensure_cert()
    assert open(cert, "rb").read() != first                      # új IP-cím: újragenerálja
    assert certs.cert_is_current(["localhost", "10.0.0.5"])


def test_cert_download_serves_only_public_cert(client, tmp_path, monkeypatch):
    from app import main, certs
    monkeypatch.setattr(main, "BASE_DIR", tmp_path)
    assert client.get("/api/cert").status_code == 404
    monkeypatch.setattr(certs, "CERT_DIR", tmp_path / "certs")
    certs.make_cert(["localhost"])
    r = client.get("/api/cert")
    assert r.status_code == 200 and b"BEGIN CERTIFICATE" in r.content and b"PRIVATE" not in r.content


def test_real_barcodes_from_photos():
    gs1 = logic.analyze_barcode("01059980031671321727111610263202001")          # Pick XXL cheddar kolbász, GS1-128
    assert gs1["gtin"] == "05998003167132" and gs1["factory_expiry"] == date(2027, 11, 16) and not gs1["expiry_uncertain"]
    assert logic.analyze_barcode("8594010436895")["factory_expiry"] is None      # wrap karton, EAN-13
    assert logic.analyze_barcode("5995197000436")["gtin"] is None               # egyedi wrap, a lejárat nincs a kódban


def test_product_with_several_barcodes(client):
    r = client.post("/api/products", json={"name": "Mozzarellás wrap", "barcode": " 5995197000436, 8594010436895 "})
    assert r.status_code == 201 and r.json()["barcode"] == "5995197000436 8594010436895"
    for code in ("5995197000436", "8594010436895"):
        assert client.post("/api/parse-barcode", json={"code": code}).json()["product"]["name"] == "Mozzarellás wrap"


def test_seed_real_products_is_idempotent(client, monkeypatch, tmp_path):
    import seed_real_products as srp
    srp.main(); srp.main()
    prods = {p["name"]: p for p in client.get("/api/products").json()}
    assert len([n for n in prods if n in {x[0] for x in srp.PRODUCTS}]) == 11
    k = prods["XXL cheddaros grillkolbász"]
    assert (k["thaw_hours"], k["shelf_life_days"], k["require_factory_expiry"]) == (12, 4, 1)
    assert prods["Hot dog kifli sima"]["shelf_life_hours"] == 48
    assert client.post("/api/parse-barcode", json={"code": "01059980031671321727111610263202001"}).json()["product"]["name"] == k["name"]


def test_log_group_prefix_and_waste(client):
    pid = client.post("/api/products", json={"name": "Klasszikus teszt", "log_group": "kolbasz", "log_prefix": "K"}).json()["id"]
    p = [x for x in client.get("/api/products").json() if x["id"] == pid][0]
    assert p["log_group"] == "kolbasz" and p["log_prefix"] == "K"
    assert client.post("/api/products", json={"name": "Rossz", "log_group": "x" * 41}).status_code == 422
    assert client.post("/api/products", json={"name": "Saját csoport", "log_group": "szendvics"}).status_code == 201
    lid = client.post("/api/thaw", json={"product_id": pid, "quantity": 3}).json()["log"]["id"]
    assert client.post(f"/api/logs/{lid}/waste", json={"waste_qty": 2}).json()["waste_qty"] == 2
    assert client.post("/api/logs/99999/waste", json={"waste_qty": 1}).status_code == 404
    assert client.post(f"/api/logs/{lid}/waste", json={"waste_qty": -1}).status_code == 422


def test_expiry_date_parser_js():
    import shutil, subprocess, pathlib
    node = shutil.which("node")
    if not node:
        pytest.skip("nincs node")
    r = subprocess.run([node, str(pathlib.Path(__file__).parent / "dateparse_check.mjs")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_scanner_reads_real_gs1_photo():
    """A kamerás olvasó a valódi, nagy GS1-128 fotót is megfejti (korábban a finomító mellé fogott)."""
    import shutil, subprocess, pathlib, socket, sys, time
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        pytest.skip("nincs node")
    root = subprocess.run([npm, "root", "-g"], capture_output=True, text=True).stdout.strip()
    if not (pathlib.Path(root) / "playwright").exists():
        pytest.skip("nincs playwright")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    repo = pathlib.Path(__file__).parent.parent
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=repo,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1)
        r = subprocess.run([node, str(pathlib.Path(__file__).parent / "scan_check.js"), str(port)], capture_output=True,
                           text=True, env={**__import__("os").environ, "NODE_PATH": root}, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        srv.terminate()


def test_print_a4_is_done_by_server(client, monkeypatch, tmp_path):
    import base64, io
    from PIL import Image
    from app import a4, db
    sent = []
    monkeypatch.setattr(a4, "send_to_os", lambda p: sent.append(p))
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    buf = io.BytesIO(); Image.new("1", (320, 160), 0).save(buf, "PNG")
    img = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    client.put("/api/settings", json={"values": {"print_mode": "a4", "a4_cols": "3", "a4_rows": "8"}})
    lid = client.post("/api/thaw", json={"product_id": _wrap(client)["id"]}).json()["log"]["id"]
    r = client.post("/api/print-a4", json={"image": img, "quantity": 5, "log_id": lid})
    assert r.status_code == 200 and r.json()["a4_next"] == 5 and "nyomtatási sorba" in r.json()["message"]
    assert len(sent) == 1 and sent[0].suffix == ".pdf" and sent[0].exists()
    assert client.get("/api/settings").json()["a4_next"] == "5"
    r = client.post("/api/print-a4", json={"image": img, "quantity": 20, "log_id": lid})      # átfordul a következő lapra
    assert r.json()["a4_next"] == (5 + 20) % 24
    assert client.post("/api/print-a4/reset").json()["a4_next"] == 0


def test_print_a4_without_printer_reports_error(client, monkeypatch, tmp_path):
    import base64, io, shutil
    from PIL import Image
    from app import db
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(shutil, "which", lambda *_: None)
    buf = io.BytesIO(); Image.new("1", (320, 160), 0).save(buf, "PNG")
    lid = client.post("/api/thaw", json={"product_id": _wrap(client)["id"]}).json()["log"]["id"]
    r = client.post("/api/print-a4", json={"image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), "quantity": 1, "log_id": lid})
    assert r.status_code == 503


def test_server_expiry_parser():
    from datetime import date
    from app import vision
    t = date(2026, 12, 21)
    for text, want in [("EXP 08.11.2027", "2027-11-08"), ("08112027", "2027-11-08"), ("2027.11.08.", "2027-11-08"),
                       ("Gyártva 01.06.2026 Lejár 01.12.2027", "2027-12-01"), ("O8.11.2027", "2027-11-08"),
                       ("30.02.2027", None), ("08.11.1999", None), ("5995197000436", None)]:
        assert vision.parse_expiry(text, t) == want, text


def test_scan_endpoint_reads_real_photo(client):
    pytest.importorskip("zxingcpp")
    import base64, pathlib
    raw = (pathlib.Path(__file__).parent / "scan" / "gs1_screen_photo.jpg").read_bytes()
    img = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    r = client.post("/api/scan", json={"image": img, "mode": "code"})
    assert r.status_code == 200 and r.json()["code"] == "(01)05998003167132(17)271116(10)26320(20)01"
    parsed = client.post("/api/parse-barcode", json={"code": r.json()["code"]}).json()
    assert parsed["factory_expiry"] == "2027-11-16" and parsed["code"] == "05998003167132"


def test_scan_endpoint_falls_back_when_unavailable(client, monkeypatch):
    import base64, io
    from PIL import Image
    from app import vision
    def boom(*_a, **_k):
        raise vision.VisionUnavailable("teszt")
    monkeypatch.setattr(vision, "read_codes", boom)
    buf = io.BytesIO(); Image.new("RGB", (50, 50), "white").save(buf, "PNG")
    r = client.post("/api/scan", json={"image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()})
    assert r.status_code == 501          # nem 503 („foglalt”): erre vált át a telefon a saját olvasójára


def test_month_summary(client):
    from datetime import datetime
    a = client.post("/api/products", json={"name": "Összesítő A"}).json()["id"]
    b = client.post("/api/products", json={"name": "Összesítő B"}).json()["id"]
    l1 = client.post("/api/thaw", json={"product_id": a, "quantity": 2}).json()["log"]
    client.post("/api/thaw", json={"product_id": a}).json()
    l3 = client.post("/api/thaw", json={"product_id": b}).json()["log"]
    client.post(f"/api/logs/{l1['id']}/waste", json={"waste_qty": 2})
    client.post(f"/api/logs/{l3['id']}/close", json={"status": "discarded"})
    m = datetime.now().strftime("%Y-%m")
    r = client.get("/api/summary", params={"month": m}).json()
    assert r["events"] == 3 and r["labels"] == 4 and r["waste"] == 2 and r["discarded"] == 1 and r["open"] == 2
    assert r["products"][0]["name"] == "Összesítő A" and r["products"][0]["events"] == 2
    assert client.get("/api/summary", params={"month": "2020-01"}).json()["events"] == 0
    assert client.get("/api/summary", params={"month": "x"}).status_code == 422


# ---------------------------------------------------------------- Word szerkesztés a webappban

def _paper_bytes(tmp_path):
    d = Document()
    d.add_heading("FELENGEDÉSI NAPLÓ", 1)
    d.add_paragraph("2026 december")
    t = d.add_table(rows=3, cols=2)
    for i, r in enumerate(t.rows):
        r.cells[0].text, r.cells[1].text = f"a{i}", f"b{i}"
    f = tmp_path / "paper.docx"
    d.save(f)
    return f.read_bytes()


def test_word_upload_edit_roundtrip(client, tmp_path):
    up = client.post("/api/word/papers", files={"file": ("Felengedési napló.docx", _paper_bytes(tmp_path))})
    assert up.status_code == 201
    name = up.json()["name"]
    assert name == "Felengedési_napló.docx"
    assert client.get("/api/word/papers").json()[0]["name"] == name
    doc = client.get(f"/api/word/paper/{name}").json()
    assert [b["t"] for b in doc["blocks"]] == ["p", "p", "table"]
    assert doc["blocks"][0]["heading"] is True
    blocks = doc["blocks"]
    blocks[1]["text"] = "2027 január"
    rows = blocks[2]["rows"]
    rows[1]["cells"][1] = "ÚJ"
    rows.pop(0)                                            # törölt sor
    rows.append({"src": None, "cells": ["x", "y"]})        # új sor
    r = client.put(f"/api/word/paper/{name}", json={"rev": doc["rev"], "blocks": blocks})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/word/paper/{name}").json()["blocks"]
    assert got[1]["text"] == "2027 január"
    assert [r["cells"] for r in got[2]["rows"]] == [["a1", "ÚJ"], ["a2", "b2"], ["x", "y"]]
    assert got[0]["text"] == "FELENGEDÉSI NAPLÓ" and got[0]["heading"] is True       # formázás megmaradt
    # elavult változat: ütközés, biztonsági mentés készült
    assert client.put(f"/api/word/paper/{name}", json={"rev": doc["rev"], "blocks": blocks}).status_code == 409
    assert list((tmp_path / "output" / "backup").glob("*_szerkesztes.docx"))


def test_word_edit_rejects_bad_input(client, tmp_path):
    assert client.post("/api/word/papers", files={"file": ("x.docx", b"nem docx")}).status_code == 400
    assert client.post("/api/word/papers", files={"file": ("x.txt", b"a")}).status_code == 400
    assert client.get("/api/word/paper/..%2Fconfig.docx").status_code in (400, 404)
    assert client.get("/api/word/log/nincs.docx").status_code == 404
    name = client.post("/api/word/papers", files={"file": ("p.docx", _paper_bytes(tmp_path))}).json()["name"]
    doc = client.get(f"/api/word/paper/{name}").json()
    doc["blocks"][2]["rows"][0]["cells"].append("sok")
    assert client.put(f"/api/word/paper/{name}", json={"rev": doc["rev"], "blocks": doc["blocks"]}).status_code == 400
    assert client.put(f"/api/word/paper/{name}", json={"rev": doc["rev"], "blocks": doc["blocks"][:1]}).status_code == 400


def test_word_edit_monthly_log_and_delete(client, tmp_path):
    p = documents.ensure_month_file("haccp_sablon", "docx", 2026, 12, documents.load_config())
    doc = client.get(f"/api/word/log/{p.name}").json()
    assert any(b["t"] == "table" for b in doc["blocks"])
    assert client.put(f"/api/word/log/{p.name}", json={"rev": doc["rev"], "blocks": doc["blocks"]}).status_code == 200
    name = client.post("/api/word/papers", files={"file": ("p.docx", _paper_bytes(tmp_path))}).json()["name"]
    assert client.delete(f"/api/word/paper/{name}").status_code == 200
    assert client.get("/api/word/papers").json() == []

# ---------------------------------------------------------------- kényelmi funkciók

def _wrap(client):
    return next(p for p in client.get("/api/products").json() if p["name"] == "Wrap")


def _undo(client, t, **body):
    return client.post(f"/api/logs/{t['log']['id']}/undo", json={"token": t["undo_token"], **body})


def test_undo_voids_and_keeps_sequence(client):
    pid = _wrap(client)["id"]
    a = client.post("/api/thaw", json={"product_id": pid}).json()
    b = client.post("/api/thaw", json={"product_id": pid}).json()
    assert _undo(client, b, reason="Teszt").json()["ok"]
    assert [(l["id"], bool(l["voided_at"])) for l in client.get("/api/logs").json()] == [(b["log"]["id"], True), (a["log"]["id"], False)]
    assert [l["id"] for l in client.get("/api/logs/active").json()] == [a["log"]["id"]]
    again = client.post("/api/thaw", json={"product_id": pid}).json()["log"]
    assert again["thaw_code"] == str(int(b["log"]["thaw_code"]) + 1)      # a sorszám nem áll vissza
    assert client.post("/api/logs/99999/undo", json={"token": "x"}).status_code == 404


def test_undo_too_old(client):
    pid = _wrap(client)["id"]
    t = client.post("/api/thaw", json={"product_id": pid}).json()
    old = (logic.now() - timedelta(minutes=30)).isoformat()
    with db.get_conn() as conn:
        conn.execute("UPDATE thaw_logs SET created_at = ? WHERE id = ?", (old, t["log"]["id"]))
    assert client.post(f"/api/logs/{t['log']['id']}/undo", json={"token": t["undo_token"]}).status_code == 409


def test_reopen_closed_log(client):
    pid = _wrap(client)["id"]
    log = client.post("/api/thaw", json={"product_id": pid}).json()["log"]
    client.post(f"/api/logs/{log['id']}/close", json={"status": "discarded"})
    assert client.get("/api/logs/active").json() == []
    assert client.post(f"/api/logs/{log['id']}/reopen").json()["status"] == "open"        # 10 percen belül PIN nélkül
    assert [l["id"] for l in client.get("/api/logs/active").json()] == [log["id"]]


def test_recent_and_favorites(client):
    prods = {p["name"]: p["id"] for p in client.get("/api/products").json()}
    for _ in range(3):
        client.post("/api/thaw", json={"product_id": prods["Wrap"], "quantity": 2})
    client.post("/api/thaw", json={"product_id": prods["Hotdog kifli"]})
    rec = client.get("/api/logs/recent?days=2").json()
    assert [(r["product_name"], r["quantity"], r["count"]) for r in rec] == [("Hotdog kifli", 1, 1), ("Wrap", 2, 3)]
    # 2 napnál régebbi nem szerepel
    old = (logic.now() - timedelta(days=3)).isoformat()
    with db.get_conn() as conn:
        conn.execute("UPDATE thaw_logs SET removed_at = ? WHERE product_name_snapshot = 'Hotdog kifli'", (old,))
    assert [r["product_name"] for r in client.get("/api/logs/recent?days=2").json()] == ["Wrap"]
    uses = {p["name"]: p["use_count"] for p in client.get("/api/products").json()}
    assert uses["Wrap"] == 3 and uses["Hotdog kifli"] == 1


def test_printer_status_na_and_usb_missing(client):
    assert client.get("/api/printer/status").json()["state"] in ("na", "ok", "off")
    import asyncio
    assert asyncio.run(printer.check_status({"print_mode": "a4"}))["state"] == "na"
    r = asyncio.run(printer.check_status({"print_mode": "usb", "serial_port": "/dev/nincs-ilyen"}))
    assert r["state"] == "off"


def test_expiry_dotmatrix_dots_lost():
    from datetime import date
    from app import vision
    t = date(2026, 12, 22)
    assert vision.parse_expiry("LOT : K1012\nFF 1081127\n59951971000436", t) == "2027-11-08"
    assert vision.parse_expiry("FF/08.11.27", t) == "2027-11-08"
    assert vision.parse_expiry("5995197000436\n12480733", t) is None


def test_gui_qr_matrix():
    from app.gui import qr_matrix
    m = qr_matrix("https://192.168.1.5:8000")
    assert len(m) == len(m[0]) >= 21 and any(any(r) for r in m)

# ---------------------------------------------------------------- gyári lejárat korlátozza a határidőt

def _at(monkeypatch, *args):
    monkeypatch.setattr(logic, "now", lambda: datetime(*args, tzinfo=TZ))


def test_factory_expiry_caps_deadline(client, monkeypatch):
    _at(monkeypatch, 2026, 12, 23, 9, 0)                                   # kifli: 8 óra + 10 nap
    pid = _prod(client)
    free = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    assert free["fog"] == "2027.01.02. 17:00" and free["capped_by_factory"] == 0 and free["expiry_error"] is None
    late = client.post("/api/thaw/preview", json={"product_id": pid, "factory_expiry": "2027-03-01"}).json()
    assert late["fog"] == free["fog"] and late["capped_by_factory"] == 0
    prev = client.post("/api/thaw/preview", json={"product_id": pid, "factory_expiry": "2026-12-24"}).json()
    assert prev["fog"] == "2026.12.24. 23:00" and prev["capped_by_factory"] == 1 and prev["expiry_error"] is None
    r = client.post("/api/thaw", json={"product_id": pid, "factory_expiry": "2026-12-24"}).json()
    assert r["label_lines"][-1] == "2026.12.24. 23:00"
    assert r["log"]["consume_until"].startswith("2026-12-24T23:59")
    table = Document(documents.output_path("haccp_sablon", "docx", 2026, 12, documents.load_config())).tables[0]
    assert table.rows[1].cells[5].text == "2026.12.24. 23:59"


@pytest.mark.parametrize("now, expiry, msg", [
    ((2026, 12, 23, 9, 0), "2020-01-01", "már elmúlt"),
    ((2026, 12, 23, 9, 0), "2026-12-22", "már elmúlt"),
    ((2026, 12, 23, 20, 0), "2026-12-23", "után olvadna ki"),              # 8 órás olvadás: csak másnap lenne kész
])
def test_expired_or_unusable_product_is_rejected(client, monkeypatch, now, expiry, msg):
    _at(monkeypatch, *now)
    pid = _prod(client)
    prev = client.post("/api/thaw/preview", json={"product_id": pid, "factory_expiry": expiry})
    assert prev.status_code == 200 and msg in prev.json()["expiry_error"]
    r = client.post("/api/thaw", json={"product_id": pid, "factory_expiry": expiry})
    assert r.status_code == 400 and msg in r.json()["detail"]
    assert client.get("/api/logs").json() == []


def test_factory_expiry_today_is_still_usable(client, monkeypatch):
    _at(monkeypatch, 2026, 12, 23, 9, 0)
    r = client.post("/api/thaw", json={"product_id": _prod(client), "factory_expiry": "2026-12-23"})
    assert r.status_code == 201 and r.json()["label_lines"][-1] == "2026.12.23. 23:00"


# ---------------------------------------------------------------- vonalkód és PIN nélkül felvett termék

def test_barcode_cannot_be_taken_over_without_pin(client):
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    real = client.post("/api/products", json={"name": "Wrap A", "barcode": "5995197000436 8594010436918"}, headers=PIN_H).json()
    for code in ("5995197000436", "8594010436918 111222", "05995197000436"):
        r = client.post("/api/products", json={"name": "Hamis", "barcode": code, "sort_order": -1, "shelf_life_days": 730})
        assert r.status_code == 409 and "Wrap A" in r.json()["detail"], code
    assert "Hamis" not in {p["name"] for p in client.get("/api/products").json()}      # félkész termék sem marad
    assert client.post("/api/parse-barcode", json={"code": "5995197000436"}).json()["product"]["id"] == real["id"]


def test_product_without_pin_waits_for_approval(client):
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    p = client.post("/api/products", json={"name": "Új wrap", "barcode": "4006381333931", "sort_order": -5, "log_prefix": "K"}).json()
    assert p["approved"] is False and p["log_prefix"] is None
    assert p["sort_order"] == max(x["sort_order"] for x in client.get("/api/products").json())
    assert client.post("/api/thaw", json={"product_id": p["id"]}).status_code == 201       # a munka nem áll meg
    ok = client.put(f"/api/products/{p['id']}", json={"name": "Új wrap", "barcode": "4006381333931"}, headers=PIN_H).json()
    assert ok["approved"] is True
    assert any("jóváhagyva" in a["detail"] for a in client.get("/api/audit").json())


def test_barcode_is_free_after_edit_or_delete(client):
    a = client.post("/api/products", json={"name": "A", "barcode": "4006381333931"}).json()["id"]
    b = client.post("/api/products", json={"name": "B"}).json()["id"]
    assert client.put(f"/api/products/{b}", json={"name": "B", "barcode": "4006381333931"}).status_code == 409
    assert client.put(f"/api/products/{a}", json={"name": "A", "barcode": "4006381333931 04006381333931"}).status_code == 200
    assert client.put(f"/api/products/{a}", json={"name": "A"}).status_code == 200
    assert client.put(f"/api/products/{b}", json={"name": "B", "barcode": "4006381333931"}).status_code == 200
    assert client.delete(f"/api/products/{b}").status_code == 200
    assert client.post("/api/parse-barcode", json={"code": "4006381333931"}).json()["product"] is None


def test_old_barcode_conflict_goes_to_the_older_product(client):
    a = client.post("/api/products", json={"name": "Régi", "barcode": "4006381333931 111222"}).json()["id"]
    with db.get_conn() as conn:                                            # a régi verzióban ez még bekerülhetett
        conn.execute("INSERT INTO products(name, barcode, sort_order) VALUES ('Eltérítő', '4006381333931', -1)")
    db.init_db()
    assert client.post("/api/parse-barcode", json={"code": "4006381333931"}).json()["product"]["id"] == a


# ---------------------------------------------------------------- nyomon követhető napló

def _month_doc(tmp_path, fmt="docx"):
    now = logic.now()
    return tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.{fmt}"


def test_undo_leaves_a_trace(client, tmp_path):
    pid = _wrap(client)["id"]
    client.post("/api/thaw", json={"product_id": pid})
    t = client.post("/api/thaw", json={"product_id": pid}).json()
    b = t["log"]
    assert _undo(client, t, reason=" Rossz\ntermék ").json()["documents"]["errors"] == []
    names = [r.cells[1].text for r in Document(_month_doc(tmp_path)).tables[0].rows[1:]]
    assert len(names) == 2 and names[0] == "Wrap" and names[1].startswith("Wrap – VISSZAVONVA") and names[1].endswith("(Rossz termék)")
    assert load_workbook(_month_doc(tmp_path, "xlsx")).worksheets[0]["B3"].value.startswith("Wrap – VISSZAVONVA")
    assert "visszavonva (Rossz termék)" in client.get("/api/audit").json()[0]["detail"]
    assert client.get("/api/summary", params={"month": f"{logic.now():%Y-%m}"}).json()["events"] == 1
    assert client.get("/api/logs/recent").json()[0]["count"] == 1
    assert _undo(client, t).status_code == 409
    for path, body in (("close", {"status": "used"}), ("waste", {"waste_qty": 1}), ("reopen", None)):
        assert client.post(f"/api/logs/{b['id']}/{path}", json=body).status_code == 409


def test_audit_log_is_append_only(client):
    import sqlite3
    log = client.post("/api/thaw", json={"product_id": _wrap(client)["id"], "quantity": 3}).json()["log"]
    client.post(f"/api/logs/{log['id']}/waste", json={"waste_qty": 2})
    client.post(f"/api/logs/{log['id']}/waste", json={"waste_qty": 2})                     # változás nélkül nincs új bejegyzés
    client.post(f"/api/logs/{log['id']}/close", json={"status": "discarded"})
    client.post(f"/api/logs/{log['id']}/reopen")
    rows = client.get("/api/audit").json()
    assert [r["action"] for r in rows] == ["reopen", "close", "waste"] and "– → 2 db" in rows[2]["detail"]
    with db.get_conn() as conn:
        for sql in ("DELETE FROM audit_log", "UPDATE audit_log SET detail = ''"):
            with pytest.raises(sqlite3.DatabaseError):
                conn.execute(sql)
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 3


def test_waste_cannot_exceed_quantity(client):
    log = client.post("/api/thaw", json={"product_id": _wrap(client)["id"], "quantity": 2}).json()["log"]
    r = client.post(f"/api/logs/{log['id']}/waste", json={"waste_qty": 3})
    assert r.status_code == 400 and "2 db" in r.json()["detail"]
    assert client.post(f"/api/logs/{log['id']}/waste", json={"waste_qty": 2}).status_code == 200


def test_expired_item_needs_confirmation_to_close_as_used(client, monkeypatch):
    _at(monkeypatch, 2026, 12, 20, 9, 0)
    ids = [client.post("/api/thaw", json={"product_id": _wrap(client)["id"]}).json()["log"]["id"] for _ in range(2)]
    _at(monkeypatch, 2026, 12, 23, 9, 0)                                   # 4 óra + 48 óra után
    assert client.post(f"/api/logs/{ids[0]}/close", json={"status": "used"}).status_code == 409
    assert client.post(f"/api/logs/{ids[0]}/close", json={"status": "used", "used_in_time": True}).json()["status"] == "used"
    assert "lejárat után rögzítve" in client.get("/api/audit").json()[0]["detail"]
    assert client.post(f"/api/logs/{ids[1]}/close", json={"status": "discarded"}).json()["status"] == "discarded"


# ---------------------------------------------------------------- havi fájlok: mindent vagy semmit

def _files(tmp_path):
    return {f.name: f.read_bytes() for f in (tmp_path / "output").iterdir() if f.is_file()}


@pytest.mark.parametrize("where", ["open", "replace"])
def test_locked_file_never_loses_rows(client, tmp_path, monkeypatch, where):
    """Nyitott Excel mellett a visszavonás semmit nem ír át, a következő kiolvasztás pedig pótolja."""
    pid = _wrap(client)["id"]
    thaws = [client.post("/api/thaw", json={"product_id": pid}).json() for _ in range(4)]
    before = _files(tmp_path)
    with monkeypatch.context() as m:
        if where == "open":
            def check(path):
                if path.suffix == ".xlsx":
                    raise PermissionError("nyitva")
            m.setattr(documents, "_check_not_open", check)
        else:                                                              # csak a csere közben derül ki
            real = documents.os.replace

            def replace(src, dst):
                if str(dst).endswith(".xlsx"):
                    raise PermissionError(13, "nyitva", str(src), None, str(dst))
                return real(src, dst)
            m.setattr(documents.os, "replace", replace)
        r = _undo(client, thaws[3]).json()
        assert "haccp" in r["documents"]["errors"][0] and "nyitva" in r["documents"]["errors"][0]
        assert _files(tmp_path) == before                                  # a Word-fájl is érintetlen
        assert [p for p in (tmp_path / "output").iterdir() if p.name.startswith(".rebuild_")] == []
    client.post("/api/thaw", json={"product_id": pid})
    names = [row.cells[1].text for row in Document(_month_doc(tmp_path)).tables[0].rows[1:]]
    ws = load_workbook(_month_doc(tmp_path, "xlsx")).worksheets[0]
    assert len(names) == 5 and [n.startswith("Wrap – VISSZAVONVA") for n in names] == [False, False, False, True, False]
    assert [ws[f"B{r}"].value for r in range(2, 8)] == names + [None]


def test_missing_month_file_is_rebuilt_with_all_rows(client, tmp_path):
    pid = _wrap(client)["id"]
    for _ in range(3):
        client.post("/api/thaw", json={"product_id": pid})
    _month_doc(tmp_path).unlink()
    client.post("/api/thaw", json={"product_id": pid})
    assert len(Document(_month_doc(tmp_path)).tables[0].rows) == 5
    assert load_workbook(_month_doc(tmp_path, "xlsx")).worksheets[0]["A5"].value == 4


def test_rebuild_backups_are_never_overwritten(client, tmp_path):
    client.post("/api/thaw", json={"product_id": _wrap(client)["id"]})
    for _ in range(3):
        assert client.post("/api/documents/rebuild", json={"month": f"{logic.now():%Y-%m}"}).json()["errors"] == []
    assert len(list((tmp_path / "output" / "backup").glob("haccp_*.docx"))) == 3


# ---------------------------------------------------------------- javítás megjegyzéssel, a Word-napló kivonat

def test_note_reaches_documents_and_needs_pin(client, tmp_path):
    client.put("/api/settings", json={"values": {"admin_pin": "1234"}})
    log = client.post("/api/thaw", json={"product_id": _wrap(client)["id"]}).json()["log"]
    url = f"/api/logs/{log['id']}/note"
    assert client.post(url, json={"note": "x"}).status_code == 401
    r = client.post(url, json={"note": " Gyári lejárat\nhelyesen 12.30. "}, headers=PIN_H).json()
    assert r["log"]["note"] == "Gyári lejárat helyesen 12.30." and r["documents"]["errors"] == []
    cell = lambda: Document(_month_doc(tmp_path)).tables[0].rows[1].cells[1].text
    assert cell() == "Wrap – Gyári lejárat helyesen 12.30."
    assert client.get("/api/logs").json()[0]["note"] == "Gyári lejárat helyesen 12.30."
    assert client.post(url, json={"note": "a" * 201}, headers=PIN_H).status_code == 422
    client.post(url, json={"note": ""}, headers=PIN_H)
    assert cell() == "Wrap"
    assert [a["actor"] for a in client.get("/api/audit").json()] == ["vezető", "vezető"]


def test_note_column_in_template(client, tmp_path, monkeypatch):
    cfg = documents.load_config()
    cfg["columns"] = ["thaw_code", "product_name", "quantity", "note"]
    monkeypatch.setattr(documents, "load_config", lambda: cfg)
    _undo(client, client.post("/api/thaw", json={"product_id": _wrap(client)["id"], "quantity": 2}).json())
    cells = [c.text for c in Document(_month_doc(tmp_path)).tables[0].rows[1].cells]
    assert cells[:3] == ["1", "Wrap", ""] and cells[3].startswith("VISSZAVONVA")


def test_monthly_word_table_is_read_only_but_header_text_survives(client, tmp_path):
    pid = _wrap(client)["id"]
    client.post("/api/thaw", json={"product_id": pid})
    b = client.post("/api/thaw", json={"product_id": pid}).json()
    name = _month_doc(tmp_path).name
    doc = client.get(f"/api/word/log/{name}").json()
    table = next(x for x in doc["blocks"] if x["t"] == "table")
    table["rows"][1]["cells"][1] = "Átírt név"
    r = client.put(f"/api/word/log/{name}", json={"rev": doc["rev"], "blocks": doc["blocks"]})
    assert r.status_code == 400 and "megjegyzést" in r.json()["detail"]
    doc = client.get(f"/api/word/log/{name}").json()
    i = next(i for i, x in enumerate(doc["blocks"]) if x["t"] == "p" and x["text"].startswith("Egység"))
    doc["blocks"][i]["text"] = "Egység: 12-es kút   Hónap: december"
    assert client.put(f"/api/word/log/{name}", json={"rev": doc["rev"], "blocks": doc["blocks"]}).status_code == 200
    _undo(client, b)                                                       # automatikus újraépítés: a szöveg marad
    now = client.get(f"/api/word/log/{name}").json()["blocks"]
    assert now[i]["text"] == "Egység: 12-es kút   Hónap: december"
    assert len(next(x for x in now if x["t"] == "table")["rows"]) == 3
    client.post("/api/documents/rebuild", json={"month": f"{logic.now():%Y-%m}"})           # kézi: tiszta sablon
    assert client.get(f"/api/word/log/{name}").json()["blocks"][i]["text"].startswith("Egység: ____")


def test_parallel_thaw_and_rebuild_keep_every_row_once(client, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    pid = _wrap(client)["id"]
    month = f"{logic.now():%Y-%m}"
    with ThreadPoolExecutor(8) as ex:
        jobs = [ex.submit(client.post, "/api/thaw", json={"product_id": pid}) if i % 3 else
                ex.submit(client.post, "/api/documents/rebuild", json={"month": month}) for i in range(18)]
        assert {j.result().status_code for j in jobs} <= {200, 201}
    codes = [r.cells[0].text for r in Document(_month_doc(tmp_path)).tables[0].rows[1:]]
    assert sorted(map(int, codes)) == list(range(1, 13))
