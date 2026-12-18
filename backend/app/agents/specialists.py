"""The three specialists: Financial & QoE, Legal & Contract Risk, Commercial & Market.

Each works through the work items the Deal Lead assigned it:
  - a playbook item runs the matching `Check` through the ToolBelt,
  - an ad-hoc item (a question nobody planned for) gets an LLM-written SQL
    query over the data room, with hybrid search as the offline fallback.
    If nothing relevant exists, the answer is an explicit "Not found in VDR".

Every finding lands in shared deal memory, every number it established goes
to the fact store (which raises discrepancies by itself), and the context
graph records which task, tool calls and documents produced it. Legal
findings also add Clause nodes to the knowledge graph, so the Commercial
agent can later ask "which top customers can walk on a change of control?".
"""
from __future__ import annotations

import json

from app.memory.procedural import sop
from app.agents import clauses, reader
from app.agents.context import emit, pace
from app.agents.playbook import BY_ID, CATEGORY, OWNERS
from app.agents.toolbelt import ToolBelt, belt, ev_sql
from app.agents.trace import finding_node, task_node
from app.graphdb.store import get_graph
from app.llm import ask_json, llm_available
from app.memory.facts import record_fact
from app.memory.store import get_memory
from app.rules import deal
from app.tools.sql import SQLError, schema_text
from app.vdr.acl import DEFAULT_ROLE
from app.vdr.retrieval import tokenize

GENERIC = {"is", "there", "any", "what", "the", "a", "an", "of", "in", "on", "to", "and", "or", "for", "how", "much",
           "does", "do", "we", "they", "it", "its", "are", "was", "be", "which", "who", "risk", "risks", "issue",
           "issues", "company", "target", "main", "key", "about", "have", "has", "our", "their", "this"}

FOCUS = {
    "financial": "historical income statement, balance sheet and cash flow, quality of earnings and add-backs, "
                 "working capital, net debt and debt-like items, corporate tax, related-party dealings and any "
                 "jurisdiction-specific items from the loaded rule pack; all arithmetic in deterministic tools",
    "legal": "customer, supplier, lease, debt, employment and transaction agreements: change of control, indemnities, "
             "exclusivity, most-favoured-customer, auto-renewal; licences and local regulatory compliance from the rule pack",
    "commercial": "the management deck's growth story against customer concentration, cohorts, pipeline, renewals, "
                  "churn signals and external market benchmarks",
}

OWNER_KEYWORDS = {
    "financial": ["revenue", "margin", "ebitda", "cost", "capex", "cash", "profit", "ledger", "expense", "financial",
                  "qoe", "add-back", "addback", "debt", "loan", "working capital", "earnings", "gratuity", "tax", "related"],
    "legal": ["contract", "clause", "change of control", "change-of-control", "indemn", "exclusiv", "mfn", "favoured",
              "renewal", "spa", "lease", "legal", "licence", "license", "emirati", "mohre", "compliance",
              "supplier", "agreement", "covenant", "regulat"],
    "commercial": ["customer", "churn", "concentration", "pipeline", "growth", "market", "benchmark", "peer",
                   "valuation", "multiple", "deck", "cim", "account manager", "sales", "cohort"],
}


def owner_for(text: str) -> str:
    t = text.lower()
    scores = {o: sum(t.count(k) for k in kws) for o, kws in OWNER_KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "financial"


def _polish(owner: str, findings: list[dict]) -> None:
    """Let the LLM rewrite the 'so what' in plain language. Numbers are never touched."""
    if not findings or not llm_available():
        return
    payload = [{"id": f["finding_id"], "title": f["title"], "claim": f["claim"], "so_what": f["so_what"]} for f in findings]
    out = ask_json(
        sop(owner) + f"You are the {OWNERS[owner]} on a private equity due-diligence team. For each finding, write a 'so_what' of "
        "at most two sentences in plain English that a newcomer to private equity understands: why it matters to a "
        "buyer and what to do about it. Never introduce or change a number.",
        json.dumps({"findings": payload}) + '\nReturn {"findings":[{"id":..., "so_what":...}]}',
    )
    mem = get_memory()
    for item in (out or {}).get("findings", []):
        if item.get("id") and item.get("so_what"):
            mem.update_finding(item["id"], so_what=item["so_what"])


def _focus_gap(question: str) -> dict:
    """A pack focus area that no agent could investigate (no model key): an open diligence item for the seller."""
    why = next((f[2] for f in deal().get("focus_areas") or [] if f[1] == question and len(f) > 2), "")
    return {"title": f"Open diligence item: {question[:110]}", "kind": "gap", "severity": "Low",
            "claim": "This is a standard diligence area for this kind of deal that the fixed checks do not test. "
                     "No agent investigated it in this run (the open-ended agents need a Claude key), so it is listed "
                     "for the team and the seller.",
            "so_what": why or "Cover it before signing.", "metric": {"engine": "focus area"},
            "evidence": [{"type": "gap", "note": "Focus area from the deal-type, sector or country pack", "detail": question}]}


def _adhoc(owner: str, question: str, focus: bool = False) -> dict:
    """Open question: LLM-written SQL (validated, read-only, permission-checked), else hybrid search, else a gap."""
    b = belt()
    from app.agents import lc_agent

    if lc_agent.available():
        emit("langchain_agent", owner, detail=f"LangChain agent investigating: {question[:120]}")
        try:
            got = lc_agent.investigate(owner, OWNERS[owner], FOCUS[owner], question, schema_text(b.role), deal()["currency"])
        except Exception as e:  # noqa: BLE001  (any agent failure falls back to the fixed path below)
            got = None
            emit("langchain_agent", owner, detail=f"LangChain agent failed, using the fixed path: {str(e)[:160]}")
        if got:
            emit("langchain_agent", owner, detail=f"LangChain agent answered with {len(got['metric']['tool_calls'])} tool calls: "
                                                  + ", ".join(got["metric"]["tool_calls"]))
            return got
    if focus and not llm_available():
        return _focus_gap(question)
    if llm_available():
        system = sop(owner) + (f"You are the {OWNERS[owner]} on a PE due-diligence team, focused on {FOCUS[owner]}. Write ONE DuckDB "
                  "SELECT over this data room schema that answers the task. Prefer the std_* views (standard fields mapped "
                  f"from the seller's files; money in {deal()['currency']} millions, std_ledger.amount negative for costs). "
                  "If the schema cannot answer it, return sql null.\n"
                  f"Schema:\n{schema_text(b.role)}\n" 'Return {"sql": "..." or null, "why": "..."}')
        user = f"Task: {question}"
        for _ in range(2):
            plan = ask_json(system, user)
            if not plan or not plan.get("sql"):
                break
            try:
                e = ev_sql(plan["sql"], plan.get("why") or "Ad-hoc analysis", limit=30)
            except (SQLError, PermissionError) as err:
                user = f"Task: {question}\nYour previous SQL failed: {err}\nSQL was: {plan['sql']}\nFix it."
                continue
            s = ask_json(
                f"You are the {OWNERS[owner]}. Turn the query result into one due-diligence finding. Use only numbers "
                "present in the rows; do no arithmetic yourself. severity is High, Medium or Low; kind is risk, strength "
                "or observation.",
                json.dumps({"task": question, "sql": e["sql"], "columns": e["columns"], "rows": e["rows"][:30]}, default=str)
                + '\nReturn {"title":..., "claim":..., "so_what":..., "severity":..., "kind":...}')
            if s and s.get("title"):
                return {**{k: s.get(k, "") for k in ("title", "claim", "so_what")},
                        "severity": s.get("severity") if s.get("severity") in ("High", "Medium", "Low") else "Medium",
                        "kind": s.get("kind") if s.get("kind") in ("risk", "strength", "observation") else "observation",
                        "metric": {"rows": len(e["rows"])}, "evidence": [e]}
    res = b.search(question, k=3, expand=True)
    terms = set(tokenize(question)) - GENERIC
    if res["found"] and terms:  # lexical sanity check: a hit must share a content word with the question
        res["results"] = [h for h in res["results"] if terms & set(tokenize(h["quote"] + " " + (h.get("section") or "")))]
        res["found"] = bool(res["results"])
    if not res["found"]:
        return {"title": f"Not found in VDR: {question[:80]}", "kind": "gap", "severity": "Low",
                "claim": f"Nothing in the data room answers this. Searched {', '.join(res.get('searched_folders') or [])}"
                         + (f"; {res['restricted_matches']} restricted passages were not visible to this role." if res.get("restricted_matches") else "."),
                "so_what": "Ask the seller for it rather than guess. It is now in the Q&A tracker.",
                "metric": {}, "evidence": [{"type": "gap", "note": "Not found in VDR", "query": question,
                                            "searched_folders": res.get("searched_folders")}]}
    top = res["results"][0]
    return {"title": f"Document lead: {question[:80]}", "kind": "observation", "severity": "Low",
            "claim": f"The closest passage is in {top['file']}" + (f" (page {top['page']})" if top.get("page") else "")
                     + f": \"{top['quote'][:240]}\"",
            "so_what": "This is a document lead, not a computed result. With a model key (Claude or OpenAI) the specialist writes a query for it.",
            "metric": {}, "evidence": [{**h, "note": "Hybrid search hit"} for h in res["results"][:2]]}


def _clauses_to_graph(deal_id: str, f: dict, clauses: list[dict]) -> None:
    g = get_graph()
    for c in clauses:
        k = g.node(deal_id, "Contract", c["file"])
        cl = g.node(deal_id, "Clause", f"{c['clause_type']}:{c['file']}", name=c["clause_type"].replace("_", " "),
                    clause_type=c["clause_type"], text=c["quote"][:400],
                    citation={"file": c["file"], "page": c.get("page"), "bbox": c.get("bbox")})
        g.edge(k, "CONTAINS", cl)
        g.edge(cl, "FLAGGED_IN", g.node(deal_id, "Finding", f["finding_id"]))


def _special_item(deal_id: str, run_id: str, owner: str, w: dict, tuid: str, role: str, so_far: list[dict]) -> list[dict]:
    """The two model-driven work items: the open reading pass and contract clause extraction."""
    mem = get_memory()
    made: list[dict] = []
    try:
        with ToolBelt(deal_id, run_id, owner, tuid, role=role):
            if w["check_id"] == clauses.CHECK_ID:
                out = clauses.extract(deal_id, role)
                mem.set_work_item_status(w["item_id"], "done")
                emit("work_done", owner, item_id=w["item_id"],
                     result=f"{out['clauses']} clauses from {out['contracts']} contracts written to the knowledge graph "
                            f"({out['method']}{'; ' + str(out['unverified']) + ' unverified quotes kept out' if out['unverified'] else ''})")
                return []
            known = [f["title"] for f in mem.findings(deal_id) if f["run_id"] == run_id and f["owner"] == owner]
            drafts, stats = reader.read_domain(owner, known, role)
            for i, draft in enumerate(drafts, 1):
                f = mem.add_finding(deal_id, run_id, {**draft, "owner": owner, "check_id": f"{reader.CHECK_ID}-{owner}-{i}",
                                                      "category": CATEGORY[owner], "confidence": 0.5})
                finding_node(deal_id, f, tuid)
                made.append(f)
                emit("finding_drafted", owner, item_id=w["item_id"], finding=mem.get_finding(f["finding_id"]))
            mem.set_work_item_status(w["item_id"], "done" if drafts else "no_issue")
            emit("work_done", owner, item_id=w["item_id"],
                 result=stats.get("skipped") or (f"Read {stats['documents']} documents in {stats['pieces']} pieces: "
                                                 f"{stats['new']} new findings, {stats['dropped_quotes']} unsupported quotes dropped"))
    except Exception as e:  # noqa: BLE001
        emit("work_error", owner, item_id=w["item_id"], error=str(e))
        mem.set_work_item_status(w["item_id"], "error")
    return made


def run_specialist(deal_id: str, run_id: str, owner: str, item_ids: list[str], role: str | None = None) -> list[str]:
    mem = get_memory()
    items = [w for w in mem.work_items(deal_id) if w["item_id"] in set(item_ids)]
    emit("agent_status", owner, status="working", detail=f"{len(items)} work items")
    created: list[dict] = []
    for w in items:
        emit("work_started", owner, item_id=w["item_id"], title=w["title"])
        mem.set_work_item_status(w["item_id"], "in_progress")
        tuid = task_node(deal_id, w)
        check = BY_ID.get(w.get("check_id") or "")
        kw = {"role": role} if role else {}
        if w.get("check_id") in (reader.CHECK_ID, clauses.CHECK_ID):
            created += _special_item(deal_id, run_id, owner, w, tuid, role or DEFAULT_ROLE, created)
            continue
        try:
            with ToolBelt(deal_id, run_id, owner, tuid, **kw):
                try:
                    draft = check.run() if check else _adhoc(owner, w["title"], focus=w.get("source") == "plan")
                except PermissionError as e:   # permission boundary enforced at retrieval time
                    emit("permission_denied", owner, item_id=w["item_id"], detail=str(e))
                    draft = {"title": f"Restricted for this role: {w['title']}", "kind": "gap", "severity": "Low",
                             "claim": f"{e}. The agent did not read it; a clean-team member must review this item.",
                             "so_what": "Permission boundaries are enforced when data is retrieved, not just hidden in the UI.",
                             "metric": {}, "evidence": [{"type": "gap", "note": "Permission boundary", "detail": str(e)}]}
                pace()
                if not draft:
                    mem.set_work_item_status(w["item_id"], "no_issue")
                    emit("work_done", owner, item_id=w["item_id"], result="Nothing material found")
                    continue
                f = mem.add_finding(deal_id, run_id, {
                    **{k: v for k, v in draft.items() if k not in ("facts", "clauses", "restricted")},
                    "owner": owner, "check_id": check.id if check else f"ADHOC-{w['item_id']}",
                    "category": CATEGORY[owner], "confidence": 0.5})
                finding_node(deal_id, f, tuid)
                for fact in draft.get("facts") or []:
                    record_fact(deal_id, run_id, agent=owner, finding_id=f["finding_id"], **fact)
                if draft.get("clauses"):
                    _clauses_to_graph(deal_id, f, draft["clauses"])
                if draft.get("kind") == "gap" and not draft["title"].startswith("Restricted"):
                    mem.add_question(deal_id, run_id, {"question": f"Please provide information on: {w['title']}",
                                                       "category": "Missing information", "priority": "Medium",
                                                       "owner": owner, "source": "not_found", "linked_id": f["finding_id"]})
        except Exception as e:  # noqa: BLE001 - one broken check must not sink the run
            emit("work_error", owner, item_id=w["item_id"], error=str(e))
            mem.set_work_item_status(w["item_id"], "error")
            continue
        created.append(f)
        mem.set_work_item_status(w["item_id"], "done")
        emit("finding_drafted", owner, item_id=w["item_id"], finding=mem.get_finding(f["finding_id"]))
    _polish(owner, created)
    for f in created:
        emit("finding_updated", owner, finding=mem.get_finding(f["finding_id"]))
    get_graph().flush()
    emit("agent_status", owner, status="done", detail=f"{len(created)} findings drafted")
    return [f["finding_id"] for f in created]


def rework(deal_id: str, run_id: str, owner: str, finding_ids: list[str]) -> list[str]:
    """Answer the Red Team's 'weak evidence' challenges by finding an independent second source."""
    mem = get_memory()
    emit("agent_status", owner, status="working", detail=f"Reworking {len(finding_ids)} challenged findings")
    done = []
    for fid in finding_ids:
        f = mem.get_finding(fid)
        if not f:
            continue
        check = BY_ID.get(f["check_id"])
        extra: list[dict] = []
        with ToolBelt(deal_id, run_id, owner):
            if check and check.corroborate:
                try:
                    extra = [e for e in check.corroborate(f) if e]
                except Exception as e:  # noqa: BLE001
                    emit("work_error", owner, finding_id=fid, error=str(e))
            if not extra:
                cited = {e.get("file") for e in f["evidence"]}
                res = belt().search(f["title"] + " " + f["claim"], k=5)
                hit = next((h for h in res["results"] if h["file"] not in cited), None)
                if hit:
                    extra = [{**hit, "note": "Corroborating passage (independent document)"}]
        pace()
        f = mem.update_finding(fid, evidence=f["evidence"] + extra, rework_count=f["rework_count"] + 1)
        finding_node(deal_id, f)
        emit("finding_reworked", owner, finding=f, added=len(extra))
        done.append(fid)
    get_graph().flush()
    emit("agent_status", owner, status="done", detail="Rework submitted")
    return done
