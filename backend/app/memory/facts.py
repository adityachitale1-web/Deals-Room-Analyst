"""Entity and fact store with automatic discrepancy detection.

A fact is one number with a key ("top10_customer_share_pct"), a unit, who
asserted it (the data room data, or a claim by management in a deck, a
prospectus or a meeting) and a source pointer. When a new fact arrives whose
key already has a fact with a materially different value, a discrepancy is
logged, a CONTRADICTS edge is drawn in the knowledge graph, and a follow-up
question lands in the Q&A tracker. Nobody has to ask.
"""
from __future__ import annotations

from app.agents.context import emit
from app.agents.toolbelt import doc_node
from app.graphdb.store import get_graph
from app.memory.store import get_memory

# Per-key tolerance: (absolute, relative). Differences within either are not discrepancies.
TOLERANCE: dict[str, tuple[float, float]] = {
    "top10_customer_share_pct": (2.0, 0.0),
    "subscription_share_pct": (2.0, 0.0),
    "nrr_pct": (3.0, 0.0),
    "long_term_debt_cr": (1.0, 0.0),
    "adjusted_ebitda_cr": (5.0, 0.01),
    "max_top20_contraction_pct": (5.0, 0.0),
    "open_ipo_blockers": (0.0, 0.0),
}
SEVERITY = {"long_term_debt_cr": "High", "top10_customer_share_pct": "High", "adjusted_ebitda_cr": "High",
            "nrr_pct": "High", "max_top20_contraction_pct": "High", "subscription_share_pct": "Medium",
            "open_ipo_blockers": "High"}


def _differs(key: str, a: float, b: float) -> bool:
    abs_t, rel_t = TOLERANCE.get(key, (0.0, 0.02))
    if abs(a - b) <= abs_t:
        return False
    if rel_t and b and abs(a - b) / abs(b) <= rel_t:
        return False
    return True


def _source_label(f: dict) -> str:
    s = f.get("source") or {}
    where = s.get("file") or (f"meeting {s.get('meeting_no')}" if s.get("meeting_no") else "") or "the data room"
    if s.get("page"):
        where += f" p.{s['page']}"
    if s.get("sheet"):
        where += f" {s['sheet']}!{s.get('range', '')}"
    return where


def record_fact(deal_id: str, run_id: str, *, key: str, label: str, value: float, unit: str, kind: str,
                asserted_by: str, agent: str, source: dict, period: str | None = None,
                finding_id: str | None = None) -> dict:
    mem, g = get_memory(), get_graph()
    existing = mem.facts(deal_id, key)
    same = [e for e in existing if e["asserted_by"] == asserted_by and abs(e["value"] - value) < 1e-9]
    if same:
        return same[0]
    fact = mem.add_fact(deal_id, run_id, {"key": key, "label": label, "value": value, "unit": unit, "kind": kind,
                                          "asserted_by": asserted_by, "agent": agent, "source": source, "period": period})
    fuid = g.node(deal_id, "Fact", fact["fact_id"], name=f"{label}: {value:g}{unit}", fact_key=key, value=value,
                  unit=unit, kind=kind, asserted_by=asserted_by, citation=source)
    if source.get("file"):
        g.edge(fuid, "SOURCED_FROM", doc_node(deal_id, source["file"], source.get("path")),
               page=source.get("page") or 0, cells=source.get("range") or "")
    g.edge(g.node(deal_id, "Company", "target", name="TechNova Inc."), "HAS_FACT", fuid)
    emit("fact", agent, fact=fact)

    # Compare against facts already known for this key: claims vs data, or data vs data.
    for other in existing:
        if not _differs(key, value, other["value"]):
            continue
        if kind == "claim" and other["kind"] == "claim":
            continue  # two claims disagreeing is noted only when data is involved
        claim, data = (fact, other) if kind == "claim" else (other, fact)
        if claim["kind"] == "data" and data["kind"] == "data":
            claim, data = other, fact
        summary = (f"{label}: {claim['asserted_by']} says {claim['value']:g}{unit} ({_source_label(claim)}), "
                   f"but {data['asserted_by']} shows {data['value']:g}{unit} ({_source_label(data)}).")
        # One discrepancy per claim: compare it with the first data source that contradicts it.
        if claim["kind"] == "claim" and any(d["fact_a"] == claim["fact_id"] for d in mem.discrepancies(deal_id)):
            continue
        if any(d["key"] == key and {d["fact_a"], d["fact_b"]} == {claim["fact_id"], data["fact_id"]}
               for d in mem.discrepancies(deal_id)):
            continue
        disc = mem.add_discrepancy(deal_id, run_id, {
            "key": key, "label": label, "fact_a": claim["fact_id"], "fact_b": data["fact_id"], "value_a": claim["value"],
            "value_b": data["value"], "unit": unit, "delta": round(data["value"] - claim["value"], 2),
            "severity": SEVERITY.get(key, "Medium"), "summary": summary, "finding_id": finding_id})
        g.edge(g.node(deal_id, "Fact", claim["fact_id"]), "CONTRADICTS", g.node(deal_id, "Fact", data["fact_id"]),
               delta=disc["delta"])
        q = mem.add_question(deal_id, run_id, {
            "question": f"Please reconcile {label.lower()}: {claim['asserted_by']} states {claim['value']:g}{unit} "
                        f"while {data['asserted_by']} shows {data['value']:g}{unit}. Which is correct, and why do they differ?",
            "category": "Discrepancy", "priority": disc["severity"], "owner": agent, "source": "discrepancy",
            "linked_id": disc["disc_id"]})
        mem.update_discrepancy(disc["disc_id"], question_id=q["question_id"])
        issue = g.node(deal_id, "Issue", disc["disc_id"], name=f"Discrepancy: {label}", severity=disc["severity"],
                       summary=summary)
        g.edge(issue, "ABOUT", g.node(deal_id, "Fact", claim["fact_id"]))
        g.edge(issue, "ABOUT", g.node(deal_id, "Fact", data["fact_id"]))
        emit("discrepancy", agent, discrepancy={**disc, "question_id": q["question_id"]}, question=q)
    return fact
