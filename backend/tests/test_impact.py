"""Impact evidence: value per review, reviewer verdicts, interviews, and the typed-total override rule."""
import openpyxl

from app import impact, value
from app.vdr.formulas import Workbook


def test_value_estimate_is_positive_and_uses_overrides(team_run):
    run, mem = team_run
    v = value.estimate("t")
    assert v and v["manual_hours"] > v["human_check_hours"] and v["hours_saved"] > 0
    cheaper = value.estimate("t", {"hourly_cost_usd": 50})
    assert cheaper["cost_saved_usd"] < v["cost_saved_usd"]


def test_reviewer_verdicts_are_kept_one_per_reviewer(team_run):
    run, mem = team_run
    f = next(x for x in mem.findings("t") if x["status"] == "verified")
    mem.add_feedback("t", f, "disagree", "wrong period", "Deal team")
    mem.add_feedback("t", f, "agree", "", "Deal team")          # replaces the first verdict
    mem.add_feedback("t", f, "agree", "", "Clean team")
    s = impact.feedback_summary("t")
    assert s["total"] == 2 and s["agree"] == 2 and s["agree_rate"] == 100


def test_interviews_hide_names_without_consent(team_run):
    run, mem = team_run
    mem.add_interview({"person": "A. Person", "role": "VP", "firm_type": "PE fund", "quote": "Useful", "consent_to_quote": False})
    r = [x for x in impact.interviews() if x.get("quote") == "Useful"][0]
    assert "A. Person" not in r["shown_as"] and "VP" in r["shown_as"]
    assert "Useful" in impact.interviews_yaml([r])


def test_typed_total_over_a_bridge_is_an_override(tmp_path):
    wb = openpyxl.Workbook()
    br = wb.active
    br.title = "Bridge"
    br.append(["Item", "Value"])
    br.append(["EBITDA", 10])
    br.append(["Add-back", 2])
    br.append(["Adjusted EBITDA", "=B2+B3"])
    sm = wb.create_sheet("Summary", 0)
    sm.append(["Item", "FY2025"])
    sm.append(["Revenue", "=Bridge!B2*5"])
    sm.append(["Adjusted EBITDA", 13.5])
    p = tmp_path / "pack.xlsx"
    wb.save(p)
    ovs = Workbook(p).overrides()
    hit = [o for o in ovs if o["sheet"] == "Summary" and o["cell"] == "B3"]
    assert hit and hit[0]["expected_value"] == 12
