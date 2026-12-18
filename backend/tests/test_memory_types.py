"""The four kinds of agent memory: working, episodic, semantic and procedural."""
from app.memory import episodic, procedural, semantic, working
from app.orchestration.runner import start_ask


def _answer(run):
    return next(e for e in reversed(run.events) if e.get("type") == "answer")


def test_procedural_memory_loads_one_procedure_per_agent():
    procs = procedural.load_all()
    for agent in ("deal_lead", "librarian", "financial", "legal", "commercial", "red_team", "guardrails", "judge", "memo", "ask"):
        assert agent in procs and procs[agent]["steps"] and len(procs[agent]["version"]) == 8
    assert procedural.sop("judge").startswith("Standard operating procedure")


def test_episodic_memory_records_the_review_with_procedures(team_run):
    run, mem = team_run
    reviews = mem.episodes("t", "review")
    assert reviews and reviews[-1]["status"] == "complete"
    d = reviews[-1]["details"]
    assert d["score"] is not None and d["findings"]
    assert {p["agent"] for p in d["procedures"]} >= {"financial", "judge", "red_team"}
    assert working.pads("t") == []          # the scratchpad is gone once the task ends


def test_semantic_memory_answers_definitions_with_the_deal_figure(team_run):
    run, mem = team_run
    ans = _answer(start_ask("t", "What is NRR?", background=False))
    assert ans["route"] == "definition" and "Net revenue retention" in ans["answer"]
    assert semantic.summary("t")["index"]["passages"] > 0


def test_working_memory_resolves_a_follow_up(team_run):
    run, mem = team_run
    start_ask("t", "What did the CFO say about churn?", background=False)
    q, prev = working.resolve_followup("t", "and why is that?")
    assert prev == "What did the CFO say about churn?" and "churn" in q
    r = start_ask("t", "and why is that?", background=False)
    assert any(e.get("type") == "followup_resolved" for e in r.events)
    assert working.conversation("t")[-1]["question"]


def test_history_route_reads_past_episodes(team_run):
    run, mem = team_run
    ans = _answer(start_ask("t", "What changed since the last review?", background=False))
    assert ans["route"] == "history" and "full reviews" in ans["answer"]
    asks = mem.episodes("t", "ask")
    assert asks and all(e["status"] == "complete" for e in asks)
