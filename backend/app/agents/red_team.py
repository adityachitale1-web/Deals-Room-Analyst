"""Red Team: the skeptical partner.

Reviews every draft finding and raises three kinds of challenge:

  contradiction   the seller's own documents or meetings say something the
                  data does not support. The finding is upgraded and the
                  contradiction goes into the memo.
  weak_evidence   the finding rests on a single document. It goes back to the
                  specialist for rework (capped at N rounds).
  missed_angle    something the plan did not cover. The Deal Lead decides
                  whether to add it to the plan (the second feedback loop).

It uses `search_deal_history` to compare management's statements in meetings
with the numbers, and the debate log so it never repeats a settled argument.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

from app.agents.context import emit, pace
from app.llm import ask_json, llm_available
from app.memory.history import search_deal_history
from app.memory.store import get_memory
from app.tools.docs import find_sentence

AGENT = "red_team"


@dataclass
class Claim:
    id: str
    target: str               # check_id of the finding this claim is tested against
    source: str               # "doc" or "meeting"
    where: str                # doc filename, or search query for the meeting history
    pattern: str              # regex locating the claim (group 1 = claimed number if any)
    judge: Callable[[dict, re.Match], tuple[str, dict] | None]


def _num(m: re.Match) -> float | None:
    try:
        return float(m.group(1))
    except (IndexError, TypeError, ValueError):
        return None


def _conc(f: dict, m: re.Match):
    claimed, actual = _num(m), f["metric"].get("top10_pct")
    if claimed is not None and actual is not None and actual - claimed >= 3:
        return (f"Seller says the top 10 customers are about {claimed:g}% of revenue, but the customer list puts them at "
                f"{actual}% of ARR, {round(actual - claimed, 1)} points higher.",
                {"severity": "High", "compare": {"label": "Top 10 customers, % of revenue", "claimed": claimed, "actual": actual}})
    return None


def _sub_mix(f: dict, m: re.Match):
    claimed, actual = _num(m), f["metric"].get("subscription_pct")
    if claimed is not None and actual is not None and claimed - actual >= 2:
        return (f"Seller claims subscription is {claimed:g}% of revenue; the ledger and the Q4 report both show {actual}%. "
                "The recurring share is overstated.",
                {"severity": "Medium", "compare": {"label": "Subscription, % of revenue", "claimed": claimed, "actual": actual},
                 "title": f"Recurring revenue overstated: {claimed:g}% claimed vs {actual}% actual"})
    return None


def _audit(f: dict, m: re.Match):
    n = f["metric"].get("open_blockers", 0)
    if n:
        return (f"Seller says \"{m.group(0).strip()}\", yet {n} IPO-blocking audit findings are still in progress.", {})
    return None


def _churn(f: dict, m: re.Match):
    return (f"Management describes churn as under {m.group(1)}%, but {f['metric'].get('arr_at_risk_pct')}% of ARR sits with "
            f"customers whose product usage is flashing churn warnings. Past churn understates future churn.",
            {"compare": {"label": "Churn claimed vs ARR at churn risk, %", "claimed": float(m.group(1)),
                         "actual": f["metric"].get("arr_at_risk_pct")}})


def _capex_audit(f: dict, m: re.Match):
    return ("The CFO said Deloitte has agreed the accounting treatment, but the board minutes record it as still being "
            "discussed with management. Management's account conflicts with the record.", {"severity": "High"})


def _am(f: dict, m: re.Match):
    return (f"The CFO says there is no dependence on individual account managers, but one person manages "
            f"{f['metric'].get('top_am_pct')}% of ARR.", {})


def _oncall(f: dict, m: re.Match):
    return (f"Management says on-call engineers are well supported; {f['metric'].get('engineers_at_risk')} show sustained "
            f"burnout risk and {f['metric'].get('oncall_engineers')} engineers carry {f['metric'].get('services')} critical services.", {})


def _breach(f: dict, m: re.Match):
    return ("Management says no customer data of significance was lost, but the incident report records 2.3 GB "
            "exfiltrated from 847 customer accounts, and breaches are still open.", {})


CLAIMS: list[Claim] = [
    Claim("drhp-concentration", "C-CONC", "doc", "TechNova_DRHP_Draft.pdf", r"top 10 customers contributed approximately (\d+)%", _conc),
    Claim("m1-concentration", "C-CONC", "meeting", "top 10 customers revenue diversified", r"top 10 customers are only around (\d+)%", _conc),
    Claim("drhp-subscription", "F-REV-MIX", "doc", "TechNova_DRHP_Draft.pdf", r"Subscription revenue contributed (\d+)%", _sub_mix),
    Claim("m1-subscription", "F-REV-MIX", "meeting", "subscription recurring revenue", r"Subscription is about (\d+)%", _sub_mix),
    Claim("m1-audit", "R-IPO", "meeting", "critical audit items closed", r"All critical audit items[^.]*closed", _audit),
    Claim("board-audit", "R-IPO", "doc", "TechNova_Board_Minutes_Q4.pdf", r"no material observations", _audit),
    Claim("m1-churn", "C-CHURN", "meeting", "churn low lost customers", r"churn is under (\d+)%", _churn),
    Claim("m2-capex", "F-AI-CAPEX", "meeting", "capitalised AI development Deloitte", r"Deloitte has agreed", _capex_audit),
    Claim("m2-am", "C-AM", "meeting", "dependent account managers relationships", r"Not at all", _am),
    Claim("m2-oncall", "P-BURN", "meeting", "on-call engineers supported attrition", r"well supported", _oncall),
    Claim("m1-breach", "R-BREACH", "meeting", "security incident customer data lost", r"no customer data of any significance", _breach),
]

# If finding A exists, the plan should also have covered B.
MISSED_ANGLES: list[tuple[str, str, str, str]] = [
    ("C-CONC", "C-TOP-RENEW", "commercial",
     "Concentration is high, but nobody checked whether those top 10 customers are actually under contract. Check their renewal status."),
    ("R-DPA", "R-DPA-TOP", "risk",
     "Missing data agreements are flagged in aggregate. Are any of the top 10 customers among them? That changes the size of the risk."),
]


def _locate(deal_id: str, c: Claim) -> dict | None:
    rx = re.compile(c.pattern, re.I)
    if c.source == "doc":
        hit = find_sentence(c.where, c.pattern)
        if hit:
            return {"match": rx.search(hit[0]), "evidence": {"type": "doc", "note": "Seller's claim", "doc": c.where,
                                                              "page": hit[1], "quote": hit[0]}}
        return None
    for h in search_deal_history(deal_id, c.where, k=8):
        m = rx.search(h["text"])
        if m:
            return {"match": m, "evidence": {"type": "meeting", "note": "Management statement", "meeting_no": h["meeting_no"],
                                             "meeting_title": h["meeting_title"], "speaker": h["speaker"], "quote": h["text"],
                                             "date": (h.get("meta") or {}).get("date")}}
    return None


def review(deal_id: str, run_id: str, round_no: int, can_rework: bool) -> dict:
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail=f"Challenging findings (round {round_no})")

    # 1. Settle weak-evidence challenges that were answered by rework.
    for d in mem.debates(deal_id):
        if d["kind"] == "weak_evidence" and d["outcome"] == "pending" and d["run_id"] == run_id:
            f = mem.get_finding(d["finding_id"])
            if f and f["rework_count"] > 0:
                ok = len(f["evidence"]) > 1
                outcome = "resolved: second source added" if ok else "unresolved: no second source found"
                mem.settle_debate(d["debate_id"], outcome)
                emit("debate_settled", AGENT, debate_id=d["debate_id"], outcome=outcome, finding_id=f["finding_id"])

    drafts = [f for f in mem.findings(deal_id) if f["run_id"] == run_id and not f["rt_reviewed"]]
    by_check = {f["check_id"]: f for f in mem.findings(deal_id) if f["run_id"] == run_id}
    rework: dict[str, list[str]] = {}
    missed: list[dict] = []

    for f in drafts:
        pace()
        emit("reviewing", AGENT, finding_id=f["finding_id"], title=f["title"])
        # Weak evidence: the finding rests on one document and no data. Numbers computed from
        # the full ledger are checked by the Verifier instead, by re-running the query.
        cur = mem.get_finding(f["finding_id"])
        doc_only = all(e.get("type") != "sql" for e in cur["evidence"]) and len(cur["evidence"]) < 2
        if doc_only and cur["kind"] == "risk" and cur["severity"] in ("High", "Medium"):
            d = mem.add_debate(deal_id, run_id, round_no, AGENT, cur["owner"], cur["finding_id"], "weak_evidence",
                               f"\"{cur['title']}\" rests on a single document. Find a second, independent source before this goes to IC.")
            if can_rework:
                rework.setdefault(cur["owner"], []).append(cur["finding_id"])
            else:
                mem.settle_debate(d["debate_id"], "unresolved: rework limit reached")
                d = {**d, "outcome": "unresolved: rework limit reached"}
            emit("challenge", AGENT, debate=d, finding=cur)
        # Contradictions with the seller's own story.
        for c in [c for c in CLAIMS if c.target == f["check_id"]]:
            loc = _locate(deal_id, c)
            if not loc or not loc["match"]:
                continue
            verdict = c.judge(mem.get_finding(f["finding_id"]), loc["match"])
            if not verdict:
                continue
            message, effect = verdict
            extra = [{"type": "compare", **effect["compare"]}] if effect.get("compare") else []
            d = mem.add_debate(deal_id, run_id, round_no, AGENT, f["owner"], f["finding_id"], "contradiction",
                               message, [loc["evidence"]] + extra)
            cur = mem.get_finding(f["finding_id"])
            changes = {"evidence": cur["evidence"] + [loc["evidence"]]}
            rank = {"Low": 0, "Medium": 1, "High": 2}
            if effect.get("severity") and rank[effect["severity"]] > rank[cur["severity"]]:
                changes["severity"] = effect["severity"]
            if effect.get("title"):
                changes["title"] = effect["title"]
            upd = mem.update_finding(f["finding_id"], **changes)
            outcome = (f"upheld: severity raised to {upd['severity']}" if "severity" in changes
                       else "upheld: contradiction recorded")
            mem.settle_debate(d["debate_id"], outcome)
            emit("challenge", AGENT, debate={**d, "outcome": outcome}, finding=upd)
        mem.update_finding(f["finding_id"], rt_reviewed=True)

    # Missed angles for the Deal Lead's gap loop.
    for trigger, follow, owner, message in MISSED_ANGLES:
        raised = any(d["kind"] == "missed_angle" and d["evidence"] and d["evidence"][0].get("check_id") == follow
                     for d in mem.debates(deal_id) if d["run_id"] == run_id)
        if trigger in by_check and follow not in by_check and not raised:
            d = mem.add_debate(deal_id, run_id, round_no, AGENT, owner, by_check[trigger]["finding_id"], "missed_angle",
                               message, [{"type": "follow_up", "check_id": follow}])
            missed.append({"check_id": follow, "owner": owner, "debate_id": d["debate_id"]})
            emit("challenge", AGENT, debate=d)

    # Optional LLM pass for challenges no rule anticipated.
    if llm_available() and drafts:
        _llm_challenges(deal_id, run_id, round_no, drafts)

    n_rework = sum(len(v) for v in rework.values())
    emit("agent_status", AGENT, status="done",
         detail=f"Reviewed {len(drafts)} findings; {n_rework} sent back for rework, {len(missed)} gaps raised")
    return {"rework": rework, "missed": missed}


def _llm_challenges(deal_id: str, run_id: str, round_no: int, drafts: list[dict]) -> None:
    mem = get_memory()
    payload = [{"id": f["finding_id"], "owner": f["owner"], "title": f["title"], "claim": f["claim"]} for f in drafts]
    out = ask_json(
        "You are the Red Team on a private equity deal: a skeptical partner. Read the draft findings and raise at "
        "most 2 sharp challenges a real IC member would ask that the findings do not already answer: a missed angle "
        "or an alternative explanation. Be specific and short.",
        json.dumps({"findings": payload}) + '\nReturn {"challenges":[{"finding_id":..., "message":...}]}',
    )
    for ch in (out or {}).get("challenges", [])[:2]:
        f = mem.get_finding(ch.get("finding_id", "")) if ch.get("finding_id") else None
        d = mem.add_debate(deal_id, run_id, round_no, AGENT, f["owner"] if f else "deal_lead",
                           f["finding_id"] if f else None, "question", ch.get("message", "")[:500])
        mem.settle_debate(d["debate_id"], "noted: added to questions for management")
        emit("challenge", AGENT, debate=mem.debates(deal_id)[-1])
