"""Value of a review: how long a first-pass red-flag review would take by hand, against what the
agents took plus the time a person needs to check their output. Assumptions live in
packs/value.yaml and can be overridden per call (the dashboard lets users edit them)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

PACK = Path(__file__).resolve().parents[1] / "packs" / "value.yaml"


@lru_cache(maxsize=1)
def assumptions() -> dict:
    return yaml.safe_load(PACK.read_text())


def _review_seconds(mem, deal_id: str) -> float | None:
    eps = [e for e in mem.episodes(deal_id, "review") if e.get("finished_at") and e.get("started_at")]
    if not eps:
        return None
    from datetime import datetime

    e = eps[-1]
    t = [x if isinstance(x, datetime) else datetime.fromisoformat(str(x)) for x in (e["started_at"], e["finished_at"])]
    return max(1.0, (t[1] - t[0]).total_seconds())


def estimate(deal_id: str, overrides: dict | None = None) -> dict | None:
    """Manual hours vs agent run plus human check, for the latest review of a deal."""
    from app import workspace
    from app.memory.store import get_memory

    mem = get_memory()
    memo = mem.memo(deal_id)
    if not memo:
        return None
    a = {**assumptions(), **(overrides or {})}
    docs = len((workspace.deal_map() or {}).get("documents", {}))
    run = memo["run_id"]
    items = [w for w in mem.work_items(deal_id) if w["run_id"] == run]
    findings = [f for f in mem.findings(deal_id) if f["run_id"] == run and f["status"] == "verified"]
    claims = len([d for d in mem.discrepancies(deal_id)]) or 0
    questions = len(mem.questions(deal_id))
    manual_min = (docs * a["minutes_per_document"] + len(items) * a["minutes_per_analysis"]
                  + claims * a["minutes_per_claim_check"])
    secs = _review_seconds(mem, deal_id)
    check_min = len(findings) * a["minutes_to_review_finding"] + questions * a["minutes_to_review_question"]
    agent_min = (secs or 0) / 60
    saved_h = max(0.0, (manual_min - check_min - agent_min) / 60)
    from app import usage

    model_cost = usage.summary(deal_id, run)["total"]["cost_usd"]
    return {
        "documents": docs, "analyses": len(items), "claims_contradicted": claims, "findings": len(findings), "questions": questions,
        "manual_hours": round(manual_min / 60, 1), "manual_days": round(manual_min / 60 / a["hours_per_day"], 1),
        "agent_minutes": round(agent_min, 1) if secs else None, "human_check_hours": round(check_min / 60, 1),
        "hours_saved": round(saved_h, 1), "days_saved": round(saved_h / a["hours_per_day"], 1),
        "cost_saved_usd": round(saved_h * a["hourly_cost_usd"] - model_cost),
        "model_cost_usd": round(model_cost, 2),
        "assumptions": a,
    }
