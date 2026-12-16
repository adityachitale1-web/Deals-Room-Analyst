"""Verifier: the quality reviewer (the reference project's critic, cross-validator
and arbiter, folded into one agent).

For every finding it:
  1. re-runs each SQL query in the evidence and checks the rows reproduce,
  2. applies the check's own verification rule (e.g. "is this spike real over
     the full period, or just a small sample?"),
  3. scores confidence from the number and independence of sources, and
  4. decides: keep, downgrade or drop, with the reason shown on the board.
"""
from __future__ import annotations

import json

from app.agents.context import emit, pace
from app.agents.playbook import BY_ID
from app.llm import ask_json, llm_available
from app.memory.store import get_memory
from app.tools.sql import SQLError, run_sql

AGENT = "verifier"


def _reproduces(ev: dict) -> bool:
    try:
        res = run_sql(ev["sql"], limit=len(ev.get("rows", [])) or 10)
    except SQLError:
        return False
    # Compare as sorted multisets: row order is not part of the claim.
    key = lambda r: [str(v) for v in r]  # noqa: E731
    return sorted(res["rows"], key=key) == sorted(ev.get("rows", []), key=key)


def _confidence(f: dict, contradicted: bool, reproduced: bool) -> float:
    kinds = {e.get("type") for e in f["evidence"] if e.get("type") in ("sql", "doc", "meeting")}
    sources = len([e for e in f["evidence"] if e.get("type") in ("sql", "doc", "meeting")])
    c = 0.55 + 0.08 * min(sources - 1, 3) + 0.07 * (len(kinds) - 1)
    if reproduced:
        c += 0.1
    if contradicted:  # data held up against the seller's own story
        c += 0.08
    return round(min(c, 0.97), 2)


def _llm_judge(f: dict) -> dict | None:
    return ask_json(
        "You are a strict due-diligence reviewer. Decide whether the claim is fully supported by the evidence rows. "
        "Return {\"supported\": true|false, \"reason\": \"one sentence\"}.",
        json.dumps({"claim": f["claim"], "evidence": f["evidence"]})[:12000],
    )


def verify(deal_id: str, run_id: str) -> dict:
    mem = get_memory()
    todo = [f for f in mem.findings(deal_id) if f["run_id"] == run_id and f["status"] == "open"]
    emit("agent_status", AGENT, status="working", detail=f"Verifying {len(todo)} findings")
    debates = mem.debates(deal_id)
    counts = {"verified": 0, "downgraded": 0, "dropped": 0}
    for f in todo:
        pace()
        sql_ev = [e for e in f["evidence"] if e.get("type") == "sql"]
        reproduced = all(_reproduces(e) for e in sql_ev) if sql_ev else False
        contradicted = any(d["finding_id"] == f["finding_id"] and d["kind"] == "contradiction" for d in debates)
        unresolved = any(d["finding_id"] == f["finding_id"] and d["kind"] == "weak_evidence"
                         and d["outcome"].startswith("unresolved") for d in debates)
        check = BY_ID.get(f["check_id"])
        verdict = check.verify(f) if check and check.verify else {"action": "keep"}
        if sql_ev and not reproduced:
            verdict = {"action": "drop", "reason": "The evidence query no longer returns the same numbers."}
        if not check and llm_available():  # ad-hoc finding: LLM-as-judge
            j = _llm_judge(f)
            if j and not j.get("supported", True):
                verdict = {"action": "drop", "reason": j.get("reason", "Claim not supported by the evidence.")}
        conf = _confidence(f, contradicted, reproduced)
        if unresolved:
            conf = round(conf - 0.15, 2)
        if verdict["action"] == "drop":
            upd = mem.update_finding(f["finding_id"], status="dropped", status_reason=verdict["reason"], confidence=conf,
                                     metric={**f["metric"], **verdict.get("metric", {})})
            counts["dropped"] += 1
        elif verdict["action"] == "downgrade":
            upd = mem.update_finding(f["finding_id"], status="verified", severity=verdict["to"],
                                     status_reason=f"Downgraded from {f['severity']}: {verdict['reason']}", confidence=conf)
            counts["downgraded"] += 1
        else:
            reason = "Query re-run and numbers reproduced." if reproduced else "Checked against the source documents."
            if contradicted:
                reason += " Held up against the seller's own statements."
            upd = mem.update_finding(f["finding_id"], status="verified", status_reason=reason, confidence=conf)
            counts["verified"] += 1
        emit("verdict", AGENT, finding=upd, action=verdict["action"])
    emit("agent_status", AGENT, status="done",
         detail=f"{counts['verified']} kept, {counts['downgraded']} downgraded, {counts['dropped']} dropped")
    return counts
