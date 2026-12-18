"""LangGraph features: checkpointed state, the human approval interrupt, and the native step stream."""


def test_review_pauses_for_approval_and_resumes_from_checkpoint(team_run):
    from app.orchestration.runner import _config, decide_approval
    from app.orchestration.team import TEAM_GRAPH

    run, mem = team_run
    assert any(e["type"] == "graph_step" and e["node"] == "deal_lead_memo" for e in run.events)
    assert any(e["type"] == "graph_paused" for e in run.events)
    ap = mem.approval("t")
    if ap["status"] == "pending":       # other tests may share the fixture; only the first one decides
        assert TEAM_GRAPH.get_state(_config(run.run_id)).next == ("ic_approval",)
        out = decide_approval("t", "approve", by="Tester", note="ok")
        assert out == {"ok": True, "status": "approved", "resumed_from_checkpoint": True}
        assert not TEAM_GRAPH.get_state(_config(run.run_id)).next
    assert mem.approval("t")["status"] == "approved"
    assert any(e["action"] == "memo_approved" for e in mem.audit_log("t"))


def test_memory_is_mirrored_into_the_context_graph(team_run):
    from app.agents.trace import sync_memory
    from app.graphdb.store import get_graph
    from app.orchestration.runner import decide_approval

    run, mem = team_run
    if mem.approval("t")["status"] == "pending":
        decide_approval("t", "approve", by="Tester", note="ok")
    f = mem.findings("t")[0]
    mem.add_feedback("t", f, "agree", "", "Deal team")
    out = sync_memory("t")
    assert out["episodes"] >= 1 and out["procedures"] >= 5 and out["verdicts"] >= 1 and out["approval"]
    g = get_graph()
    labels = {n["label"] for n in g.nodes("t", graph="context")}
    assert {"Episode", "Procedure", "Approval", "Verdict", "Reviewer"} <= labels
    ep = g.nodes("t", "Episode")[0]
    assert any(n.get("label") == "AgentRun" for n in g.neighbours(ep["uid"], "RECORDED_AS"))
    appr = g.nodes("t", "Approval")[0]
    assert appr["status"] == "approved"
    assert sync_memory("t")["episodes"] == out["episodes"]          # idempotent
