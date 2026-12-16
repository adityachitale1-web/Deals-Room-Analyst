"""Find things in any financial workbook by their labels, not their addresses.

A seller's QoE workbook or management pack can put "Reported EBITDA" in A6 or
in C31. These helpers read the formula-aware `cells` table and locate rows
by label, so a check can say "the EBITDA bridge" or "the DSO row" and get
back the exact sheet and cell range to cite.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.vdr.ingest import connect

TOTAL = re.compile(r"\b(total|sub-?total|adjusted|normali[sz]ed|pro forma ebitda)\b", re.I)


@dataclass
class Row:
    sheet: str
    row: int
    label: str
    label_col: int
    values: list[tuple[int, float | None, str, str | None, str | None]]  # (col, num, address, formula, raw)

    def num_at(self, col: int) -> float | None:
        return next((n for c, n, *_ in self.values if c == col), None)

    def text_at(self, col: int) -> str | None:
        return next((raw for c, n, a, f, raw in self.values if c == col and n is None and raw), None)

    @property
    def numbers(self) -> list[tuple[int, float, str]]:
        return [(c, n, a) for c, n, a, *_ in self.values if n is not None]


def _col_letter(c: int) -> str:
    s = ""
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def _rows(file: str) -> dict[tuple[str, int], list]:
    with connect() as con:
        d = con.execute("SELECT doc_id FROM documents WHERE file=?", [file]).fetchone()
        if not d:
            return {}
        cells = con.execute("SELECT sheet, row, col, address, value, num, formula FROM cells WHERE doc_id=? ORDER BY sheet, row, col",
                            [d[0]]).fetchall()
    out: dict[tuple[str, int], list] = {}
    for sheet, row, col, addr, value, num, formula in cells:
        out.setdefault((sheet, row), []).append((col, num, addr, formula, value))
    return out


def rows(file: str) -> list[Row]:
    out = []
    for (sheet, r), cells in _rows(file).items():
        label = next(((c, v) for c, n, a, f, v in cells if n is None and v and str(v).strip()), None)
        if not label:
            continue
        out.append(Row(sheet, r, str(label[1]).strip(), label[0], cells))
    return out


def find_row(file: str, label: str, sheet: str | None = None, numeric: bool = True) -> Row | None:
    """First row whose label matches `label` (regex) and that holds a number (unless numeric=False)."""
    rx = re.compile(label, re.I)
    for r in rows(file):
        if sheet and not re.search(sheet, r.sheet, re.I):
            continue
        if rx.search(r.label) and (r.numbers or not numeric):
            return r
    return None


def header(file: str, sheet: str, before_row: int) -> dict[int, str]:
    """The header row above `before_row`: the nearest row with three or more text cells."""
    cand = sorted([r for r in rows(file) if r.sheet == sheet and r.row < before_row], key=lambda r: -r.row)
    for r in cand:
        texts = {c: str(v) for c, n, a, f, v in r.values if n is None and v}
        if len(texts) >= 2 and not r.numbers:
            return texts
    return {}


def span(r: Row, cols: list[int] | None = None) -> str:
    cols = cols or [c for c, *_ in r.values]
    return f"{_col_letter(min(cols + [r.label_col]))}{r.row}:{_col_letter(max(cols))}{r.row}"


@dataclass
class Bridge:
    sheet: str
    start: Row                 # reported EBITDA
    end: Row | None            # adjusted EBITDA as computed in the bridge
    amount_col: int
    items: list[tuple[str, float, bool, str | None, Row]]   # (label, amount, has_support, category, row)

    @property
    def range(self) -> str:
        last = self.end.row if self.end else max(i[4].row for i in self.items)
        return f"{_col_letter(self.start.label_col)}{self.start.row}:{_col_letter(self.amount_col + 2)}{last}"


def ebitda_bridge(file: str) -> Bridge | None:
    """The add-backs between reported and adjusted EBITDA, with whether each cites support."""
    rs = rows(file)
    start = next((r for r in rs if re.search(r"(reported|statutory|audited|unadjusted) ebitda|^ebitda$", r.label, re.I)
                  and r.numbers and any(re.search(r"add|adjust|normali", x.label, re.I) for x in rs if x.sheet == r.sheet and x.row > r.row)), None)
    if not start:
        return None
    amount_col = start.numbers[0][0]
    same = sorted([r for r in rs if r.sheet == start.sheet and r.row > start.row], key=lambda r: r.row)
    end = next((r for r in same if re.search(r"adjusted ebitda|normali[sz]ed ebitda|pro forma ebitda", r.label, re.I)), None)
    head = header(file, start.sheet, start.row)
    support_col = next((c for c, t in head.items() if re.search(r"support|reference|evidence|source|basis|backup", t, re.I)), None)
    cat_col = next((c for c, t in head.items() if re.search(r"categor|type|nature|class", t, re.I)), None)
    items = []
    for r in same:
        if end and r.row >= end.row:
            break
        amt = r.num_at(amount_col)
        if amt is None or TOTAL.search(r.label):
            continue
        sup = bool(r.text_at(support_col)) if support_col else False
        items.append((r.label, amt, sup, r.text_at(cat_col) if cat_col else None, r))
    return Bridge(start.sheet, start, end, amount_col, items) if items else None


def series(file: str, label: str, sheet: str | None = None) -> list[tuple[str, float, str]]:
    """A labelled row as [(column header, value, address)], left to right."""
    r = find_row(file, label, sheet)
    if not r:
        return []
    head = header(file, r.sheet, r.row)
    return [(head.get(c, _col_letter(c)), n, a) for c, n, a in r.numbers]
