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


def test_light_tier_uses_the_cheaper_model_and_is_metered(team_run, monkeypatch):
    from types import SimpleNamespace

    from app import llm, usage

    run, mem = team_run
    sent = []

    def create(**kw):
        sent.append(kw)
        return SimpleNamespace(model=kw["model"], stop_reason="end_turn", content=[SimpleNamespace(type="text", text='{"ok": 1}')],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0,
                                                     cache_creation_input_tokens=0))

    fake = SimpleNamespace(messages=SimpleNamespace(create=create), beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "_client", lambda: fake)
    usage.begin("t", "run_cost_test")
    llm._claude("sys", "user", "light")
    llm._claude("sys", "user")
    assert sent[0]["model"] == "claude-haiku-5-5" and "fallbacks" not in sent[0]
    assert sent[1]["model"] == "claude-opus-5-5" and sent[1]["fallbacks"] == "default"
    s = usage.summary("t", "run_cost_test")
    assert s["total"]["calls"] == 2
    # 1000 in + 200 out: Haiku 0.0002 USD, Opus 0.008 USD
    assert abs(s["total"]["cost_usd"] - (0.0002 + 0.008)) < 1e-6


def test_money_at_stake_ranks_firm_amounts_before_worst_cases():
    from app import stake

    fs = [{"finding_id": "a", "check_id": "C-COC-EXPOSURE", "severity": "High", "metric": {"revenue_pct": 30}},
          {"finding_id": "b", "check_id": "F-QOE-ADDBACKS", "severity": "High", "metric": {"disallowed_m": 2}},
          {"finding_id": "c", "check_id": "L-EXCL", "severity": "Medium", "metric": {}}]
    r = stake.ranked(fs, {"implied_multiple": 8, "diligence_ebitda": 50, "basis": "EBITDA"})
    assert [f["finding_id"] for f in r] == ["b", "a", "c"]
    assert r[0]["stake"]["amount_m"] == 16 and r[1]["stake"]["kind"] == "at risk" and r[2]["stake"] is None
    # On an ARR-priced deal an EBITDA item is not multiplied by the ARR multiple
    arr = stake.estimate(fs, {"implied_multiple": 5, "diligence_ebitda": 40, "basis": "ARR"})
    assert "b" not in arr and arr["a"]["amount_m"] == 60


def test_exports_open_in_word_and_excel(team_run):
    import io

    import openpyxl
    from docx import Document

    from app import exports

    run, mem = team_run
    doc = Document(io.BytesIO(exports.memo_docx("t")))
    assert doc.paragraphs[0].text.startswith("Investment committee memo")
    wb = openpyxl.load_workbook(io.BytesIO(exports.tracker_xlsx("t")))
    assert wb.sheetnames == ["Red flags", "Seller requests", "Contradicted claims", "Reviewer verdicts"]
    assert wb["Red flags"].max_row > 5 and wb["Seller requests"].max_row > 5
