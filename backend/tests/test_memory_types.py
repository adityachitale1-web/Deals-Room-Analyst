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


def test_search_understands_paraphrases(team_run):
    from app.vdr import retrieval

    assert "change of control" in retrieval.expand_query("Which customers can walk away if the business is sold?")
    r = retrieval.search("Which customers can walk away if the business is sold?", k=3)
    assert r["found"] and any("change of control" in h["quote"].lower() for h in r["results"])
    r = retrieval.search("Is the business borrowing money from shareholders?", k=2)
    assert any("Shareholder_Loan" in h["file"] for h in r["results"])


def test_memo_reports_changes_since_the_last_review(team_run):
    from app.agents.memo import _since_last_review

    run, mem = team_run
    verified = [f for f in mem.findings("t") if f["status"] == "verified"]
    lines = _since_last_review("t", verified[:-1], 40)
    assert lines and lines[0].startswith("## Since the last review") and "findings no longer raised" in "\n".join(lines)
