from datetime import date, datetime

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


def test_round_times():
    r = datetime(2026, 12, 21, 9, 40, tzinfo=TZ)        # kivétel 9:40
    t = datetime(2026, 12, 21, 17, 40, tzinfo=TZ)
    c = datetime(2026, 12, 31, 17, 40, tzinfo=TZ)
    rr, tt, cc = logic.round_times(r, t, c, "safe")
    assert (rr.hour, tt.hour, cc.hour) == (10, 18, 17)   # fogyasztható LEFELÉ: sosem később a valódinál
    rr, tt, cc = logic.round_times(r, t, c, "nearest")
    assert (rr.hour, tt.hour, cc.hour) == (10, 18, 18)
    assert logic.round_times(r, t, c, "minute") == (r, t, c)
    exact = datetime(2026, 12, 21, 18, 0, tzinfo=TZ)
    assert logic.round_hour(exact, "ceil") == exact
    assert logic.round_hour(datetime(2026, 12, 31, 23, 45, tzinfo=TZ), "nearest") == datetime(2027, 1, 1, 0, 0, tzinfo=TZ)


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


def test_find_product_gtin_matches_ean13():
    products = [{"id": 1, "barcode": "5998765432103"}, {"id": 2, "barcode": "ABC-1"}]
    assert logic.find_product(products, ["05998765432103"])["id"] == 1
    assert logic.find_product(products, ["abc-1"])["id"] == 2
    assert logic.find_product(products, ["123"]) is None


def test_label_lines():
    rec = {"thaw_code": "4", "consume_until": "2026-12-31T15:20:00+01:00", "product_name": "Wrap"}
    assert logic.build_label_lines(rec, None) == ["#4", "Fogyasztható / Consume by", "2026.12.31. 15:20"]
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
    body = {**r.json(), "seq_next": 4}
    assert client.put(f"/api/products/{pid}", json=body).json()["seq_next"] == 4

    prev = client.post("/api/thaw/preview", json={"product_id": pid}).json()
    assert prev["thaw_code"] == "4"
    assert prev["label_lines"][0] == "#4" and prev["label_lines"][2][:4] == "2026"
    # közben valaki más kiolvaszt -> a megerősítő kártyán szerkesztett „#4” „#5”-re javul,
    # de a dátumban lévő 4-esek nem változnak
    t0 = client.post("/api/thaw", json={"product_id": pid}).json()
    t1 = client.post("/api/thaw", json={"product_id": pid, "factory_expiry": "2027-01-15", "quantity": 2,
                                        "label_lines": ["#4", "Fogyasztható / Consume by", "2027.04.14. 14:44"],
                                        "preview_code": "4"}).json()
    t2 = client.post("/api/thaw", json={"product_id": pid}).json()
    assert t1["documents"]["errors"] == []
    assert [t0["log"]["thaw_code"], t1["log"]["thaw_code"], t2["log"]["thaw_code"]] == ["4", "5", "6"]
    assert t1["label_lines"] == ["#5", "Fogyasztható / Consume by", "2027.04.14. 14:44"]
    assert len(client.get("/api/logs/today").json()) == 3
    products = {p["id"]: p for p in client.get("/api/products").json()}
    assert products[pid]["seq_next"] == 7
    # a többi termék sorszáma független
    other = next(p for p in products.values() if p["id"] != pid)
    assert other["seq_next"] == 1
    assert client.post("/api/thaw", json={"product_id": other["id"]}).json()["log"]["thaw_code"] == "1"
    # egész órás idők (alapértelmezett „safe” kerekítés)
    for key in ("removed_at", "thawed_at", "consume_until"):
        assert datetime.fromisoformat(t1["log"][key]).minute == 0

    now = logic.now()
    xlsx = tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.xlsx"
    docx = tmp_path / "output" / f"haccp_{now.year}_{now.month:02d}.docx"
    ws = load_workbook(xlsx).worksheets[0]
    assert ws["A3"].value == 5 and ws["B3"].value == "Csirkés wrap"
    assert ws["A4"].value == 6
    table = Document(docx).tables[0]
    assert len(table.rows) == 5 and table.rows[3].cells[0].text == "6"
    assert table.rows[2].cells[2].text == "2027.01.15."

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
