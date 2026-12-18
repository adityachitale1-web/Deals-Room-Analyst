"""Evidence of impact: practitioner interviews, reviewer verdicts on findings, and accuracy on
unseen deals (eval/results/unseen_eval.json, written by eval/run_unseen.py)."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
INTERVIEWS = ROOT / "data" / "feedback" / "interviews.yaml"
UNSEEN = ROOT / "eval" / "results" / "unseen_eval.json"


def interviews() -> list[dict]:
    """Interviews from the committed file plus any added in the app (this server only)."""
    from app.memory.store import get_memory

    rows = []
    if INTERVIEWS.exists():
        rows += [dict(r, source="file") for r in (yaml.safe_load(INTERVIEWS.read_text()) or {}).get("interviews") or []]
    rows += [dict(r, source="app") for r in get_memory().interviews()]
    for r in rows:
        r["shown_as"] = (f"{r.get('person')}, {r.get('role')}" if r.get("consent_to_quote") and r.get("person")
                         else f"{r.get('role') or 'Practitioner'}" + (f", {r['firm_type']}" if r.get("firm_type") else ""))
    return rows


def interviews_yaml(rows: list[dict]) -> str:
    keep = ("person", "role", "firm_type", "held_on", "quote", "pain_points", "what_changed", "consent_to_quote")
    return yaml.safe_dump({"interviews": [{k: (str(r.get(k)) if k == "held_on" and r.get(k) else r.get(k)) for k in keep}
                                          for r in rows]}, sort_keys=False, allow_unicode=True)


def feedback_summary(deal_id: str | None = None) -> dict:
    from app.memory.store import get_memory

    fb = get_memory().feedback(deal_id)
    n = len(fb)
    agree = sum(1 for f in fb if f["verdict"] == "agree")
    disagree = sum(1 for f in fb if f["verdict"] == "disagree")
    by_check: dict[str, dict] = {}
    for f in fb:
        b = by_check.setdefault(f["check_id"], {"check": f["check_id"], "title": f["title"], "agree": 0, "disagree": 0, "unsure": 0})
        b[f["verdict"]] = b.get(f["verdict"], 0) + 1
    return {"total": n, "agree": agree, "disagree": disagree, "unsure": n - agree - disagree,
            "agree_rate": round(100 * agree / (agree + disagree)) if agree + disagree else None,
            "by_check": sorted(by_check.values(), key=lambda b: -b["disagree"]), "rows": fb}


def unseen_eval() -> dict | None:
    return json.loads(UNSEEN.read_text()) if UNSEEN.exists() else None
