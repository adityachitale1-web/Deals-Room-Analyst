"""Confidence and "needs human review" flags for findings.

Every finding already carries a confidence score from the Guardrails (0.3 to 0.97: how many independent sources,
whether its numbers were re-run and reproduced, whether it survived the Red Team). This module turns that into a
band a reader can act on, and flags the findings a person should check before relying on them. A reviewer's
"Agree" verdict clears the flag; "Disagree" or "Not sure" keeps it.
"""
from __future__ import annotations

BANDS = ((0.75, "High"), (0.55, "Medium"), (0.0, "Low"))
STRONG = ("sql", "calc", "cells")


def band(conf: float | None) -> str:
    c = float(conf or 0)
    return next(label for cut, label in BANDS if c >= cut)


def assess(f: dict, verdicts: dict[str, dict] | None = None) -> dict:
    """{'confidence': 0.62, 'band': 'Medium', 'review': True, 'reasons': [...], 'cleared_by': None}"""
    reasons = []
    ev = f.get("evidence") or []
    kinds = {e.get("type") for e in ev}
    files = {e.get("file") for e in ev if e.get("file")}
    reason_txt = (f.get("status_reason") or "").lower()
    conf = float(f.get("confidence") or 0)
    gap = f.get("kind") == "gap"
    if not gap:
        if str(f.get("check_id") or "").startswith(("READ", "ADHOC")) or (f.get("metric") or {}).get("engine"):
            reasons.append("Found by the model reading documents, not by a fixed check")
        if "judge: downgrad" in reason_txt or "downgraded" in reason_txt:
            reasons.append("The Judge lowered its severity")
        if "superseded or duplicate" in reason_txt:
            reasons.append("Cites a superseded or duplicate file")
        if "quotes removed" in reason_txt:
            reasons.append("Some quotes did not match the source and were removed")
        if f.get("severity") in ("High", "Medium") and len(files) <= 1 and not (kinds & set(STRONG)):
            reasons.append("Rests on a single quoted source with no recomputed figure")
        if band(conf) == "Low":
            reasons.append("Low confidence")
    v = (verdicts or {}).get(f.get("finding_id"))
    cleared = None
    if v and v.get("verdict") == "agree":
        cleared = v.get("reviewer")
    elif v and v.get("verdict") in ("disagree", "unsure"):
        reasons.append(f"A reviewer marked it {'Disagree' if v['verdict'] == 'disagree' else 'Not sure'}")
    return {"confidence": round(conf, 2), "band": "n/a" if gap else band(conf), "review": bool(reasons) and not cleared,
            "reasons": reasons, "cleared_by": cleared}


def latest_verdicts(feedback: list[dict]) -> dict[str, dict]:
    """The newest verdict per finding, across reviewers."""
    out: dict[str, dict] = {}
    for fb in feedback:
        out[fb["finding_id"]] = fb
    return out


def queue(findings: list[dict], feedback: list[dict]) -> list[tuple[dict, dict]]:
    """Findings that need a person, most severe first."""
    v = latest_verdicts(feedback)
    order = {"High": 0, "Medium": 1, "Low": 2}
    rows = [(f, assess(f, v)) for f in findings if f.get("status") == "verified"]
    return sorted([(f, a) for f, a in rows if a["review"]], key=lambda x: (order.get(x[0]["severity"], 3), x[1]["confidence"]))
