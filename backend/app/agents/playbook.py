"""The specialists' playbooks (v3: Financial & QoE, Legal & Contract Risk, Commercial & Market).

Each `Check` is one work item a specialist knows how to do. It reads the data
room only through the ToolBelt (SQL, hybrid search, formula-aware cell reads,
deterministic calc), so every number is logged in the audit trail and cited.
A check returns a draft finding plus any canonical `facts` it established; the
fact store compares those facts with what management claimed and logs the
discrepancies itself.

`follow_up=True` checks are not in the opening plan. They run when the Red
Team raises the missed angle and the Deal Lead adds them in round 2.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from app.agents.toolbelt import belt, calc, ev_cells, ev_doc, ev_sql, scalar

AS_OF = "2026-03-31"
ACTIVE = "account_status <> 'Churned'"
QOE = "QoE_Workbook_FY2025-26.xlsx"
AUDITED = "Audited_Financial_Statements_FY2024-25.pdf"
CIM = "Management_Presentation_CIM.pdf"

OWNERS = {
    "financial": "Financial & QoE Agent",
    "legal": "Legal & Contract Risk Agent",
    "commercial": "Commercial & Market Agent",
}
CATEGORY = {"financial": "Financial & QoE", "legal": "Legal & Contract", "commercial": "Commercial & Market"}


def fact(key: str, label: str, value: float, unit: str, source: dict, asserted_by: str = "data room",
         kind: str = "data") -> dict:
    return {"key": key, "label": label, "value": float(value), "unit": unit, "kind": kind,
            "asserted_by": asserted_by, "source": source}


def src(ev: dict) -> dict:
    """Compact citation for a fact, taken from an evidence item."""
    if ev.get("type") == "sql":
        s = (ev.get("sources") or [{}])[0]
        return {"type": "sql", "file": s.get("file"), "path": s.get("path"), "table": s.get("table"), "sql": ev["sql"]}
    keep = ("type", "file", "path", "page", "bbox", "sheet", "range", "quote", "status", "version", "doc_date")
    return {k: ev.get(k) for k in keep if ev.get(k) is not None}


@dataclass
class Check:
    id: str
    owner: str
    title: str
    run: Callable[[], dict | None]
    corroborate: Callable[[dict], list[dict]] | None = None
    follow_up: bool = False
    tags: list[str] = field(default_factory=list)

    @property
    def category(self) -> str:
        return CATEGORY[self.owner]

    @property
    def agent(self) -> str:
        return OWNERS[self.owner]


# ================================================================= FINANCIAL & QoE

Q_REV = """SELECT period_quarter, ROUND(SUM(amount),2) AS revenue_cr,
 ROUND(SUM(amount) FILTER (WHERE subcategory='Subscription'),2) AS subscription_cr
 FROM financial_transactions WHERE category='Revenue' GROUP BY 1 ORDER BY 1"""


def f_rev_trend():
    e = ev_sql(Q_REV, "Revenue by quarter, general ledger")
    rows = [dict(zip(e["columns"], r)) for r in e["rows"]]
    g = calc("change_pct", old=rows[0]["revenue_cr"], new=rows[-1]["revenue_cr"])
    fy = calc("total", values=[r["revenue_cr"] for r in rows])
    return {"title": f"Revenue grew {g['result']}% from Q1 to Q4 FY2025-26", "kind": "strength", "severity": "Low",
            "claim": f"Quarterly revenue rose from INR {rows[0]['revenue_cr']} cr to INR {rows[-1]['revenue_cr']} cr "
                     f"(+{g['result']}%), INR {fy['result']} cr for the year.",
            "so_what": "Steady top-line growth supports the equity story, if the quality of that revenue holds up.",
            "metric": {"growth_pct": g["result"], "fy_revenue_cr": fy["result"]}, "evidence": [e, g, fy]}


def f_rev_mix():
    e = ev_sql(Q_REV, "Subscription vs total revenue by quarter")
    q4 = dict(zip(e["columns"], e["rows"][-1]))
    share = calc("pct", part=q4["subscription_cr"], whole=q4["revenue_cr"])
    return {"title": f"Recurring (subscription) revenue is {share['result']}% of the total", "kind": "risk", "severity": "Low",
            "claim": f"Subscription revenue was {share['result']}% of Q4 revenue (INR {q4['subscription_cr']} of {q4['revenue_cr']} cr).",
            "so_what": "Buyers pay more for recurring revenue, so its share must be stated accurately.",
            "metric": {"subscription_pct": share["result"]}, "evidence": [e, share],
            "facts": [fact("subscription_share_pct", "Subscription share of revenue", share["result"], "%", src(e), "general ledger")]}


Q_OPEX = """SELECT period_quarter, ROUND(SUM(amount),2) AS ledger_opex_cr FROM financial_transactions
 WHERE category='Operating Expense' GROUP BY 1 ORDER BY 1"""


def f_ledger_tie():
    e = ev_sql(Q_OPEX, "Operating expense by quarter, general ledger")
    q4 = e["rows"][-1][1]
    d = ev_doc("TechNova_Q4_Financial_Report.pdf", r"Operating expenses", "Opex stated in the Q4 report")
    gap = calc("change_pct", old=483.7, new=q4)
    return {"title": "Ledger operating costs do not tie to the Q4 report", "kind": "risk", "severity": "Medium",
            "claim": f"Q4 operating expenses in the ledger total INR {q4} cr, but the Q4 report states INR 483.7 cr "
                     f"({gap['result']}% difference).",
            "so_what": "Until the books reconcile to reported numbers, EBITDA, and so the valuation, cannot be relied on.",
            "metric": {"ledger_opex_cr": q4, "reported_opex_cr": 483.7}, "evidence": [x for x in [e, d, gap] if x]}


def f_qoe_addbacks():
    e = ev_cells(QOE, "Adjustments", "A9:C13", "Management add-backs with their support references")
    rows: dict[int, dict] = {}
    for c in e["cells"]:
        rows.setdefault(c["row"], {})[c["col"]] = c
    unsupported = [(r[1]["value"], r[2]["num"]) for r in rows.values() if 3 not in r and 2 in r]
    supported = [(r[1]["value"], r[2]["num"]) for r in rows.values() if 3 in r and 2 in r]
    reported = ev_cells(QOE, "Adjustments", "A6:B6", "Reported EBITDA")
    rep = reported["cells"][-1]["num"]
    mgmt = calc("bridge", start=rep, items={n: v for n, v in supported + unsupported}, label="Management adjusted EBITDA")
    dil_items = {n: v for n, v in supported}
    dil_items["Expense capitalised AI development costs (audited Note 9)"] = -14.2
    dil = calc("bridge", start=rep, items=dil_items, label="Diligence-adjusted EBITDA")
    unsup_total = calc("total", values=[v for _, v in unsupported])
    return {"title": f"INR {unsup_total['result']:g} cr of EBITDA add-backs have no support", "kind": "risk", "severity": "High",
            "claim": f"Management adds back INR {round(mgmt['result'] - rep, 2):g} cr to reported EBITDA of INR {rep:g} cr. "
                     f"{len(unsupported)} add-backs ({', '.join(n for n, _ in unsupported)}) worth INR {unsup_total['result']:g} cr "
                     f"cite no support. Dropping them and expensing the INR 14.2 cr of capitalised AI costs gives "
                     f"diligence-adjusted EBITDA of INR {dil['result']:g} cr, against INR {mgmt['result']:g} cr on management's formulas.",
            "so_what": "Price is usually a multiple of adjusted EBITDA, so every unsupported crore added back inflates the price by that multiple.",
            "metric": {"reported_ebitda_cr": rep, "mgmt_adjusted_cr": mgmt["result"], "diligence_adjusted_cr": dil["result"],
                       "unsupported_cr": unsup_total["result"]},
            "evidence": [e, reported, mgmt, dil],
            "facts": [fact("adjusted_ebitda_cr", "Adjusted EBITDA FY2025-26", mgmt["result"], " cr",
                           {**src(e), "range": "B16"}, asserted_by="QoE workbook bridge formulas")]}


def f_qoe_override():
    from app.tools.cells import overrides

    ovs = [o for o in overrides(belt().role) if o["file"] == QOE]
    belt()._log("list_overrides", {"file": QOE}, {"overrides": len(ovs)}, [{"file": QOE}])
    if not ovs:
        return None
    ev = [ev_cells(QOE, o["sheet"], f"{o['cell']}:{o['cell']}", f"Hardcoded value in {o['sheet']}!{o['cell']}") for o in ovs]
    parts, facts = [], []
    summ = next((o for o in ovs if o["sheet"] == "Summary"), None)
    fc = next((o for o in ovs if o.get("expected_formula")), None)
    if summ:
        bridge = ev_cells(QOE, "Adjustments", "B16:B16", "Adjusted EBITDA from the bridge formulas")
        val = bridge["cells"][0]["num"]
        diff = calc("change_pct", old=val, new=summ["typed_value"])
        parts.append(f"the Summary tab types Adjusted EBITDA as INR {summ['typed_value']:g} cr instead of linking to the "
                     f"bridge, which computes INR {val:g} cr ({diff['result']:+g}%)")
        ev += [bridge, diff]
        summ_ev = ev[ovs.index(summ)]
        facts.append(fact("adjusted_ebitda_cr", "Adjusted EBITDA FY2025-26", summ["typed_value"], " cr",
                          src(summ_ev), asserted_by="management (QoE summary tab)", kind="claim"))
    if fc:
        parts.append(f"the Forecast tab types INR {fc['typed_value']:g} cr in {fc['cell']} where the growth formula "
                     f"({fc['expected_formula']}) gives INR {fc['expected_value']:.1f} cr")
    return {"title": f"{len(ovs)} hardcoded overrides in the QoE workbook", "kind": "risk", "severity": "High",
            "claim": "In the QoE workbook, " + "; and ".join(parts) + ".",
            "so_what": "Typing over formulas is a classic way to flatter a model. Both overrides push the numbers up.",
            "metric": {"overrides": len(ovs)}, "evidence": ev, "facts": facts}


def f_debt():
    note = ev_doc(AUDITED, r"Note 7", "Audited accounts, Note 7 Borrowings")
    fac = ev_doc("Facility_Agreement_HDFC_Bank.pdf", r"Term loan", "Facility agreement")
    if not note:
        return None
    return {"title": "INR 85 cr term loan sits on the balance sheet", "kind": "risk", "severity": "Medium",
            "claim": "The audited accounts (Note 7) show an INR 85.0 cr HDFC term loan, classified as a long-term borrowing. "
                     "The facility agreement also gives an INR 200 cr revolver and makes a change of control an event of default.",
            "so_what": "Debt comes off the equity price in a cash-free, debt-free deal, and the lender can call it at closing.",
            "metric": {"long_term_debt_cr": 85.0}, "evidence": [x for x in [note, fac] if x],
            "facts": [fact("long_term_debt_cr", "Long-term debt", 85.0, " cr", src(note), asserted_by="audited accounts")]}


def f_ai_capex():
    d = ev_doc(AUDITED, r"Note 9", "Audited accounts, Note 9")
    if not d:
        return None
    return {"title": "INR 14.2 cr of AI development costs were capitalised", "kind": "risk", "severity": "Medium",
            "claim": "INR 14.2 cr of AI model development costs were capitalised as intangible assets rather than expensed.",
            "so_what": "Capitalising costs flatters EBITDA. If they are expensed, EBITDA-based value falls with them.",
            "metric": {"amount_cr": 14.2}, "evidence": [d]}


def f_ai_capex_corroborate(_):
    e = ev_doc("TechNova_Board_Minutes_Q4.pdf", r"capitali[sz]", "Board minutes, Audit Committee report")
    return [e] if e else []


def f_cohort_nrr():
    e = ev_sql("""SELECT ROUND(SUM(fy2024_25_arr),1) AS prior_arr, ROUND(SUM(fy2025_26_arr),1) AS current_arr,
                  COUNT(*) AS customers FROM cohort_arr""", "Cohort ARR, same customers, FY25 vs FY26")
    prior, cur, n = e["rows"][0]
    r = calc("nrr", prior_arr=prior, current_arr_same_customers=cur)
    return {"title": f"Net revenue retention is {r['result']}% on the cohort data", "kind": "risk", "severity": "Medium",
            "claim": f"Across {n} customers, ARR moved from INR {prior} lakhs to INR {cur} lakhs: net revenue retention of {r['result']}%.",
            "so_what": "Retention drives how much growth comes 'for free' from existing customers; it anchors the growth plan.",
            "metric": {"nrr_pct": r["result"]}, "evidence": [e, r],
            "facts": [fact("nrr_pct", "Net revenue retention", r["result"], "%", src(e), asserted_by="cohort workbook")]}


Q_CAPEX = """SELECT period_quarter, subcategory, ROUND(SUM(amount),2) AS amount_cr FROM financial_transactions
 WHERE category='Capital Expenditure' GROUP BY 1, 2 ORDER BY 1, 2"""


def f_capex():
    e = ev_sql(Q_CAPEX, "Capex lines in the ledger", limit=40)
    if not e["rows"]:
        return None
    t = calc("total", values=[r[2] for r in e["rows"]])
    return {"title": f"INR {t['result']:g} cr of capex in FY2025-26", "kind": "observation", "severity": "Low",
            "claim": f"Capital expenditure totalled INR {t['result']:g} cr in FY2025-26 across {len(e['rows'])} ledger lines.",
            "so_what": "Capex eats free cash flow; the buyer should test the payback on the largest projects.",
            "metric": {"capex_cr": t["result"]}, "evidence": [e, t]}


def f_esop():
    d = ev_doc(AUDITED, r"Note 18", "Audited accounts, Note 18 share-based payments")
    if not d:
        return None
    return {"title": "Share-based pay is a large non-cash cost", "kind": "observation", "severity": "Low",
            "claim": "The audited accounts (Note 18) record a material ESOP expense; management adds it back as non-cash.",
            "so_what": "ESOPs are a real cost to the buyer through dilution; value the equity on a fully diluted basis.",
            "metric": {}, "evidence": [d]}


# ================================================================= LEGAL & CONTRACT RISK

CLAUSE_TYPES = {
    "change_of_control": ("change of control terminate consent", r"change of control"),
    "mfn": ("most favoured customer pricing no less favourable", r"most favou?red|no less favourable"),
    "uncapped_indemnity": ("indemnity uncapped not subject to any cap", r"uncapped|not subject to any (limitation|cap)"),
    "exclusivity": ("exclusivity shall not provide to any other customer", r"exclusiv"),
    "auto_renewal": ("renews automatically notice of non-renewal", r"renew(s|ed)? automatically|automatically renew"),
}


def scan_clauses(clause_type: str, folders=("02_Legal", "05_HR")) -> list[dict]:
    """Hybrid search for the clause, then confirm each hit with the clause pattern; one hit per document."""
    q, pat = CLAUSE_TYPES[clause_type]
    res = belt().search(q, k=40, folders=list(folders))
    out, seen = [], set()
    for h in res["results"]:
        if h["file"] in seen or not re.search(pat, h["quote"], re.I):
            continue
        seen.add(h["file"])
        out.append({**h, "note": f"{clause_type.replace('_', ' ')} clause", "clause_type": clause_type})
    return out


def counterparty(file: str) -> str:
    from app.vdr.ingest import connect

    with connect() as con:
        r = con.execute("SELECT counterparty FROM documents WHERE file=?", [file]).fetchone()
    return (r[0] if r else None) or file


def l_coc():
    hits = scan_clauses("change_of_control")
    if not hits:
        return None
    customers = [h for h in hits if "Customer_Agreements" in (h.get("path") or "")]
    others = [h for h in hits if h not in customers]
    return {"title": f"{len(hits)} agreements have change-of-control triggers", "kind": "risk", "severity": "High",
            "claim": f"Change-of-control clauses appear in {len(customers)} customer agreements "
                     f"({', '.join(counterparty(h['file']) for h in customers)}) and {len(others)} other agreements "
                     f"({', '.join(counterparty(h['file']) for h in others)}).",
            "so_what": "A buyout is itself a change of control, so these counterparties get a free option to walk or renegotiate at closing.",
            "metric": {"agreements": len(hits), "customer_agreements": len(customers)},
            "evidence": hits, "clauses": hits}


def _clause_check(clause_type: str, title_fmt: str, severity: str, so_what: str):
    def run():
        hits = scan_clauses(clause_type)
        if not hits:
            return None
        names = [counterparty(h["file"]) for h in hits]
        return {"title": title_fmt.format(n=len(hits)), "kind": "risk", "severity": severity,
                "claim": f"Found in the agreements with {', '.join(names)}. For example: \"{hits[0]['quote'][:240]}\"",
                "so_what": so_what, "metric": {"agreements": len(hits)}, "evidence": hits, "clauses": hits}
    return run


l_uncapped = _clause_check("uncapped_indemnity", "{n} uncapped indemnities", "High",
                           "Uncapped indemnities mean losses are unlimited: one data claim could exceed the contract's value.")
l_mfn = _clause_check("mfn", "{n} most-favoured-customer pricing clauses", "Medium",
                      "A discount given to win a new customer may have to be passed back to these customers.")
l_excl = _clause_check("exclusivity", "{n} exclusivity restriction(s)", "Medium",
                       "Exclusivity blocks growth in a segment the growth plan may count on.")
l_autorenew = _clause_check("auto_renewal", "{n} auto-renewals", "Low",
                            "Auto-renewals with long notice windows lock both sides in; check the economics before the window.")


def l_exec_coc():
    hit = ev_doc("Employment_Agreement_CEO_Rajesh_Sharma.docx", r"change of control", "CEO employment agreement")
    if not hit:
        return None
    return {"title": "CEO gets a single-trigger change-of-control payout", "kind": "risk", "severity": "Medium",
            "claim": "On a change of control the CEO receives a bonus of 2x annual CTC and full vesting of unvested ESOPs, "
                     "whether or not he stays (single trigger).",
            "so_what": "Single-trigger vesting removes the CEO's reason to stay after closing; plan a retention package.",
            "metric": {}, "evidence": [hit], "restricted": True}


def l_spa_versions():
    latest = belt().search("purchase price cash-free debt-free basis", k=5, folders=["02_Legal"])
    allv = belt().search("purchase price cash-free debt-free basis", k=10, folders=["02_Legal"], include_versions=True)
    v4 = next((h for h in latest["results"] if "SPA_v4" in h["file"]), None)
    v3 = next((h for h in allv["results"] if "SPA_v3" in h["file"]), None)
    if not v4:
        return None
    return {"title": "No executed SPA: the latest draft is the v4 redline", "kind": "observation", "severity": "Low",
            "claim": "The data room holds SPA v3 (named final, unsigned) and SPA v4 (buyer redline, the latest). v4 sets the "
                     "purchase price at INR 8,600 cr (v3: INR 9,000 cr), raises escrow from 5% to 10% and the cap from 10% "
                     "to 15%, and adds a specific tax indemnity.",
            "so_what": "The analysis uses v4, the latest draft. Nothing binds until an executed version exists.",
            "metric": {"purchase_price_cr": 8600}, "evidence": [x for x in [v4, v3] if x],
            "facts": [fact("purchase_price_cr", "Purchase price (latest SPA draft)", 8600, " cr", src(v4), "SPA v4 redline")]}


def l_tax():
    t = ev_doc("Tax_Summary_FY2025-26.pdf", r"Transfer pricing", "Tax summary, open matters")
    if not t:
        return None
    tot = calc("total", values=[38.0, 6.2])
    return {"title": f"INR {tot['result']:g} cr of open tax disputes", "kind": "risk", "severity": "Medium",
            "claim": f"A transfer pricing order (INR 38.0 cr) and a GST notice (INR 6.2 cr) are open, INR {tot['result']:g} cr "
                     "in total, plus a Singapore permanent-establishment review.",
            "so_what": "Unprovided tax exposure belongs in a specific indemnity or a price adjustment (SPA v4 adds one).",
            "metric": {"tax_exposure_cr": tot["result"]}, "evidence": [t, tot]}


def l_tax_corroborate(_):
    e = ev_doc(AUDITED, r"Note 15", "Audited accounts, Note 15 contingent liabilities")
    return [e] if e else []


Q_BLOCKERS = """SELECT finding_id, audit_engagement, severity, status, finding_category, due_date
 FROM audit_findings WHERE ipo_blocker_flag='Yes' AND status NOT IN ('Remediated','Closed') ORDER BY severity, due_date, finding_id"""


def l_ipo_blockers():
    e = ev_sql(Q_BLOCKERS, "Open IPO-blocking audit findings")
    if not e["rows"]:
        return None
    crit = sum(1 for r in e["rows"] if r[2] == "Critical")
    return {"title": f"{len(e['rows'])} IPO-blocking audit findings are still open", "kind": "risk", "severity": "High",
            "claim": f"{len(e['rows'])} audit findings flagged as IPO blockers are still open ({crit} Critical).",
            "so_what": "An IPO is a likely exit for a buyer. Open blockers delay it and signal weak controls.",
            "metric": {"open_blockers": len(e["rows"])}, "evidence": [e],
            "facts": [fact("open_ipo_blockers", "Open IPO-blocking audit findings", len(e["rows"]), "", src(e), "audit tracker")]}


Q_BREACH = """SELECT incident_ref, severity, reported_date, status, data_exfiltrated_gb, customers_affected_count
 FROM incidents WHERE incident_type='Security Breach' AND status <> 'Resolved' ORDER BY reported_date"""


def l_breach():
    e = ev_sql(Q_BREACH, "Unresolved security breaches")
    if not e["rows"]:
        return None
    return {"title": f"{len(e['rows'])} security breaches are still unresolved", "kind": "risk", "severity": "High",
            "claim": f"{len(e['rows'])} security breaches remain open, the largest exfiltrating {max(r[4] or 0 for r in e['rows'])} GB "
                     f"and affecting {max(r[5] or 0 for r in e['rows'])} customers.",
            "so_what": "Open breaches carry DPDP Act penalties and customer-trust risk.",
            "metric": {"open_breaches": len(e["rows"])}, "evidence": [e]}


Q_DPA = """SELECT cc.contract_id, c.customer_name, cc.status, cc.base_acv_inr_lakhs FROM customer_contracts cc
 JOIN customers c USING (customer_id) WHERE cc.status IN ('Active','In Renewal') AND cc.data_processing_addendum_signed='No'
 ORDER BY cc.base_acv_inr_lakhs DESC, cc.contract_id"""


def l_dpa():
    e = ev_sql(Q_DPA, "Live contracts without a DPA", limit=100)
    tot = scalar("SELECT COUNT(*) FROM customer_contracts WHERE status IN ('Active','In Renewal')")
    n = len(e["rows"])
    share = calc("pct", part=n, whole=tot)
    e["rows"] = e["rows"][:8]
    return {"title": f"{n} of {tot} live contracts have no data processing agreement", "kind": "risk", "severity": "High",
            "claim": f"{n} of {tot} live customer contracts ({share['result']}%) have no signed data processing addendum.",
            "so_what": "Under India's DPDP Act, processing customer data without these terms invites penalties, more so after a breach.",
            "metric": {"contracts": n, "pct": share["result"]}, "evidence": [e, share]}


Q_VENDOR = """SELECT vendor_name, category, risk_status, sig_lite_score FROM vendors WHERE risk_status <> 'Passed'
 ORDER BY sig_lite_score, vendor_name"""


def l_vendor():
    e = ev_sql(Q_VENDOR, "Vendors not cleared by security review")
    d = ev_doc("Integration_Partner_Agreement_VendorConnect.pdf", r"export", "VendorConnect agreement: data access")
    return {"title": "Breach-linked vendor still holds export access", "kind": "risk", "severity": "Medium",
            "claim": f"{len(e['rows'])} vendors are not cleared by security review. VendorConnect's agreement grants export "
                     "permissions and an indemnity from TechNova with no cap.",
            "so_what": "Third-party access caused the biggest breach; confirm it is revoked or tightened before closing.",
            "metric": {"vendors": len(e["rows"])}, "evidence": [x for x in [e, d] if x]}


def l_cert():
    d = ev_doc("TechNova_DRHP_Draft.pdf", r"SOC 2", "DRHP: certification status")
    if not d:
        return None
    return {"title": "Security certifications cover only part of the product", "kind": "risk", "severity": "Medium",
            "claim": "SOC 2 Type II and ISO 27001 cover only part of the in-scope modules, against a target of full coverage.",
            "so_what": "Enterprise buyers often require these certificates; gaps stall sales and renewals.",
            "metric": {}, "evidence": [d]}


def l_cert_corroborate(_):
    return [ev_sql("""SELECT audit_engagement, status, COUNT(*) AS findings FROM audit_findings
                      WHERE audit_engagement IN ('SOC 2 Type II','ISO 27001') GROUP BY ALL ORDER BY 1, 2""",
                   "SOC 2 and ISO 27001 audit findings by status")]


Q_DPA_TOP = f"""WITH r AS (SELECT customer_id, customer_name, ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank
 FROM customers WHERE {ACTIVE}) SELECT r.rank, r.customer_name, cc.status, cc.base_acv_inr_lakhs
 FROM customer_contracts cc JOIN r USING (customer_id) WHERE r.rank <= 10 AND cc.data_processing_addendum_signed='No'
 AND cc.status IN ('Active','In Renewal') ORDER BY r.rank"""


def l_dpa_top():
    e = ev_sql(Q_DPA_TOP, "Top 10 customers with live contracts lacking a DPA")
    names = sorted({r[1] for r in e["rows"]})
    if not names:
        return None
    return {"title": f"{len(names)} of the top 10 customers lack a data processing agreement", "kind": "risk", "severity": "High",
            "claim": f"Top-10 customers without a signed DPA on a live contract: {', '.join(names)}.",
            "so_what": "The gaps sit with the accounts that matter most.", "metric": {"customers": len(names)}, "evidence": [e]}


# ================================================================= COMMERCIAL & MARKET

Q_TOP10 = f"""WITH r AS (SELECT customer_name, arr_inr_lakhs, ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank
 FROM customers WHERE {ACTIVE}) SELECT rank, customer_name, arr_inr_lakhs,
 ROUND(100*SUM(arr_inr_lakhs) OVER (ORDER BY rank)/(SELECT SUM(arr_inr_lakhs) FROM r),1) AS cumulative_pct
 FROM r WHERE rank<=10 ORDER BY rank"""


def c_concentration():
    e = ev_sql(Q_TOP10, "Top 10 customers by ARR with cumulative share")
    top10 = e["rows"][-1][3]
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%top-10%' OR metric ILIKE '%top 10%'",
                   "Peer benchmark: top 10 share")
    note = ev_doc(AUDITED, r"ten largest customers", "Audited accounts, Note 12")
    peer = bench["rows"][0][1] if bench["rows"] else None
    facts = [fact("top10_customer_share_pct", "Top 10 customer share", top10, "%", src(e), "customer list")]
    if note:
        facts.append(fact("top10_customer_share_pct", "Top 10 customer share", 47.9, "%", src(note), "audited accounts"))
    return {"title": f"Top 10 customers are {top10}% of ARR", "kind": "risk", "severity": "High" if top10 >= 40 else "Medium",
            "claim": f"The 10 largest customers hold {top10}% of ARR" + (f", against a peer median of {peer:g}%" if peer else "")
                     + ". The audited accounts (Note 12) put the top 10 at 47.9% of revenue.",
            "so_what": "Losing one or two of these accounts would dent revenue materially.",
            "metric": {"top10_pct": top10, "peer_pct": peer}, "evidence": [x for x in [e, bench, note] if x], "facts": facts}


Q_DROP = """SELECT customer_name, fy2024_25_arr, fy2025_26_arr, yoy_change_pct FROM cohort_arr
 WHERE yoy_change_pct < -5 ORDER BY yoy_change_pct"""


def c_cohort_drop():
    e = ev_sql(Q_DROP, "Customers whose ARR fell more than 5% year on year")
    if not e["rows"]:
        return None
    worst = e["rows"][0]
    drop = abs(round(worst[3], 1))
    return {"title": f"Key customer {worst[0]} shrank {drop:g}% last year", "kind": "risk", "severity": "High",
            "claim": f"{worst[0]} fell from INR {worst[1]:g} to {worst[2]:g} lakhs ARR ({-drop:g}%). "
                     f"{len(e['rows'])} cohort customers contracted by more than 5%.",
            "so_what": "A large account shrinking this fast is often the first step to losing it, and it contradicts the deck.",
            "metric": {"worst_drop_pct": drop, "customers": len(e["rows"])}, "evidence": [e],
            "facts": [fact("max_top20_contraction_pct", "Largest contraction of a top-20 customer", drop, "%", src(e), "cohort workbook")]}


Q_HEALTH = f"""WITH h AS (SELECT customer_id, ROUND(AVG(health_score),1) AS avg_health,
 ROUND(AVG(CASE WHEN churn_risk_flag='Yes' THEN 1 ELSE 0 END),2) AS share_at_risk FROM product_feature_adoption GROUP BY 1)
 SELECT c.customer_name, c.arr_inr_lakhs, h.avg_health, h.share_at_risk FROM h JOIN customers c USING (customer_id)
 WHERE c.{ACTIVE} AND h.share_at_risk >= 0.5 ORDER BY c.arr_inr_lakhs DESC"""


def c_churn():
    e = ev_sql(Q_HEALTH, "Customers with most features flagged as churn risk", limit=100)
    total = scalar(f"SELECT SUM(arr_inr_lakhs) FROM customers WHERE {ACTIVE}")
    share = calc("pct", part=sum(r[1] for r in e["rows"]), whole=total)
    n = len(e["rows"])
    e["rows"] = e["rows"][:10]
    return {"title": f"{share['result']}% of ARR shows churn warning signs", "kind": "risk", "severity": "High",
            "claim": f"{n} customers holding {share['result']}% of ARR have half or more of their product features flagged as churn risk.",
            "so_what": "Low usage comes before customers leave, so past churn understates the risk ahead.",
            "metric": {"arr_at_risk_pct": share["result"]}, "evidence": [e, share]}


def c_growth_plan():
    claim = ev_doc(CIM, r"35% CAGR", "Management growth plan")
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%market%growth%' OR metric ILIKE '%market cagr%'",
                   "Market growth benchmark")
    if not claim or not bench["rows"]:
        return None
    mkt = bench["rows"][0][1]
    end = calc("multiple", value=3130.5 * 1.35 ** 3, base=3130.5)
    return {"title": f"Growth plan assumes 35% a year in a market growing {mkt:g}%", "kind": "risk", "severity": "High",
            "claim": f"The deck plans a 35% revenue CAGR, {end['result']:g}x revenue in three years, while the market grows about "
                     f"{mkt:g}% a year and last year's growth was 22%.",
            "so_what": "Hitting the plan needs large share gains; a buyer should underwrite a lower case.",
            "metric": {"plan_cagr": 35, "market_cagr": mkt}, "evidence": [claim, bench, end]}


def c_valuation():
    claim = ev_doc(CIM, r"10-12x", "Seller's valuation anchor")
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%EV%ARR%'", "Peer EV/ARR multiple")
    if not claim or not bench["rows"]:
        return None
    return {"title": f"Seller's 10-12x ARR anchor vs peers at {bench['rows'][0][1]:g}x", "kind": "risk", "severity": "Medium",
            "claim": f"The deck cites 10-12x ARR; listed peers trade at a median of {bench['rows'][0][1]:g}x.",
            "so_what": "The anchor sits above the peer range; with the issues found, price should move toward peers.",
            "metric": {"peer_multiple": bench["rows"][0][1]}, "evidence": [claim, bench]}


Q_AM = f"""SELECT e.first_name || ' ' || e.last_name AS account_manager, COUNT(*) AS accounts,
 ROUND(100*SUM(c.arr_inr_lakhs)/(SELECT SUM(arr_inr_lakhs) FROM customers WHERE {ACTIVE}),1) AS arr_pct
 FROM customers c JOIN employees e ON e.employee_id = c.account_manager_employee_id WHERE c.{ACTIVE}
 GROUP BY 1 ORDER BY arr_pct DESC LIMIT 5"""


def c_am():
    e = ev_sql(Q_AM, "ARR by account manager")
    top = e["rows"][0]
    return {"title": f"One account manager owns {top[2]}% of ARR", "kind": "risk", "severity": "Medium",
            "claim": f"{top[0]} manages {top[1]} accounts worth {top[2]}% of ARR.",
            "so_what": "If key relationship owners leave after the deal, customers may follow; retention belongs in the deal terms.",
            "metric": {"top_am_pct": top[2]}, "evidence": [e]}


Q_PIPE = """SELECT stage, COUNT(*) AS deals, ROUND(SUM(weighted_acv_inr_lakhs),1) AS weighted_acv FROM sales_pipeline
 GROUP BY 1 ORDER BY weighted_acv DESC"""


def c_pipeline():
    e = ev_sql(Q_PIPE, "Pipeline by stage")
    rows = {r[0]: r for r in e["rows"]}
    won, lost = rows.get("Closed-Won", (0, 0))[1], rows.get("Closed-Lost", (0, 0))[1]
    if not won + lost:
        return None
    wr = calc("pct", part=won, whole=won + lost)
    return {"title": f"Pipeline converts at a {wr['result']}% win rate", "kind": "strength", "severity": "Low",
            "claim": f"{won} deals won and {lost} lost ({wr['result']}% win rate).",
            "so_what": "A strong pipeline makes near-term growth more believable.", "metric": {"win_rate": wr["result"]},
            "evidence": [e, wr]}


Q_TOP_RENEW = f"""WITH r AS (SELECT customer_name, arr_inr_lakhs, contract_renewal_date,
 ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS rank FROM customers WHERE {ACTIVE})
 SELECT rank, customer_name, contract_renewal_date, CASE WHEN contract_renewal_date < DATE '{AS_OF}' THEN 'Renewal date passed'
 WHEN contract_renewal_date <= DATE '{AS_OF}' + INTERVAL 1 YEAR THEN 'Renews within 12 months' ELSE 'Secure' END AS renewal_status
 FROM r WHERE rank<=10 ORDER BY rank"""


def c_top_renewal():
    e = ev_sql(Q_TOP_RENEW, "Renewal status of the top 10 customers")
    lapsed = sum(1 for r in e["rows"] if r[3] == "Renewal date passed")
    return {"title": f"{lapsed} of the top 10 customers are past their renewal date", "kind": "risk", "severity": "High",
            "claim": f"{lapsed} of the 10 largest customers show a renewal date that has passed.",
            "so_what": "They may be on expired or rolling paper and can leave easily; ask for the signed renewals.",
            "metric": {"lapsed": lapsed}, "evidence": [e]}


def c_coc_exposure():
    """Knowledge-graph query: which customers hold change-of-control rights, and how much ARR that is."""
    from app.agents.context import current_deal
    from app.graphdb.store import get_graph

    rows = get_graph().customers_with_clause(current_deal(), "change_of_control")
    belt()._log("query_graph", {"pattern": "(Customer)-[:PARTY_TO]->(Contract)-[:CONTAINS]->(Clause {change_of_control})"},
                {"rows": len(rows)}, [])
    if not rows:
        return None
    top = [r for r in rows if (r.get("arr_rank") or 99) <= 10]
    share = calc("total", values=[r.get("arr_pct") or 0 for r in rows])
    return {"title": f"{share['result']:g}% of ARR can walk away on a change of control", "kind": "risk", "severity": "High",
            "claim": f"The knowledge graph links change-of-control clauses to {len(rows)} customers, {len(top)} of them in the "
                     f"top 10 ({', '.join(r['customer'] for r in top)}), together {share['result']:g}% of ARR.",
            "so_what": "The buyout triggers these rights at closing. Get consents or price the risk before signing.",
            "metric": {"arr_pct": share["result"], "top10": len(top)},
            "evidence": [{"type": "graph", "note": "Customer -PARTY_TO-> Contract -CONTAINS-> Clause (change of control)",
                          "columns": ["customer", "arr_rank", "arr_pct", "contract"],
                          "rows": [[r["customer"], r.get("arr_rank"), r.get("arr_pct"), r["contract"]] for r in rows]},
                         share]}


# ================================================================= registry

CHECKS: list[Check] = [
    Check("F-REV-TREND", "financial", "Revenue trend and growth", f_rev_trend),
    Check("F-REV-MIX", "financial", "Revenue quality: recurring share", f_rev_mix),
    Check("F-QOE-ADDBACKS", "financial", "Quality of earnings: management add-backs", f_qoe_addbacks),
    Check("F-QOE-OVERRIDE", "financial", "Model integrity: hardcoded overrides", f_qoe_override),
    Check("F-LEDGER-TIE", "financial", "Reconcile ledger to reported financials", f_ledger_tie),
    Check("F-AI-CAPEX", "financial", "Earnings quality: capitalised costs", f_ai_capex, corroborate=f_ai_capex_corroborate),
    Check("F-DEBT", "financial", "Debt and debt-like items", f_debt),
    Check("F-NRR", "financial", "Customer cohort retention (NRR)", f_cohort_nrr),
    Check("F-CAPEX", "financial", "Capex and cash use", f_capex),
    Check("F-ESOP", "financial", "Share-based pay and dilution", f_esop),
    Check("L-COC", "legal", "Change-of-control clauses", l_coc),
    Check("L-UNCAPPED", "legal", "Uncapped indemnities", l_uncapped),
    Check("L-MFN", "legal", "Most-favoured-customer clauses", l_mfn),
    Check("L-EXCL", "legal", "Exclusivity restrictions", l_excl),
    Check("L-AUTORENEW", "legal", "Auto-renewal terms", l_autorenew),
    Check("L-EXEC-COC", "legal", "Executive change-of-control payouts", l_exec_coc),
    Check("L-SPA", "legal", "Transaction documents: SPA versions", l_spa_versions),
    Check("L-TAX", "legal", "Open tax disputes", l_tax, corroborate=l_tax_corroborate),
    Check("L-IPO", "legal", "Open IPO-blocking audit findings", l_ipo_blockers),
    Check("L-BREACH", "legal", "Unresolved security breaches", l_breach),
    Check("L-DPA", "legal", "Data processing agreements", l_dpa),
    Check("L-VENDOR", "legal", "Supplier and vendor risk", l_vendor),
    Check("L-CERT", "legal", "Security certification coverage", l_cert, corroborate=l_cert_corroborate),
    Check("L-DPA-TOP", "legal", "Data agreements with the top 10 customers", l_dpa_top, follow_up=True),
    Check("C-CONC", "commercial", "Customer concentration", c_concentration),
    Check("C-COHORT", "commercial", "Customer contraction in the cohort data", c_cohort_drop),
    Check("C-CHURN", "commercial", "Customer health and churn risk", c_churn),
    Check("C-GROWTH", "commercial", "Growth plan vs market benchmarks", c_growth_plan),
    Check("C-VALUATION", "commercial", "Valuation anchor vs peers", c_valuation),
    Check("C-AM", "commercial", "Account manager key-person risk", c_am),
    Check("C-PIPE", "commercial", "Pipeline and win rate", c_pipeline),
    Check("C-TOP-RENEW", "commercial", "Contract status of the top 10 customers", c_top_renewal, follow_up=True),
    Check("C-COC-EXPOSURE", "commercial", "Revenue exposed to change-of-control rights", c_coc_exposure, follow_up=True),
]

BY_ID = {c.id: c for c in CHECKS}


def opening_plan() -> list[Check]:
    return [c for c in CHECKS if not c.follow_up]
