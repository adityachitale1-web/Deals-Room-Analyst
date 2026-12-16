"""The Deal Lead's memo: merges every verified finding into one document.

Full review: an investment committee (IC) memo with a transparent deal score.
Question: a short answer memo built from the findings the sub-tasks produced
plus the ones reused from shared memory.

Every bullet carries numbered pinpoint citations (file, page or sheet and
cell range, or the SQL query and its source tables), and each memo line is
written to the context graph as a MemoLine that CITES its Finding, so any
sentence can be traced back to the agent, tool calls and document versions
behind it.
"""
from __future__ import annotations

import json

from app.agents.context import emit, pace
from app.agents.playbook import CATEGORY, OWNERS
from app.graphdb.store import get_graph
from app.llm import ask_text, llm_available
from app.memory.store import get_memory

AGENT = "deal_lead"
PENALTY = {"High": 5.0, "Medium": 2.0, "Low": 0.75}
CATEGORIES = list(CATEGORY.values())
SEV = {"High": 0, "Medium": 1, "Low": 2}

QUESTION_BANK = {
    "F-QOE-ADDBACKS": "Provide support (payroll records, signed cloud contracts) for the founder salary and cloud cost add-backs.",
    "F-QOE-OVERRIDE": "Why is Adjusted EBITDA typed into the QoE summary rather than linked, and what drives the Q3 FY27 forecast override?",
    "F-LEDGER-TIE": "Provide a full reconciliation of ledger operating expenses to the Q4 reported figure.",
    "F-AI-CAPEX": "Provide the auditor's written position on capitalising INR 14.2 cr of AI development costs.",
    "F-DEBT": "Confirm all debt and debt-like items, and the lender's position on change of control.",
    "C-CONC": "Provide revenue by customer for 3 years and the signed contracts for every top-10 customer.",
    "C-COHORT": "Explain the contraction at Crescent Media and any other top-20 customer, with current renewal status.",
    "C-CHURN": "Share the account health plan for every customer with low product adoption, and gross churn by quarter.",
    "C-TOP-RENEW": "Which top-10 customers operate on expired contracts, and what renewal terms are being negotiated?",
    "C-COC-EXPOSURE": "Which customers have been approached for change-of-control consent, and what is their position?",
    "C-GROWTH": "Bridge the 35% CAGR plan to named customers, pipeline and pricing; provide a downside case.",
    "C-AM": "What retention arrangements exist for the top account managers, and who backs up each Tier 1 account?",
    "L-COC": "List every agreement with a change-of-control right and the consent strategy for each.",
    "L-UNCAPPED": "Why were uncapped indemnities given to Atlas Telecom and VendorConnect, and is there insurance cover?",
    "L-MFN": "Has any customer received pricing that would trigger the most-favoured-customer clauses?",
    "L-EXCL": "Confirm the scope and end date of the Summit Industries exclusivity.",
    "L-EXEC-COC": "Will the CEO accept a double-trigger structure and a retention package in place of the single trigger?",
    "L-TAX": "Provide the transfer pricing order, the GST notice and advisers' views on the likely outcome.",
    "L-IPO": "Give a remediation plan and owner for each open IPO-blocking audit finding.",
    "L-BREACH": "Provide status, regulator correspondence and customer notifications for the open breaches.",
    "L-DPA": "Provide a plan and timeline to sign data processing agreements on all live contracts.",
    "L-DPA-TOP": "Which top-10 customers lack a DPA, and have any raised data-protection concerns?",
    "L-VENDOR": "Is VendorConnect still connected to production systems? Share the latest vendor risk register.",
    "L-CERT": "Share the SOC 2 and ISO 27001 scope expansion plan with dates.",
}


def score_deal(findings: list[dict]) -> tuple[int, dict, str]:
    verified = [f for f in findings if f["status"] == "verified"]
    pen = {c: 0.0 for c in CATEGORIES}
    total = 100.0
    for f in verified:
        if f["kind"] == "strength":
            total += 2
        elif f["kind"] == "risk":
            p = PENALTY.get(f["severity"], 2) * f["confidence"]
            total -= p
            pen[f["category"]] = pen.get(f["category"], 0) + p
    score = int(max(0, min(100, round(total))))
    breakdown = {c: int(max(0, round(100 - 3 * p))) for c, p in pen.items()}
    rec = "Proceed" if score >= 70 else "Proceed with conditions" if score >= 40 else "Do not proceed at the current price"
    return score, breakdown, rec


def cite(e: dict) -> str | None:
    t = e.get("type")
    if t == "sql":
        tables = ", ".join(sorted({f"{s.get('file')} ({s.get('table')})" for s in e.get("sources") or []}))
        return f"SQL over {tables}" if tables else None
    if t == "cells":
        return f"{e['file']}, sheet {e['sheet']}, cells {e['range']}"
    if t == "calc":
        return f"Calculation: {e.get('formula')} = {e.get('result')}"
    if t == "meeting":
        return f"Meeting {e.get('meeting_no')} ({e.get('meeting_title')}), {e.get('speaker')}"
    if t == "graph":
        return f"Knowledge graph: {e.get('note')}"
    if e.get("file"):
        where = f", p.{e['page']}" if e.get("page") else (f", {e['section']}" if e.get("section") else "")
        return f"{e['file']}{where}" + (f" ({e['status']})" if e.get("status") and e.get("status") not in ("final", "executed") else "")
    return None


class _Refs:
    def __init__(self):
        self.items: list[str] = []

    def add(self, f: dict) -> str:
        nums = []
        for e in f["evidence"]:
            c = cite(e)
            if not c:
                continue
            if c not in self.items:
                self.items.append(c)
            n = self.items.index(c) + 1
            if n not in nums:
                nums.append(n)
        return "".join(f"[{n}]" for n in nums[:6])


def _bullet(f: dict, refs: _Refs) -> str:
    return (f"- **{f['title']}** ({f['severity']}, confidence {int(f['confidence'] * 100)}%). {f['claim']} "
            f"*{f['so_what']}* {refs.add(f)}")


def _memo_lines_to_graph(deal_id: str, run_id: str, findings: list[dict]) -> None:
    g = get_graph()
    for i, f in enumerate(findings):
        ml = g.node(deal_id, "MemoLine", f"{run_id}:{i}", name=f["title"][:100], run_id=run_id, position=i)
        g.edge(ml, "CITES", g.node(deal_id, "Finding", f["finding_id"]))
        g.edge(g.node(deal_id, "AgentRun", run_id), "WROTE", ml)
    g.flush()


def _questions(deal_id: str, run_id: str, findings: list[dict]) -> None:
    mem = get_memory()
    for f in findings:
        q = QUESTION_BANK.get(f["check_id"])
        if q and f["status"] == "verified" and f["kind"] == "risk" and f["severity"] in ("High", "Medium"):
            mem.add_question(deal_id, run_id, {"question": q, "category": f["category"], "priority": f["severity"],
                                               "owner": f["owner"], "source": "finding", "linked_id": f["finding_id"]})


def write_memo(deal_id: str, run_id: str, triage: dict | None) -> dict:
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Merging findings into the IC memo")
    deal = mem.get_deal(deal_id) or {}
    findings = [f for f in mem.findings(deal_id) if f["run_id"] == run_id]
    _questions(deal_id, run_id, findings)
    score, breakdown, rec = score_deal(findings)
    verified = [f for f in findings if f["status"] == "verified"]
    risks = sorted([f for f in verified if f["kind"] == "risk"], key=lambda f: (SEV[f["severity"]], -f["confidence"]))
    highs = [f for f in risks if f["severity"] == "High"]
    others = [f for f in risks if f["severity"] != "High"]
    strengths = [f for f in verified if f["kind"] == "strength"]
    observations = [f for f in verified if f["kind"] in ("observation", "gap")]
    withheld = [f for f in findings if f["status"] == "withheld"]
    discs = mem.discrepancies(deal_id)
    questions = mem.questions(deal_id)
    refs = _Refs()

    summary = (f"The team reviewed {deal.get('target', 'the target')} and verified {len(verified)} findings ({len(highs)} high "
               f"severity). Management's claims differ from the data room in {len(discs)} places. The deal scores {score}/100, "
               f"so the recommendation is **{rec}**.")
    if llm_available():
        llm = ask_text(
            "You are an associate at a private equity fund writing the executive summary of an IC memo. One paragraph of "
            "4 to 5 plain-English sentences for readers new to private equity. Use only the facts given; add no numbers.",
            json.dumps({"target": deal.get("target"), "score": score, "recommendation": rec,
                        "high_risks": [f["title"] + ": " + f["claim"] for f in highs],
                        "discrepancies": [d["summary"] for d in discs], "strengths": [f["claim"] for f in strengths]}))
        if llm:
            summary = llm.strip()

    missing = (triage or {}).get("missing", [])
    lines = [
        f"# Investment Committee memo: {deal.get('target', '')}", "",
        f"**Recommendation: {rec}**  |  **Deal score: {score}/100**", "",
        f"*Mandate:* {deal.get('mandate', '')}", "",
        "## Executive summary", summary, "",
        "## Score by workstream", *[f"- {c}: {v}/100" for c, v in breakdown.items()], "",
        "## Key risks (high severity)", *([_bullet(f, refs) for f in highs] or ["- None verified."]), "",
        "## Other risks", *([_bullet(f, refs) for f in others] or ["- None."]), "",
        "## Strengths", *([f"- **{f['title']}**. {f['claim']} {refs.add(f)}" for f in strengths] or ["- None recorded."]), "",
    ]
    if observations:
        lines += ["## Observations and gaps", *[f"- {f['title']}. {f['claim']} {refs.add(f)}" for f in observations], ""]
    lines += [
        "## Where management's story differs from the data",
        *([f"- {d['summary']}" for d in discs] or ["- No discrepancies found."]), "",
        "## Data room gaps", *([f"- Not found in VDR: {m}" for m in missing] or ["- None."]), "",
        f"## Questions for management ({len(questions)} in the Q&A tracker)",
        *[f"{i}. {q['question']}" for i, q in enumerate(sorted(questions, key=lambda q: SEV.get(q["priority"], 3))[:15], 1)], "",
        "## Withheld by the guardrails", *([f"- ~~{f['title']}~~: {f['status_reason']}" for f in withheld] or ["- None."]), "",
        "## Sources", *[f"[{i}] {c}" for i, c in enumerate(refs.items, 1)], "",
        "## How this memo was produced",
        f"Six agents worked the deal. The Data Room Librarian filed {((triage or {}).get('documents') or 0)} documents and checked "
        f"the request list; the Deal Lead planned {len([w for w in mem.work_items(deal_id) if w['run_id'] == run_id])} sub-tasks; "
        f"the {', '.join(OWNERS.values())} worked them in parallel through audited tools; the Red Team tested management's "
        f"claims and raised {len([d for d in mem.debates(deal_id) if d['run_id'] == run_id])} challenges; and the guardrails "
        "re-ran every query and checked every citation before anything reached this memo.",
    ]
    md = "\n".join(lines)
    pace()
    _memo_lines_to_graph(deal_id, run_id, highs + others + strengths)
    mem.save_memo(deal_id, run_id, md, score, rec, breakdown, [q["question"] for q in questions])
    out = {"markdown": md, "score": score, "recommendation": rec, "breakdown": breakdown, "questions": len(questions)}
    emit("memo", AGENT, **out)
    emit("agent_status", AGENT, status="done", detail=f"Memo ready: {rec}, score {score}/100")
    emit("decision", AGENT, score=score, recommendation=rec,
         message=f"Recommendation: {rec}. Deal score {score}/100 from {len(verified)} verified findings.")
    return out


def write_answer(deal_id: str, run_id: str, question: str, reused: list[str]) -> dict:
    """Question mode: one short memo answering the question, from new and reused findings."""
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Merging the specialists' answers")
    new = [f for f in mem.findings(deal_id) if f["run_id"] == run_id]
    old = [mem.get_finding(i) for i in reused]
    shown = sorted([f for f in new + old if f and f["status"] == "verified"],
                   key=lambda f: (f["kind"] == "gap", SEV[f["severity"]], -f["confidence"]))
    withheld = [f for f in new if f["status"] == "withheld"]
    ids = {f["finding_id"] for f in shown}
    discs = [d for d in mem.discrepancies(deal_id) if d["finding_id"] in ids]
    refs = _Refs()
    lead = (f"The team looked at this through {len({f['owner'] for f in shown})} specialists"
            + (f", reusing {len(reused)} verified findings from shared memory" if reused else "") + ".")
    if llm_available() and shown:
        llm = ask_text(
            "You are the Deal Lead answering a question from the deal team. Answer in 3 to 5 plain-English sentences using "
            "ONLY the findings given; add no numbers that are not in them.",
            json.dumps({"question": question, "findings": [{"title": f["title"], "claim": f["claim"]} for f in shown],
                        "discrepancies": [d["summary"] for d in discs]}))
        if llm:
            lead = llm.strip()
    lines = [f"## {question}", "", lead, ""]
    for owner, label in OWNERS.items():
        mine = [f for f in shown if f["owner"] == owner]
        if mine:
            lines += [f"### {label}", *[_bullet(f, refs) for f in mine], ""]
    if discs:
        lines += ["### Where management's story differs", *[f"- {d['summary']}" for d in discs], ""]
    if withheld:
        lines += ["### Withheld by the guardrails", *[f"- {f['title']}: {f['status_reason']}" for f in withheld], ""]
    if not shown:
        lines += ["Not found in VDR: nothing in the data room answers this. The question is in the Q&A tracker for the seller.", ""]
    lines += ["### Sources", *[f"[{i}] {c}" for i, c in enumerate(refs.items, 1)]]
    md = "\n".join(lines)
    _memo_lines_to_graph(deal_id, run_id, shown)
    citations = [{"type": "finding", "finding_id": f["finding_id"], "title": f["title"], "severity": f["severity"]} for f in shown]
    mem.add_timeline(deal_id, "answer", md, speaker="Deal Lead", meta={"citations": citations, "run_id": run_id})
    out = {"answer": md, "citations": citations, "new_findings": [f for f in new if f["status"] == "verified"],
           "reused": reused, "route": "team"}
    emit("answer", AGENT, **out)
    emit("agent_status", AGENT, status="done", detail=f"Answer ready from {len(shown)} findings")
    return out
