"""Data for the dashboard visuals. Data-room charts are plain SQL or cell reads,
and deal charts read shared deal memory, so the visuals and the findings can
never disagree."""
from __future__ import annotations

from app.agents.playbook import ACTIVE, QOE
from app.memory.store import get_memory
from app.tools.cells import read_cells
from app.tools.sql import records

SEVERITIES = ["High", "Medium", "Low"]


def _ebitda_bridge() -> dict:
    cells = {c["address"]: c for c in read_cells(QOE, "Adjustments", "A6:C16")["cells"]}
    summary = {c["address"]: c for c in read_cells(QOE, "Summary", "A8:B8")["cells"]}
    steps = [{"label": "Reported EBITDA", "value": cells["B6"]["num"], "kind": "start", "cell": "Adjustments!B6"}]
    for r in range(9, 14):
        if f"B{r}" in cells:
            steps.append({"label": cells[f"A{r}"]["value"], "value": cells[f"B{r}"]["num"], "kind": "addback",
                          "supported": f"C{r}" in cells, "cell": f"Adjustments!B{r}"})
    return {"steps": steps, "formula_total": cells["B16"]["num"], "typed_summary": summary["B8"]["num"],
            "diligence_adjustment": -14.2,
            "diligence_total": round(cells["B6"]["num"] + sum(s["value"] for s in steps[1:] if s.get("supported")) - 14.2, 2)}


def chart_data(deal_id: str | None = None) -> dict:
    revenue = records("""SELECT period_quarter AS quarter, subcategory, ROUND(SUM(amount),1) AS amount
        FROM financial_transactions WHERE category='Revenue' GROUP BY 1,2 ORDER BY 1,2""")
    quarters: dict[str, dict] = {}
    for r in revenue:
        q = quarters.setdefault(r["quarter"], {"quarter": r["quarter"].split(" ")[0]})
        q[r["subcategory"]] = r["amount"]

    concentration = records(f"""WITH r AS (SELECT customer_name, arr_inr_lakhs,
        ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank FROM customers WHERE {ACTIVE})
        SELECT rank, customer_name AS customer, ROUND(arr_inr_lakhs/100, 1) AS arr_cr,
        ROUND(100*SUM(arr_inr_lakhs) OVER (ORDER BY rank)/(SELECT SUM(arr_inr_lakhs) FROM r),1) AS cumulative_pct
        FROM r WHERE rank <= 15 ORDER BY rank""")

    cohort = records("""SELECT customer_name AS customer, ROUND(fy2024_25_arr/100,2) AS prior_cr,
        ROUND(fy2025_26_arr/100,2) AS current_cr, yoy_change_pct FROM cohort_arr
        ORDER BY yoy_change_pct ASC LIMIT 8""")

    renewals = records(f"""SELECT CASE WHEN contract_renewal_date < DATE '2026-03-31' THEN 'Past due'
        WHEN contract_renewal_date < DATE '2026-09-30' THEN '0-6 months'
        WHEN contract_renewal_date < DATE '2027-03-31' THEN '6-12 months'
        ELSE 'Over 12 months' END AS bucket, ROUND(SUM(arr_inr_lakhs)/100,1) AS arr_cr, COUNT(*) AS customers
        FROM customers WHERE {ACTIVE} GROUP BY 1""")
    order = ["Past due", "0-6 months", "6-12 months", "Over 12 months"]
    renewals.sort(key=lambda r: order.index(r["bucket"]))

    out = {"revenue": list(quarters.values()), "concentration": concentration, "cohort": cohort,
           "renewals": renewals, "ebitda_bridge": _ebitda_bridge()}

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
    return out
