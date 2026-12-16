import pytest

from app.tools.sql import SQLError, run_sql


def test_sql_is_read_only():
    with pytest.raises(SQLError):
        run_sql("DELETE FROM customers")
    with pytest.raises(SQLError):
        run_sql("SELECT 1; DROP TABLE customers")
    assert run_sql("SELECT COUNT(*) FROM customers")["rows"][0][0] == 90


def test_run_completes_with_memo(team_run):
    run, mem = team_run
    types = [e["type"] for e in run.events]
    assert types[0] == "run_started" and types[-1] == "run_finished"
    memo = mem.memo("t")
    assert memo and 0 <= memo["score"] <= 100
    assert "Investment Committee memo" in memo["markdown"]


def test_specialists_ran_in_parallel_lanes(team_run):
    run, _ = team_run
    owners = {e["agent"] for e in run.events if e["type"] == "finding_drafted"}
    assert owners == {"financial", "commercial", "risk", "people"}


def test_rework_loop_adds_second_source(team_run):
    _, mem = team_run
    reworked = [f for f in mem.findings("t") if f["rework_count"] > 0]
    assert reworked, "Red Team should send at least one single-document finding back"
    assert all(len(f["evidence"]) >= 2 for f in reworked)


def test_gap_loop_adds_round_two_work(team_run):
    _, mem = team_run
    round2 = [w for w in mem.work_items("t") if w["plan_round"] == 2]
    assert {w["check_id"] for w in round2} == {"C-TOP-RENEW", "R-DPA-TOP"}


def test_red_team_catches_concentration_contradiction(team_run):
    _, mem = team_run
    f = next(f for f in mem.findings("t") if f["check_id"] == "C-CONC")
    contra = [d for d in mem.debates("t") if d["finding_id"] == f["finding_id"] and d["kind"] == "contradiction"]
    assert contra and "38%" in contra[0]["message"]


def test_verifier_drops_small_sample_spike(team_run):
    _, mem = team_run
    f = next(f for f in mem.findings("t") if f["check_id"] == "P-BURN-SPIKE")
    assert f["status"] == "dropped" and "24 weeks" in f["status_reason"]


def test_ask_recalls_meeting_one(team_run):
    from app.agents.ask import answer_question
    from app.agents.context import set_context

    set_context("t", None)
    out = answer_question("t", "What did management say about churn in the first meeting?")
    assert out["route"] == "answer"
    assert "meeting 1" in out["answer"].lower() and "under 2%" in out["answer"]
    assert any(c["type"] == "meeting" and c["meeting_no"] == 1 for c in out["citations"])
