"""Formula-aware spreadsheet reads: value AND formula for a cell or range, with a
citation pointing at file, sheet and cell range."""
from __future__ import annotations

from openpyxl.utils import range_boundaries

from app.vdr.acl import DEFAULT_ROLE, allowed
from app.vdr.ingest import connect


def _doc(file: str) -> dict:
    with connect() as con:
        r = con.execute("SELECT doc_id, file, path, access, status, doc_date FROM documents WHERE file=?", [file]).fetchone()
    if not r:
        raise FileNotFoundError(file)
    return dict(zip(["doc_id", "file", "path", "access", "status", "doc_date"], r))


def read_cells(file: str, sheet: str, rng: str, role: str = DEFAULT_ROLE) -> dict:
    d = _doc(file)
    if not allowed(role, d["access"]):
        raise PermissionError(f"{file} is restricted for role '{role}'")
    c1, r1, c2, r2 = range_boundaries(rng)
    with connect() as con:
        rows = con.execute("""SELECT address, row, col, value, num, formula, label FROM cells
            WHERE doc_id=? AND sheet=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? ORDER BY row, col""",
                           [d["doc_id"], sheet, r1, r2, c1, c2]).fetchall()
    cells = [dict(zip(["address", "row", "col", "value", "num", "formula", "label"], r)) for r in rows]
    return {"cells": cells, "citation": {"type": "cells", "doc_id": d["doc_id"], "file": d["file"], "path": d["path"],
                                         "sheet": sheet, "range": rng, "status": d["status"],
                                         "doc_date": d["doc_date"].isoformat() if d["doc_date"] else None,
                                         "access": d["access"],
                                         "quote": "; ".join(f"{c['address']} {c['label']} = {c['value']}"
                                                            + (f" ({c['formula']})" if c["formula"] else " (typed)") for c in cells)[:500]}}


def cell(file: str, sheet: str, addr: str, role: str = DEFAULT_ROLE) -> dict:
    out = read_cells(file, sheet, f"{addr}:{addr}", role)
    return {**(out["cells"][0] if out["cells"] else {}), "citation": out["citation"]}


def overrides(role: str = DEFAULT_ROLE) -> list[dict]:
    with connect() as con:
        rows = con.execute("""SELECT o.*, d.file, d.path, d.access FROM overrides o JOIN documents d USING (doc_id)""").fetchall()
        cols = [c[0] for c in con.description]
    return [dict(zip(cols, r)) for r in rows if allowed(role, r[cols.index("access")])]
