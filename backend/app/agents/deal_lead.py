"""Deal Lead: the engagement manager.

Plans the work from the mandate, assigns it to specialists, runs the gap loop
(adding the Red Team's missed angles to the plan until coverage is good
enough) and makes the final go / no-go call with the deal score.
"""
from __future__ import annotations

import json

from app.agents.context import emit, pace
from app.agents.playbook import BY_ID, OWNERS, opening_plan
from app.agents.specialists import FOCUS, owner_for
from app.llm import ask_json, llm_available
from app.memory.store import get_memory

AGENT = "deal_lead"


def make_plan(deal_id: str, run_id: str, mandate: str) -> dict[str, list[str]]:
    """Returns {owner: [work item ids]} for round 1."""
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Reading the mandate and drafting the work plan")
    assignments: dict[str, list[str]] = {o: [] for o in OWNERS}
    for c in opening_plan():
        w = mem.add_work_item(deal_id, run_id, c.owner, c.title, c.id, "plan", 1)
        assignments[c.owner].append(w["item_id"])
    rationale = ("Standard buy-side diligence playbook: test revenue quality, customer risk, compliance exposure "
                 "and people risk, then challenge everything against what management has told us.")
    if llm_available() and mandate.strip():
        out = ask_json(
            "You are the Deal Lead (engagement manager) of a private equity due-diligence team. A standard playbook is "
            "already planned. Read the mandate and add at most 3 extra, specific analysis tasks it calls for that the "
            "playbook does not cover. Each task goes to one of: " + json.dumps(FOCUS) + ". Also write a two-sentence "
            "plan rationale in plain English.",
            json.dumps({"mandate": mandate, "playbook": [c.title for c in opening_plan()]})
            + '\nReturn {"rationale": "...", "extra_tasks": [{"owner": "financial|commercial|risk|people", "task": "..."}]}',
        )
        if out:
            rationale = out.get("rationale") or rationale
            for t in out.get("extra_tasks", [])[:3]:
                owner = t.get("owner") if t.get("owner") in OWNERS else owner_for(t.get("task", ""))
                if t.get("task"):
                    w = mem.add_work_item(deal_id, run_id, owner, t["task"], None, "mandate", 1)
                    assignments[owner].append(w["item_id"])
    pace()
    items = mem.work_items(deal_id)
    emit("plan", AGENT, round=1, rationale=rationale, items=items)
    emit("agent_status", AGENT, status="done", detail=f"{len(items)} work items assigned to 4 specialists")
    return {o: ids for o, ids in assignments.items() if ids}


def review_coverage(deal_id: str, run_id: str, plan_round: int, can_extend: bool) -> dict[str, list[str]]:
    """The gap loop: turn the Red Team's missed angles into new work, while rounds remain."""
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Reviewing coverage and confidence")
    pace()
    pending = [d for d in mem.debates(deal_id)
               if d["run_id"] == run_id and d["kind"] == "missed_angle" and d["outcome"] == "pending"]
    new: dict[str, list[str]] = {}
    for d in pending:
        follow = (d["evidence"] or [{}])[0].get("check_id")
        check = BY_ID.get(follow or "")
        if can_extend and check:
            w = mem.add_work_item(deal_id, run_id, check.owner, check.title, check.id, "red_team", plan_round + 1)
            new.setdefault(check.owner, []).append(w["item_id"])
            mem.settle_debate(d["debate_id"], f"accepted: added to plan round {plan_round + 1}")
        else:
            mem.settle_debate(d["debate_id"], "deferred: noted as an open question")
    findings = mem.findings(deal_id)
    verified = [f for f in findings if f["run_id"] == run_id and f["status"] == "verified"]
    covered = sorted({f["owner"] for f in verified})
    avg_conf = round(sum(f["confidence"] for f in verified) / len(verified), 2) if verified else 0
    if new:
        emit("plan", AGENT, round=plan_round + 1, rationale="Red Team found gaps in coverage; extending the plan.",
             items=mem.work_items(deal_id))
        detail = f"Gaps found: {sum(len(v) for v in new.values())} new work items for round {plan_round + 1}"
    else:
        detail = f"Coverage complete across {len(covered)} workstreams, average confidence {avg_conf}"
    emit("coverage", AGENT, round=plan_round, covered=covered, avg_confidence=avg_conf, new_items=sum(len(v) for v in new.values()))
    emit("agent_status", AGENT, status="done", detail=detail)
    return new
