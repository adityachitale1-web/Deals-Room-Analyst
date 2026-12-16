"""Context-graph writers: how the team worked, as a graph.

The knowledge graph says what is true about the target (customers, contracts,
clauses, facts). The context graph says how the team got there:

    (AgentRun)-[:HAS_TASK]->(Task)-[:ASSIGNED_TO]->(Agent)
    (Task)-[:CALLED]->(ToolCall)-[:READ]->(Document)
    (Task)-[:PRODUCED]->(Finding)-[:CITES]->(Document)
    (Challenge)-[:CHALLENGES]->(Finding)
    (MemoLine)-[:CITES]->(Finding)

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
