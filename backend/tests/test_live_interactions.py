from app import live_interactions as li


def test_steps_follow_the_event_stream():
    evs = [
        {"type": "triage", "agent": "librarian", "seq": 1, "documents": 12, "missing": ["a"]},
        {"type": "plan", "agent": "deal_lead", "seq": 2, "round": 1,
         "items": [{"owner": "financial"}, {"owner": "financial"}, {"owner": "legal"}]},
        {"type": "finding_drafted", "agent": "financial", "seq": 3,
         "finding": {"finding_id": "f1", "owner": "financial", "title": "EBITDA bridge does not add up"}},
        {"type": "challenge", "agent": "red_team", "seq": 4,
         "debate": {"target_owner": "financial", "finding_id": "f1", "kind": "contradiction", "message": "Ledger says 74"}},
        {"type": "fact", "agent": "red_team", "seq": 5, "fact": {"label": "Adjusted EBITDA", "value": 74.1, "unit": "AED m"}},
        {"type": "judge_verdict", "agent": "judge", "seq": 6, "verdict": "downgrade",
         "finding": {"finding_id": "f1", "owner": "financial", "title": "EBITDA bridge does not add up"}},
        {"type": "memo", "agent": "deal_lead", "seq": 7, "score": 40, "recommendation": "Proceed with conditions"},
    ]
    st = li.steps_from_events(evs)
    pairs = [(s["src"], s["dst"], s["kind"]) for s in st]
    assert pairs == [("librarian", "deal_lead", "result"), ("deal_lead", "financial", "assign"),
                     ("deal_lead", "legal", "assign"), ("financial", "red_team", "result"),
                     ("red_team", "financial", "challenge"), ("red_team", "memory", "memory"),
                     ("judge", "financial", "challenge"), ("deal_lead", "human", "result")]
    assert "Assigns 2 tasks" in st[1]["label"] and "74.1" in st[5]["label"]
