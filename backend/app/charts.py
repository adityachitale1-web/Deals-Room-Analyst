"""Data for the dashboard visuals. Every chart is a plain SQL query over the
data room, so the visuals and the findings can never disagree."""
from __future__ import annotations

from app.agents.playbook import ACTIVE
from app.tools.sql import records


def chart_data() -> dict:
    revenue = records("""SELECT period_quarter AS quarter, subcategory, ROUND(SUM(amount),1) AS amount
        FROM financial_transactions WHERE category='Revenue' GROUP BY 1,2 ORDER BY 1,2""")
    quarters: dict[str, dict] = {}
    for r in revenue:
        q = quarters.setdefault(r["quarter"], {"quarter": r["quarter"].split(" ")[0]})
        q[r["subcategory"]] = r["amount"]
    opex = {r["q"]: r["v"] for r in records("""SELECT period_quarter AS q, ROUND(SUM(amount),1) AS v
        FROM financial_transactions WHERE category='Operating Expense' GROUP BY 1""")}
    for full, q in quarters.items():
        q["Operating expense"] = opex.get(full, 0)

    concentration = records(f"""WITH r AS (SELECT customer_name, arr_inr_lakhs,
        ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank FROM customers WHERE {ACTIVE})
        SELECT rank, customer_name AS customer, ROUND(arr_inr_lakhs/100, 1) AS arr_cr,
        ROUND(100*SUM(arr_inr_lakhs) OVER (ORDER BY rank)/(SELECT SUM(arr_inr_lakhs) FROM r),1) AS cumulative_pct
        FROM r WHERE rank <= 15 ORDER BY rank""")

    audit = records("""SELECT severity, CASE WHEN status IN ('Remediated','Closed') THEN 'Closed'
        WHEN status='Accepted Risk' THEN 'Accepted risk' ELSE 'Open' END AS state, COUNT(*) AS n
        FROM audit_findings GROUP BY 1,2""")
    audit_rows = []
    for sev in ["Critical", "High", "Medium", "Low"]:
        row = {"severity": sev}
        for a in audit:
            if a["severity"] == sev:
                row[a["state"]] = a["n"]
        audit_rows.append(row)

    burnout = records("""SELECT employee_name AS engineer, ROUND(AVG(burnout_risk_score),1) AS avg_burnout,
        SUM(pages_received_count) AS pages FROM oncall_rotations GROUP BY 1 ORDER BY 2 DESC LIMIT 10""")

    renewals = records(f"""SELECT CASE WHEN contract_renewal_date < DATE '2026-03-31' THEN 'Past due'
        WHEN contract_renewal_date < DATE '2026-09-30' THEN '0-6 months'
        WHEN contract_renewal_date < DATE '2027-03-31' THEN '6-12 months'
        ELSE 'Over 12 months' END AS bucket, ROUND(SUM(arr_inr_lakhs)/100,1) AS arr_cr, COUNT(*) AS customers
        FROM customers WHERE {ACTIVE} GROUP BY 1""")
    order = ["Past due", "0-6 months", "6-12 months", "Over 12 months"]
    renewals.sort(key=lambda r: order.index(r["bucket"]))

    return {"revenue": list(quarters.values()), "concentration": concentration, "audit": audit_rows,
            "burnout": burnout, "renewals": renewals}
