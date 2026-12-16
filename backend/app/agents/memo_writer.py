"""Memo Writer: drafts the investment committee (IC) memo from verified findings,
computes the deal score and writes the questions for management.

The score is transparent on purpose: start at 100, subtract a penalty per
verified risk weighted by the Verifier's confidence, add a little for
strengths. Every point can be traced to a finding on the board.
"""
from __future__ import annotations

import json

from app.agents.context import emit, pace
from app.agents.playbook import OWNERS
from app.llm import ask_text, llm_available
from app.memory.store import get_memory

AGENT = "memo_writer"
PENALTY = {"High": 5.0, "Medium": 2.0, "Low": 0.75}
CATEGORIES = ["Financial", "Commercial", "Risk & Compliance", "People & Operations"]

QUESTION_BANK = {
    "C-CONC": "Provide revenue by customer for the last 3 years and the signed contracts for the top 10 customers.",
    "C-TOP-RENEW": "Which of the top 10 customers are operating on expired contracts, and what renewal terms are being negotiated?",
    "C-CHURN": "Share the account health plan for every customer with low product adoption, and gross churn by quarter.",
    "C-AM": "What retention arrangements exist for the top three account managers, and who is the named backup on each Tier 1 account?",
    "C-RENEW": "List every renewal in the next 12 months with expected pricing and risk rating.",
    "C-TFC": "Why do 26 live contracts allow termination for convenience, and has any customer used it?",
    "F-REV-MIX": "Reconcile the 78% subscription share in the DRHP to the 72.3% in the ledger and Q4 report.",
    "F-LEDGER-TIE": "Provide a full reconciliation of ledger operating expenses to the Q4 reported figure.",
    "F-AI-CAPEX": "Provide Deloitte's written position on capitalising INR 14.2 cr of AI development costs.",
    "F-CAPEX": "Share the business case and expected payback for the Singapore data centre.",
    "R-IPO": "Give a remediation plan and owner for each open IPO-blocking audit finding.",
    "R-REPEAT": "Why did 13 audit findings recur, and what root-cause fixes are in place?",
    "R-BREACH": "Provide status, regulator correspondence and customer notifications for the open breaches.",
    "R-VENDOR": "Is VendorConnect still connected to production systems? Share the latest vendor risk register.",
    "R-DPA": "Provide a plan and timeline to sign data processing agreements on all live contracts.",
    "R-DPA-TOP": "Which top-10 customers lack a DPA, and have any raised data-protection concerns?",
    "R-CERT": "Share the SOC 2 and ISO 27001 scope expansion plan with dates.",
    "P-BURN": "What is the on-call staffing plan for critical services, and what is engineer attrition in SRE teams?",
    "P-ATTR": "Provide attrition by department and level for the last 8 quarters.",
}


def score_deal(findings: list[dict]) -> tuple[int, dict, str]:
    verified = [f for f in findings if f["status"] == "verified"]
    cat_pen = {c: 0.0 for c in CATEGORIES}
    total = 100.0
    for f in verified:
        if f["kind"] == "strength":
            total += 2
            continue
        if f["kind"] not in ("risk",):
            continue
        p = PENALTY.get(f["severity"], 2) * f["confidence"]
        total -= p
        cat_pen[f["category"]] = cat_pen.get(f["category"], 0) + p
    score = int(max(0, min(100, round(total))))
    breakdown = {c: int(max(0, round(100 - 4 * pen))) for c, pen in cat_pen.items()}
    if score >= 70:
        rec = "Proceed"
    elif score >= 40:
        rec = "Proceed with conditions"
    else:
        rec = "Do not proceed at the current price"
    return score, breakdown, rec


def _questions(findings: list[dict], debates: list[dict], missing_docs: list[str]) -> list[dict]:
    qs = []
    for f in findings:
        if f["status"] == "verified" and f["kind"] == "risk" and f["severity"] in ("High", "Medium"):
            q = QUESTION_BANK.get(f["check_id"])
            if q:
                qs.append({"question": q, "finding_id": f["finding_id"], "owner": f["owner"], "severity": f["severity"]})
    for d in debates:
        if d["kind"] == "question":
            qs.append({"question": d["message"], "finding_id": d["finding_id"], "owner": "red_team", "severity": "Medium"})
    for m in missing_docs:
        qs.append({"question": f"Please add to the data room: {m}.", "finding_id": None, "owner": "intake", "severity": "Low"})
    order = {"High": 0, "Medium": 1, "Low": 2}
    return sorted(qs, key=lambda q: order.get(q["severity"], 3))


def _bullet(f: dict) -> str:
    return f"- **{f['title']}** ({f['severity']}, confidence {int(f['confidence'] * 100)}%). {f['claim']} *{f['so_what']}*"


def write_memo(deal_id: str, run_id: str, intake: dict | None) -> dict:
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Drafting the IC memo")
    deal = mem.get_deal(deal_id) or {}
    findings = [f for f in mem.findings(deal_id) if f["run_id"] == run_id]
    debates = [d for d in mem.debates(deal_id) if d["run_id"] == run_id]
    score, breakdown, rec = score_deal(findings)
    verified = [f for f in findings if f["status"] == "verified"]
    risks = sorted([f for f in verified if f["kind"] == "risk"], key=lambda f: ({"High": 0, "Medium": 1, "Low": 2}[f["severity"]], -f["confidence"]))
    highs = [f for f in risks if f["severity"] == "High"]
    others = [f for f in risks if f["severity"] != "High"]
    strengths = [f for f in verified if f["kind"] == "strength"]
    observations = [f for f in verified if f["kind"] == "observation"]
    dropped = [f for f in findings if f["status"] == "dropped"]
    contradictions = [d for d in debates if d["kind"] == "contradiction"]
    questions = _questions(findings, debates, (intake or {}).get("missing", []))

    summary = (f"The team reviewed {deal.get('target', 'the target')} against the mandate and verified {len(verified)} findings "
               f"({len(highs)} high severity). Management's account differs from the data in {len(contradictions)} places. "
               f"The deal scores {score}/100, so the recommendation is **{rec}**.")
    if llm_available():
        llm = ask_text(
            "You are an associate at a private equity fund writing the executive summary of an IC memo. Write one "
            "paragraph of 4 to 5 plain-English sentences for readers new to private equity. Use only the facts given.",
            json.dumps({"target": deal.get("target"), "mandate": deal.get("mandate"), "score": score, "recommendation": rec,
                        "high_risks": [f["title"] + ": " + f["claim"] for f in highs],
                        "strengths": [f["claim"] for f in strengths],
                        "contradictions": [d["message"] for d in contradictions]}),
        )
        if llm:
            summary = llm.strip()

    lines = [
        f"# Investment Committee memo: {deal.get('target', '')}",
        "",
        f"**Recommendation: {rec}**  |  **Deal score: {score}/100**",
        "",
        f"*Mandate:* {deal.get('mandate', '')}",
        "",
        "## Executive summary",
        summary,
        "",
        "## Score by workstream",
        *[f"- {c}: {v}/100" for c, v in breakdown.items()],
        "",
        "## Key risks (high severity)",
        *([_bullet(f) for f in highs] or ["- None verified."]),
        "",
        "## Other risks",
        *([_bullet(f) for f in others] or ["- None."]),
        "",
        "## Strengths",
        *([f"- **{f['title']}**. {f['claim']}" for f in strengths] or ["- None recorded."]),
        "",
    ]
    if observations:
        lines += ["## Observations", *[f"- {f['title']}. {f['claim']}" for f in observations], ""]
    lines += [
        "## Where management's story differs from the data",
        *([f"- {d['message']}" for d in contradictions] or ["- No contradictions found."]),
        "",
        "## Questions for management",
        *[f"{i}. {q['question']}" for i, q in enumerate(questions, 1)],
        "",
        "## Findings the Verifier dropped",
        *([f"- ~~{f['title']}~~: {f['status_reason']}" for f in dropped] or ["- None."]),
        "",
        "## How this memo was produced",
        f"Nine agents worked the deal: a Deal Lead planned {len(mem.work_items(deal_id))} work items, an Intake Analyst mapped the "
        f"data room, the {', '.join(OWNERS.values())} analysed it in parallel, the Red Team raised {len(debates)} challenges, "
        "and the Verifier re-ran every query before anything reached this memo.",
    ]
    md = "\n".join(lines)
    pace()
    mem.save_memo(deal_id, run_id, md, score, rec, breakdown, questions)
    out = {"markdown": md, "score": score, "recommendation": rec, "breakdown": breakdown, "questions": questions}
    emit("memo", AGENT, **out)
    emit("agent_status", AGENT, status="done", detail=f"Memo ready: {rec}, score {score}/100")
    emit("decision", "deal_lead", score=score, recommendation=rec,
         message=f"Recommendation: {rec}. Deal score {score}/100 based on {len(verified)} verified findings.")
    return out
