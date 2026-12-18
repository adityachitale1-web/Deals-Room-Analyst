"""Context-graph writers: how the team worked, as a graph.

The knowledge graph says what is true about the target (customers, contracts,
clauses, facts). The context graph says how the team got there:

    (AgentRun)-[:HAS_TASK]->(Task)-[:ASSIGNED_TO]->(Agent)
    (Task)-[:CALLED]->(ToolCall)-[:READ]->(Document)
    (Task)-[:PRODUCED]->(Finding)-[:CITES]->(Document)
    (Challenge)-[:CHALLENGES]->(Finding)
    (MemoLine)-[:CITES]->(Finding)

and, from the team's memory (see sync_memory below):

    (AgentRun)-[:RECORDED_AS]->(Episode)-[:FOLLOWED]->(Procedure)<-[:FOLLOWS]-(Agent)
    (Episode)-[:NEXT]->(Episode)                      episodic memory, in time order
    (Agent {human})-[:DECIDED]->(Approval)-[:ON]->(AgentRun)
    (Reviewer)-[:GAVE]->(Verdict)-[:ON]->(Finding)    practitioner feedback

Agents read it too: the Deal Lead checks which tasks already produced
verified findings before planning new work for a question.
"""
from __future__ import annotations

from app.agents.toolbelt import doc_node
from app.graphdb.store import get_graph

AGENT_NAMES = {
    "deal_lead": "Deal Lead (orchestrator)",
    "librarian": "Data Room Librarian",
    "financial": "Financial & QoE Agent",
    "legal": "Legal & Contract Risk Agent",
    "commercial": "Commercial & Market Agent",
    "red_team": "Red Team (skeptic)",
    "guardrails": "Guardrails",
    "judge": "Judge",
    "memo": "Memo Writer",
    "human": "Human reviewer (IC approval)",
}


def agent_node(deal_id: str, agent: str) -> str:
    return get_graph().node(deal_id, "Agent", agent, name=AGENT_NAMES.get(agent, agent))


def run_node(deal_id: str, run_id: str, mode: str, question: str | None = None) -> str:
    g = get_graph()
    uid = g.node(deal_id, "AgentRun", run_id, name=f"Run {run_id}" if mode == "full" else f"Question: {question[:60]}",
                 mode=mode, question=question or "")
    if question:
        q = g.node(deal_id, "Question", run_id, name=question[:120], text=question)
        g.edge(q, "ANSWERED_BY", uid)
    return uid


def task_node(deal_id: str, w: dict) -> str:
    g = get_graph()
    uid = g.node(deal_id, "Task", w["item_id"], name=w["title"], check_id=w.get("check_id") or "", source=w["source"],
                 plan_round=w["plan_round"])
    g.edge(g.node(deal_id, "AgentRun", w["run_id"]), "HAS_TASK", uid)
    g.edge(uid, "ASSIGNED_TO", agent_node(deal_id, w["owner"]))
    return uid


def finding_node(deal_id: str, f: dict, task_uid: str | None = None) -> str:
    g = get_graph()
    uid = g.node(deal_id, "Finding", f["finding_id"], name=f["title"], severity=f["severity"], status=f["status"],
                 check_id=f.get("check_id") or "", confidence=f.get("confidence"))
    if task_uid:
        g.edge(task_uid, "PRODUCED", uid)
    seen = set()
    for e in f.get("evidence") or []:
        files = [e.get("file")] + [s.get("file") for s in e.get("sources") or []]
        for file in files:
            if file and file not in seen:
                seen.add(file)
                g.edge(uid, "CITES", doc_node(deal_id, file, e.get("path")), page=e.get("page") or 0,
                       cells=e.get("range") or "")
    return uid


def challenge_node(deal_id: str, debate: dict) -> str:
    g = get_graph()
    uid = g.node(deal_id, "Challenge", debate["debate_id"], name=debate["message"][:120], kind=debate["kind"],
                 outcome=debate.get("outcome") or "pending")
    g.edge(uid, "RAISED_BY", agent_node(deal_id, debate["challenger"]))
    if debate.get("finding_id"):
        g.edge(uid, "CHALLENGES", g.node(deal_id, "Finding", debate["finding_id"]))
    return uid


# ------------------------------------------------------------------ memory -> context graph
def sync_memory(deal_id: str) -> dict:
    """Mirror the team's episodic and procedural memory, the human IC approval and reviewer verdicts into the
    context graph. Idempotent (nodes and edges are merged), so it is safe to call after every change."""
    from app import usage
    from app.memory.procedural import load_all
    from app.memory.store import get_memory

    g, mem = get_graph(), get_memory()
    procs = load_all()
    for agent, p in procs.items():
        puid = g.node(deal_id, "Procedure", f"{agent}:{p['version']}", name=p.get("name") or agent, file=p["file"],
                      version=p["version"], agent=agent)
        g.edge(agent_node(deal_id, agent), "FOLLOWS", puid)

    eps = mem.episodes(deal_id)
    prev = None
    for e in eps:
        det = e.get("details") or {}
        euid = g.node(deal_id, "Episode", e["episode_id"], name=f"{e['kind'].title()}: {(e.get('summary') or e['goal'] or '')[:90]}",
                      kind=e["kind"], goal=(e.get("goal") or "")[:300], status=e["status"], summary=(e.get("summary") or "")[:500],
                      started_at=str(e["started_at"]), finished_at=str(e.get("finished_at") or ""),
                      score=det.get("score"), recommendation=det.get("recommendation"))
        if e.get("run_id"):
            cost = usage.summary(deal_id, e["run_id"])["total"]
            ruid = g.node(deal_id, "AgentRun", e["run_id"], model_calls=cost["calls"], cost_usd=cost["cost_usd"])
            g.edge(ruid, "RECORDED_AS", euid)
        for u in det.get("procedures") or []:
            g.edge(euid, "FOLLOWED", g.node(deal_id, "Procedure", f"{u['agent']}:{u['version']}", name=u.get("name"),
                                             file=u.get("file"), version=u["version"], agent=u["agent"]))
        if prev:
            g.edge(prev, "NEXT", euid)
        prev = euid

    ap = mem.approval(deal_id)
    if ap:
        auid = g.node(deal_id, "Approval", ap["run_id"], name=f"IC memo {ap['status'].replace('_', ' ')}",
                      status=ap["status"], decided_by=ap.get("decided_by") or "", note=ap.get("note") or "",
                      requested_at=str(ap.get("requested_at") or ""), decided_at=str(ap.get("decided_at") or ""))
        g.edge(auid, "ON", g.node(deal_id, "AgentRun", ap["run_id"]))
        if ap["status"] != "pending":
            g.edge(agent_node(deal_id, "human"), "DECIDED", auid)

    fb = mem.feedback(deal_id)
    for v in fb:
        r = g.node(deal_id, "Reviewer", v["reviewer"], name=v["reviewer"])
        vuid = g.node(deal_id, "Verdict", f"{v['finding_id']}:{v['reviewer']}", name=f"{v['verdict']}: {v['title'][:80]}",
                      verdict=v["verdict"], comment=v.get("comment") or "", at=str(v["created_at"]))
        g.edge(r, "GAVE", vuid)
        g.edge(vuid, "ON", g.node(deal_id, "Finding", v["finding_id"]))
    pushed = g.flush()
    return {"procedures": len(procs), "episodes": len(eps), "approval": bool(ap), "verdicts": len(fb), **pushed}


def sync_memory_safe(deal_id: str) -> None:
    """sync_memory for hooks: the graph is a mirror, so a failure here must never break the run."""
    import logging

    try:
        sync_memory(deal_id)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("Could not mirror memory into the context graph", exc_info=True)
