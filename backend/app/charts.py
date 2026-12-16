"""Data for the dashboard visuals. Data-room charts are plain SQL or cell reads,
and deal charts read shared deal memory, so the visuals and the findings can
never disagree."""
from __future__ import annotations

from app.agents.playbook import QOE
from app.memory.store import get_memory
from app.rules import deal
from app.tools.cells import read_cells
from app.tools.sql import records

SEVERITIES = ["High", "Medium", "Low"]


def _ebitda_bridge(deal_id: str | None) -> dict:
    """Reported -> management adjusted (from the QoE formulas) -> diligence adjusted (from the verified finding)."""
    cells = {c["address"]: c for c in read_cells(QOE, "Adjustments", "A6:C18")["cells"]}
    summary = {c["address"]: c for c in read_cells(QOE, "Summary", "A8:B8")["cells"]}
    steps = [{"label": "Reported EBITDA", "value": cells["B6"]["num"], "kind": "start", "cell": "Adjustments!B6"}]
    for r in range(9, 16):
        if f"B{r}" in cells:
            label = cells[f"A{r}"]["value"]
            steps.append({"label": label, "value": cells[f"B{r}"]["num"], "kind": "addback",
                          "supported": f"C{r}" in cells and "emiratisation" not in label.lower(), "cell": f"Adjustments!B{r}"})
    out = {"steps": steps, "formula_total": cells["B18"]["num"], "typed_summary": summary["B8"]["num"],
           "diligence": [], "diligence_total": None}
    if deal_id:
        f = next((f for f in get_memory().findings(deal_id) if f["check_id"] == "F-QOE-ADDBACKS" and f["status"] == "verified"), None)
        if f:
            m = f["metric"]
            out["diligence"] = [{"label": "Related-party rent at market", "value": -m["rent_gap_aed_m"]}]
            out["diligence_total"] = m["diligence_adjusted_aed_m"]
    return out


def _price_bridge(deal_id: str) -> dict | None:
    from app.agents.memo import price_implications

    px = price_implications(get_memory().findings(deal_id))
    if not px:
        return None
    return {k: v for k, v in px.items() if k != "calcs"}


def chart_data(deal_id: str | None = None) -> dict:
    revenue = records("""SELECT month, customer_location AS channel, entity, ROUND(SUM(amount_aed_m),2) AS amount
        FROM general_ledger WHERE category='Revenue' GROUP BY 1,2,3 ORDER BY 1""")
    months: dict[str, dict] = {}
    for r in revenue:
        q = months.setdefault(r["month"], {"month": r["month"]})
        key = "FZE mainland (non-qualifying)" if r["entity"].endswith("FZE") and r["channel"] == "Mainland" else (
            "Mainland (LLC)" if r["channel"] == "Mainland" else "Free zone and export (FZE)")
        q[key] = round(q.get(key, 0) + r["amount"], 2)

    concentration = records("""WITH r AS (SELECT customer_name, revenue_fy2025_aed_m AS rev,
        ROW_NUMBER() OVER (ORDER BY revenue_fy2025_aed_m DESC) AS rank FROM customers)
        SELECT rank, customer_name AS customer, rev AS revenue,
        ROUND(100*SUM(rev) OVER (ORDER BY rank)/(SELECT SUM(rev) FROM r),1) AS cumulative_pct
        FROM r WHERE rank <= 15 ORDER BY rank""")

    cohort = records("""SELECT customer_name AS customer, fy2024_revenue AS prior, fy2025_revenue AS current, yoy_change_pct
        FROM cohort_revenue ORDER BY yoy_change_pct ASC LIMIT 8""")

    as_of = deal()["as_of"]
    renewals = records(f"""SELECT CASE WHEN contract_end_date < DATE '{as_of}' THEN 'Past due'
        WHEN contract_end_date < DATE '{as_of}' + INTERVAL 6 MONTH THEN '0-6 months'
        WHEN contract_end_date < DATE '{as_of}' + INTERVAL 12 MONTH THEN '6-12 months'
        ELSE 'Over 12 months' END AS bucket, ROUND(SUM(revenue_fy2025_aed_m),1) AS revenue, COUNT(*) AS customers
        FROM customers GROUP BY 1""")
    order = ["Past due", "0-6 months", "6-12 months", "Over 12 months"]
    renewals.sort(key=lambda r: order.index(r["bucket"]))

    out = {"currency": deal()["currency"], "revenue": list(months.values()), "concentration": concentration,
           "cohort": cohort, "renewals": renewals, "ebitda_bridge": _ebitda_bridge(deal_id)}

    if deal_id:
        mem = get_memory()
        findings = [f for f in mem.findings(deal_id) if f["status"] == "verified" and f["kind"] == "risk"]
        cats = sorted({f["category"] for f in mem.findings(deal_id)})
        out["heatmap"] = {"categories": cats, "severities": SEVERITIES,
                          "cells": [{"category": c, "severity": s,
                                     "count": sum(1 for f in findings if f["category"] == c and f["severity"] == s),
                                     "titles": [f["title"] for f in findings if f["category"] == c and f["severity"] == s]}
                                    for c in cats for s in SEVERITIES]}
        facts = {f["fact_id"]: f for f in mem.facts(deal_id)}
        seen, claims = set(), []
        for d in mem.discrepancies(deal_id):
            if d["value_a"] is None or d["key"] in seen:
                continue
            seen.add(d["key"])
            a, b = facts.get(d["fact_a"]) or {}, facts.get(d["fact_b"]) or {}
            claims.append({"key": d["key"], "label": d["label"], "unit": d["unit"], "claimed": d["value_a"],
                           "actual": d["value_b"], "claimed_by": a.get("asserted_by"), "actual_from": b.get("asserted_by"),
                           "severity": d["severity"]})
        out["claims_vs_reality"] = claims
        out["price_bridge"] = _price_bridge(deal_id)
    return out
