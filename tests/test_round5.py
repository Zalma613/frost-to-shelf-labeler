"""Gyári lejárat, visszavonás, módosítási napló, tanúsítvány, dokumentumok, selejt, beolvasás, nyomtatás."""
import json
import os
import shutil
from datetime import date, datetime, timedelta

import pytest
from docx import Document
from openpyxl import load_workbook

from app import db, documents, logic
from test_app import client, fresh_client  # noqa: F401  (fixture-ök)


def _wrap(client):
    return next(p for p in client.get("/api/products").json() if p["name"] == "Wrap")


def _thaw(client, **kw):
    r = client.post("/api/thaw", json={"product_id": _wrap(client)["id"], **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _set_pin(client, pin="1234"):
    assert client.put("/api/settings", json={"values": {"admin_pin": pin}}).status_code == 200


def _age(log_id, minutes, col="created_at"):
    with db.get_conn() as conn:
        conn.execute(f"UPDATE thaw_logs SET {col} = ? WHERE id = ?",
                     ((logic.now() - timedelta(minutes=minutes)).isoformat(), log_id))


# ---------------------------------------------------------------- H1 gyári lejárat

def test_expired_factory_date_rejected(client):
    old = (logic.now().date() - timedelta(days=3)).isoformat()
    r = client.post("/api/thaw", json={"product_id": _wrap(client)["id"], "factory_expiry": old})
    assert r.status_code == 400 and "már elmúlt" in r.json()["detail"]
    pv = client.post("/api/thaw/preview", json={"product_id": _wrap(client)["id"], "factory_expiry": old})
    assert pv.status_code == 200 and "már elmúlt" in pv.json()["expiry_error"]      # az előnézet jelzi, nem hibázik


def test_factory_expiry_caps_consume_until(client):
    tomorrow = logic.now().date() + timedelta(days=1)
    out = _thaw(client, factory_expiry=tomorrow.isoformat())
    log = out["log"]
    limit = logic.factory_deadline(tomorrow)
    assert datetime.fromisoformat(log["consume_until"]) <= limit
    assert datetime.fromisoformat(log["label_consume_until"]) <= limit
    assert log["capped_by_factory"] == 1
    # a matricán álló „fog” sem későbbi a gyári lejáratnál
    assert out["label_lines"][-1].startswith(tomorrow.strftime("%Y.%m.%d."))


def test_no_factory_expiry_unchanged_and_far_expiry_not_capped(client):
    a = _thaw(client)["log"]
    assert a["capped_by_factory"] == 0
    far = (logic.now().date() + timedelta(days=60)).isoformat()
    b = _thaw(client, factory_expiry=far)["log"]
    assert b["capped_by_factory"] == 0 and b["consume_until"][:13] == a["consume_until"][:13]


def test_expiry_before_thaw_rejected(client):
    p = client.post("/api/products", json={"name": "Lassú", "thaw_hours": 48, "shelf_life_days": 5}).json()
    tomorrow = (logic.now().date() + timedelta(days=1)).isoformat()
    r = client.post("/api/thaw", json={"product_id": p["id"], "factory_expiry": tomorrow})
    assert r.status_code == 400 and "után olvadna ki" in r.json()["detail"]


def test_preview_matches_saved_fog_with_factory_expiry(client):
    tomorrow = (logic.now().date() + timedelta(days=1)).isoformat()
    pid = _wrap(client)["id"]
    pv = client.post("/api/thaw/preview", json={"product_id": pid, "factory_expiry": tomorrow}).json()
    assert pv["capped_by_factory"] == 1
    saved = client.post("/api/thaw", json={"product_id": pid, "factory_expiry": tomorrow,
                                           "preview_code": pv["thaw_code"], "preview_fog": pv["fog"]}).json()
    assert saved["log"]["label_lines"][-1] == pv["fog"] or pv["fog"] in saved["label_lines"][-1]


# ---------------------------------------------------------------- H2 visszavonás

def test_undo_voids_row_and_sequence_never_goes_back(client):
    a, b = _thaw(client), _thaw(client)
    assert b["undo_token"] and "undo_token_hash" not in b["log"]
    assert client.post(f"/api/logs/{b['log']['id']}/undo", json={"token": b["undo_token"], "reason": "Teszt"}).status_code == 200
    third = _thaw(client)["log"]
    assert third["thaw_code"] == str(int(b["log"]["thaw_code"]) + 1)
    rows = {l["id"]: l for l in client.get("/api/logs").json()}
    assert rows[b["log"]["id"]]["voided_at"] and rows[b["log"]["id"]]["void_reason"] == "Teszt"
    assert rows[a["log"]["id"]]["voided_at"] is None and "undo_token_hash" not in rows[a["log"]["id"]]
    assert b["log"]["id"] not in [l["id"] for l in client.get("/api/logs/active").json()]
    assert client.post(f"/api/logs/{b['log']['id']}/undo", json={"token": b["undo_token"]}).status_code == 409


def test_own_undo_and_reopen_work_with_stale_pin_on_the_device(client):
    """Az eszközön maradt régi PIN ne akadályozza a frissen rögzített tétel visszavonását."""
    _set_pin(client)
    t = _thaw(client)
    lid, stale = t["log"]["id"], {"X-Admin-Pin": "0000"}
    client.post(f"/api/logs/{lid}/close", json={"status": "used"})
    assert client.post(f"/api/logs/{lid}/reopen", headers=stale).status_code == 200
    assert client.post(f"/api/logs/{lid}/undo", json={"token": t["undo_token"]}, headers=stale).status_code == 200
    assert {a["actor"] for a in client.get("/api/audit").json()} == {"pult"}


def test_undo_needs_token_or_pin(client):
    _set_pin(client)
    t = _thaw(client)
    lid = t["log"]["id"]
    assert client.post(f"/api/logs/{lid}/undo").status_code == 403
    assert client.post(f"/api/logs/{lid}/undo", json={"token": "hibas"}).status_code == 403
    # a vezető PIN-nel token nélkül, 10 perc után is visszavonhat
    _age(lid, 30)
    assert client.post(f"/api/logs/{lid}/undo", json={"token": t["undo_token"]}).status_code == 409
    assert client.post(f"/api/logs/{lid}/undo", json={"reason": "Egyéb"}, headers={"X-Admin-Pin": "9999"}).status_code == 401
    assert client.post(f"/api/logs/{lid}/undo", json={"reason": "Egyéb"}, headers={"X-Admin-Pin": "1234"}).status_code == 200


def test_voided_in_summary_separately_and_marked_in_documents(client):
    a, b = _thaw(client), _thaw(client, quantity=3)
    client.post(f"/api/logs/{b['log']['id']}/undo", json={"token": b["undo_token"]})
    m = datetime.now().strftime("%Y-%m")
    s = client.get("/api/summary", params={"month": m}).json()
    assert s["events"] == 1 and s["labels"] == 1 and s["voided"] == 1
    table = Document(_month_docx()).tables[0]
    texts = [r.cells[1].text for r in table.rows[1:] if r.cells[1].text]
    assert len(texts) == 2 and texts[0] == "Wrap" and texts[1].startswith("Wrap – VISSZAVONVA")


# ---------------------------------------------------------------- H3 lezárás visszanyitása, módosítások

def test_reopen_limited_and_logged(client):
    _set_pin(client)
    lid = _thaw(client)["log"]["id"]
    client.post(f"/api/logs/{lid}/close", json={"status": "used"})
    _age(lid, 11, "closed_at")
    assert client.post(f"/api/logs/{lid}/reopen").status_code == 401
    assert client.post(f"/api/logs/{lid}/reopen", headers={"X-Admin-Pin": "9999"}).status_code == 401
    r = client.post(f"/api/logs/{lid}/reopen", headers={"X-Admin-Pin": "1234"})
    assert r.status_code == 200 and r.json()["status"] == "open" and r.json()["closed_at"] is None
    ev = client.get(f"/api/logs/{lid}/events").json()
    assert [(e["action"], e["actor"]) for e in ev] == [("close", "pult"), ("reopen", "vezető")]
    assert ev[0]["detail"] == "elfogyott"                             # a termék neve nélkül, a korábbi lezárás megmarad
    assert client.get("/api/logs/99999/events").status_code == 404


def test_reopen_within_10_minutes_without_pin(client):
    _set_pin(client)
    lid = _thaw(client)["log"]["id"]
    client.post(f"/api/logs/{lid}/close", json={"status": "discarded"})
    assert client.post(f"/api/logs/{lid}/reopen").status_code == 200


def test_events_for_waste_and_void(client):
    t = _thaw(client, quantity=2)
    lid = t["log"]["id"]
    client.post(f"/api/logs/{lid}/waste", json={"waste_qty": 1})
    client.post(f"/api/logs/{lid}/close", json={"status": "used"})
    client.post(f"/api/logs/{lid}/reopen")
    client.post(f"/api/logs/{lid}/undo", json={"token": t["undo_token"], "reason": "Rossz darabszám"})
    ev = client.get(f"/api/logs/{lid}/events").json()
    assert [e["action"] for e in ev] == ["waste", "close", "reopen", "undo"] and "Rossz darabszám" in ev[-1]["detail"]


# ---------------------------------------------------------------- K1 selejt

def test_waste_limits(client):
    t = _thaw(client, quantity=2)
    lid = t["log"]["id"]
    r = client.post(f"/api/logs/{lid}/waste", json={"waste_qty": 3})
    assert r.status_code == 400 and "(2 db)" in r.json()["detail"]
    assert client.post(f"/api/logs/{lid}/waste", json={"waste_qty": 2}).status_code == 200
    client.post(f"/api/logs/{lid}/undo", json={"token": t["undo_token"]})
    assert client.post(f"/api/logs/{lid}/waste", json={"waste_qty": 1}).status_code == 409


# ---------------------------------------------------------------- B1 tanúsítvány

def _certs(tmp_path, monkeypatch, ips):
    from app import certs
    monkeypatch.setattr(certs, "CERT_DIR", tmp_path / "certs")
    monkeypatch.setattr(certs, "local_ips", lambda: list(ips))
    return certs


def _x509(path):
    from cryptography import x509
    return x509.load_pem_x509_certificate(open(path, "rb").read())


def test_ca_is_name_constrained_and_server_cert_is_leaf(tmp_path, monkeypatch):
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID
    certs = _certs(tmp_path, monkeypatch, ["192.168.1.20"])
    cert, key = certs.ensure_cert()
    ca = _x509(tmp_path / "certs" / "ca.pem")
    bc = ca.extensions.get_extension_for_class(x509.BasicConstraints).value
    assert bc.ca and bc.path_length == 0
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical
    dns = [g.value for g in nc.value.permitted_subtrees if isinstance(g, x509.DNSName)]
    assert dns == ["localhost", ".local"]
    assert len([g for g in nc.value.permitted_subtrees if isinstance(g, x509.IPAddress)]) == 5
    srv = _x509(cert)
    assert not srv.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    assert ExtendedKeyUsageOID.SERVER_AUTH in srv.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert srv.not_valid_after_utc - srv.not_valid_before_utc <= timedelta(days=397)
    srv.verify_directly_issued_by(ca)
    if os.name == "posix":
        assert oct((tmp_path / "certs" / "ca-key.pem").stat().st_mode & 0o777) == "0o600"
        assert oct((tmp_path / "certs" / "key.pem").stat().st_mode & 0o777) == "0o600"


def test_ip_change_regenerates_only_server_cert(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import hashes
    certs = _certs(tmp_path, monkeypatch, ["192.168.1.20"])
    cert, _ = certs.ensure_cert()
    fp_ca = _x509(tmp_path / "certs" / "ca.pem").fingerprint(hashes.SHA256())
    fp_srv = _x509(cert).fingerprint(hashes.SHA256())
    monkeypatch.setattr(certs, "local_ips", lambda: ["192.168.1.20", "10.1.2.3"])
    certs.ensure_cert()
    assert _x509(tmp_path / "certs" / "ca.pem").fingerprint(hashes.SHA256()) == fp_ca
    assert _x509(cert).fingerprint(hashes.SHA256()) != fp_srv
    assert certs.cert_is_current(["localhost", "10.1.2.3"])


def test_public_ip_is_not_put_in_cert(tmp_path, monkeypatch):
    certs = _certs(tmp_path, monkeypatch, ["8.8.8.8", "192.168.0.7"])
    assert "8.8.8.8" not in certs.wanted_names()
    certs.ensure_cert()


def test_legacy_certificate_is_migrated(tmp_path, monkeypatch, capsys):
    """A régi (ca=True, névkorlátozás nélküli) cert.pem a certs/old/ mappába kerül, és új CA + szervertanúsítvány készül."""
    import datetime as dt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    certs = _certs(tmp_path, monkeypatch, ["192.168.1.20"])
    d = tmp_path / "certs"
    d.mkdir()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fresh-corner.local")])
    now = dt.datetime.now(dt.timezone.utc)
    old = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(key.public_key())
           .serial_number(x509.random_serial_number()).not_valid_before(now).not_valid_after(now + dt.timedelta(days=3650))
           .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256()))
    (d / "cert.pem").write_bytes(old.public_bytes(serialization.Encoding.PEM))
    (d / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                                  serialization.NoEncryption()))
    certs.ensure_cert()
    assert "távolítsd el a telefonokról" in capsys.readouterr().out
    assert len(list((d / "old").glob("*.pem"))) == 2
    assert (d / "ca.pem").exists() and not _x509(d / "cert.pem").extensions.get_extension_for_class(x509.BasicConstraints).value.ca


def test_api_cert_serves_ca_only(client, tmp_path, monkeypatch):
    from app import main
    certs = _certs(tmp_path, monkeypatch, ["192.168.1.20"])
    monkeypatch.setattr(main, "BASE_DIR", tmp_path)
    certs.ensure_cert()
    r = client.get("/api/cert")
    assert r.status_code == 200 and r.content == (tmp_path / "certs" / "ca.pem").read_bytes()
    assert b"PRIVATE KEY" not in r.content


# ---------------------------------------------------------------- D1-D3 dokumentumok

def _month_docx():
    n = datetime.now()
    return documents.output_path("haccp_sablon", "docx", n.year, n.month, documents.load_config())


def test_header_edit_survives_pending_retry_and_void(client):
    """A kézzel kitöltött fejléc az automatikus pótlás és a visszavonás után is megmarad."""
    from app import main
    t = _thaw(client)
    p = _month_docx()
    doc = client.get(f"/api/word/log/{p.name}").json()
    i = next(i for i, b in enumerate(doc["blocks"]) if b["t"] == "p" and b["text"].startswith("Egység"))
    doc["blocks"][i]["text"] = "Egység: 12-es kút"
    assert client.put(f"/api/word/log/{p.name}", json={"rev": doc["rev"], "blocks": doc["blocks"]}).status_code == 200
    with db.get_conn() as conn:
        conn.execute("UPDATE thaw_logs SET doc_pending = 1, doc_pending_fmts = 'docx'")
    main.flush_pending()
    client.post(f"/api/logs/{t['log']['id']}/undo", json={"token": t["undo_token"]})
    after = client.get(f"/api/word/log/{p.name}").json()["blocks"]
    assert after[i]["text"] == "Egység: 12-es kút"
    assert any("VISSZAVONVA" in r.cells[1].text for r in Document(p).tables[0].rows[1:])
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM thaw_logs WHERE doc_pending = 1").fetchone()[0] == 0


def _rows():
    from app.db import row_to_log
    with db.get_conn() as conn:
        return [row_to_log(r) for r in conn.execute("SELECT * FROM thaw_logs ORDER BY id")]


@pytest.mark.parametrize("fail_on", [1, 2])
def test_rebuild_is_atomic_when_a_swap_fails(client, monkeypatch, fail_on):
    _thaw(client)
    n = datetime.now()
    folder = _month_docx().parent
    before = {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()}
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == fail_on:
            raise PermissionError("nyitva")
        return real(src, dst)

    monkeypatch.setattr(documents.os, "replace", flaky)
    res = documents.rebuild_month(n.year, n.month, _rows())
    assert "nyitva" in res["errors"][0] and len(calls) == fail_on
    assert {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()} == before
    assert not list(folder.glob(".rebuild_*"))


def test_rebuild_with_mixed_log_groups_keeps_every_row_in_order(client):
    """Alapbeállítással minden csoport egy fájlba kerül: az újraépítés nem hibázhat, és nem keverheti a sorrendet."""
    names = ["Wrap 1", "Kolbász", "Kifli", "Wrap 2"]
    for name, group in zip(names, ("wrap", "kolbasz", "kifli", "wrap")):
        p = client.post("/api/products", json={"name": name, "log_group": group}).json()
        assert client.post("/api/thaw", json={"product_id": p["id"]}).json()["documents"]["errors"] == []
    r = client.post("/api/documents/rebuild", json={"month": datetime.now().strftime("%Y-%m")}).json()
    assert r["errors"] == [] and len(r["written"]) == 2
    assert [row.cells[1].text for row in Document(_month_docx()).tables[0].rows[1:]] == names


def test_control_characters_do_not_block_the_log(client):
    p = client.post("/api/products", json={"name": "Rossz\x01név"}).json()
    assert client.post("/api/thaw", json={"product_id": p["id"]}).json()["documents"]["errors"] == []
    assert Document(_month_docx()).tables[0].rows[1].cells[1].text == "Rossznév"


def test_backup_cleanup_keeps_30_and_drops_old_but_not_deleted_papers(tmp_path):
    b = tmp_path / "backup"
    b.mkdir()
    now = datetime(2026, 12, 22, 12, 0, 0)
    for i in range(40):                                                # 40 friss példány ugyanabból a fájlból
        ts = now - timedelta(minutes=i + 1)
        (b / f"haccp_2026_12_{ts:%Y%m%d_%H%M%S}.docx").write_text("x")
    for i in range(3):                                                 # 100+ napos
        ts = now - timedelta(days=100 + i)
        (b / f"masik_{ts:%Y%m%d_%H%M%S}.docx").write_text("x")
    (b / f"regi_{now - timedelta(days=200):%Y%m%d_%H%M%S}_torolt.docx").write_text("x")
    ts = now - timedelta(minutes=5)
    (b / f"haccp_2026_12_{ts:%Y%m%d_%H%M%S}_2.docx").write_text("x")      # ugyanabban a másodpercben készült második mentés
    documents.cleanup_backup(b, now)
    names = [f.name for f in b.iterdir()]
    assert len([n for n in names if n.startswith("haccp_")]) == 30
    assert not [n for n in names if n.startswith("masik_")]
    assert [n for n in names if n.endswith("_torolt.docx")]


# ---------------------------------------------------------------- D4 oszlopok, csoport

def _with_config(monkeypatch, tmp_path, **docs):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"documents": docs}), encoding="utf-8")
    monkeypatch.setattr(documents, "CONFIG_PATH", cfg)


def test_waste_status_prefix_columns_in_xlsx(client, monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, columns=["thaw_code", "product_name", "log_prefix", "quantity", "waste_qty", "status"])
    p = client.post("/api/products", json={"name": "Klasszikus", "log_prefix": "K", "log_group": "kolbasz"}).json()
    t = client.post("/api/thaw", json={"product_id": p["id"], "quantity": 4}).json()
    client.post(f"/api/logs/{t['log']['id']}/waste", json={"waste_qty": 2})
    n = datetime.now()
    path = documents.output_path("haccp_sablon", "xlsx", n.year, n.month, documents.load_config())
    rows = [r for ws in load_workbook(path).worksheets for r in ws.iter_rows(min_row=2, values_only=True) if r[1]]
    assert rows[0][2] == "K" and rows[0][4] == 2 and rows[0][5] == "Pulton"
    client.post(f"/api/logs/{t['log']['id']}/close", json={"status": "used"})
    rows = [r for ws in load_workbook(path).worksheets for r in ws.iter_rows(min_row=2, values_only=True) if r[1]]
    assert rows[0][5] == "Elfogyott"
    client.post(f"/api/logs/{t['log']['id']}/reopen")
    client.post(f"/api/logs/{t['log']['id']}/undo", json={"token": t["undo_token"]})
    rows = [r for ws in load_workbook(path).worksheets for r in ws.iter_rows(min_row=2, values_only=True) if r[1]]
    assert len(rows) == 1 and rows[0][5] == "Visszavonva" and rows[0][3] is None and rows[0][4] is None


def test_status_column_heals_after_locked_file(client, monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, columns=["thaw_code", "product_name", "removed_at", "status"])
    lid = _thaw(client)["log"]["id"]
    with monkeypatch.context() as m:
        def locked(src, dst):
            raise PermissionError("nyitva")
        m.setattr(documents.os, "replace", locked)
        assert client.post(f"/api/logs/{lid}/close", json={"status": "discarded"}).status_code == 200
    state = lambda: [r.cells[3].text for r in Document(_month_docx()).tables[0].rows[1:] if r.cells[1].text]
    assert state() == ["Pulton"]
    _thaw(client)
    assert state() == ["Kidobva", "Pulton"]


def test_log_prefix_snapshot_survives_product_change(client):
    p = client.post("/api/products", json={"name": "Sajtos", "log_prefix": "S", "log_group": "kolbasz"}).json()
    t = client.post("/api/thaw", json={"product_id": p["id"]}).json()["log"]
    assert t["log_prefix_snapshot"] == "S" and t["log_group_snapshot"] == "kolbasz"
    body = {k: v for k, v in p.items() if k in ("name", "category", "thaw_hours", "shelf_life_days", "shelf_life_hours")}
    assert client.put(f"/api/products/{p['id']}", json={**body, "log_prefix": "Z", "log_group": "wrap"}).status_code == 200
    with db.get_conn() as conn:
        r = conn.execute("SELECT log_prefix_snapshot, log_group_snapshot FROM thaw_logs WHERE id = ?", (t["id"],)).fetchone()
    assert (r[0], r[1]) == ("S", "kolbasz")


def test_document_per_log_group_in_file_name(client, monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, document_per_log_group=True)
    n = datetime.now()
    out = documents.output_dir(documents.load_config())
    p = client.post("/api/products", json={"name": "Wrapos", "log_group": "wrap"}).json()
    client.post("/api/thaw", json={"product_id": p["id"]})
    assert (out / f"haccp_wrap_{n.year}_{n.month:02d}.docx").exists()
    q = client.post("/api/products", json={"name": "Kif"}).json()
    client.post("/api/thaw", json={"product_id": q["id"]})
    assert (out / f"haccp_{n.year}_{n.month:02d}.docx").exists()
    r = client.post("/api/documents/rebuild", json={"month": f"{n:%Y-%m}"}).json()
    assert r["errors"] == [] and len(r["written"]) == 4
    names = lambda f: [x.cells[1].text for x in Document(out / f).tables[0].rows[1:] if x.cells[1].text]
    assert names(f"haccp_wrap_{n.year}_{n.month:02d}.docx") == ["Wrapos"] and names(f"haccp_{n.year}_{n.month:02d}.docx") == ["Kif"]


def test_default_columns_unchanged():
    assert documents.DEFAULT_CONFIG["columns"] == ["thaw_code", "product_name", "factory_expiry", "removed_at", "thawed_at", "consume_until"]


# ---------------------------------------------------------------- K2 OCR-es lejárat

def test_expiry_ocr_narrow_range_and_ambiguity():
    from app import vision
    t = date(2026, 12, 22)
    assert vision.parse_expiry("LOT 120635", t) is None
    assert vision.parse_expiry("FF/08.11.27", t) == "2027-11-08"
    assert vision.parse_expiry("FF 1081127", t) == "2027-11-08"
    assert vision.parse_expiry("LOT : K1012\nFE/081127", t) == "2027-11-08"   # a valódi wrap fotó: az OCR az FF-et FE-nek olvassa
    assert vision.parse_expiry("1081127", t) is None                      # lejáratra utaló szó nélkül nem dátum
    assert vision.parse_expiry("2041.01.01", t) is None
    assert vision.parse_expiry("2029.12.23", t) is None and vision.parse_expiry("2029.12.22", t) == "2029-12-22"
    r = vision.analyze_expiry("EXP 2027.03.01 PROD 2026.11.01", t)
    assert r["date"] == "2027-03-01" and r["ambiguous"] is True and r["dates"] == ["2026-11-01", "2027-03-01"]
    assert vision.analyze_expiry("EXP 2027.03.01", t)["ambiguous"] is False
    assert vision.MAX_EXPIRY_YEARS == 3


# ---------------------------------------------------------------- K3 szerveroldali olvasás

def _png_url(w=100, h=50):
    import base64, io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (w, h), "white").save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def test_scan_busy_returns_503_after_wait(client, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from app import main, vision
    monkeypatch.setattr(main, "SCAN_WAIT_SECONDS", 0.4)
    monkeypatch.setattr(vision, "read_codes", lambda img, t, fast: (time.sleep(1.5), [])[1])
    img = _png_url()

    def call(_):
        return client.post("/api/scan", json={"image": img, "mode": "code"}).status_code

    with ThreadPoolExecutor(3) as ex:
        futs = []
        for i in range(3):
            futs.append(ex.submit(call, i)); time.sleep(0.05)
        codes = sorted(f.result() for f in futs)
    assert codes == [200, 200, 503]


def test_scan_expiry_only_every_fourth_request_and_size_limit(client, monkeypatch):
    from app import main, vision
    calls = []
    monkeypatch.setattr(vision, "read_codes", lambda img, t, fast: [])
    monkeypatch.setattr(vision, "read_expiry", lambda img: (calls.append(1), {"date": "2027-01-01", "dates": ["2027-01-01"], "ambiguous": False, "text": ""})[1])
    main._expiry_counts.clear()
    dates = [client.post("/api/scan", json={"image": _png_url(), "mode": "code", "expiry": True}).json()["date"] for _ in range(8)]
    assert dates == ["2027-01-01", None, None, None, "2027-01-01", None, None, None] and len(calls) == 2
    assert client.post("/api/scan", json={"image": "A" * (3 * 1024 * 1024 + 1)}).status_code == 400


# ---------------------------------------------------------------- K4 nyomtatás

def test_print_requires_logged_content(client, monkeypatch, tmp_path):
    from app import a4
    monkeypatch.setattr(a4, "send_to_os", lambda p: None)
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    img = _png_url(320, 160)
    for url in ("/api/print-image", "/api/print-a4"):
        assert client.post(url, json={"image": img}).status_code == 400
    t = _thaw(client)
    client.post(f"/api/logs/{t['log']['id']}/undo", json={"token": t["undo_token"]})
    for url in ("/api/print-image", "/api/print-a4"):
        assert client.post(url, json={"image": img, "log_id": t["log"]["id"]}).status_code == 409
        assert client.post(url, json={"image": img, "log_id": 9999}).status_code == 400
        assert client.post(url, json={"image": img, "custom_print_id": 9999}).status_code == 400
    cp = client.post("/api/custom-print", json={"lines": ["Teszt"]}).json()
    assert client.post("/api/print-a4", json={"image": img, "custom_print_id": cp["id"]}).status_code == 200
    with db.get_conn() as conn:
        conn.execute("UPDATE custom_prints SET printed_at = ?", ((logic.now() - timedelta(minutes=30)).isoformat(),))
    assert client.post("/api/print-a4", json={"image": img, "custom_print_id": cp["id"]}).status_code == 409
    big = _png_url(500, 100)
    assert client.post("/api/print-a4", json={"image": big, "log_id": _thaw(client)["log"]["id"]}).status_code == 400


def test_a4_reset_needs_pin(client):
    _set_pin(client)
    assert client.post("/api/print-a4/reset").status_code in (401, 403)
    assert client.post("/api/print-a4/reset", headers={"X-Admin-Pin": "1234"}).status_code == 200


def test_parallel_a4_prints_get_different_start(client, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from app import a4
    starts = []

    def fake(data_url, qty, cols, rows, start, out_dir):
        starts.append(start)
        time.sleep(0.3)
        return (start + qty) % (cols * rows)

    monkeypatch.setattr(a4, "print_sheet", fake)
    lid = _thaw(client)["log"]["id"]
    img = _png_url(320, 160)
    with ThreadPoolExecutor(2) as ex:
        rs = list(ex.map(lambda _: client.post("/api/print-a4", json={"image": img, "quantity": 2, "log_id": lid}), range(2)))
    assert all(r.status_code == 200 for r in rs)
    assert sorted(starts) == [0, 2]
