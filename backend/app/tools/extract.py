"""Read numbers out of cited text, whatever the currency or unit.

The number and its citation are always the same quote, so a reviewer can see
exactly where a figure came from. Amounts are returned in millions.
"""
from __future__ import annotations

import re

CUR = r"(?:[A-Z]{3}\s?|US\$\s?|\$|£|€|Rs\.?\s?)"
UNIT = r"(?:\s?(m|mn|mm|million|millions|bn|billion|k|thousand|'000)\b)?"
AMOUNT = re.compile(CUR + r"\s?(\d[\d,]*(?:\.\d+)?)" + UNIT, re.I)
SCALE = {"m": 1, "mn": 1, "mm": 1, "million": 1, "millions": 1, "bn": 1e3, "billion": 1e3, "k": 1e-3, "thousand": 1e-3,
         "'000": 1e-3}


def unit_scale(text: str | None) -> float | None:
    """Multiplier to millions stated in a heading or note ("AED '000", "£000", "USD thousands", "$m"); None when silent."""
    t = text or ""
    if re.search(r"(?:\b(?:[A-Z]{3}|US\$)|[$£€])\s?['’‘]?000s?\b|\b(?:in )?thousands\b|['’‘]000s?\b|\(000s?\)", t):
        return 1e-3
    if re.search(r"(?:\b[A-Z]{3}|[$£€])\s?(?:m|mn|mm|million)\b|\bin millions\b", t):
        return 1.0
    return None


def _num(s: str) -> float:
    s = s.strip()
    neg = s.startswith("(") and s.endswith(")")
    v = float(s.strip("()").replace(",", ""))
    return -v if neg else v


def money_after(text: str | None, label: str | None = None) -> float | None:
    """The first currency amount in `text` (after `label`, when given), in millions."""
    if not text:
        return None
    if label:
        m = re.search(label, text, re.I)
        if not m:
            return None
        text = text[m.end():]
    m = AMOUNT.search(text)
    if not m:
        return None
    v = _num(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit:
        return v * SCALE[unit]
    return v / 1e6 if v >= 1e4 else v


def table_value(line: str | None, col: int = -1) -> float | None:
    """A number from a table line 'Label | 2024 | 2025' (the last column by default)."""
    if not line or "|" not in line:
        return None
    cells = [c.strip() for c in line.split("|")[1:]]
    nums = []
    for c in cells:
        try:
            nums.append(_num(c.replace("%", "")))
        except ValueError:
            continue
    return nums[col] if nums else None


def pct_after(text: str | None, label: str) -> float | None:
    if not text:
        return None
    m = re.search(label + r"[^%]{0,80}?(\d+(?:\.\d+)?)\s?%", text, re.I)
    return float(m.group(1)) if m else None


def first_number(text: str | None, pattern: str) -> float | None:
    """Group 1 of `pattern` in `text`, as a number."""
    if not text:
        return None
    m = re.search(pattern, text, re.I)
    return _num(m.group(1)) if m else None
