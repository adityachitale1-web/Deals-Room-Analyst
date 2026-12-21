"""Cost and speed per review: every model call is metered (model, tokens, seconds) against the run
that made it, so the dashboard can show what a review cost and where the money went.

Prices are USD per million tokens from Anthropic's public price list (checked 18 Dec 2026). Prompt-cache
writes are counted at 1.25x the input price and cache reads at the listed cache-read price."""
from __future__ import annotations

import contextvars
import threading

PRICES = {  # model prefix: (input, output, cache read) USD per million tokens
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-fable-5-2": (8.0, 40.0, 0.20),
}
_lock = threading.Lock()
# Per request context (runner threads copy it), so concurrent runs from several visitors are metered separately.
_current: contextvars.ContextVar[dict] = contextvars.ContextVar("usage_run", default={})


def begin(deal_id: str, run_id: str) -> None:
    _current.set({"deal_id": deal_id, "run_id": run_id})


def _price(model: str) -> tuple[float, float, float] | None:
    return next((p for k, p in PRICES.items() if model and model.startswith(k)), None)


def cost_usd(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float | None:
    p = _price(model)
    if not p:
        return None
    return round((inp * p[0] + cache_write * p[0] * 1.25 + cache_read * p[2] + out * p[1]) / 1e6, 6)


def _get(u, k: str) -> int:
    v = u.get(k) if isinstance(u, dict) else getattr(u, k, None)
    return int(v or 0)


def record(model: str, tier: str, u, seconds: float) -> None:
    """Store one call's usage. `u` is an Anthropic usage object or a dict with the same field names."""
    if u is None:
        return
    cur = _current.get()
    deal_id, run_id = cur.get("deal_id"), cur.get("run_id")
    if not deal_id:
        return
    inp, out = _get(u, "input_tokens"), _get(u, "output_tokens")
    cr, cw = _get(u, "cache_read_input_tokens"), _get(u, "cache_creation_input_tokens")
    try:
        from app.memory.store import get_memory

        get_memory().add_usage(deal_id, run_id, model, tier, inp, out, cr, cw, round(seconds, 2),
                               cost_usd(model, inp, out, cr, cw))
    except Exception:  # noqa: BLE001  metering must never break a run
        pass


def summary(deal_id: str, run_id: str | None = None) -> dict:
    """Totals for a run (or the whole deal), split by model."""
    from app.memory.store import get_memory

    rows = [r for r in get_memory().usage(deal_id) if not run_id or r["run_id"] == run_id]
    by: dict[str, dict] = {}
    for r in rows:
        b = by.setdefault(r["model"], {"model": r["model"], "tier": r["tier"], "calls": 0, "input_tokens": 0,
                                       "output_tokens": 0, "seconds": 0.0, "cost_usd": 0.0})
        b["calls"] += 1
        b["input_tokens"] += r["input_tokens"] + r["cache_read_tokens"] + r["cache_write_tokens"]
        b["output_tokens"] += r["output_tokens"]
        b["seconds"] += r["seconds"] or 0
        b["cost_usd"] += r["cost_usd"] or 0
    tot = {k: sum(b[k] for b in by.values()) for k in ("calls", "input_tokens", "output_tokens", "seconds", "cost_usd")}
    tot["cost_usd"] = round(tot["cost_usd"], 4)
    return {"total": tot, "by_model": sorted(by.values(), key=lambda b: -b["cost_usd"])}
