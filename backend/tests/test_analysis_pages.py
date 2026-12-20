"""The Due diligence analysis schedules read the same standard views the checks use."""
from app import analysis as A


def test_schedules_on_the_sample_deal(team_run):
    pnl = A.pnl_monthly()
    assert len(pnl) == 12 and round(sum(r["revenue"] for r in pnl)) == 489
    conc = A.concentration_summary()
    assert conc["top10_pct"] == 59.5 and conc["top1_pct"] == 21.4
    walk = A.revenue_movement()
    assert walk[0]["step"] == "Prior year" and round(walk[0]["value"] + sum(w["value"] for w in walk[1:-1]), 1) == round(walk[-1]["value"], 1)
    assert A.retention()["nrr_pct"] > 100
    assert {s["stage"] for s in A.pipeline_by_stage()} and A.win_rate()["win_rate_pct"] is not None
    assert A.contract_terms()["coc_consent"]["rows"] and A.licences()
    assert sum(r["headcount"] for r in A.headcount()) == sum(r["headcount"] for r in A.tenure())
    rp = A.risk_profile("t")
    assert rp["by_workstream"] and rp["confidence"]


def test_missing_data_is_left_out_not_an_error():
    assert A.claims_deviation([{"label": "x", "claimed": None, "actual": 2}]) == []
    assert A.claims_deviation([{"label": "x", "claimed": 10, "actual": 8, "severity": "High"}])[0]["deviation_pct"] == -20.0
