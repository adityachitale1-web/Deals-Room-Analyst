"""Click-through citations, confidence and "needs human review" flags, and reviewing only new documents."""
from __future__ import annotations

import pytest

from app import review_flags, viewer, workspace
from app.agents import model_cache
from app.memory import episodic


def test_flags_model_found_and_single_source_findings():
    strong = {"finding_id": "a", "severity": "High", "status": "verified", "confidence": 0.9, "check_id": "F-EBITDA",
              "evidence": [{"type": "sql", "sources": []}, {"type": "doc", "file": "x.pdf"}]}
    single = {"finding_id": "b", "severity": "High", "status": "verified", "confidence": 0.6, "check_id": "L-COC",
              "evidence": [{"type": "doc", "file": "msa.docx", "quote": "may terminate"}]}
    model = {"finding_id": "c", "severity": "Medium", "status": "verified", "confidence": 0.5, "check_id": "READ-1",
             "evidence": [{"type": "doc", "file": "a.pdf"}, {"type": "doc", "file": "b.pdf"}]}
    assert review_flags.assess(strong) == {"confidence": 0.9, "band": "High", "review": False, "reasons": [], "cleared_by": None}
    assert "single quoted source" in review_flags.assess(single)["reasons"][0]
    a = review_flags.assess(model)
    assert a["review"] and a["band"] == "Low" and any("model" in r for r in a["reasons"])
    # an Agree verdict clears it; Disagree flags even a strong finding
    v = {"c": {"verdict": "agree", "reviewer": "Ana"}, "a": {"verdict": "disagree", "reviewer": "Ben"}}
    assert review_flags.assess(model, v)["cleared_by"] == "Ana" and not review_flags.assess(model, v)["review"]
    assert review_flags.assess(strong, v)["review"]
    assert [f["finding_id"] for f, _ in review_flags.queue([strong, single, model], [])] == ["b", "c"]


def test_doc_changes_by_content_hash():
    before = [{"file": "a.pdf", "path": "x/a.pdf", "sha": "1"}, {"file": "b.pdf", "path": "x/b.pdf", "sha": "2"}]
    after = [{"file": "a.pdf", "path": "x/a.pdf", "sha": "1"}, {"file": "b.pdf", "path": "x/b.pdf", "sha": "9"},
             {"file": "c.pdf", "path": "new/c.pdf", "sha": "3"}]
    ch = episodic.doc_changes(before, after)
    assert [d["file"] for d in ch["new"]] == ["c.pdf"] and [d["file"] for d in ch["changed"]] == ["b.pdf"] and not ch["removed"]


def test_model_cache_reuses_unchanged_text():
    model_cache.stats(reset=True)
    k = model_cache.key("financial", "the same passage")
    assert model_cache.get("read", k) is None
    model_cache.put("read", k, [{"title": "x"}])
    assert model_cache.get("read", k) == [{"title": "x"}]
    assert model_cache.get("read", model_cache.key("financial", "a changed passage")) is None
    assert model_cache.stats(reset=True) == {"reused": 1, "read": 2}


def test_citations_open_the_exact_page_and_cells(team_run):
    run, mem = team_run
    evs = [e for f in mem.findings("t") for e in f.get("evidence") or []]
    pdf = next(e for e in evs if (e.get("file") or "").endswith(".pdf") and e.get("page"))
    png = viewer.pdf_page(viewer.resolve(pdf), pdf["page"], pdf.get("bbox"), pdf.get("quote"))
    assert png[:4] == b"\x89PNG"
    cell = next(e for e in evs if e.get("sheet") and e.get("range"))
    df, cited, _ = viewer.sheet_window(cell)
    assert cited and any(c in df.columns for _, c in cited)
    word = next((e for e in evs if (e.get("file") or "").endswith(".docx") and e.get("quote")), None)
    if word:
        assert any(r["cited"] for r in viewer.passage(word))


def test_restricted_sources_stay_closed_to_the_deal_team(team_run):
    from app.vdr.ingest import connect

    with connect() as con:
        f = con.execute("SELECT file FROM documents WHERE access='clean_team' LIMIT 1").fetchone()
    if f:
        assert not viewer.can_open({"file": f[0]}, "deal_team") and viewer.can_open({"file": f[0]}, "clean_team")


def test_samples_refuse_new_documents():
    with pytest.raises(PermissionError):
        workspace.add_documents("najm", [("x.txt", b"hello")])
