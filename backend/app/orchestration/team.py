"""The analyst team as a LangGraph graph with two capped feedback loops.

    librarian -> deal_lead_plan -> [financial | legal | commercial in parallel, via Send] -> red_team
    red_team --(weak evidence, rework rounds left)--> [specialists rework] -> red_team        (loop 1)
    red_team -> guardrails -> judge -> deal_lead_review
    deal_lead_review --(missed angles, plan rounds left)--> [specialists] -> red_team ...     (loop 2)
    deal_lead_review -> deal_lead_memo -> END

The same graph answers Ask-bar questions: the Deal Lead splits the question
into sub-tasks and reuses verified findings from shared memory, and the run
ends with an answer memo instead of the IC memo. Findings, facts and graphs
live in shared deal memory, so the graph state only carries control data.
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.agents import deal_lead, guardrails, judge, librarian, memo, red_team, specialists
from app.agents.context import set_context
from app.config import get_settings
from app.graphdb.store import get_graph

EMITTERS: dict[str, Callable[[dict], None]] = {}


class TeamState(TypedDict, total=False):
    deal_id: str
    run_id: str
    question: str | None
    role: str | None
    triage: dict
    plan_round: int
    rework_round: int
    assignments: dict
    reused: list
    rework: dict
    drafted: Annotated[list, operator.add]


class SpecialistTask(TypedDict):
    deal_id: str
    run_id: str
    owner: str
    item_ids: list
    finding_ids: list
    mode: str
    role: str | None


def _ctx(state: dict) -> None:
    set_context(state["deal_id"], EMITTERS.get(state["run_id"]))


def node_librarian(state: TeamState) -> dict:
    _ctx(state)
    return {"triage": librarian.run_librarian(state["deal_id"], state["run_id"]), "plan_round": 1, "rework_round": 0}


def node_plan(state: TeamState) -> dict:
    _ctx(state)
    out = deal_lead.make_plan(state["deal_id"], state["run_id"], state.get("question"), state.get("role"))
    return {"assignments": out["assignments"], "reused": out["reused"], "plan_round": state.get("plan_round", 1),
            "rework_round": state.get("rework_round", 0)}


def node_specialist(task: SpecialistTask) -> dict:
    _ctx(task)
    if task["mode"] == "rework":
        specialists.rework(task["deal_id"], task["run_id"], task["owner"], task["finding_ids"])
        return {"drafted": []}
    return {"drafted": specialists.run_specialist(task["deal_id"], task["run_id"], task["owner"], task["item_ids"],
                                                  role=task.get("role"))}


def node_red_team(state: TeamState) -> dict:
    _ctx(state)
    can = state.get("rework_round", 0) < get_settings().max_rework_rounds
    out = red_team.review(state["deal_id"], state["run_id"], state.get("rework_round", 0) + 1, can)
    return {"rework": out["rework"]}


def node_rework_dispatch(state: TeamState) -> dict:
    return {"rework_round": state.get("rework_round", 0) + 1}


def node_guardrails(state: TeamState) -> dict:
    _ctx(state)
    guardrails.check(state["deal_id"], state["run_id"])
    return {}


def node_judge(state: TeamState) -> dict:
    _ctx(state)
    judge.review(state["deal_id"], state["run_id"])
    return {}


def node_review(state: TeamState) -> dict:
    _ctx(state)
    can = state.get("plan_round", 1) < get_settings().max_plan_rounds
    new = deal_lead.review_coverage(state["deal_id"], state["run_id"], state.get("plan_round", 1), can)
    return {"assignments": new, "plan_round": state.get("plan_round", 1) + (1 if new else 0), "rework": {}}


def node_memo(state: TeamState) -> dict:
    _ctx(state)
    if state.get("question"):
        memo.write_answer(state["deal_id"], state["run_id"], state["question"], state.get("reused") or [])
    else:
        memo.write_memo(state["deal_id"], state["run_id"], state.get("triage"))
    return {}


def route_start(state: TeamState) -> str:
    """Questions skip triage when the Librarian has already built the knowledge graph."""
    if state.get("question") and get_graph().nodes(state["deal_id"], "Document"):
        return "deal_lead_plan"
    return "librarian"


def _fan_out(state: TeamState) -> list[Send]:
    return [Send("specialist", {"deal_id": state["deal_id"], "run_id": state["run_id"], "owner": o, "item_ids": ids,
                                "finding_ids": [], "mode": "work", "role": state.get("role")})
            for o, ids in (state.get("assignments") or {}).items() if ids]


def route_after_plan(state: TeamState) -> Any:
    return _fan_out(state) or "red_team"


def route_after_red_team(state: TeamState) -> Any:
    return "rework_dispatch" if state.get("rework") else "guardrails"


def route_rework(state: TeamState) -> list[Send]:
    return [Send("specialist", {"deal_id": state["deal_id"], "run_id": state["run_id"], "owner": o, "item_ids": [],
                                "finding_ids": ids, "mode": "rework", "role": state.get("role")})
            for o, ids in (state.get("rework") or {}).items() if ids]


def route_after_review(state: TeamState) -> Any:
    return _fan_out(state) or "deal_lead_memo"


def build_graph():
    g = StateGraph(TeamState)
    g.add_node("librarian", node_librarian)
    g.add_node("deal_lead_plan", node_plan)
    g.add_node("specialist", node_specialist)
    g.add_node("red_team", node_red_team)
    g.add_node("rework_dispatch", node_rework_dispatch)
    g.add_node("guardrails", node_guardrails)
    g.add_node("judge", node_judge)
    g.add_node("deal_lead_review", node_review)
    g.add_node("deal_lead_memo", node_memo)

    g.add_conditional_edges(START, route_start, ["librarian", "deal_lead_plan"])
    g.add_edge("librarian", "deal_lead_plan")
    g.add_conditional_edges("deal_lead_plan", route_after_plan, ["specialist", "red_team"])
    g.add_edge("specialist", "red_team")
    g.add_conditional_edges("red_team", route_after_red_team, ["rework_dispatch", "guardrails"])
    g.add_conditional_edges("rework_dispatch", route_rework, ["specialist"])
    g.add_edge("guardrails", "judge")
    g.add_edge("judge", "deal_lead_review")
    g.add_conditional_edges("deal_lead_review", route_after_review, ["specialist", "deal_lead_memo"])
    g.add_edge("deal_lead_memo", END)
    return g.compile()


TEAM_GRAPH = build_graph()
