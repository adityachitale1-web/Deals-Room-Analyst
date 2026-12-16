"""Deterministic calculations. Agents never do arithmetic in text: they call one
of these named functions, and the formula, inputs and result are stored with
the finding and shown in the UI."""
from __future__ import annotations

from typing import Any


def _r(x: float, nd: int = 2) -> float:
    return round(float(x), nd)


def pct(part: float, whole: float) -> dict:
    v = _r(100 * part / whole, 1) if whole else 0.0
    return {"name": "pct", "formula": "part / whole × 100", "inputs": {"part": part, "whole": whole}, "result": v}


def change_pct(old: float, new: float) -> dict:
    v = _r(100 * (new - old) / old, 1) if old else 0.0
    return {"name": "change_pct", "formula": "(new − old) / old × 100", "inputs": {"old": old, "new": new}, "result": v}


def cagr(start: float, end: float, years: float) -> dict:
    v = _r(100 * ((end / start) ** (1 / years) - 1), 1) if start and years else 0.0
    return {"name": "cagr", "formula": "((end / start)^(1 / years) − 1) × 100",
            "inputs": {"start": start, "end": end, "years": years}, "result": v}


def margin(numerator: float, revenue: float) -> dict:
    v = _r(100 * numerator / revenue, 1) if revenue else 0.0
    return {"name": "margin", "formula": "numerator / revenue × 100", "inputs": {"numerator": numerator, "revenue": revenue}, "result": v}


def multiple(value: float, base: float) -> dict:
    v = _r(value / base, 2) if base else 0.0
    return {"name": "multiple", "formula": "value / base", "inputs": {"value": value, "base": base}, "result": v}


def bridge(start: float, items: dict[str, float], label: str = "EBITDA") -> dict:
    total = _r(start + sum(items.values()))
    return {"name": "bridge", "formula": f"{label} start + Σ adjustments",
            "inputs": {"start": start, **items}, "result": total,
            "steps": [{"label": "Starting point", "value": start}] + [{"label": k, "value": v} for k, v in items.items()]
            + [{"label": label, "value": total}]}


def total(values: list[float]) -> dict:
    return {"name": "total", "formula": "Σ values", "inputs": {"values": values}, "result": _r(sum(values))}


def nrr(prior_arr: float, current_arr_same_customers: float) -> dict:
    v = _r(100 * current_arr_same_customers / prior_arr, 1) if prior_arr else 0.0
    return {"name": "nrr", "formula": "current ARR of last year's customers / last year's ARR × 100",
            "inputs": {"prior_arr": prior_arr, "current_arr": current_arr_same_customers}, "result": v}


FUNCTIONS = {f.__name__: f for f in (pct, change_pct, cagr, margin, multiple, bridge, total, nrr)}


def calc(name: str, **kwargs: Any) -> dict:
    if name not in FUNCTIONS:
        raise ValueError(f"Unknown calculation {name}; available: {', '.join(FUNCTIONS)}")
    # `args` keeps the exact call so the guardrails can recompute it.
    return {"type": "calc", **FUNCTIONS[name](**kwargs), "args": kwargs}


def recompute(e: dict) -> dict:
    return calc(e["name"], **e["args"])
