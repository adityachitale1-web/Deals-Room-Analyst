"""Deal Lead / Orchestrator.

Full review: plans the standard buy-side playbook across the three specialists.
Question from the Ask bar ("What are the main EBITDA adjustments and
change-of-control risks?"): breaks it into sub-tasks, reads shared deal memory
and the context graph first (work that already produced a verified finding is
reused, not redone), and routes only the new sub-tasks to specialists.

Afterwards it runs the gap loop (the Red Team's missed angles become new work
while plan rounds remain) and merges everything into one memo.
"""
from __future__ import annotations

import json
import re

from app.memory.procedural import sop
from app.agents.context import emit, pace
from app.agents.playbook import BY_ID, OWNERS, active_checks, opening_plan
from app.agents.specialists import FOCUS, owner_for
from app.agents.trace import run_node, task_node
from app.graphdb.store import get_graph
from app.llm import ask_json, llm_available
from app.memory.store import get_memory
from app.vdr.acl import DEFAULT_ROLE, visible

AGENT = "deal_lead"

# Question topics -> playbook checks. Used offline, and to sanity-check the LLM's plan.
TOPICS: list[tuple[str, list[str]]] = [
    (r"ebitda|add.?backs?|quality of earnings|\bqoe\b|adjust|earnings|profit", ["F-QOE-ADDBACKS", "F-QOE-OVERRIDE", "F-LEDGER-TIE", "F-RELATED-PARTY"]),
    (r"change.of.control|\bcoc\b|walk away|consent", ["L-COC", "C-COC-EXPOSURE", "L-EXEC-COC", "F-DEBT"]),
    (r"debt|loan|borrow|covenant|leverage|debt.like", ["F-DEBT", "F-GRATUITY"]),
    (r"indemn", ["L-UNCAPPED", "L-SPA"]),
    (r"exclusiv|most.favou?red|\bmfn\b|auto.?renew|non.standard|clauses?|contracts? risk", ["L-COC", "L-UNCAPPED", "L-MFN", "L-EXCL", "L-AUTORENEW"]),
    (r"\bspa\b|purchase price|escrow|version|redline|draft", ["L-SPA"]),
    (r"tax|free.?zone|qfzp|de minimis", ["F-CT", "L-LICENCE"]),
    (r"licen[cs]e|mainland", ["L-LICENCE", "F-CT"]),
    (r"gratuity|end.of.service|eosb", ["F-GRATUITY"]),
    (r"emirati|mohre|quota|nationals", ["L-EMIRATISATION"]),
    (r"related.party|family|chairman|shareholder loan|landlord|rent", ["F-RELATED-PARTY", "F-DEBT"]),
    (r"uae|regulat|local rules|compliance", ["F-CT", "F-GRATUITY", "L-EMIRATISATION", "L-LICENCE"]),
    (r"concentrat|top (10|ten)|largest customers?|key customers", ["C-CONC", "C-TOP-RENEW"]),
    (r"churn|retention|cohort|contract(ed|ion)|shr[iu]nk|\bnrr\b|\barr\b", ["C-NRR", "C-COHORT", "C-TOP-RENEW"]),
    (r"growth|plan|forecast|market|benchmark|cagr", ["C-GROWTH", "F-REV-TREND", "F-QOE-OVERRIDE"]),
    (r"valuation|multiple|price|worth", ["C-VALUATION", "L-SPA"]),
    (r"revenue|sales", ["F-REV-TREND", "C-CONC"]),
    (r"working capital|receivable|dso|cash", ["F-WC", "F-DEBT"]),
    (r"account manager|key.person|relationship", ["C-AM"]),
    (r"pipeline|win rate", ["C-PIPE"]),
    (r"\bceo\b|executive|management team", ["L-EXEC-COC"]),
    (r"ledger|reconcil|tie.?out|management accounts", ["F-LEDGER-TIE"]),
]


def decompose(question: str) -> dict:
    """Split a question into sub-tasks: playbook checks where they fit, ad-hoc tasks otherwise."""
    q = question.lower()
    picked: list[str] = []
    subq: list[str] = []
    for rx, ids in TOPICS:
        if re.search(rx, q):
            subq.append(re.search(rx, q).group(0))
            picked += [i for i in ids if i not in picked]
    adhoc: list[dict] = []
    rationale = (f"Split into {len(subq)} topics ({', '.join(dict.fromkeys(subq))}) mapped to {len(picked)} playbook checks."
                 if picked else "No playbook check covers this; routing it as an ad-hoc task.")
    if llm_available():
        out = ask_json(
            sop("deal_lead") + "You are the Deal Lead of a private equity due-diligence team. Break the user's question into sub-tasks. Pick "
            "every relevant check id from the playbook, and add at most 2 ad-hoc tasks only for parts no check covers, "
            "each owned by one specialist: " + json.dumps(FOCUS),
            json.dumps({"question": question, "playbook": {c.id: c.title for c in active_checks()}})
            + '\nReturn {"rationale": "...", "check_ids": [...], "adhoc": [{"owner": "financial|legal|commercial", "task": "..."}]}')
        if out:
            ids = [i for i in out.get("check_ids", []) if i in BY_ID]
            picked = ids + [i for i in picked if i not in ids]
            adhoc = [{"owner": a["owner"] if a.get("owner") in OWNERS else owner_for(a.get("task", "")), "task": a["task"]}
                     for a in out.get("adhoc", [])[:2] if a.get("task")]
            rationale = out.get("rationale") or rationale
    # Follow-up checks depend on another check's output; if both are planned, let the gap loop add the follow-up.
    from app.agents.red_team import missed_angles
    picked = [i for i in picked if not any(follow == i and trig in picked for trig, follow, _ in missed_angles())]
    on = {c.id for c in active_checks()}
    picked = [i for i in picked if i in on]
    if not picked and not adhoc:
        adhoc = [{"owner": owner_for(question), "task": question}]
    return {"check_ids": picked[:10], "adhoc": adhoc, "rationale": rationale}


MAX_FOCUS = 10


def make_plan(deal_id: str, run_id: str, question: str | None = None, role: str | None = None) -> dict:
    """Returns {"assignments": {owner: [item ids]}, "reused": [finding ids]}."""
    mem = get_memory()
    run_node(deal_id, run_id, "question" if question else "full", question)
    assignments: dict[str, list[str]] = {o: [] for o in OWNERS}
    reused: list[str] = []
    if not question:
        emit("agent_status", AGENT, status="working", detail="Drafting the full due-diligence work plan")
        from app.agents import clauses, reader
        if "legal" in OWNERS:  # clause register first, so the graph is ready for the clause checks
            w = mem.add_work_item(deal_id, run_id, "legal", clauses.TITLE, clauses.CHECK_ID, "plan", 1)
            task_node(deal_id, w)
            assignments["legal"].append(w["item_id"])
        for c in opening_plan():
            w = mem.add_work_item(deal_id, run_id, c.owner, c.title, c.id, "plan", 1)
            task_node(deal_id, w)
            assignments[c.owner].append(w["item_id"])
        # Structure-, sector- and country-specific diligence from the packs (carve-out separation costs, payer mix,
        # zakat, ...): open tasks no fixed check covers. With a Claude key a LangChain agent investigates each one;
        # without, the specialist searches the room and logs a document lead or a "Not found in VDR" question.
        from app.rules import deal as _deal
        for owner, task, *_why in (_deal().get("focus_areas") or [])[:MAX_FOCUS]:
            if owner in OWNERS:
                w = mem.add_work_item(deal_id, run_id, owner, task, None, "plan", 1)
                task_node(deal_id, w)
                assignments[owner].append(w["item_id"])
        if llm_available():  # open reading pass last, so it knows what the checklist already found
            for o in OWNERS:
                w = mem.add_work_item(deal_id, run_id, o, reader.TITLE.format(domain=reader.DOMAIN[o]), reader.CHECK_ID, "plan", 1)
                task_node(deal_id, w)
                assignments[o].append(w["item_id"])
        from app.rules import deal
        d = deal()
        nf = min(len(d.get("focus_areas") or []), MAX_FOCUS)
        rationale = (f"{d['pack_names']['deal_type']} playbook ({len(opening_plan())} checks"
                     + (f", {nf} focus areas for this structure, sector and country" if nf else "")
                     + (f", including {d['pack_names']['jurisdiction']} rules" if d["jurisdiction"] != "generic" else "")
                     + (f" and {d['pack_names']['sector']} metrics" if d['pack_names'].get('sector') else "")
                     + "): test earnings quality, contract risk and the commercial story in parallel, then challenge "
                       "every number against what the seller has claimed."
                     + (" Each specialist then reads its documents for issues the checklist does not cover."
                        if llm_available() else " (Open reading pass off: no model key.)"))
        prev = [e for e in mem.episodes(deal_id, "review") if e["status"] == "complete"]
        if prev:  # episodic memory: the plan knows what the last review concluded
            pd = prev[-1].get("details") or {}
            sev = pd.get("severity") or {}
            rationale += (f" Last review ({str(prev[-1]['started_at'])[:10]}) scored {pd.get('score')}/100 with "
                          f"{sev.get('High', 0)} High findings; the memo will show what changed since then.")
    else:
        emit("agent_status", AGENT, status="working", detail="Breaking the question into sub-tasks")
        plan = decompose(question)
        rationale = plan["rationale"]
        # Shared memory is read through the same permission boundary as the data room.
        known = {f["check_id"]: f for f in mem.findings(deal_id)
                 if f["status"] == "verified" and visible(f, role or DEFAULT_ROLE)}
        for cid in plan["check_ids"]:
            if cid in known:                       # shared memory already has a verified answer
                reused.append(known[cid]["finding_id"])
                continue
            c = BY_ID[cid]
            w = mem.add_work_item(deal_id, run_id, c.owner, c.title, c.id, "question", 1)
            task_node(deal_id, w)
            assignments[c.owner].append(w["item_id"])
        for a in plan["adhoc"]:
            w = mem.add_work_item(deal_id, run_id, a["owner"], a["task"], None, "question", 1)
            task_node(deal_id, w)
            assignments[a["owner"]].append(w["item_id"])
        g = get_graph()
        for fid in reused:
            g.edge(g.node(deal_id, "AgentRun", run_id), "REUSED", g.node(deal_id, "Finding", fid))
    pace()
    items = [w for w in mem.work_items(deal_id) if w["run_id"] == run_id]
    get_graph().flush()
    emit("plan", AGENT, round=1, rationale=rationale, items=items, reused=reused, question=question)
    n_new = sum(len(v) for v in assignments.values())
    emit("agent_status", AGENT, status="done",
         detail=f"{n_new} sub-tasks routed to {sum(1 for v in assignments.values() if v)} specialists"
                + (f"; {len(reused)} answered from shared memory" if reused else ""))
    return {"assignments": {o: ids for o, ids in assignments.items() if ids}, "reused": reused}


def review_coverage(deal_id: str, run_id: str, plan_round: int, can_extend: bool) -> dict[str, list[str]]:
    """The gap loop: turn the Red Team's missed angles into new work while plan rounds remain."""
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Reviewing coverage and confidence")
    pace()
    pending = [d for d in mem.debates(deal_id) if d["run_id"] == run_id and d["kind"] == "missed_angle" and d["outcome"] == "pending"]
    new: dict[str, list[str]] = {}
    for d in pending:
        check = BY_ID.get((d["evidence"] or [{}])[0].get("check_id") or "")
        if can_extend and check:
            w = mem.add_work_item(deal_id, run_id, check.owner, check.title, check.id, "red_team", plan_round + 1)
            task_node(deal_id, w)
            new.setdefault(check.owner, []).append(w["item_id"])
            mem.settle_debate(d["debate_id"], f"accepted: added to plan round {plan_round + 1}")
        else:
            mem.settle_debate(d["debate_id"], "deferred: noted as an open question")
    verified = [f for f in mem.findings(deal_id) if f["run_id"] == run_id and f["status"] == "verified"]
    covered = sorted({f["owner"] for f in verified})
    avg = round(sum(f["confidence"] for f in verified) / len(verified), 2) if verified else 0
    if new:
        emit("plan", AGENT, round=plan_round + 1, rationale="The Red Team found gaps in coverage; extending the plan.",
             items=[w for w in mem.work_items(deal_id) if w["run_id"] == run_id])
        detail = f"Gaps found: {sum(len(v) for v in new.values())} new sub-tasks for round {plan_round + 1}"
    else:
        detail = f"Coverage complete across {len(covered)} workstreams, average confidence {avg}"
    get_graph().flush()
    emit("coverage", AGENT, round=plan_round, covered=covered, avg_confidence=avg, new_items=sum(len(v) for v in new.values()))
    emit("agent_status", AGENT, status="done", detail=detail)
    return new
