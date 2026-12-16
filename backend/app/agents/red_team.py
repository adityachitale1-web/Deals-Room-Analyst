"""Red Team / Skeptic: challenges optimistic claims before the user sees them.

Each review round it:
  1. extracts management's claims (the CIM deck, the draft prospectus, the
     Q4 report and what was said in meetings) as facts in the fact store.
     The store compares each claim with what the data room shows and logs a
     discrepancy automatically; the Red Team then attaches it to the
     specialist's finding, raises severity, and the question for management
     is already in the Q&A tracker;
  2. tests qualitative statements ("Deloitte has agreed", "no customer data
     of significance was lost") against footnotes, minutes and schedules;
  3. sends findings that rest on a single document back for rework (loop 1);
  4. raises missed angles for the Deal Lead's gap loop (loop 2).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.agents.context import emit, pace
from app.agents.toolbelt import ToolBelt, belt, ev_doc
from app.agents.trace import challenge_node
from app.graphdb.store import get_graph
from app.llm import ask_json, llm_available
from app.memory.facts import record_fact
from app.memory.history import search_deal_history
from app.memory.store import get_memory

AGENT = "red_team"
CIM = "Management_Presentation_CIM.pdf"
DRHP = "TechNova_DRHP_Draft.pdf"
Q4 = "TechNova_Q4_Financial_Report.pdf"


@dataclass
class Claim:
    id: str
    source: str                 # "doc" or "meeting"
    where: str                  # file name, or a search query over meeting history
    pattern: str                # regex; group 1 is the number when there is one
    key: str | None = None      # fact key for numeric claims
    label: str = ""
    unit: str = ""
    value: float | None = None  # fixed value when the claim has no number ("zero debt")
    target: str = ""            # check_id of the finding this claim is about
    message: str = ""           # qualitative claims: the challenge, {metric} placeholders allowed
    evidence: tuple[str, str] | None = None   # qualitative: (file, regex) of the contradicting record


NUMERIC: list[Claim] = [
    Claim("cim-top10", "doc", CIM, r"top 10 customers are only (\d+)%", "top10_customer_share_pct", "Top 10 customer share", "%", target="C-CONC"),
    Claim("drhp-top10", "doc", DRHP, r"top 10 customers contributed approximately (\d+)%", "top10_customer_share_pct", "Top 10 customer share", "%", target="C-CONC"),
    Claim("m1-top10", "meeting", "top 10 customers revenue diversified", r"top 10 customers are only around (\d+)%", "top10_customer_share_pct", "Top 10 customer share", "%", target="C-CONC"),
    Claim("drhp-sub", "doc", DRHP, r"Subscription revenue contributed (\d+)%", "subscription_share_pct", "Subscription share of revenue", "%", target="F-REV-MIX"),
    Claim("m1-sub", "meeting", "subscription recurring revenue", r"Subscription is about (\d+)%", "subscription_share_pct", "Subscription share of revenue", "%", target="F-REV-MIX"),
    Claim("cim-nrr", "doc", CIM, r"Net revenue retention of (\d+)%", "nrr_pct", "Net revenue retention", "%", target="F-NRR"),
    Claim("q4-nrr", "doc", Q4, r"Net Revenue Retention Rate was ([\d.]+)%", "nrr_pct", "Net revenue retention", "%", target="F-NRR"),
    Claim("cim-debt", "doc", CIM, r"Zero long-term debt", "long_term_debt_cr", "Long-term debt", " cr", value=0.0, target="F-DEBT"),
    Claim("drhp-debt", "doc", DRHP, r"zero long-term debt", "long_term_debt_cr", "Long-term debt", " cr", value=0.0, target="F-DEBT"),
    Claim("cim-ebitda", "doc", CIM, r"Adjusted EBITDA of INR (\d+)", "adjusted_ebitda_cr", "Adjusted EBITDA FY2025-26", " cr", target="F-QOE-ADDBACKS"),
    Claim("cim-contraction", "doc", CIM, r"No top-20 customer has contracted by more than (\d+)%", "max_top20_contraction_pct",
          "Largest contraction of a top-20 customer", "%", target="C-COHORT"),
    Claim("m1-audit", "meeting", "critical audit items closed", r"All critical audit items[^.]*closed", "open_ipo_blockers",
          "Open IPO-blocking audit findings", "", value=0.0, target="L-IPO"),
]

QUALITATIVE: list[Claim] = [
    Claim("m1-churn", "meeting", "churn low lost customers", r"churn is under (\d+)%", target="C-CHURN",
          message="Management describes gross churn as under {g1}%, but {arr_at_risk_pct}% of ARR sits with customers "
                  "whose product usage is flashing churn warnings, and the cohort data shows a top account down 31%."),
    Claim("m2-capex", "meeting", "capitalised AI development Deloitte", r"Deloitte has agreed", target="F-AI-CAPEX",
          message="The CFO said Deloitte has agreed the capitalisation, but the Q4 board minutes record the auditors' "
                  "observation as still being discussed with management.",
          evidence=("TechNova_Board_Minutes_Q4.pdf", r"capitali[sz]ation treatment")),
    Claim("m2-am", "meeting", "dependent account managers relationships", r"Not at all", target="C-AM",
          message="The CFO says there is no dependence on individual account managers, but one person manages "
                  "{top_am_pct}% of ARR."),
    Claim("m1-breach", "meeting", "security incident customer data lost", r"no customer data of any significance", target="L-BREACH",
          message="Management says no customer data of significance was lost, but the incident report records about 2.3 GB "
                  "transferred to an external IP address, and breaches are still open.",
          evidence=("TechNova_Security_Incident_Report.pdf", r"2\.3 ?GB")),
]

# If finding A exists, the plan should also have covered B.
MISSED_ANGLES: list[tuple[str, str, str]] = [
    ("C-CONC", "C-TOP-RENEW",
     "Concentration is high, but nobody checked whether those top 10 customers are actually under contract. Check their renewal status."),
    ("L-DPA", "L-DPA-TOP",
     "Missing data agreements are flagged in aggregate. Are any of the top 10 customers among them? That changes the size of the risk."),
    ("L-COC", "C-COC-EXPOSURE",
     "Legal found change-of-control clauses. How much ARR do they put at risk? Query the knowledge graph for the customers behind them."),
]

RANK = {"Low": 0, "Medium": 1, "High": 2}


def _finding_for(deal_id: str, check_id: str) -> dict | None:
    fs = [f for f in get_memory().findings(deal_id) if f["check_id"] == check_id and f["status"] != "dropped"]
    return fs[-1] if fs else None


def _locate(deal_id: str, c: Claim) -> tuple[re.Match, dict] | None:
    rx = re.compile(c.pattern, re.I)
    if c.source == "doc":
        hit = belt().find(c.where, c.pattern)
        if hit:
            return rx.search(hit["quote"]), {**hit, "note": "Seller's claim"}
        return None
    for h in search_deal_history(deal_id, c.where, k=8):
        m = rx.search(h["text"])
        if m:
            belt()._log("search_deal_history", {"query": c.where}, {"hit": h["speaker"]}, [])
            return m, {"type": "meeting", "note": "Management statement", "meeting_no": h["meeting_no"],
                       "meeting_title": h["meeting_title"], "speaker": h["speaker"], "quote": h["text"],
                       "date": (h.get("meta") or {}).get("date")}
    return None


def _who(ev: dict) -> str:
    if ev.get("type") == "meeting":
        return f"management (meeting {ev['meeting_no']}, {ev['speaker'].split(' (')[0]})"
    names = {CIM: "management deck (CIM)", DRHP: "draft prospectus (DRHP)", Q4: "Q4 management report"}
    return names.get(ev.get("file"), ev.get("file", "seller"))


def extract_claims(deal_id: str, run_id: str) -> int:
    """Record every numeric claim as a fact. Discrepancies are raised by the fact store."""
    if any(f["kind"] == "claim" and f["agent"] == AGENT for f in get_memory().facts(deal_id)):
        return 0  # already extracted for this deal; the fact store keeps comparing new data against them
    n = 0
    for c in NUMERIC:
        loc = _locate(deal_id, c)
        if not loc or not loc[0]:
            continue
        m, ev = loc
        value = c.value if c.value is not None else float(m.group(1))
        f = _finding_for(deal_id, c.target)
        src = {k: ev.get(k) for k in ("type", "file", "path", "page", "bbox", "quote", "meeting_no", "speaker", "date") if ev.get(k) is not None}
        record_fact(deal_id, run_id, key=c.key, label=c.label, value=value, unit=c.unit, kind="claim",
                    asserted_by=_who(ev), agent=AGENT, source=src, finding_id=f["finding_id"] if f else None)
        n += 1
    return n


def _challenge(deal_id: str, run_id: str, round_no: int, f: dict, kind: str, message: str, evidence: list[dict],
               severity: str | None = None, outcome: str | None = None) -> dict:
    mem = get_memory()
    d = mem.add_debate(deal_id, run_id, round_no, AGENT, f["owner"], f["finding_id"], kind, message, evidence)
    changes = {"evidence": f["evidence"] + evidence}
    if severity and RANK[severity] > RANK.get(f["severity"], 0):
        changes["severity"] = severity
    upd = mem.update_finding(f["finding_id"], **changes)
    outcome = outcome or (f"upheld: severity raised to {upd['severity']}" if "severity" in changes else "upheld: contradiction recorded")
    mem.settle_debate(d["debate_id"], outcome)
    d = {**d, "outcome": outcome}
    challenge_node(deal_id, d)
    emit("challenge", AGENT, debate=d, finding=upd)
    return d


def attach_discrepancies(deal_id: str, run_id: str, round_no: int) -> int:
    """Every open discrepancy becomes a challenge on the finding it concerns."""
    mem = get_memory()
    facts = {f["fact_id"]: f for f in mem.facts(deal_id)}
    challenged = {e.get("disc_id") for d in mem.debates(deal_id) for e in d["evidence"] if e.get("disc_id")}
    target_for_key = {c.key: c.target for c in NUMERIC}
    n = 0
    for disc in mem.discrepancies(deal_id):
        if disc["disc_id"] in challenged or disc["status"] != "open":
            continue
        f = mem.get_finding(disc["finding_id"]) if disc["finding_id"] else None
        if not f or f["status"] == "dropped":
            f = _finding_for(deal_id, target_for_key.get(disc["key"], ""))
        if not f:
            continue
        mem.update_discrepancy(disc["disc_id"], finding_id=f["finding_id"])
        a, b = facts.get(disc["fact_a"]), facts.get(disc["fact_b"])
        claim_src = (a or {}).get("source") or {}
        evidence = [{**claim_src, "note": f"Seller's claim ({(a or {}).get('asserted_by', '')})", "disc_id": disc["disc_id"]},
                    {"type": "compare", "label": disc["label"], "claimed": disc["value_a"], "actual": disc["value_b"],
                     "unit": disc["unit"], "claimed_by": (a or {}).get("asserted_by"), "actual_from": (b or {}).get("asserted_by"),
                     "disc_id": disc["disc_id"]}]
        _challenge(deal_id, run_id, round_no, f, "contradiction", disc["summary"], evidence, severity=disc["severity"])
        n += 1
    return n


def test_qualitative(deal_id: str, run_id: str, round_no: int) -> int:
    mem = get_memory()
    done = {d["key"] for d in mem.discrepancies(deal_id)}
    n = 0
    for c in QUALITATIVE:
        if f"qualitative:{c.id}" in done:
            continue
        f = _finding_for(deal_id, c.target)
        if not f:
            continue
        loc = _locate(deal_id, c)
        if not loc or not loc[0]:
            continue
        m, ev = loc
        fmt = {k: v for k, v in (f["metric"] or {}).items()}
        fmt["g1"] = m.group(1) if m.groups() else ""
        try:
            message = c.message.format(**fmt)
        except (KeyError, IndexError):
            continue
        record = ev_doc(c.evidence[0], c.evidence[1], "What the record shows") if c.evidence else None
        disc = mem.add_discrepancy(deal_id, run_id, {"key": f"qualitative:{c.id}", "label": f["title"], "unit": "",
                                                     "severity": "High" if c.evidence else "Medium", "summary": message,
                                                     "finding_id": f["finding_id"]})
        q = mem.add_question(deal_id, run_id, {"question": f"Please reconcile: {message}", "category": "Discrepancy",
                                               "priority": disc["severity"], "owner": AGENT, "source": "discrepancy",
                                               "linked_id": disc["disc_id"]})
        mem.update_discrepancy(disc["disc_id"], question_id=q["question_id"])
        g = get_graph()
        issue = g.node(deal_id, "Issue", disc["disc_id"], name=f"Discrepancy: {f['title'][:60]}", severity=disc["severity"],
                       summary=message)
        g.edge(issue, "ABOUT", g.node(deal_id, "Finding", f["finding_id"]))
        g.edge(g.node(deal_id, "Company", "target", name="TechNova Inc."), "HAS_ISSUE", issue)
        emit("discrepancy", AGENT, discrepancy={**disc, "question_id": q["question_id"]}, question=q)
        _challenge(deal_id, run_id, round_no, f, "contradiction", message,
                   [{**ev, "disc_id": disc["disc_id"]}] + ([record] if record else []),
                   severity="High" if c.evidence else None)
        n += 1
    return n


def review(deal_id: str, run_id: str, round_no: int, can_rework: bool) -> dict:
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail=f"Challenging findings (round {round_no})")
    with ToolBelt(deal_id, run_id, AGENT):
        # 1. Settle weak-evidence challenges that were answered by rework.
        for d in mem.debates(deal_id):
            if d["kind"] == "weak_evidence" and d["outcome"] == "pending" and d["run_id"] == run_id:
                f = mem.get_finding(d["finding_id"])
                if f and f["rework_count"] > 0:
                    files = {e.get("file") for e in f["evidence"] if e.get("file")}
                    outcome = "resolved: independent second source added" if len(files) > 1 else "unresolved: no second source found"
                    mem.settle_debate(d["debate_id"], outcome)
                    challenge_node(deal_id, {**d, "outcome": outcome})
                    emit("debate_settled", AGENT, debate_id=d["debate_id"], outcome=outcome, finding_id=f["finding_id"])

        # 2. Management's claims vs the data.
        n_claims = extract_claims(deal_id, run_id)
        pace()
        n_contra = attach_discrepancies(deal_id, run_id, round_no) + test_qualitative(deal_id, run_id, round_no)

        drafts = [f for f in mem.findings(deal_id) if f["run_id"] == run_id and not f["rt_reviewed"]]
        by_check = {f["check_id"]: f for f in mem.findings(deal_id) if f["status"] != "dropped"}
        rework: dict[str, list[str]] = {}
        missed: list[dict] = []
        for f in drafts:
            pace()
            emit("reviewing", AGENT, finding_id=f["finding_id"], title=f["title"])
            cur = mem.get_finding(f["finding_id"])
            files = {e.get("file") for e in cur["evidence"] if e.get("file")}
            has_data = any(e.get("type") in ("sql", "cells", "graph") for e in cur["evidence"])
            if not has_data and len(files) < 2 and cur["kind"] == "risk" and cur["severity"] in ("High", "Medium"):
                d = mem.add_debate(deal_id, run_id, round_no, AGENT, cur["owner"], cur["finding_id"], "weak_evidence",
                                   f"\"{cur['title']}\" rests on a single document. Find an independent second source before this goes to IC.")
                if can_rework:
                    rework.setdefault(cur["owner"], []).append(cur["finding_id"])
                else:
                    mem.settle_debate(d["debate_id"], "unresolved: rework limit reached")
                    d = {**d, "outcome": "unresolved: rework limit reached"}
                challenge_node(deal_id, d)
                emit("challenge", AGENT, debate=d, finding=cur)
            mem.update_finding(f["finding_id"], rt_reviewed=True)

        # 3. Missed angles for the Deal Lead's gap loop.
        raised = {e.get("check_id") for d in mem.debates(deal_id) if d["run_id"] == run_id and d["kind"] == "missed_angle"
                  for e in d["evidence"]}
        for trigger, follow, message in MISSED_ANGLES:
            if trigger in by_check and follow not in by_check and follow not in raised:
                t = by_check[trigger]
                d = mem.add_debate(deal_id, run_id, round_no, AGENT, t["owner"], t["finding_id"], "missed_angle", message,
                                   [{"type": "follow_up", "check_id": follow}])
                challenge_node(deal_id, d)
                missed.append({"check_id": follow, "debate_id": d["debate_id"]})
                emit("challenge", AGENT, debate=d)

        if llm_available() and drafts:
            _llm_challenges(deal_id, run_id, round_no, drafts)
    get_graph().flush()
    n_rework = sum(len(v) for v in rework.values())
    emit("agent_status", AGENT, status="done",
         detail=(f"{n_claims} seller claims extracted, " if n_claims else "") + f"{n_contra} contradictions logged; {n_rework} sent back for rework, {len(missed)} gaps raised")
    return {"rework": rework, "missed": missed}


def _llm_challenges(deal_id: str, run_id: str, round_no: int, drafts: list[dict]) -> None:
    mem = get_memory()
    payload = [{"id": f["finding_id"], "owner": f["owner"], "title": f["title"], "claim": f["claim"]} for f in drafts]
    out = ask_json(
        "You are the Red Team on a private equity deal: a skeptical partner. Read the draft findings and raise at most 2 "
        "sharp questions an investment committee member would ask that the findings do not already answer. Be specific.",
        json.dumps({"findings": payload}) + '\nReturn {"challenges":[{"finding_id":..., "message":...}]}')
    for ch in (out or {}).get("challenges", [])[:2]:
        f = mem.get_finding(ch.get("finding_id") or "") if ch.get("finding_id") else None
        if not f or not ch.get("message"):
            continue
        d = mem.add_debate(deal_id, run_id, round_no, AGENT, f["owner"], f["finding_id"], "question", ch["message"][:500])
        mem.settle_debate(d["debate_id"], "noted: added to the Q&A tracker")
        mem.add_question(deal_id, run_id, {"question": ch["message"][:500], "category": "Red Team", "priority": "Medium",
                                           "owner": AGENT, "source": "red_team", "linked_id": f["finding_id"]})
        challenge_node(deal_id, {**d, "outcome": "noted"})
        emit("challenge", AGENT, debate={**d, "outcome": "noted: added to the Q&A tracker"})
