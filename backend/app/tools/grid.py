"""Find things in any financial workbook by their labels, not their addresses.

A seller's QoE workbook or management pack can put "Reported EBITDA" in A6 or
in C31. These helpers read the formula-aware `cells` table and locate rows
by label, so a check can say "the EBITDA bridge" or "the DSO row" and get
back the exact sheet and cell range to cite.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.tools.extract import unit_scale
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
        texts = [(c, v) for c, n, a, f, v in cells if n is None and v and str(v).strip()]
        label = next(((c, v) for c, v in texts if not re.fullmatch(r"\s*[A-Z]{0,3}\.?\d{1,3}\s*", str(v))), texts[0] if texts else None)  # not a "A1" reference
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


def column(file: str, pattern: str) -> tuple[str, str, list[tuple[float, str]]] | None:
    """A column whose header cell matches `pattern`: (sheet, header address, [(value, address)] below it).

    For tables laid out with years down the rows and measures across, where the label sits in a header cell.
    """
    rx = re.compile(pattern, re.I)
    grid_ = _rows(file)
    for (sheet, r), cells in sorted(grid_.items()):
        for c, n, a, f, v in cells:
            if n is None and v and rx.search(str(v)):
                vals = []
                for (s2, r2), cells2 in sorted(grid_.items()):
                    if s2 != sheet or r2 <= r:
                        continue
                    hit = next((x for x in cells2 if x[0] == c), None)
                    if hit and hit[1] is not None:
                        vals.append((hit[1], hit[2]))
                if vals:
                    return sheet, a, vals
    return None


def span(r: Row, cols: list[int] | None = None) -> str:
    cols = cols or [c for c, *_ in r.values]
    return f"{_col_letter(min(cols + [r.label_col]))}{r.row}:{_col_letter(max(cols))}{r.row}"


@dataclass
class Bridge:
    sheet: str
    start: Row                 # reported EBITDA
    end: Row | None            # adjusted EBITDA as computed in the bridge
    amount_col: int
    items: list[tuple[str, float, bool, str | None, Row]]   # (label, amount in millions, has_support, category, row)
    support_column: bool = True   # False when the sheet has no column where support could be cited
    scale: float = 1.0         # multiplier from the sheet's figures to millions

    def amount(self, r: Row) -> float | None:
        v = r.num_at(self.amount_col)
        return None if v is None else round(v * self.scale, 6)

    @property
    def range(self) -> str:
        last = self.end.row if self.end else max(i[4].row for i in self.items)
        return f"{_col_letter(self.start.label_col)}{self.start.row}:{_col_letter(self.amount_col + 2)}{last}"


def sheet_scale(file: str, sheet: str) -> float:
    """Multiplier to millions from the unit written at the top of a sheet; 1 when it says nothing."""
    top = " ".join(str(v) for (s, r), cells in _rows(file).items() if s == sheet and r <= 6 for _c, n, _a, _f, v in cells if n is None and v)
    return unit_scale(top) or 1.0


def _year(text: str | None) -> int | None:
    m = re.search(r"(?:(?:FY|CY)\s?'?|\d-[A-Za-z]{3}-)(20\d\d|\d\d)\b|\b(20\d\d)\b", str(text or ""), re.I)
    if not m:
        return None
    y = int(m.group(1) or m.group(2))
    return y + 2000 if y < 100 else y


def latest_column(r: Row, head: dict[int, str]) -> int:
    """The column of the latest actual year when the header names years; otherwise the first number."""
    dated = [(_year(head.get(c)), c) for c, _n, _a in r.numbers if _year(head.get(c))
             and not re.search(r"budget|forecast|plan|\b\d\dE\b", head.get(c) or "", re.I)]
    return max(dated)[1] if len(dated) >= 2 else r.numbers[0][0]


def earlier_years(file: str, br: "Bridge", r: Row) -> list[float]:
    """Amounts for the same add-back in earlier years, from the bridge's own year columns. A cost that was also
    "one-off" last year and the year before is not one-off."""
    head = header(file, br.sheet, br.start.row)
    now = _year(head.get(br.amount_col))
    if not now:
        return []
    return [n for c, n, _a in r.numbers if (_year(head.get(c)) or now) < now and abs(n) > 0]


def _words(label: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", label.lower()) if w not in {"cost", "costs", "programme", "program", "other", "expenses", "items", "with", "from"}}


def same_cost_before(files: list[str], label: str) -> tuple[str, Row, list[float]] | None:
    """A cost line in the accounts that shares two words with an add-back and also has amounts in earlier years."""
    want = _words(label.split("(")[0])
    for f in files:
        for r in rows(f):
            if len(want & _words(r.label)) < 2:
                continue
            head = header(f, r.sheet, r.row)
            ys = {c: y for c, _n, _a in r.numbers if (y := _year(head.get(c))) and not re.search(r"budget|forecast|plan", head.get(c) or "", re.I)}
            past = [n for c, n, _a in r.numbers if c in ys and ys[c] < max(ys.values()) and abs(n) > 0]
            if past:
                return f, r, past
    return None


NO_SUPPORT = re.compile(r"^\s*(none|n/?a|nil|no|-+|–|—|tbc|tbd|pending|to follow|not (?:yet )?(?:available|provided)|management (?:view|estimate|projection))\s*\.?$", re.I)


def ebitda_bridge(file: str) -> Bridge | None:
    """The add-backs between reported and adjusted EBITDA, with whether each cites support.

    A workbook can show reported EBITDA more than once (a summary sheet and the bridge itself),
    so every candidate start row is tried and the first one followed by add-back rows wins.
    """
    rs = rows(file)
    starts = [r for r in rs if re.search(r"(reported|statutory|audited|unadjusted) ebitda|^ebitda$|^ebitda \((?:as )?(?:reported|statutory|audited)\)", r.label, re.I)
              and r.numbers and any(re.search(r"add|adjust|normali", x.label, re.I) for x in rs if x.sheet == r.sheet and x.row > r.row)]
    for start in starts:
        head = header(file, start.sheet, start.row)
        amount_col = latest_column(start, head)
        scale = sheet_scale(file, start.sheet)
        same = sorted([r for r in rs if r.sheet == start.sheet and r.row > start.row], key=lambda r: r.row)
        end = next((r for r in same if re.search(r"adjusted ebitda|normali[sz]ed ebitda|pro forma ebitda", r.label, re.I)), None)
        support_col = next((c for c, t in head.items() if re.search(r"support|reference|evidence|source|basis|backup|comment|note|explanation", t, re.I)), None)
        cat_col = next((c for c, t in head.items() if re.search(r"categor|type|nature|class", t, re.I)), None)
        items = []
        for r in same:
            if end and r.row >= end.row:
                break
            amt = r.num_at(amount_col)
            if amt is None or TOTAL.search(r.label):
                continue
            txt = r.text_at(support_col) if support_col else None
            sup = support_col is None or bool(txt) and not NO_SUPPORT.match(str(txt))
            items.append((r.label, round(amt * scale, 6), sup, r.text_at(cat_col) if cat_col else None, r))
        if items:
            return Bridge(start.sheet, start, end, amount_col, items, support_col is not None, scale)
    return None


def series(file: str, label: str, sheet: str | None = None) -> list[tuple[str, float, str]]:
    """A labelled row as [(column header, value, address)], left to right."""
    r = find_row(file, label, sheet)
    if not r:
        return []
    head = header(file, r.sheet, r.row)
    return [(head.get(c, _col_letter(c)), n, a) for c, n, a in r.numbers]
