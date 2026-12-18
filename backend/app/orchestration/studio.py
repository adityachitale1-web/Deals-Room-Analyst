"""Entry point for LangGraph Studio (`langgraph dev`, see langgraph.json at the repo root).

Studio brings its own persistence, so the graph is compiled without the app's SQLite checkpointer.
Loading this file indexes the active deal (the UAE sample by default) so a run can start straight away.

In Studio, start a run with the input:  {"deal_id": "<shown in the Studio logs>", "run_id": "studio-1"}
Add "question": "..." to run the team on one question instead of a full review.
"""
from app import workspace
from app.orchestration.team import build_graph
from app.rules import deal

DEAL_ID = workspace.activate(deal()["deal_id"])["deal_id"]
print(f"[studio] active deal_id = {DEAL_ID}", flush=True)

graph = build_graph(checkpointer=None)
