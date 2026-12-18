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
