import pytest

from app.tools.sql import SQLError, run_sql


def test_sql_is_read_only():
    with pytest.raises(SQLError):
        run_sql("DELETE FROM customers")
    with pytest.raises(SQLError):
        run_sql("SELECT 1; DROP TABLE customers")
    assert run_sql("SELECT COUNT(*) FROM customers")["rows"][0][0] == 40


def test_permission_boundary_at_retrieval():
    from app.vdr.retrieval import find_sentence, search

    with pytest.raises(PermissionError):
        run_sql("SELECT * FROM employee_roster", role="deal_team")
    with pytest.raises(PermissionError):
        find_sentence("Employment_Agreement_CEO_Omar_Al_Faris.docx", "change of control", role="deal_team")
    res = search("CEO change of control bonus vesting", role="deal_team", folders=["05_HR"])
    assert all("CEO" not in h["file"] for h in res["results"])


def test_formula_aware_overrides():
    from app.tools.cells import overrides

    ovs = {(o["sheet"], o["cell"]): o for o in overrides() if o["file"].startswith("QoE")}
    assert ovs[("Summary", "B8")]["typed_value"] == 88
    assert round(ovs[("Forecast", "D6")]["expected_value"], 1) == 680.9


def test_version_policy_defaults_to_latest():
    from app.vdr.retrieval import search

    latest = search("enterprise value purchase price", folders=["02_Legal"])
    assert latest["results"] and all("SPA_v2" not in h["file"] for h in latest["results"])
    both = search("enterprise value purchase price", folders=["02_Legal"], include_versions=True, k=10)
    assert any("SPA_v2" in h["file"] for h in both["results"])


def test_not_found_in_vdr():
    from app.vdr.retrieval import search

    assert search("Is there a pension scheme deficit?")["found"] is False


def test_calc_is_deterministic_and_recomputable():
    from app.tools.calc import calc, recompute

    b = calc("bridge", start=720.0, items={"a": 44.1, "b": -14.2})
    assert b["result"] == 749.9 and recompute(b)["result"] == b["result"]


def test_run_completes_with_memo(team_run):
    run, mem = team_run
    assert run.events[-1]["type"] == "run_finished"
    memo = mem.memo("t")
    assert memo and 0 <= memo["score"] <= 100 and "## Sources" in memo["markdown"]


def test_six_agents_took_part(team_run):
    run, _ = team_run
    agents = {e["agent"] for e in run.events if e["type"] == "agent_status"}
    assert {"librarian", "deal_lead", "financial", "legal", "commercial", "red_team", "guardrails"} <= agents


def test_discrepancies_and_questions(team_run):
    _, mem = team_run
    keys = {d["key"] for d in mem.discrepancies("t")}
    assert {"net_debt_m", "top10_customer_share_pct", "eosb_liability_m", "adjusted_ebitda_m", "free_zone_non_qualifying_pct"} <= keys
    linked = {q["linked_id"] for q in mem.questions("t")}
    assert all(d["disc_id"] in linked for d in mem.discrepancies("t"))


def test_every_finding_cited_and_reproduced(team_run):
    _, mem = team_run
    for f in mem.findings("t"):
        assert f["status"] == "verified", (f["check_id"], f["status_reason"])
        assert f["evidence"]


def test_gap_loop_uses_knowledge_graph(team_run):
    _, mem = team_run
    f = next(f for f in mem.findings("t") if f["check_id"] == "C-COC-EXPOSURE")
    assert any(e["type"] == "graph" for e in f["evidence"])
    assert {w["check_id"] for w in mem.work_items("t") if w["plan_round"] == 2} >= {"C-COC-EXPOSURE", "C-TOP-RENEW"}


def test_audit_chain_intact_and_tamper_evident(team_run):
    _, mem = team_run
    assert mem.verify_audit("t")["intact"]
    mem._exec("UPDATE audit_log SET outputs='{\"rows\": 999}' WHERE deal_id='t' AND seq=3")
    assert not mem.verify_audit("t")["intact"]


def test_question_mode_reuses_shared_memory(team_run):
    from app.orchestration.runner import start_ask

    run = start_ask("t", "What are the main EBITDA adjustments and change-of-control risks?", background=False)
    plan = next(e for e in run.events if e["type"] == "plan")
    assert plan["reused"]
    answer = next(e for e in run.events if e["type"] == "answer")
    assert "EBITDA" in answer["answer"] and "change-of-control" in answer["answer"].lower()


def test_ask_recalls_meeting(team_run):
    from app.orchestration.runner import start_ask

    run = start_ask("t", "What did the CFO say about the Emiratisation contributions?", background=False)
    answer = next(e for e in run.events if e["type"] == "answer")
    assert answer["route"] == "recall" and "one-off" in answer["answer"]


def test_rule_pack_drives_uae_checks(team_run):
    from app.tools.calc import calc

    _, mem = team_run
    cited = {e["rule_id"] for f in mem.findings("t") for e in f["evidence"] if e.get("type") == "rule"}
    assert {"UAE-CT", "UAE-EOSB", "UAE-EMR"} <= cited
    # 7 years at AED 60,000 basic: (5 x 21 + 2 x 30) days at AED 2,000 a day = AED 330,000
    g = calc("gratuity", employees=[[7, 60000]], days_first_5=21, days_after_5=30, daily_divisor=30, cap_years=2, min_years=1)
    assert g["result"] == 0.33


def test_seller_loop_closes_and_reopens(team_run):
    from app.agents.seller_qa import load_round
    from app.orchestration.runner import start_seller_review

    _, mem = team_run
    r = load_round()
    start_seller_review("t", r["answers"], sender=r["from"], date=r["date"], background=False)
    by_key = {d["key"]: d["status"] for d in mem.discrepancies("t")}
    assert by_key["free_zone_non_qualifying_pct"] == "resolved"     # seller agrees with the data
    assert by_key["eosb_liability_m"] == "reopened"        # restates the provision with no evidence
    assert by_key["max_top20_contraction_pct"] == "reopened"   # own letter contradicts the answer


def test_agent_interaction_graph(team_run):
    from app.graphdb.store import get_graph
    from app.interactions import agent_interactions

    d = agent_interactions("t")
    pairs = {(e["source"], e["target"]) for e in d["edges"]}
    for s in ("financial", "legal", "commercial"):
        assert ("deal_lead", s) in pairs and (s, "red_team") in pairs
    assert ("guardrails", "deal_lead") in pairs
    ctx = get_graph().subgraph(d["deal_id"], "context", 2000)
    assert any(e["rel"] == "INTERACTS_WITH" for e in ctx["edges"])
