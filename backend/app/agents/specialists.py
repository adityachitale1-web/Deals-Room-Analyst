"""The four specialists: Financial, Commercial, Risk and Compliance, People and Operations.

Each works through the work items the Deal Lead assigned it:
  - a playbook item runs the matching `Check` (SQL + documents),
  - an ad-hoc item (from the Ask bar or the Red Team) is handled by an
    LLM-written SQL query, with document search as the offline fallback.
Rework requests from the Red Team add corroborating evidence.
"""
from __future__ import annotations

import json
import re

from app.agents.context import emit, pace
from app.agents.playbook import BY_ID, OWNERS, ev_search
from app.data.dataroom import schema_text
from app.llm import ask_json, llm_available
from app.memory.store import get_memory
from app.tools.sql import SQLError, run_sql

FOCUS = {
    "financial": "revenue quality, margins, cost anomalies, capex, cash and accounting treatment",
    "commercial": "customers, concentration, churn, renewals, contracts and the sales pipeline",
    "risk": "audit findings, security incidents, vendors, data-protection and regulatory compliance",
    "people": "employees, compensation, attrition, on-call load, key-person risk and training",
}

OWNER_KEYWORDS = {
    "financial": ["revenue", "margin", "ebitda", "cost", "capex", "cash", "profit", "ledger", "expense", "financial", "budget"],
    "commercial": ["customer", "churn", "renewal", "contract", "pipeline", "concentration", "arr", "sales", "account"],
    "risk": ["vendor", "audit", "breach", "security", "compliance", "dpa", "privacy", "incident", "soc", "iso", "regulat", "legal"],
    "people": ["employee", "people", "staff", "burnout", "on-call", "oncall", "attrition", "salary", "esop", "talent", "training", "hr"],
}


def owner_for(text: str) -> str:
    t = text.lower()
    scores = {o: sum(t.count(k) for k in kws) for o, kws in OWNER_KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "financial"


def _polish(owner: str, findings: list[dict]) -> None:
    """Let the LLM rewrite the 'so what' in plain language for a newcomer to PE."""
    if not findings or not llm_available():
        return
    payload = [{"id": f["finding_id"], "title": f["title"], "claim": f["claim"], "so_what": f["so_what"]} for f in findings]
    out = ask_json(
        f"You are the {OWNERS[owner]} on a private equity due-diligence team. For each finding, write a "
        "'so_what' of at most two sentences in plain English that a newcomer to private equity understands: "
        "why it matters to a buyer and what to do about it. Never change any number.",
        json.dumps({"findings": payload}) + '\nReturn {"findings":[{"id":..., "so_what":...}]}',
    )
    if not out:
        return
    mem = get_memory()
    for item in out.get("findings", []):
        if item.get("id") and item.get("so_what"):
            mem.update_finding(item["id"], so_what=item["so_what"])


def _adhoc(owner: str, question: str) -> dict | None:
    """Answer an open question with an LLM-written SQL query, or document search offline."""
    if llm_available():
        system = (
            f"You are the {OWNERS[owner]} on a PE due-diligence team, focused on {FOCUS[owner]}. "
            "Write ONE DuckDB SELECT query over this data room schema that answers the task. "
            "Money columns ending _inr_lakhs are INR lakhs; financial_transactions.amount is INR crores.\n"
            f"Schema:\n{schema_text()}\n"
            'Return {"sql": "...", "why": "..."}'
        )
        user = f"Task: {question}"
        for _ in range(2):
            plan = ask_json(system, user)
            if not plan or not plan.get("sql"):
                break
            try:
                res = run_sql(plan["sql"], limit=30)
            except SQLError as e:
                user = f"Task: {question}\nYour previous SQL failed: {e}\nSQL was: {plan['sql']}\nFix it."
                continue
            summary = ask_json(
                f"You are the {OWNERS[owner]}. Turn the query result into one due-diligence finding. Use only numbers "
                "present in the rows. severity is High, Medium or Low; kind is risk, strength or observation.",
                json.dumps({"task": question, "sql": plan["sql"], "columns": res["columns"], "rows": res["rows"][:30]})
                + '\nReturn {"title":..., "claim":..., "so_what":..., "severity":..., "kind":...}',
            )
            if summary and summary.get("title"):
                return {
                    **{k: summary.get(k) for k in ("title", "claim", "so_what")},
                    "severity": summary.get("severity", "Medium") if summary.get("severity") in ("High", "Medium", "Low") else "Medium",
                    "kind": summary.get("kind", "observation"),
                    "metric": {"rows": res["row_count"]},
                    "evidence": [{"type": "sql", "note": plan.get("why", "Ad-hoc analysis"), "sql": plan["sql"],
                                  "columns": res["columns"], "rows": res["rows"][:10]}],
                }
    # Offline fallback 1: if the task names a ledger line (e.g. "GPU compute"), show its trend.
    ledger = _ledger_trend(question)
    if ledger:
        return ledger
    # Offline fallback 2: best document passage, clearly marked as an observation.
    e = ev_search(question, "Most relevant passage in the data room")
    if not e:
        return None
    return {
        "title": f"Document review: {question[:70]}",
        "kind": "observation", "severity": "Low",
        "claim": f"The most relevant passage is in {e['doc']} (page {e['page']}): \"{e['quote'][:220]}...\"",
        "so_what": "This is a document lead, not a computed result. Add an OpenAI key for a full SQL analysis.",
        "metric": {}, "evidence": [e],
    }


def _ledger_trend(question: str) -> dict | None:
    words = set(re.findall(r"[a-z]+", question.lower())) - {"and", "the", "of", "costs", "cost", "into", "dig", "spend"}
    subs = [r[0] for r in run_sql("SELECT DISTINCT subcategory FROM financial_transactions")["rows"]]
    best = max(subs, key=lambda s: len(words & set(s.lower().split())), default=None)
    if not best or not words & set(best.lower().split()):
        return None
    safe = best.replace("'", "''")
    sql = (f"SELECT period_quarter, category, ROUND(SUM(amount),2) AS amount_cr FROM financial_transactions "
           f"WHERE subcategory='{safe}' GROUP BY 1, 2 ORDER BY 1")
    res = run_sql(sql)
    if not res["rows"]:
        return None
    first, last = res["rows"][0][2], res["rows"][-1][2]
    change = round(100 * (last - first) / first, 1) if first else 0
    return {
        "title": f"{best}: INR {last} cr in the latest quarter ({change:+}% vs first)",
        "kind": "observation", "severity": "Low",
        "claim": f"{best} moved from INR {first} cr in {res['rows'][0][0]} to INR {last} cr in {res['rows'][-1][0]} ({change:+}%).",
        "so_what": "A trend to compare against management's budget commentary.",
        "metric": {"first": first, "last": last, "change_pct": change},
        "evidence": [{"type": "sql", "note": f"{best} by quarter, general ledger", "sql": sql,
                      "columns": res["columns"], "rows": res["rows"]}],
    }


def run_specialist(deal_id: str, run_id: str, owner: str, item_ids: list[str]) -> list[str]:
    mem = get_memory()
    items = [w for w in mem.work_items(deal_id) if w["item_id"] in set(item_ids)]
    emit("agent_status", owner, status="working", detail=f"{len(items)} work items")
    created: list[dict] = []
    for w in items:
        emit("work_started", owner, item_id=w["item_id"], title=w["title"])
        mem.set_work_item_status(w["item_id"], "in_progress")
        try:
            draft = BY_ID[w["check_id"]].run() if w.get("check_id") else _adhoc(owner, w["title"])
        except Exception as e:  # noqa: BLE001 - one broken check must not sink the run
            emit("work_error", owner, item_id=w["item_id"], error=str(e))
            mem.set_work_item_status(w["item_id"], "error")
            continue
        pace()
        if not draft:
            mem.set_work_item_status(w["item_id"], "no_issue")
            emit("work_done", owner, item_id=w["item_id"], result="Nothing material found")
            continue
        check = BY_ID.get(w.get("check_id") or "")
        f = mem.add_finding(deal_id, run_id, {
            **draft, "owner": owner, "check_id": w.get("check_id") or f"ADHOC-{w['item_id']}",
            "category": check.category if check else {"financial": "Financial", "commercial": "Commercial",
                                                      "risk": "Risk & Compliance", "people": "People & Operations"}[owner],
            "confidence": 0.5,
        })
        created.append(f)
        mem.set_work_item_status(w["item_id"], "done")
        emit("finding_drafted", owner, item_id=w["item_id"], finding=f)
    _polish(owner, created)
    for f in created:
        emit("finding_updated", owner, finding=mem.get_finding(f["finding_id"]))
    emit("agent_status", owner, status="done", detail=f"{len(created)} findings drafted")
    return [f["finding_id"] for f in created]


def rework(deal_id: str, run_id: str, owner: str, finding_ids: list[str]) -> list[str]:
    """Answer the Red Team's 'weak evidence' challenges by finding a second source."""
    mem = get_memory()
    emit("agent_status", owner, status="working", detail=f"Reworking {len(finding_ids)} challenged findings")
    done = []
    for fid in finding_ids:
        f = mem.get_finding(fid)
        check = BY_ID.get(f["check_id"]) if f else None
        extra: list[dict] = []
        if check and check.corroborate:
            try:
                extra = [e for e in check.corroborate(f) if e]
            except Exception as e:  # noqa: BLE001
                emit("work_error", owner, finding_id=fid, error=str(e))
        if not extra and f:
            hit = ev_search(f["title"] + " " + f["claim"], "Corroborating passage")
            if hit and all(hit.get("quote") != e.get("quote") for e in f["evidence"]):
                extra = [hit]
        pace()
        f = mem.update_finding(fid, evidence=f["evidence"] + extra, rework_count=f["rework_count"] + 1)
        emit("finding_reworked", owner, finding=f, added=len(extra))
        done.append(fid)
    emit("agent_status", owner, status="done", detail="Rework submitted")
    return done

