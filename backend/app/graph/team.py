"""The analyst team as a LangGraph supervisor graph with two feedback loops.

    intake -> deal_lead_plan -> [specialists in parallel, via Send] -> red_team
    red_team --(weak evidence, rework rounds left)--> [specialists rework] -> red_team     (loop 1)
    red_team -> verifier -> deal_lead_review
    deal_lead_review --(gaps, plan rounds left)--> [specialists] -> red_team ...          (loop 2)
    deal_lead_review -> memo_writer -> END

The findings themselves live in the shared deal memory (DuckDB), so the graph
state only carries control information. Both loops are capped, so a run
always finishes.
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.agents import deal_lead, intake, memo_writer, red_team, specialists, verifier
from app.agents.context import set_context
from app.config import get_settings

# run_id -> emitter, so nodes running in worker threads can stream events.
EMITTERS: dict[str, Callable[[dict], None]] = {}


class TeamState(TypedDict, total=False):
    deal_id: str
    run_id: str
    mandate: str
    intake: dict
    plan_round: int
    rework_round: int
    assignments: dict          # {owner: [item_ids]} for the next fan-out
    rework: dict               # {owner: [finding_ids]} from the Red Team
    drafted: Annotated[list, operator.add]


class SpecialistTask(TypedDict):
    deal_id: str
    run_id: str
    owner: str
    item_ids: list
    finding_ids: list
    mode: str                  # "work" or "rework"


def _ctx(state: dict) -> None:
    set_context(state["deal_id"], EMITTERS.get(state["run_id"]))


# ------------------------------------------------------------------ nodes

def node_intake(state: TeamState) -> dict:
    _ctx(state)
    return {"intake": intake.run_intake(state["deal_id"]), "plan_round": 1, "rework_round": 0}


def node_plan(state: TeamState) -> dict:
    _ctx(state)
    return {"assignments": deal_lead.make_plan(state["deal_id"], state["run_id"], state.get("mandate", ""))}


def node_specialist(task: SpecialistTask) -> dict:
    _ctx(task)
    if task["mode"] == "rework":
        specialists.rework(task["deal_id"], task["run_id"], task["owner"], task["finding_ids"])
        return {"drafted": []}
    return {"drafted": specialists.run_specialist(task["deal_id"], task["run_id"], task["owner"], task["item_ids"])}


def node_red_team(state: TeamState) -> dict:
    _ctx(state)
    can = state.get("rework_round", 0) < get_settings().max_rework_rounds
    out = red_team.review(state["deal_id"], state["run_id"], state.get("rework_round", 0) + 1, can)
    return {"rework": out["rework"]}


def node_rework_dispatch(state: TeamState) -> dict:
    return {"rework_round": state.get("rework_round", 0) + 1}


def node_verifier(state: TeamState) -> dict:
    _ctx(state)
    verifier.verify(state["deal_id"], state["run_id"])
    return {}


def node_review(state: TeamState) -> dict:
    _ctx(state)
    can = state.get("plan_round", 1) < get_settings().max_plan_rounds
    new = deal_lead.review_coverage(state["deal_id"], state["run_id"], state.get("plan_round", 1), can)
    return {"assignments": new, "plan_round": state.get("plan_round", 1) + (1 if new else 0), "rework": {}}


def node_memo(state: TeamState) -> dict:
    _ctx(state)
    memo_writer.write_memo(state["deal_id"], state["run_id"], state.get("intake"))
    return {}


# ------------------------------------------------------------------ routing

def _fan_out(state: TeamState) -> list[Send]:
    return [Send("specialist", {"deal_id": state["deal_id"], "run_id": state["run_id"], "owner": o,
                                "item_ids": ids, "finding_ids": [], "mode": "work"})
            for o, ids in (state.get("assignments") or {}).items() if ids]


def route_after_red_team(state: TeamState) -> Any:
    if state.get("rework"):
        return "rework_dispatch"
    return "verifier"


def route_rework(state: TeamState) -> list[Send]:
    return [Send("specialist", {"deal_id": state["deal_id"], "run_id": state["run_id"], "owner": o,
                                "item_ids": [], "finding_ids": ids, "mode": "rework"})
            for o, ids in (state.get("rework") or {}).items() if ids]


def route_after_review(state: TeamState) -> Any:
    sends = _fan_out(state)
    return sends or "memo_writer"


def build_graph():
    g = StateGraph(TeamState)
    g.add_node("intake", node_intake)
    g.add_node("deal_lead_plan", node_plan)
    g.add_node("specialist", node_specialist)
    g.add_node("red_team", node_red_team)
    g.add_node("rework_dispatch", node_rework_dispatch)
    g.add_node("verifier", node_verifier)
    g.add_node("deal_lead_review", node_review)
    g.add_node("memo_writer", node_memo)

    g.add_edge(START, "intake")
    g.add_edge("intake", "deal_lead_plan")
    g.add_conditional_edges("deal_lead_plan", _fan_out, ["specialist"])
    g.add_edge("specialist", "red_team")
    g.add_conditional_edges("red_team", route_after_red_team, ["rework_dispatch", "verifier"])
    g.add_conditional_edges("rework_dispatch", route_rework, ["specialist"])
    g.add_edge("verifier", "deal_lead_review")
    g.add_conditional_edges("deal_lead_review", route_after_review, ["specialist", "memo_writer"])
    g.add_edge("memo_writer", END)
    return g.compile()


TEAM_GRAPH = build_graph()
