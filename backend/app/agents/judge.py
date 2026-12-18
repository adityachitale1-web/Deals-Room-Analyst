"""Judge: an adversarial second look at every High finding that passed the Guardrails.

The Red Team argues with the specialists; the Guardrails check that sources and numbers
reproduce. The Judge asks a different question: does the evidence actually justify this
conclusion at this severity? It starts from the assumption that the finding is wrong.

  with a model   the finding, its quotes (with surrounding source text), query rows and
                 calculations go to the model with accusatory framing. It returns upheld,
                 downgrade (to a lower severity) or reject, with a reason. It can never raise
                 a severity or change a number.
  without one    a deterministic rule: a High finding must rest on a recomputed number
                 (query, calculation or cell range), on two independent documents, or on a
                 recorded contradiction of the seller. Otherwise it is downgraded to Medium.

Every verdict is recorded as a debate entry (challenger "judge"), in the audit trail, and in
the context graph, so the interaction graph shows Guardrails -> Judge -> Deal Lead.
"""
from __future__ import annotations

import json

from app.memory.procedural import sop
from app.agents.context import emit, pace
from app.agents.trace import agent_node, finding_node
from app.agents.verify import _file_text, norm
from app.graphdb.store import get_graph
from app.llm import ask_json, llm_available
from app.memory.store import get_memory

AGENT = "judge"
LOWER = {"High": "Medium", "Medium": "Low", "Low": "Low"}
NUMERIC = ("sql", "calc", "cells")


def _context(e: dict, pad: int = 300) -> str:
    q = e.get("quote") or ""
    if not e.get("file") or not q:
        return q
    for _, bid, text in _file_text(e["file"]):
        if e.get("block_id") and bid != e["block_id"]:
            continue
        i = norm(text).find(norm(q)[:80])
        if i >= 0:
            return text[max(0, i - pad): i + len(q) + pad]
    return q


def _packet(f: dict) -> dict:
    ev = []
    for e in f["evidence"][:8]:
        t = e.get("type")
        if t in ("doc", "search", "meeting"):
            ev.append({"type": "quote", "file": e.get("file") or e.get("meeting_title"), "page": e.get("page"),
                       "source_text": _context(e)[:900]})
        elif t == "sql":
            ev.append({"type": "query", "sql": e.get("sql"), "columns": e.get("columns"), "rows": (e.get("rows") or [])[:12]})
        elif t == "calc":
            ev.append({"type": "calculation", "formula": e.get("formula"), "result": e.get("result")})
        elif t == "cells":
            ev.append({"type": "cells", "file": e.get("file"), "sheet": e.get("sheet"), "range": e.get("range"),
                       "cells": (e.get("cells") or [])[:12]})
        elif t in ("compare", "rule"):
            ev.append({"type": t, **{k: v for k, v in e.items() if k in ("note", "summary", "claim", "actual", "rule")}})
    return {"title": f["title"], "severity": f["severity"], "claim": f["claim"], "so_what": f["so_what"], "evidence": ev}


def _rule(f: dict, contradicted: bool) -> tuple[str, str]:
    ev = f["evidence"]
    numeric = [e for e in ev if e.get("type") in NUMERIC]
    files = {e.get("file") for e in ev if e.get("file")}
    if numeric:
        return "upheld", f"Rests on {len(numeric)} recomputed figure(s) the Guardrails reproduced."
    if len(files) >= 2:
        return "upheld", f"Supported by {len(files)} independent documents."
    if contradicted:
        return "upheld", "The seller's own statement is contradicted by the data room."
    if any(e.get("type") == "gap" for e in ev):
        return "upheld", "A documented gap: the item is missing from the data room."
    return "downgrade", "High severity rests on a single quoted source with nothing recomputed; rated Medium until corroborated."


def review(deal_id: str, run_id: str) -> dict:
    mem = get_memory()
    judged = {d["finding_id"] for d in mem.debates(deal_id) if d["kind"] == "judge"}
    todo = [f for f in mem.findings(deal_id) if f["run_id"] == run_id and f["status"] == "verified"
            and f["severity"] == "High" and f["kind"] != "gap" and f["finding_id"] not in judged]
    use_llm = llm_available()
    emit("agent_status", AGENT, status="working",
         detail=f"Cross-examining {len(todo)} High findings" + (" with the model" if use_llm else " (deterministic rules)"))
    debates = mem.debates(deal_id)
    counts = {"upheld": 0, "downgraded": 0, "rejected": 0}
    g = get_graph()
    me = agent_node(deal_id, AGENT)
    for f in todo:
        pace()
        contradicted = any(d["finding_id"] == f["finding_id"] and d["kind"] == "contradiction" for d in debates)
        verdict, reason, sev = None, "", f["severity"]
        if use_llm:
            out = ask_json(
                sop("judge") + "You are the Judge on a private equity due-diligence team. Assume this finding is WRONG or OVERSTATED "
                "and try to prove it. Check: does each quote, in its surrounding source text, really say what the claim "
                "says (watch for negations, conditions, carve-outs, wrong party, wrong period)? Do the figures in the "
                "claim appear in the evidence? Is High severity justified for a buyer? You may uphold it, downgrade it, "
                "or reject it if the evidence does not support it. You can never raise severity or change a number.",
                json.dumps(_packet(f), default=str)
                + '\nReturn {"verdict":"upheld|downgrade|reject","severity":"High|Medium|Low","reason":"one or two sentences"}')
            if out and out.get("verdict") in ("upheld", "downgrade", "reject"):
                verdict, reason = out["verdict"], str(out.get("reason") or "")[:400]
                if verdict == "downgrade":
                    s = out.get("severity")
                    sev = s if s in ("Medium", "Low") else LOWER[f["severity"]]
        if verdict is None:
            verdict, reason = _rule(f, contradicted)
            if verdict == "downgrade":
                sev = LOWER[f["severity"]]
        d = mem.add_debate(deal_id, run_id, 1, AGENT, f["owner"], f["finding_id"], "judge", reason,
                           [{"type": "judge", "verdict": verdict, "method": "model" if use_llm else "rules"}])
        if verdict == "upheld":
            mem.settle_debate(d["debate_id"], "upheld: High confirmed")
            upd = mem.update_finding(f["finding_id"], status_reason=(f["status_reason"] or "") + f" Judge: upheld. {reason}")
            counts["upheld"] += 1
        elif verdict == "downgrade":
            mem.settle_debate(d["debate_id"], f"downgraded: High to {sev}")
            upd = mem.update_finding(f["finding_id"], severity=sev,
                                     status_reason=(f["status_reason"] or "") + f" Judge: downgraded to {sev}. {reason}")
            counts["downgraded"] += 1
        else:
            mem.settle_debate(d["debate_id"], "rejected: withheld")
            upd = mem.update_finding(f["finding_id"], status="withheld",
                                     status_reason=f"Judge rejected it: {reason}")
            counts["rejected"] += 1
        mem.append_audit(deal_id, run_id, AGENT, "judge", {"finding_id": f["finding_id"], "title": f["title"]},
                         {"verdict": verdict, "severity": upd["severity"], "status": upd["status"], "reason": reason},
                         [{"file": e.get("file")} for e in f["evidence"] if e.get("file")][:6])
        finding_node(deal_id, upd)
        g.edge(me, "JUDGED", g.node(deal_id, "Finding", f["finding_id"]), verdict=verdict)
        emit("judge_verdict", AGENT, finding=upd, verdict=verdict, reason=reason)
    g.flush()
    emit("agent_status", AGENT, status="done",
         detail=f"{counts['upheld']} upheld, {counts['downgraded']} downgraded, {counts['rejected']} rejected")
    return counts
