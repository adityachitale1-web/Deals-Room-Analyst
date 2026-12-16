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


def gratuity(employees: list[list[float]], days_first_5: float, days_after_5: float, daily_divisor: float,
             cap_years: float, min_years: float) -> dict:
    """End-of-service gratuity for a list of [years of service, monthly basic salary] (AED), in AED millions.
    The rule parameters come from the jurisdiction's rule pack, never from the agent."""
    amount = 0.0
    for years, basic in employees:
        if years < min_years:
            continue
        daily = basic / daily_divisor
        days = days_first_5 * min(years, 5) + days_after_5 * max(years - 5, 0)
        amount += min(daily * days, basic * 12 * cap_years)
    return {"name": "gratuity", "formula": (f"Σ min(basic ÷ {daily_divisor:g} × ({days_first_5:g} days × first 5 years + "
                                            f"{days_after_5:g} days × later years), {cap_years:g} years' basic) ÷ 1,000,000"),
            "inputs": {"employees": len(employees), "days_first_5": days_first_5, "days_after_5": days_after_5,
                       "daily_divisor": daily_divisor, "cap_years": cap_years, "min_years": min_years},
            "result": _r(amount / 1e6)}


def corporate_tax(taxable_income: float, rate_pct: float, zero_band: float) -> dict:
    """Tax on taxable income (AED m) with a 0% band (AED m)."""
    v = _r(max(taxable_income - zero_band, 0) * rate_pct / 100, 3)
    return {"name": "corporate_tax", "formula": "max(taxable income − 0% band, 0) × rate",
            "inputs": {"taxable_income": taxable_income, "rate_pct": rate_pct, "zero_band": zero_band}, "result": v}


def de_minimis(non_qualifying: float, revenue: float, limit_pct: float, limit_abs: float) -> dict:
    """Free zone de minimis test, amounts in AED m. Result is the headroom left under the lower limit (negative = failed)."""
    limit = min(revenue * limit_pct / 100, limit_abs)
    return {"name": "de_minimis", "formula": "min(revenue × limit %, absolute limit) − non-qualifying revenue",
            "inputs": {"non_qualifying": non_qualifying, "revenue": revenue, "limit_pct": limit_pct, "limit_abs": limit_abs},
            "result": _r(limit - non_qualifying), "limit": _r(limit), "passes": non_qualifying <= limit}


def quota_shortfall(skilled_jobs: float, nationals: float, target_pct: float) -> dict:
    """Positions short of a quota: required = floor(skilled jobs × target %), shortfall = required − filled."""
    required = int(skilled_jobs * target_pct / 100)
    return {"name": "quota_shortfall", "formula": "floor(skilled jobs × target %) − nationals in skilled jobs",
            "inputs": {"skilled_jobs": skilled_jobs, "nationals": nationals, "target_pct": target_pct},
            "required": required, "result": max(required - int(nationals), 0)}


def product(a: float, b: float) -> dict:
    return {"name": "product", "formula": "a × b", "inputs": {"a": a, "b": b}, "result": _r(a * b, 3)}


def runway(cash: float, monthly_burn: float) -> dict:
    """Months of cash left at the current net burn (burn as a positive number)."""
    v = _r(cash / monthly_burn, 1) if monthly_burn > 0 else None
    return {"name": "runway", "formula": "cash / average monthly net burn", "inputs": {"cash": cash, "monthly_burn": monthly_burn},
            "result": v}


def banded_tax(profit: float, main_rate_pct: float, small_rate_pct: float | None = None, lower: float | None = None,
               upper: float | None = None, relief_fraction: float | None = None) -> dict:
    """Profits tax with a small-profits rate and marginal relief between two limits (all amounts in the same unit)."""
    if small_rate_pct is not None and lower is not None and profit <= lower:
        tax, how = profit * small_rate_pct / 100, "small profits rate"
    elif upper is not None and relief_fraction is not None and lower is not None and profit < upper:
        tax, how = profit * main_rate_pct / 100 - relief_fraction * (upper - profit), "main rate less marginal relief"
    else:
        tax, how = profit * main_rate_pct / 100, "main rate"
    return {"name": "banded_tax", "formula": f"profit × rate ({how})",
            "inputs": {"profit": profit, "main_rate_pct": main_rate_pct}, "result": _r(max(tax, 0), 3)}


FUNCTIONS = {f.__name__: f for f in (pct, change_pct, cagr, margin, multiple, bridge, total, nrr, gratuity,
                                     corporate_tax, de_minimis, quota_shortfall, product, runway, banded_tax)}


def calc(name: str, **kwargs: Any) -> dict:
    if name not in FUNCTIONS:
        raise ValueError(f"Unknown calculation {name}; available: {', '.join(FUNCTIONS)}")
    # `args` keeps the exact call so the guardrails can recompute it.
    return {"type": "calc", **FUNCTIONS[name](**kwargs), "args": kwargs}


def recompute(e: dict) -> dict:
    return calc(e["name"], **e["args"])
