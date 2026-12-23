"""Word (.docx) dokumentumok megjelenítése és szerkesztése a webappban.

A dokumentumot szöveges blokkokra bontjuk (bekezdések és táblázatok, a törzs sorrendjében),
a böngészőben szerkeszthető, mentéskor pedig a szöveget az EREDETI fájlba írjuk vissza,
így a formázás (betű, szegély, oldalbeállítás) megmarad. Csak a törzs szövege szerkeszthető;
élőfej/élőláb, szövegdoboz és kép érintetlen marad.
"""
from __future__ import annotations

import copy
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from . import documents

MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 5000


class Conflict(Exception):
    """A fájl a megnyitás óta megváltozott."""


def revision(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns}-{st.st_size}"


def papers_dir(cfg: dict) -> Path:
    return documents.output_dir(cfg) / "papers"


def safe_filename(name: str) -> str:
    """Feltöltött fájlnév: ékezet marad, a veszélyes karakterek kikerülnek, a kiterjesztés .docx."""
    stem = Path(name.replace("\\", "/").split("/")[-1]).stem
    stem = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_")[:80] or "papir"
    return f"{stem}.docx"


def _body_items(doc):
    for el in doc.element.body.iterchildren():
        if el.tag == qn("w:p"):
            yield "p", Paragraph(el, doc)
        elif el.tag == qn("w:tbl"):
            yield "table", Table(el, doc)


def _cell_text(cell) -> str:
    return "\n".join(p.text for p in cell.paragraphs)


def _row_cells(row, table):
    return [_Cell(tc, table) for tc in row._tr.tc_lst]


def to_blocks(doc) -> list[dict]:
    blocks = []
    for kind, obj in _body_items(doc):
        if kind == "p":
            style = (obj.style.name if obj.style is not None else "") or ""
            blocks.append({"t": "p", "text": obj.text, "heading": style.lower().startswith(("heading", "title", "cím"))})
        else:
            rows = [{"src": i, "cells": [_cell_text(c) for c in _row_cells(r, obj)]} for i, r in enumerate(obj.rows)]
            blocks.append({"t": "table", "rows": rows})
    return blocks


def _set_para_text(p: Paragraph, text: str) -> None:
    if p.text == text:
        return
    runs = p.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r.text = ""
    else:
        p.add_run(text)


def _set_cell_text(cell, text: str) -> None:
    if _cell_text(cell) == text:
        return
    lines = text.split("\n")
    paras = cell.paragraphs
    for i, line in enumerate(lines):
        if i < len(paras):
            _set_para_text(paras[i], line)
        else:
            new = copy.deepcopy(paras[-1]._p)
            paras[-1]._p.addnext(new)
            paras = cell.paragraphs
            _set_para_text(paras[i], line)
    for extra in cell.paragraphs[len(lines):]:
        extra._p.getparent().remove(extra._p)


def _check_text(s) -> str:
    if not isinstance(s, str) or len(s) > MAX_TEXT:
        raise ValueError("Érvénytelen vagy túl hosszú szöveg.")
    return s.replace("\r\n", "\n").replace("\r", "\n")


def apply_blocks(doc, blocks: list[dict]) -> None:
    items = list(_body_items(doc))
    if len(items) != len(blocks):
        raise ValueError("A dokumentum szerkezete nem egyezik, nyisd meg újra.")
    for (kind, obj), blk in zip(items, blocks):
        if blk.get("t") != ("p" if kind == "p" else "table"):
            raise ValueError("A dokumentum szerkezete nem egyezik, nyisd meg újra.")
        if kind == "p":
            _set_para_text(obj, _check_text(blk.get("text", "")).replace("\n", " "))
            continue
        table = obj
        orig_rows = list(table.rows)
        proto = copy.deepcopy(orig_rows[-1]._tr) if orig_rows else None
        for h in (proto.iter(qn("w:tblHeader")) if proto is not None else []):
            h.getparent().remove(h)
        wanted = blk.get("rows") or []
        new_trs = []
        for r in wanted:
            src = r.get("src")
            texts = [_check_text(c) for c in r.get("cells", [])]
            if isinstance(src, int) and 0 <= src < len(orig_rows):
                tr = orig_rows[src]._tr
                cells = [_Cell(tc, table) for tc in tr.tc_lst]
                if len(cells) != len(texts):
                    raise ValueError("A táblázat oszlopszáma nem egyezik.")
                for c, t in zip(cells, texts):
                    _set_cell_text(c, t)
            else:
                if proto is None:
                    raise ValueError("Üres táblázatba nem adható sor.")
                tr = copy.deepcopy(proto)
                cells = [_Cell(tc, table) for tc in tr.tc_lst]
                for c, t in zip(cells, texts + [""] * len(cells)):
                    _set_cell_text(c, t)
            new_trs.append(tr)
        if not new_trs:
            raise ValueError("A táblázatban legalább egy sornak maradnia kell.")
        for r in orig_rows:
            r._tr.getparent().remove(r._tr)
        parent = table._tbl
        for tr in new_trs:
            parent.append(tr)


def load(path: Path) -> dict:
    doc = Document(path)
    return {"name": path.name, "rev": revision(path), "blocks": to_blocks(doc)}


def _check_tables_unchanged(doc, blocks: list[dict]) -> None:
    def cells(bs):
        return [[r.get("cells") for r in b.get("rows") or []] for b in bs if b.get("t") == "table"]
    if cells(to_blocks(doc)) != cells(blocks):
        raise ValueError("A havi napló táblázata az adatbázisból készül, itt nem írható át. "
                         "Javításhoz a Napló listában adj megjegyzést a tételhez.")


def save(path: Path, rev: str, blocks: list[dict], backup_dir: Path, text_only: bool = False) -> dict:
    """text_only: a táblázat nem módosítható (havi napló: a következő újraépítés úgyis felülírná)."""
    with documents._lock:
        if revision(path) != rev:
            raise Conflict("A fájl közben megváltozott (új kiolvasztás került bele). Nyisd meg újra.")
        doc = Document(path)
        if text_only:
            _check_tables_unchanged(doc, blocks)
        apply_blocks(doc, blocks)
        tmp = path.with_suffix(".tmp.docx")
        try:
            doc.save(tmp)
            Document(tmp)                                  # visszaolvasható-e
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            shutil.copyfile(path, backup_dir / f"{path.stem}_{stamp}_szerkesztes{path.suffix}")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return load(path)
