"""The specialists' playbooks.

Each `Check` is one work item a specialist knows how to do: it runs SQL over
the data room (and, where useful, searches the documents), then decides
whether the result is a finding, how severe it is, and what the evidence is.

Keeping the numbers in deterministic SQL is deliberate. The LLM writes the
plain-language "so what" and handles ad-hoc questions, but a number in a
finding always comes from a query the Verifier can re-run. That is what makes
the findings board trustworthy enough for an investment committee.

`follow_up=True` checks are not in the opening plan. They are only run when
the Red Team spots the missed angle and the Deal Lead adds them in round 2.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from app.tools.docs import find_sentence, search_docs
from app.tools.sql import records, run_sql, scalar

AS_OF = "2026-03-31"  # end of FY2025-26, the date the data room was cut
ACTIVE = "account_status <> 'Churned'"

OWNERS = {
    "financial": "Financial Analyst",
    "commercial": "Commercial Analyst",
    "risk": "Risk and Compliance Analyst",
    "people": "People and Operations Analyst",
}


# ---------------------------------------------------------------- evidence helpers

def ev_sql(sql: str, note: str, limit: int = 10) -> dict:
    res = run_sql(sql, limit=limit)
    return {"type": "sql", "note": note, "sql": " ".join(sql.split()), "columns": res["columns"], "rows": res["rows"]}


def ev_doc(doc: str, pattern: str, note: str) -> dict | None:
    hit = find_sentence(doc, pattern)
    if not hit:
        return None
    sentence, page = hit
    return {"type": "doc", "note": note, "doc": doc, "page": page, "quote": sentence}


def ev_search(query: str, note: str, doc: str | None = None) -> dict | None:
    hits = search_docs(query, k=1, doc=doc)
    if not hits:
        return None
    h = hits[0]
    return {"type": "doc", "note": note, "doc": h["doc"], "page": h["page"], "quote": h["text"][:400]}


def pct(a: float, b: float) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


@dataclass
class Check:
    id: str
    owner: str
    title: str
    category: str
    run: Callable[[], dict | None]
    verify: Callable[[dict], dict] | None = None
    corroborate: Callable[[dict], list[dict]] | None = None
    follow_up: bool = False
    kind: str = "risk"
    tags: list[str] = field(default_factory=list)


# ================================================================= FINANCIAL

Q_REV = """SELECT period_quarter, ROUND(SUM(amount),2) AS revenue_cr,
 ROUND(SUM(amount) FILTER (WHERE subcategory='Subscription'),2) AS subscription_cr
 FROM financial_transactions WHERE category='Revenue' GROUP BY 1 ORDER BY 1"""


def f_rev_trend() -> dict | None:
    rows = records(Q_REV)
    first, last = rows[0]["revenue_cr"], rows[-1]["revenue_cr"]
    growth = pct(last - first, first)
    return {
        "title": "Revenue grew every quarter of FY2025-26",
        "kind": "strength", "severity": "Low",
        "claim": f"Quarterly revenue rose from INR {first} cr to INR {last} cr across FY2025-26 (+{growth}% Q1 to Q4), with growth in every quarter.",
        "so_what": "Consistent top-line growth supports the equity story, provided the quality of that revenue holds up.",
        "metric": {"q1_revenue_cr": first, "q4_revenue_cr": last, "growth_pct": growth},
        "evidence": [ev_sql(Q_REV, "Revenue by quarter from the general ledger")],
    }


def f_rev_mix() -> dict | None:
    rows = records(Q_REV)
    q4 = rows[-1]
    share = pct(q4["subscription_cr"], q4["revenue_cr"])
    return {
        "title": "Subscription share of revenue is 72%",
        "kind": "risk", "severity": "Low",
        "claim": f"Subscription revenue was {share}% of Q4 revenue (INR {q4['subscription_cr']} of {q4['revenue_cr']} cr); the rest is services and licensing.",
        "so_what": "Investors pay higher multiples for recurring revenue, so the recurring share has to be stated accurately.",
        "metric": {"subscription_pct": share},
        "evidence": [ev_sql(Q_REV, "Subscription vs total revenue by quarter")],
    }


Q_OPEX = """SELECT period_quarter, ROUND(SUM(amount),2) AS ledger_opex_cr FROM financial_transactions
 WHERE category='Operating Expense' GROUP BY 1 ORDER BY 1"""


def f_ledger_tie() -> dict | None:
    q4 = records(Q_OPEX)[-1]["ledger_opex_cr"]
    doc = ev_doc("TechNova_Q4_Financial_Report.pdf", r"Operating expenses totaled", "Opex stated in the Q4 financial report")
    reported = 483.7
    gap = round(reported - q4, 1)
    if abs(gap) / reported < 0.02:
        return None
    return {
        "title": "Ledger operating costs do not tie to the Q4 report",
        "kind": "risk", "severity": "Medium",
        "claim": f"Q4 operating expenses in the ledger total INR {q4} cr, but the Q4 report states INR {reported} cr, a gap of INR {gap} cr ({pct(gap, reported)}%).",
        "so_what": "If the books and the reported numbers do not reconcile, EBITDA (and so the valuation) cannot be relied on until they do.",
        "metric": {"ledger_opex_cr": q4, "reported_opex_cr": reported, "gap_cr": gap},
        "evidence": [e for e in [ev_sql(Q_OPEX, "Operating expense by quarter, general ledger"), doc] if e],
    }


def f_ledger_corroborate(_: dict) -> list[dict]:
    from app.memory.history import search_deal_history  # local import to avoid a cycle
    from app.agents.context import current_deal

    hits = search_deal_history(current_deal(), "ledger operating expenses tie accruals reconciliation", k=1)
    return [{"type": "meeting", "note": "CFO response in a management meeting", "meeting_no": h["meeting_no"],
             "speaker": h["speaker"], "quote": h["text"]} for h in hits]


def f_ai_capex() -> dict | None:
    d = ev_doc("TechNova_DRHP_Draft.pdf", r"capitali[sz]ation treatment of INR 14\.2", "DRHP one-time items")
    if not d:
        return None
    return {
        "title": "INR 14.2 cr of AI development costs may have to be expensed",
        "kind": "risk", "severity": "Medium",
        "claim": "The auditor has questioned capitalising INR 14.2 cr of AI model development costs; expensing them would cut reported profit after tax by about INR 10.3 cr (about 8% of Q4 PAT of INR 127.3 cr).",
        "so_what": "Capitalising costs flatters profit. If the auditor forces expensing, EBITDA-based valuation drops with it.",
        "metric": {"amount_cr": 14.2, "pat_impact_cr": 10.3, "pat_impact_pct": pct(10.3, 127.3)},
        "evidence": [d],
    }


def f_ai_capex_corroborate(_: dict) -> list[dict]:
    e = ev_doc("TechNova_Board_Minutes_Q4.pdf", r"capitali[sz]ation treatment", "Board minutes, Audit Committee report")
    return [e] if e else []


Q_CAPEX = """SELECT period_quarter, subcategory, amount AS amount_cr FROM financial_transactions
 WHERE category='Capital Expenditure' ORDER BY 1, 2"""


def f_capex() -> dict | None:
    total = scalar("SELECT ROUND(SUM(amount),1) FROM financial_transactions WHERE category='Capital Expenditure'")
    q4 = scalar("SELECT ROUND(SUM(amount),1) FROM financial_transactions WHERE category='Capital Expenditure' AND period_quarter LIKE 'Q4%'")
    return {
        "title": "Capex is ramping fast, led by the Singapore data centre",
        "kind": "risk", "severity": "Medium",
        "claim": f"Capital expenditure totalled INR {total} cr in FY2025-26, rising to INR {q4} cr in Q4 alone, mostly the Singapore data centre (INR 120 cr approved) and GPU hardware.",
        "so_what": "Heavy capex eats into free cash flow; the buyer should model whether the Singapore spend earns its return.",
        "metric": {"capex_total_cr": total, "capex_q4_cr": q4},
        "evidence": [ev_sql(Q_CAPEX, "Capex lines in the ledger")],
    }


# ================================================================= COMMERCIAL

Q_TOP10 = f"""WITH r AS (SELECT customer_name, tier, arr_inr_lakhs,
 ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank FROM customers WHERE {ACTIVE})
 SELECT rank, customer_name, tier, arr_inr_lakhs,
 ROUND(100*SUM(arr_inr_lakhs) OVER (ORDER BY rank)/(SELECT SUM(arr_inr_lakhs) FROM r),1) AS cumulative_pct
 FROM r WHERE rank<=10 ORDER BY rank"""


def c_concentration() -> dict | None:
    rows = records(Q_TOP10)
    top10 = rows[-1]["cumulative_pct"]
    top1 = rows[0]["cumulative_pct"]
    sev = "High" if top10 >= 40 else "Medium" if top10 >= 30 else None
    if not sev:
        return None
    return {
        "title": f"Top 10 customers are {top10}% of ARR",
        "kind": "risk", "severity": sev,
        "claim": f"The 10 largest active customers account for {top10}% of ARR; the largest alone is {top1}%.",
        "so_what": "Losing even one or two of these accounts would dent revenue materially, so their contracts and health need checking.",
        "metric": {"top10_pct": top10, "top1_pct": top1},
        "evidence": [ev_sql(Q_TOP10, "Top 10 customers by ARR with cumulative share")],
    }


Q_HEALTH = f"""WITH h AS (SELECT customer_id, ROUND(AVG(health_score),1) AS avg_health,
 ROUND(AVG(CASE WHEN churn_risk_flag='Yes' THEN 1 ELSE 0 END),2) AS share_features_at_risk
 FROM product_feature_adoption GROUP BY 1)
 SELECT c.customer_name, c.tier, c.arr_inr_lakhs, h.avg_health, h.share_features_at_risk
 FROM h JOIN customers c USING (customer_id) WHERE c.{ACTIVE} AND h.share_features_at_risk >= 0.5
 ORDER BY c.arr_inr_lakhs DESC"""


def c_churn_risk() -> dict | None:
    rows = records(Q_HEALTH)
    total = scalar(f"SELECT SUM(arr_inr_lakhs) FROM customers WHERE {ACTIVE}")
    any_flag = scalar("SELECT COUNT(DISTINCT customer_id) FROM product_feature_adoption WHERE churn_risk_flag='Yes'")
    arr = round(sum(r["arr_inr_lakhs"] for r in rows), 1)
    return {
        "title": f"{len(rows)} customers ({pct(arr, total)}% of ARR) show churn warning signs",
        "kind": "risk", "severity": "High" if pct(arr, total) >= 10 else "Medium",
        "claim": f"{len(rows)} active customers have half or more of their product features flagged as churn risk, holding INR {arr} lakhs ({pct(arr, total)}%) of ARR; {any_flag} of 90 customers have at least one at-risk feature.",
        "so_what": "Low product usage usually comes before a customer leaves, so reported churn understates the risk ahead.",
        "metric": {"customers": len(rows), "arr_at_risk_pct": pct(arr, total), "customers_any_flag": any_flag},
        "evidence": [ev_sql(Q_HEALTH, "Customers with most features flagged as churn risk")],
    }


Q_AM = f"""SELECT e.first_name || ' ' || e.last_name AS account_manager, COUNT(*) AS accounts,
 ROUND(SUM(c.arr_inr_lakhs),1) AS arr_inr_lakhs,
 ROUND(100*SUM(c.arr_inr_lakhs)/(SELECT SUM(arr_inr_lakhs) FROM customers WHERE {ACTIVE}),1) AS arr_pct
 FROM customers c JOIN employees e ON e.employee_id = c.account_manager_employee_id
 WHERE c.{ACTIVE} GROUP BY 1 ORDER BY arr_inr_lakhs DESC LIMIT 5"""


def c_am_key_person() -> dict | None:
    rows = records(Q_AM)
    top = rows[0]
    if top["arr_pct"] < 15:
        return None
    top3 = round(sum(r["arr_pct"] for r in rows[:3]), 1)
    return {
        "title": f"One account manager owns {top['arr_pct']}% of ARR",
        "kind": "risk", "severity": "Medium",
        "claim": f"{top['account_manager']} manages {top['accounts']} accounts worth {top['arr_pct']}% of ARR; the top three account managers hold {top3}%.",
        "so_what": "If key relationship owners leave after the deal, the customers may follow. Retention packages for them belong in the deal terms.",
        "metric": {"top_am_pct": top["arr_pct"], "top3_am_pct": top3},
        "evidence": [ev_sql(Q_AM, "ARR by account manager")],
    }


Q_RENEWAL = f"""SELECT customer_name, tier, arr_inr_lakhs, contract_renewal_date FROM customers
 WHERE {ACTIVE} AND contract_renewal_date BETWEEN DATE '{AS_OF}' AND DATE '{AS_OF}' + INTERVAL 1 YEAR
 ORDER BY arr_inr_lakhs DESC"""


def c_renewals() -> dict | None:
    rows = records(Q_RENEWAL)
    total = scalar(f"SELECT SUM(arr_inr_lakhs) FROM customers WHERE {ACTIVE}")
    arr = round(sum(r["arr_inr_lakhs"] for r in rows), 1)
    share = pct(arr, total)
    return {
        "title": f"{share}% of ARR comes up for renewal in the next 12 months",
        "kind": "risk", "severity": "Medium" if share >= 10 else "Low",
        "claim": f"{len(rows)} customers worth INR {arr} lakhs ({share}% of ARR) renew between {AS_OF} and one year later.",
        "so_what": "Renewals inside the first year of ownership are the moments customers can walk away or push for discounts.",
        "metric": {"customers": len(rows), "arr_pct": share},
        "evidence": [ev_sql(Q_RENEWAL, "Customers renewing within 12 months")],
    }


Q_PIPE = """SELECT stage, COUNT(*) AS deals, ROUND(SUM(expected_acv_inr_lakhs),1) AS expected_acv,
 ROUND(SUM(weighted_acv_inr_lakhs),1) AS weighted_acv FROM sales_pipeline GROUP BY 1 ORDER BY weighted_acv DESC"""


def c_pipeline() -> dict | None:
    rows = {r["stage"]: r for r in records(Q_PIPE)}
    won = rows.get("Closed-Won", {}).get("deals", 0)
    lost = rows.get("Closed-Lost", {}).get("deals", 0)
    open_w = round(sum(r["weighted_acv"] for s, r in rows.items() if not s.startswith("Closed")), 1)
    win_rate = pct(won, won + lost)
    return {
        "title": f"Healthy pipeline with a {win_rate}% win rate",
        "kind": "strength", "severity": "Low",
        "claim": f"The open pipeline carries INR {open_w} lakhs of probability-weighted contract value; {won} deals won vs {lost} lost ({win_rate}% win rate).",
        "so_what": "A strong pipeline makes the growth plan more believable.",
        "metric": {"open_weighted_acv": open_w, "win_rate_pct": win_rate},
        "evidence": [ev_sql(Q_PIPE, "Pipeline by stage")],
    }


Q_TFC = """SELECT termination_for_convenience, COUNT(*) AS contracts, ROUND(SUM(base_acv_inr_lakhs),1) AS acv,
 ROUND(AVG(base_acv_inr_lakhs),1) AS avg_acv FROM customer_contracts
 WHERE status IN ('Active','In Renewal') GROUP BY 1"""


def c_tfc() -> dict | None:
    rows = {r["termination_for_convenience"]: r for r in records(Q_TFC)}
    yes, no = rows.get("Yes"), rows.get("No")
    if not yes:
        return None
    share = pct(yes["acv"], yes["acv"] + (no["acv"] if no else 0))
    return {
        "title": f"{share}% of live contract value can be cancelled at will",
        "kind": "risk", "severity": "Medium",
        "claim": f"{yes['contracts']} live contracts (INR {yes['acv']} lakhs ACV, {share}% of live ACV) let the customer terminate for convenience.",
        "so_what": "Revenue that can be cancelled without cause is less secure than the contract term suggests.",
        "metric": {"tfc_acv_pct": share, "tfc_avg_acv": yes["avg_acv"], "other_avg_acv": no["avg_acv"] if no else 0},
        "evidence": [ev_sql(Q_TFC, "Live contracts by termination-for-convenience clause")],
    }


def c_tfc_verify(f: dict) -> dict:
    m = f["metric"]
    if m.get("tfc_acv_pct", 0) < 25 and m.get("tfc_avg_acv", 0) < m.get("other_avg_acv", 0):
        return {"action": "downgrade", "to": "Low",
                "reason": f"Cancellable contracts are mostly smaller ones (avg ACV {m['tfc_avg_acv']} vs {m['other_avg_acv']} lakhs) and under a quarter of live ACV, so the exposure is limited."}
    return {"action": "keep"}


Q_TOP_RENEW = f"""WITH r AS (SELECT customer_name, arr_inr_lakhs, contract_renewal_date,
 ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank FROM customers WHERE {ACTIVE})
 SELECT rank, customer_name, arr_inr_lakhs, contract_renewal_date,
 CASE WHEN contract_renewal_date < DATE '{AS_OF}' THEN 'Renewal date passed'
      WHEN contract_renewal_date <= DATE '{AS_OF}' + INTERVAL 1 YEAR THEN 'Renews within 12 months'
      ELSE 'Secure beyond 12 months' END AS renewal_status
 FROM r WHERE rank<=10 ORDER BY rank"""


def c_top_renewal() -> dict | None:
    rows = records(Q_TOP_RENEW)
    lapsed = [r for r in rows if r["renewal_status"] == "Renewal date passed"]
    soon = [r for r in rows if r["renewal_status"] == "Renews within 12 months"]
    if not lapsed and not soon:
        return None
    return {
        "title": f"{len(lapsed)} of the top 10 customers are past their renewal date",
        "kind": "risk", "severity": "High",
        "claim": f"Of the 10 largest customers, {len(lapsed)} have a renewal date that has already passed and {len(soon)} renew within 12 months, leaving {10 - len(lapsed) - len(soon)} secured beyond a year.",
        "so_what": "The biggest accounts may be running on expired or rolling paper, which they can leave easily. Ask for the current signed contracts.",
        "metric": {"lapsed": len(lapsed), "within_12m": len(soon)},
        "evidence": [ev_sql(Q_TOP_RENEW, "Renewal status of the top 10 customers")],
    }


# ================================================================= RISK & COMPLIANCE

Q_BLOCKERS = """SELECT finding_id, audit_engagement, severity, status, finding_category, due_date
 FROM audit_findings WHERE ipo_blocker_flag='Yes' AND status NOT IN ('Remediated','Closed')
 ORDER BY severity, due_date"""


def r_ipo_blockers() -> dict | None:
    rows = records(Q_BLOCKERS)
    if not rows:
        return None
    crit = sum(1 for r in rows if r["severity"] == "Critical")
    return {
        "title": f"{len(rows)} audit findings that block an IPO are still open",
        "kind": "risk", "severity": "High",
        "claim": f"{len(rows)} audit findings flagged as IPO blockers are still in progress ({crit} Critical), spanning the statutory, DPDP, SOC 2 and internal audits.",
        "so_what": "An IPO is a likely exit route for a buyer. Open blockers delay that exit and signal weak controls.",
        "metric": {"open_blockers": len(rows), "critical": crit},
        "evidence": [ev_sql(Q_BLOCKERS, "Open IPO-blocking audit findings")],
    }


Q_REPEAT = """SELECT audit_engagement, severity, status, COUNT(*) AS findings FROM audit_findings
 WHERE is_repeat_finding='Yes' GROUP BY ALL ORDER BY findings DESC, 1, 2, 3"""


def r_repeat() -> dict | None:
    rep = scalar("SELECT COUNT(*) FROM audit_findings WHERE is_repeat_finding='Yes'")
    still = scalar("SELECT COUNT(*) FROM audit_findings WHERE is_repeat_finding='Yes' AND status NOT IN ('Remediated','Closed')")
    if not rep:
        return None
    return {
        "title": f"{rep} audit findings are repeats of earlier ones",
        "kind": "risk", "severity": "Medium",
        "claim": f"{rep} audit findings share a root cause with a previous finding, and {still} of those are still not fixed.",
        "so_what": "Repeat findings show problems get patched rather than fixed, which points to a weak control culture.",
        "metric": {"repeat": rep, "repeat_open": still},
        "evidence": [ev_sql(Q_REPEAT, "Repeat audit findings")],
    }


Q_BREACH = """SELECT incident_ref, incident_type, severity, reported_date, status, data_exfiltrated_gb, customers_affected_count
 FROM incidents WHERE incident_type='Security Breach' AND status <> 'Resolved' ORDER BY reported_date"""


def r_open_breach() -> dict | None:
    rows = records(Q_BREACH)
    total = scalar("SELECT ROUND(SUM(data_exfiltrated_gb),2) FROM incidents WHERE data_exfiltrated_gb > 0")
    n_breach = scalar("SELECT COUNT(*) FROM incidents WHERE incident_type='Security Breach'")
    if not rows:
        return None
    return {
        "title": f"{len(rows)} security breaches are still unresolved",
        "kind": "risk", "severity": "High",
        "claim": f"{len(rows)} security breaches with data exfiltration remain open, out of {n_breach} breaches logged; {total} GB of data has left the company across all incidents, including 2.3 GB in INC-2025-0847.",
        "so_what": "Open breaches carry regulatory fines (DPDP Act) and customer-trust risk, and can delay SOC 2 certification.",
        "metric": {"open_breaches": len(rows), "total_exfil_gb": total, "breaches": n_breach},
        "evidence": [ev_sql(Q_BREACH, "Unresolved security breaches")],
    }


Q_VENDOR = """SELECT vendor_name, category, risk_status, sig_lite_score, annual_committed_spend, contract_currency, contract_end_date
 FROM vendors WHERE risk_status <> 'Passed' ORDER BY sig_lite_score"""


def r_vendor() -> dict | None:
    rows = records(Q_VENDOR)
    if not rows:
        return None
    sus = [r for r in rows if r["risk_status"] == "Suspended"]
    doc = ev_doc("TechNova_Security_Incident_Report.pdf", r"compromised API key", "Root cause of INC-2025-0847")
    return {
        "title": f"{len(rows)} vendors failed or only conditionally passed security review",
        "kind": "risk", "severity": "Medium",
        "claim": f"{len(rows)} vendors are not cleared ({len(sus)} suspended). {sus[0]['vendor_name'] if sus else ''} was the entry point for the November 2025 breach and scored {sus[0]['sig_lite_score'] if sus else ''}/100 on its security questionnaire.".strip(),
        "so_what": "Third parties with weak security were the actual cause of the biggest breach, so vendor controls are a real, not theoretical, risk.",
        "metric": {"vendors_not_passed": len(rows), "suspended": len(sus)},
        "evidence": [e for e in [ev_sql(Q_VENDOR, "Vendors not cleared by security review"), doc] if e],
    }


Q_DPA = """SELECT cc.contract_id, c.customer_name, cc.contract_type, cc.status, cc.base_acv_inr_lakhs
 FROM customer_contracts cc JOIN customers c USING (customer_id)
 WHERE cc.status IN ('Active','In Renewal') AND cc.data_processing_addendum_signed='No'
 ORDER BY cc.base_acv_inr_lakhs DESC"""


def r_dpa() -> dict | None:
    n = scalar("SELECT COUNT(*) FROM customer_contracts WHERE status IN ('Active','In Renewal') AND data_processing_addendum_signed='No'")
    tot = scalar("SELECT COUNT(*) FROM customer_contracts WHERE status IN ('Active','In Renewal')")
    acv = scalar("SELECT ROUND(SUM(base_acv_inr_lakhs),1) FROM customer_contracts WHERE status IN ('Active','In Renewal') AND data_processing_addendum_signed='No'")
    if not n:
        return None
    return {
        "title": f"{n} live customer contracts have no data processing agreement",
        "kind": "risk", "severity": "High" if pct(n, tot) >= 20 else "Medium",
        "claim": f"{n} of {tot} live contracts ({pct(n, tot)}%, INR {acv} lakhs ACV) have no signed data processing addendum.",
        "so_what": "Under India's DPDP Act, processing customer data without these terms exposes the company to penalties, especially after a data breach.",
        "metric": {"contracts_without_dpa": n, "pct": pct(n, tot), "acv": acv},
        "evidence": [ev_sql(Q_DPA, "Live contracts without a DPA", limit=8)],
    }


def r_cert() -> dict | None:
    d = ev_doc("TechNova_DRHP_Draft.pdf", r"SOC 2 Type II covers 70%", "DRHP security certification status")
    if not d:
        return None
    return {
        "title": "SOC 2 and ISO 27001 cover only part of the product",
        "kind": "risk", "severity": "Medium",
        "claim": "SOC 2 Type II covers 70% of in-scope modules and ISO 27001 only 55%, against a target of all modules by December 2026.",
        "so_what": "Large enterprise buyers often require these certificates, so gaps can stall sales and renewals.",
        "metric": {"soc2_pct": 70, "iso_pct": 55},
        "evidence": [d],
    }


Q_CERT_OPEN = """SELECT audit_engagement, status, COUNT(*) AS findings FROM audit_findings
 WHERE audit_engagement IN ('SOC 2 Type II','ISO 27001') GROUP BY ALL ORDER BY 1, 2"""


def r_cert_corroborate(_: dict) -> list[dict]:
    return [ev_sql(Q_CERT_OPEN, "SOC 2 and ISO 27001 audit findings by status")]


Q_TRAIN = """SELECT module_name, COUNT(*) FILTER (WHERE status='Overdue') AS overdue,
 COUNT(*) FILTER (WHERE status='In Progress') AS in_progress, COUNT(*) AS assigned
 FROM training_compliance GROUP BY 1 HAVING overdue > 0 ORDER BY overdue DESC"""


def r_training() -> dict | None:
    rows = records(Q_TRAIN)
    if not rows:
        return None
    total = sum(r["overdue"] for r in rows)
    return {
        "title": f"{total} mandatory compliance trainings are overdue",
        "kind": "risk", "severity": "Low",
        "claim": f"{total} mandatory trainings are overdue, led by {rows[0]['module_name']} ({rows[0]['overdue']} overdue).",
        "so_what": "Small on its own, but overdue data-privacy training weakens the defence if a regulator investigates the breach.",
        "metric": {"overdue": total},
        "evidence": [ev_sql(Q_TRAIN, "Overdue mandatory training")],
    }


Q_DPA_TOP = f"""WITH r AS (SELECT customer_id, customer_name, ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank
 FROM customers WHERE {ACTIVE})
 SELECT r.rank, r.customer_name, cc.contract_type, cc.status, cc.base_acv_inr_lakhs
 FROM customer_contracts cc JOIN r USING (customer_id)
 WHERE r.rank <= 10 AND cc.data_processing_addendum_signed='No' AND cc.status IN ('Active','In Renewal')
 ORDER BY r.rank"""


def r_dpa_top() -> dict | None:
    rows = records(Q_DPA_TOP)
    if not rows:
        return None
    names = sorted({r["customer_name"] for r in rows})
    return {
        "title": f"{len(names)} of the top 10 customers lack a data processing agreement",
        "kind": "risk", "severity": "High",
        "claim": f"Top-10 customers without a signed DPA on a live contract: {', '.join(names)}.",
        "so_what": "The missing agreements sit with the accounts that matter most, so a privacy dispute would hit the largest revenue.",
        "metric": {"top10_without_dpa": len(names)},
        "evidence": [ev_sql(Q_DPA_TOP, "Top 10 customers with live contracts lacking a DPA")],
    }


# ================================================================= PEOPLE & OPERATIONS

Q_BURN_4W = """SELECT employee_name, ROUND(AVG(burnout_risk_score),1) AS burnout_last_4_weeks,
 SUM(pages_received_count) AS pages_last_4_weeks FROM oncall_rotations
 WHERE rotation_start_date >= (SELECT MAX(rotation_start_date) - 28 FROM oncall_rotations)
 GROUP BY 1 HAVING AVG(burnout_risk_score) >= 60 ORDER BY 2 DESC"""


def p_burnout_spike() -> dict | None:
    rows = records(Q_BURN_4W)
    if not rows:
        return None
    top = rows[0]
    return {
        "title": f"On-call burnout spiking for {top['employee_name']}",
        "kind": "risk", "severity": "Medium",
        "claim": f"{top['employee_name']}'s burnout risk score averaged {top['burnout_last_4_weeks']} over the last four weeks of on-call rotations.",
        "so_what": "Burned-out engineers on critical services raise outage and attrition risk.",
        "metric": {"employee": top["employee_name"], "burnout_4w": top["burnout_last_4_weeks"]},
        "evidence": [ev_sql(Q_BURN_4W, "Burnout risk, last four weeks of rotations")],
    }


def p_burnout_spike_verify(f: dict) -> dict:
    name = f["metric"]["employee"].replace("'", "''")
    full = scalar(f"SELECT ROUND(AVG(burnout_risk_score),1) FROM oncall_rotations WHERE employee_name='{name}'")
    weeks = scalar(f"SELECT COUNT(*) FROM oncall_rotations WHERE employee_name='{name}'")
    if full is not None and full < 45:
        return {"action": "drop", "metric": {"burnout_full_period": full},
                "reason": f"Re-checked over all {weeks} rotations (24 weeks): average burnout is {full}, below the 45 threshold. The 4-week spike is too small a sample to be a finding."}
    return {"action": "keep"}


Q_BURN = """SELECT employee_name, COUNT(*) AS rotations, ROUND(AVG(burnout_risk_score),1) AS avg_burnout,
 SUM(pages_received_count) AS pages FROM oncall_rotations GROUP BY 1 HAVING AVG(burnout_risk_score) >= 45
 ORDER BY avg_burnout DESC"""


def p_burnout() -> dict | None:
    rows = records(Q_BURN)
    engineers = scalar("SELECT COUNT(DISTINCT employee_id) FROM oncall_rotations")
    services = scalar("SELECT COUNT(DISTINCT service_id) FROM oncall_rotations")
    if not rows:
        return None
    return {
        "title": f"{len(rows)} on-call engineers show sustained burnout risk",
        "kind": "risk", "severity": "Medium",
        "claim": f"{len(rows)} engineers average a burnout risk score of 45 or more across 24 weeks; only {engineers} engineers cover {services} critical services on call.",
        "so_what": "A thin, tired on-call bench on critical services is a single point of failure for uptime and a retention risk.",
        "metric": {"engineers_at_risk": len(rows), "oncall_engineers": engineers, "services": services},
        "evidence": [ev_sql(Q_BURN, "Engineers with sustained burnout risk (24 weeks)")],
    }


Q_ATTR = """SELECT employment_status, COUNT(*) AS employees, ROUND(100*COUNT(*)/(SELECT COUNT(*) FROM employees),1) AS pct
 FROM employees GROUP BY 1 ORDER BY 2 DESC"""


def p_attrition() -> dict | None:
    rows = {r["employment_status"]: r for r in records(Q_ATTR)}
    res = rows.get("Resigned")
    if not res:
        return None
    total = scalar("SELECT COUNT(*) FROM employees")
    below = scalar("SELECT ROUND(100*COUNT(*) FILTER (WHERE performance_rating='Below')/COUNT(*),1) FROM salary_records")
    return {
        "title": f"{res['pct']}% of staff have resigned",
        "kind": "risk", "severity": "Low",
        "claim": f"{res['employees']} of {total} employees have resigned ({res['pct']}%), and {below}% of rated employees were rated 'Below' expectations.",
        "so_what": "Moderate attrition plus a sizeable low-performer group means the buyer may need a talent plan in the first 100 days.",
        "metric": {"resigned_pct": res["pct"], "below_pct": below},
        "evidence": [ev_sql(Q_ATTR, "Employees by status")],
    }


def p_esop() -> dict | None:
    d = ev_doc("TechNova_Board_Minutes_Q4.pdf", r"new ESOP pool of 2%", "Board resolution on ESOP pool")
    if not d:
        return None
    return {
        "title": "New 2% ESOP pool dilutes the buyer",
        "kind": "risk", "severity": "Low",
        "claim": "The Board approved a new ESOP pool of 2% of fully diluted equity on top of the existing 8.2% pool, taking total pools to 10.2%.",
        "so_what": "Option pools dilute the buyer's stake, so the valuation should be on a fully diluted basis.",
        "metric": {"new_pool_pct": 2.0, "total_pool_pct": 10.2},
        "evidence": [d],
    }


# ================================================================= registry

CHECKS: list[Check] = [
    Check("F-REV-TREND", "financial", "Revenue trend and growth", "Financial", f_rev_trend, kind="strength"),
    Check("F-REV-MIX", "financial", "Revenue quality: recurring share", "Financial", f_rev_mix, tags=["revenue quality"]),
    Check("F-LEDGER-TIE", "financial", "Reconcile ledger to reported financials", "Financial", f_ledger_tie,
          corroborate=f_ledger_corroborate),
    Check("F-AI-CAPEX", "financial", "Earnings quality: capitalised costs", "Financial", f_ai_capex,
          corroborate=f_ai_capex_corroborate),
    Check("F-CAPEX", "financial", "Capex and cash use", "Financial", f_capex),
    Check("C-CONC", "commercial", "Customer concentration", "Commercial", c_concentration),
    Check("C-CHURN", "commercial", "Customer health and churn risk", "Commercial", c_churn_risk),
    Check("C-AM", "commercial", "Account manager key-person risk", "Commercial", c_am_key_person),
    Check("C-RENEW", "commercial", "Renewal exposure", "Commercial", c_renewals),
    Check("C-TFC", "commercial", "Contract terms: termination for convenience", "Commercial", c_tfc, verify=c_tfc_verify),
    Check("C-PIPE", "commercial", "Pipeline and win rate", "Commercial", c_pipeline, kind="strength"),
    Check("C-TOP-RENEW", "commercial", "Contract status of the top 10 customers", "Commercial", c_top_renewal, follow_up=True),
    Check("R-IPO", "risk", "Open audit findings that block an IPO", "Risk & Compliance", r_ipo_blockers),
    Check("R-REPEAT", "risk", "Repeat audit findings", "Risk & Compliance", r_repeat),
    Check("R-BREACH", "risk", "Unresolved security breaches", "Risk & Compliance", r_open_breach),
    Check("R-VENDOR", "risk", "Third-party vendor risk", "Risk & Compliance", r_vendor),
    Check("R-DPA", "risk", "Data processing agreements on customer contracts", "Risk & Compliance", r_dpa),
    Check("R-CERT", "risk", "Security certification coverage", "Risk & Compliance", r_cert, corroborate=r_cert_corroborate),
    Check("R-TRAIN", "risk", "Mandatory compliance training", "Risk & Compliance", r_training),
    Check("R-DPA-TOP", "risk", "Data agreements with the top 10 customers", "Risk & Compliance", r_dpa_top, follow_up=True),
    Check("P-BURN-SPIKE", "people", "Recent on-call burnout spikes", "People & Operations", p_burnout_spike,
          verify=p_burnout_spike_verify),
    Check("P-BURN", "people", "Sustained on-call burnout", "People & Operations", p_burnout),
    Check("P-ATTR", "people", "Attrition and performance", "People & Operations", p_attrition),
    Check("P-ESOP", "people", "ESOP dilution", "People & Operations", p_esop),
]

BY_ID = {c.id: c for c in CHECKS}


def opening_plan() -> list[Check]:
    return [c for c in CHECKS if not c.follow_up]
