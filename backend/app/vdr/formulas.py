"""Formula-aware spreadsheet reading.

openpyxl gives us formulas but not their values (files written by code have no
cached results), so this module evaluates the simple arithmetic formulas a
financial model uses: cell references (also across sheets), + - * / ( ),
SUM over ranges and ROUND. Anything fancier is left unevaluated and flagged.

It also finds hardcoded overrides: a typed number sitting where the
surrounding cells are formulas. In diligence, that is often a finding.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import openpyxl
from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

# A sheet prefix is either bare (Sheet1!A1) or quoted when the name has spaces ('Adj EBITDA'!A1).
_SHEET = r"(?:'(?P<qsheet>[^']+)'|(?P<sheet>[A-Za-z_][A-Za-z0-9_.]*))!"
REF = re.compile(r"(?:" + _SHEET + r")?\$?(?P<col>[A-Z]{1,3})\$?(?P<row>\d+)")
RANGE = re.compile(r"(?:" + _SHEET + r")?(?P<a>\$?[A-Z]{1,3}\$?\d+):(?P<b>\$?[A-Z]{1,3}\$?\d+)")


@dataclass
class Cell:
    sheet: str
    address: str
    row: int
    col: int
    raw: object            # typed value, or the formula string
    formula: str | None
    value: object = None   # evaluated value


class Workbook:
    def __init__(self, path: str):
        wb = openpyxl.load_workbook(path, data_only=False)
        self.cells: dict[tuple[str, str], Cell] = {}
        self.sheets = wb.sheetnames
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if c.value is None:
                        continue
                    f = c.value if isinstance(c.value, str) and c.value.startswith("=") else None
                    self.cells[(ws.title, c.coordinate)] = Cell(ws.title, c.coordinate, c.row, c.column, c.value, f)
        self._busy: set = set()
        for key in list(self.cells):
            self.value(*key)

    def value(self, sheet: str, addr: str):
        addr = addr.replace("$", "")
        c = self.cells.get((sheet, addr))
        if c is None:
            return 0
        if c.formula is None:
            c.value = c.raw
            return c.value
        if c.value is not None:
            return c.value
        if (sheet, addr) in self._busy:
            return None
        self._busy.add((sheet, addr))
        try:
            c.value = self.evaluate(c.formula, sheet)
        finally:
            self._busy.discard((sheet, addr))
        return c.value

    def _range_values(self, sheet: str, a: str, b: str) -> list:
        c1, r1, c2, r2 = range_boundaries(f"{a.replace('$', '')}:{b.replace('$', '')}")
        out = []
        for r in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                v = self.value(sheet, f"{get_column_letter(col)}{r}")
                if isinstance(v, (int, float)):
                    out.append(v)
        return out

    def evaluate(self, formula: str, sheet: str):
        expr = formula.lstrip("=")

        def rng(m: re.Match) -> str:
            return repr(self._range_values(m.group("qsheet") or m.group("sheet") or sheet, m.group("a"), m.group("b")))

        expr = RANGE.sub(rng, expr)

        def ref(m: re.Match) -> str:
            v = self.value(m.group("qsheet") or m.group("sheet") or sheet, f"{m.group('col')}{m.group('row')}")
            return repr(v if isinstance(v, (int, float)) else 0)

        expr = REF.sub(ref, expr)
        expr = re.sub(r"\bSUM\(", "_sum(", expr, flags=re.I)
        expr = re.sub(r"\bROUND\(", "round(", expr, flags=re.I)
        try:
            v = eval(expr, {"__builtins__": {}}, {"_sum": lambda *a: sum(sum(x) if isinstance(x, list) else x for x in a),
                                                  "round": round})
        except Exception:  # noqa: BLE001 - unsupported formula: leave unevaluated
            return None
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        return round(v, 6) if isinstance(v, float) else v

    # ------------------------------------------------------------------ overrides

    def overrides(self) -> list[dict]:
        """Typed numbers where neighbouring cells are formulas (row or column pattern)."""
        found = []
        for (sheet, addr), c in self.cells.items():
            if c.formula is not None or not isinstance(c.raw, (int, float)) or isinstance(c.raw, bool):
                continue
            left = self.cells.get((sheet, f"{get_column_letter(c.col - 1)}{c.row}")) if c.col > 1 else None
            right = self.cells.get((sheet, f"{get_column_letter(c.col + 1)}{c.row}"))
            up = self.cells.get((sheet, f"{get_column_letter(c.col)}{c.row - 1}")) if c.row > 1 else None
            down = self.cells.get((sheet, f"{get_column_letter(c.col)}{c.row + 1}"))
            pattern = None
            if left and left.formula and right and right.formula and self._same_pattern(left, right) \
                    and not (re.search(rf"\b{addr}\b", right.formula.replace("$", ""))
                             and any(self._input_between(sheet, c, r) for r in (c.row - 1, c.row + 1))):
                # the exception is a column of typed inputs that the next column reads
                pattern = left
            elif up and up.formula and down and down.formula and (
                    self._same_pattern(up, down) or self._derived_label(c)):
                pattern = None  # column sandwich: no safe formula to copy, but still suspicious
                found.append(self._override(c, None, "Typed number between formula cells in the same column"))
                continue
            if pattern:
                expected_f = Translator(pattern.formula, origin=pattern.address).translate_formula(addr)
                expected = self.evaluate(expected_f, sheet)
                found.append(self._override(c, expected_f, "Typed number in a row of formulas", expected))
                continue
            hit = self._typed_total(c)
            if hit:
                found.append(hit)
        return found

    def _input_between(self, sheet: str, c: Cell, row: int) -> bool:
        """The next row has the same shape: a typed number with a formula on each side, so the column holds inputs."""
        at = lambda col: self.cells.get((sheet, f"{get_column_letter(col)}{row}"))  # noqa: E731
        mid, sides = at(c.col), (at(c.col - 1), at(c.col + 1))
        return bool(mid and mid.formula is None and isinstance(mid.raw, (int, float)) and all(x and x.formula for x in sides))

    def _derived_label(self, c: Cell) -> bool:
        """The row is a figure that should always be computed: a total, a margin, adjusted EBITDA."""
        lab = self.cells.get((c.sheet, f"A{c.row}"))
        return bool(lab and isinstance(lab.raw, str) and self.DERIVED.search(lab.raw))

    @staticmethod
    def _same_pattern(a: Cell, b: Cell) -> bool:
        """The two neighbours hold one formula copied across, so a typed number between them breaks a pattern. Without
        this, any input column that sits between two different calculated columns looks like an override."""
        try:
            return Translator(a.formula, origin=a.address).translate_formula(b.address) == b.formula
        except Exception:  # noqa: BLE001 - an untranslatable formula proves nothing
            return False

    DERIVED = re.compile(r"total|subtotal|adjusted|ebitda|gross (profit|margin)|net (income|profit|debt)|operating (profit|income)", re.I)

    def _typed_total(self, c: Cell) -> dict | None:
        """A typed number on a derived line (a total, adjusted EBITDA...) in a summary that otherwise links by formula,
        when the same line is computed by a formula elsewhere in the workbook. Catches a summary figure typed over
        the bridge it should link to."""
        lab = self.cells.get((c.sheet, f"A{c.row}"))
        if not lab or not isinstance(lab.raw, str) or not self.DERIVED.search(lab.raw):
            return None
        if not any(x.formula for (sh, _), x in self.cells.items() if sh == c.sheet and x.col == c.col and x.row != c.row):
            return None
        key = re.sub(r"\W+", " ", lab.raw).strip().lower()
        for (sh, _), x in self.cells.items():
            if sh == c.sheet or x.col != 1 or not isinstance(x.raw, str) or re.sub(r"\W+", " ", x.raw).strip().lower() != key:
                continue
            for col in range(2, 8):
                y = self.cells.get((sh, f"{get_column_letter(col)}{x.row}"))
                heads = [self._header_row(s).get(k) for s, k in ((c.sheet, c.col), (sh, col))]
                if all(heads) and heads[0] != heads[1] and all(re.search(r"\d\d", h) for h in heads):
                    continue  # another period's figure
                if y is not None and y.formula:
                    ref = f"='{sh}'!{y.address}" if " " in sh else f"={sh}!{y.address}"
                    expected = self.evaluate(ref, c.sheet)
                    if isinstance(expected, (int, float)) and abs(float(expected) - float(c.raw)) > 1e-6:
                        return self._override(c, ref, f"Typed number where {sh}!{y.address} computes the same line", expected)
                    return None
        return None

    def _override(self, c: Cell, expected_formula: str | None, why: str, expected=None) -> dict:
        return {"sheet": c.sheet, "cell": c.address, "typed_value": c.raw, "reason": why,
                "expected_formula": expected_formula, "expected_value": expected}

    def _header_row(self, sheet: str) -> dict[int, str]:
        cache = self.__dict__.setdefault("_hdr", {})
        if sheet not in cache:
            rows: dict[int, dict[int, str]] = {}
            for (sh, _), c in self.cells.items():
                if sh == sheet and c.row <= 5 and isinstance(c.raw, str):
                    rows.setdefault(c.row, {})[c.col] = c.raw
            cache[sheet] = max(rows.values(), key=len) if rows else {}
        return cache[sheet]

    def label_for(self, sheet: str, addr: str) -> str:
        """Row label (column A) and column header (row 4 or first text above) for a cell."""
        c = self.cells.get((sheet, addr))
        if not c:
            return addr
        row_label = self.cells.get((sheet, f"A{c.row}"))
        col_header = None
        for r in range(c.row - 1, max(0, c.row - 8), -1):  # look a few rows up for a text header
            h = self.cells.get((sheet, f"{get_column_letter(c.col)}{r}"))
            if h and isinstance(h.raw, str) and not h.formula:
                col_header = h.raw
                break
        if col_header is None:
            col_header = self._header_row(sheet).get(c.col)
        return " / ".join(str(x) for x in [row_label.raw if row_label else None, col_header] if x)


def column_index(col: str) -> int:
    return column_index_from_string(col)
