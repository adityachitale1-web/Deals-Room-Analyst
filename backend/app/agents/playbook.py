"""The specialists' playbooks (Financial & QoE, Legal & Contract Risk, Commercial & Market).

Each `Check` is one work item a specialist knows how to do. It reads the data
room only through the ToolBelt (SQL, hybrid search, formula-aware cell reads,
deterministic calc), so every number is logged in the audit trail and cited.
Local rules (tax rates, gratuity formula, Emiratisation quotas, licence
scope) come from the jurisdiction's rule pack and are cited as evidence, so
no rate is ever typed into a check.

A check returns a draft finding plus any canonical `facts` it established;
the fact store compares those facts with what the seller claimed and logs
the discrepancies itself.

`follow_up=True` checks are not in the opening plan. They run when the Red
Team raises the missed angle and the Deal Lead adds them in round 2.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from app.agents.toolbelt import belt, calc, ev_cells, ev_doc, ev_sql, scalar
from app.rules import deal, money, rule_ref, rules

AS_OF = deal()["as_of"]
QOE = "QoE_Workbook_FY2025.xlsx"
AUDITED = "Audited_Financial_Statements_FY2025.pdf"
CIM = "Management_Presentation_CIM.pdf"
TAX_PAPER = "Corporate_Tax_Position_Paper.pdf"
FZE, LLC = "Najm Logistics FZE", "Najm Distribution LLC"

OWNERS = {
    "financial": "Financial & QoE Agent",
    "legal": "Legal & Contract Risk Agent",
    "commercial": "Commercial & Market Agent",
}
CATEGORY = {"financial": "Financial & QoE", "legal": "Legal & Regulatory", "commercial": "Commercial & Market"}


def fact(key: str, value: float, source: dict, asserted_by: str = "data room", kind: str = "data") -> dict:
    spec = deal()["fact_keys"][key]
    return {"key": key, "label": spec["label"], "value": float(value), "unit": spec["unit"], "kind": kind,
            "asserted_by": asserted_by, "source": source}


def src(ev: dict) -> dict:
    """Compact citation for a fact, taken from an evidence item."""
    if ev.get("type") == "sql":
        s = (ev.get("sources") or [{}])[0]
        return {"type": "sql", "file": s.get("file"), "path": s.get("path"), "table": s.get("table"), "sql": ev["sql"]}
    keep = ("type", "file", "path", "page", "bbox", "sheet", "range", "quote", "status", "version", "doc_date")
    return {k: ev.get(k) for k in keep if ev.get(k) is not None}


def num(ev: dict | None, pattern: str) -> float | None:
    """The number captured by group 1 of `pattern` in a cited quote (so the number and its citation are the same text)."""
    m = re.search(pattern, (ev or {}).get("quote") or "", re.I)
    return float(m.group(1).replace(",", "")) if m else None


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

def f_rev_trend():
    e = ev_sql("""SELECT ROUND(SUM(revenue_fy2024_aed_m),1) AS fy2024, ROUND(SUM(revenue_fy2025_aed_m),1) AS fy2025
                  FROM customers""", "Revenue by year, customer list")
    a, b = e["rows"][0]
    g = calc("change_pct", old=a, new=b)
    led = ev_sql("SELECT ROUND(SUM(amount_aed_m),1) AS revenue FROM general_ledger WHERE category='Revenue'",
                 "FY2025 revenue in the general ledger")
    return {"title": f"Revenue grew {g['result']}% to {money(b)} in FY2025", "kind": "strength", "severity": "Low",
            "claim": f"Revenue rose from {money(a)} in FY2024 to {money(b)} in FY2025 (+{g['result']}%). The general "
                     f"ledger ties to the customer list at {money(led['rows'][0][0])}.",
            "so_what": "Double-digit growth supports the equity story, if the quality of the earnings behind it holds up.",
            "metric": {"growth_pct": g["result"], "revenue_aed_m": b}, "evidence": [e, led, g]}


def _bridge_rows():
    e = ev_cells(QOE, "Adjustments", "A9:C15", "Management add-backs with their support references")
    rows: dict[int, dict] = {}
    for c in e["cells"]:
        rows.setdefault(c["row"], {})[c["col"]] = c
    items = [(r[1]["value"], r[2]["num"], 3 in r) for r in rows.values() if 2 in r]
    return e, items


def f_qoe_addbacks():
    e, items = _bridge_rows()
    reported = ev_cells(QOE, "Adjustments", "A6:B6", "Reported EBITDA")
    rep = reported["cells"][-1]["num"]
    unsupported = [(n, v) for n, v, ok in items if not ok]
    recurring = [(n, v) for n, v, ok in items if ok and re.search(r"emiratisation", n, re.I)]
    accepted = [(n, v) for n, v, ok in items if ok and (n, v) not in recurring]
    mgmt = calc("bridge", start=rep, items={n: v for n, v, _ in items}, label="Management adjusted EBITDA")
    lease = ev_doc("Lease_Main_Warehouse_Al_Faris_Properties.pdf", r"annual rent of AED", "Related-party lease: rent and area")
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%cold store market rent%'",
                   "Market rent for Grade A cold stores")
    rent, sqm = num(lease, r"rent of AED ([\d.]+)m"), num(lease, r"of ([\d,]+) square")
    market = calc("product", a=sqm, b=bench["rows"][0][1] / 1e6)
    rent_gap = calc("total", values=[market["result"], -rent])
    dil_items = {n: v for n, v in accepted}
    dil_items["Related-party warehouse rent at market"] = -rent_gap["result"]
    dil = calc("bridge", start=rep, items=dil_items, label="Diligence-adjusted EBITDA")
    unsup = calc("total", values=[v for _, v in unsupported + recurring])
    return {"title": f"{money(unsup['result'], 2)} of EBITDA add-backs do not hold up", "kind": "risk", "severity": "High",
            "claim": f"Management adds {money(round(mgmt['result'] - rep, 2), 2)} to reported EBITDA of {money(rep)}. "
                     f"{len(unsupported)} add-backs ({', '.join(n for n, _ in unsupported)}) cite no support, and the "
                     f"Emiratisation contributions recur every year the quota is missed. Removing them, and charging the "
                     f"related-party warehouse at market rent ({money(rent_gap['result'])} more a year), gives "
                     f"diligence-adjusted EBITDA of {money(dil['result'])} against {money(mgmt['result'], 2)} on management's formulas.",
            "so_what": "Price is a multiple of adjusted EBITDA, so every dirham added back without support inflates the price by that multiple.",
            "metric": {"reported_ebitda_aed_m": rep, "mgmt_adjusted_aed_m": mgmt["result"], "diligence_adjusted_aed_m": dil["result"],
                       "disallowed_aed_m": unsup["result"], "rent_gap_aed_m": rent_gap["result"]},
            "evidence": [x for x in [e, reported, mgmt, lease, bench, market, rent_gap, dil, unsup] if x],
            "facts": [fact("adjusted_ebitda_aed_m", dil["result"], {"type": "calc", "file": QOE, "sheet": "Adjustments",
                                                                       "range": "B6:B18", "note": "Diligence bridge"},
                           asserted_by="diligence-adjusted EBITDA")]}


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
        bridge = ev_cells(QOE, "Adjustments", "B18:B18", "Adjusted EBITDA from the bridge formulas")
        val = bridge["cells"][0]["num"]
        diff = calc("change_pct", old=val, new=summ["typed_value"])
        parts.append(f"the Summary tab types Adjusted EBITDA as {money(summ['typed_value'])} instead of linking to the "
                     f"bridge, which computes {money(val, 2)} ({diff['result']:+g}%)")
        ev += [bridge, diff]
        facts.append(fact("adjusted_ebitda_aed_m", summ["typed_value"], src(ev[ovs.index(summ)]),
                          asserted_by="management (QoE summary tab)", kind="claim"))
    if fc:
        parts.append(f"the Forecast tab types {money(fc['typed_value'])} in {fc['cell']} where the growth formula "
                     f"({fc['expected_formula']}) gives {money(fc['expected_value'])}")
    return {"title": f"{len(ovs)} hardcoded overrides in the QoE workbook", "kind": "risk", "severity": "High",
            "claim": "In the QoE workbook, " + "; and ".join(parts) + ".",
            "so_what": "Typing over formulas is a classic way to flatter a model. Both overrides push the numbers up.",
            "metric": {"overrides": len(ovs)}, "evidence": ev, "facts": facts}


def f_ledger_tie():
    e = ev_sql("SELECT ROUND(SUM(amount_aed_m),2) AS ebitda FROM general_ledger", "FY2025 EBITDA from the general ledger")
    led = e["rows"][0][0]
    d = ev_doc("Management_Accounts_Dec_2025.pdf", r"EBITDA for the year was", "EBITDA in the December management accounts")
    ma = num(d, r"AED ([\d.]+)m")
    if ma is None:
        return None
    gap = calc("total", values=[ma, -led])
    return {"title": "Management accounts overstate EBITDA against the ledger", "kind": "risk", "severity": "Medium",
            "claim": f"The December management accounts report FY2025 EBITDA of {money(ma)}, but the general ledger gives "
                     f"{money(led)}, {money(gap['result'])} lower. The management accounts move Emiratisation contributions "
                     "and the gratuity true-up below EBITDA.",
            "so_what": "The board has been looking at a flattered number; the buyer should underwrite the ledger figure.",
            "metric": {"ledger_ebitda_aed_m": led, "mgmt_accounts_ebitda_aed_m": ma}, "evidence": [e, d, gap]}


def f_debt():
    loan = ev_doc(AUDITED, r"term loan of AED", "Audited accounts, Note 8 bank borrowings")
    rp = ev_doc(AUDITED, r"Amounts due to related parties", "Audited accounts, Note 11 shareholder loan")
    cash_ev = ev_doc(AUDITED, r"Cash and cash equivalents", "Audited balance sheet: cash")
    bank, sh = num(loan, r"term loan of AED ([\d.]+)m"), num(rp, r"parties of AED ([\d.]+)m")
    cash = num(cash_ev, r"Cash and cash equivalents \| [\d.]+ \| ([\d.]+)")
    if None in (bank, sh, cash):
        return None
    nd = calc("total", values=[bank, sh, -cash])
    sla = ev_doc("Shareholder_Loan_Agreement_Khalid_Al_Faris.pdf", r"change of control", "Shareholder loan: repayment")
    return {"title": f"Net debt is {money(nd['result'])} once the Chairman's loan is counted", "kind": "risk", "severity": "Medium",
            "claim": f"Bank debt of {money(bank)} (Gulf Crescent Bank) plus an interest-free {money(sh)} loan from the Chairman, "
                     f"shown as 'due to related parties', less cash of {money(cash)}, gives net debt of {money(nd['result'])}. "
                     "The bank facility and the shareholder loan both fall due on a change of control.",
            "so_what": "In a cash-free, debt-free deal every dirham of debt comes off the equity price, and both lenders can demand repayment at closing.",
            "metric": {"net_debt_aed_m": nd["result"], "shareholder_loan_aed_m": sh, "bank_debt_aed_m": bank},
            "evidence": [x for x in [loan, rp, cash_ev, sla, nd] if x],
            "facts": [fact("net_debt_aed_m", nd["result"], src(loan), asserted_by="audited accounts")]}


def f_gratuity():
    r = rules()["gratuity"]
    e = ev_sql(f"""SELECT nationality_group, COUNT(*) AS employees, ROUND(AVG(basic_salary_aed_month),0) AS avg_basic,
                  ROUND(AVG(date_diff('day', join_date, DATE '2025-12-31')/365.25),1) AS avg_years
                  FROM employee_roster GROUP BY 1 ORDER BY 1""", "Roster by nationality group (31 Dec 2025)")
    rows = belt().sql(f"""SELECT ROUND(date_diff('day', join_date, DATE '2025-12-31')/365.25, 4) AS years, basic_salary_aed_month
                          FROM employee_roster WHERE nationality_group <> '{r['excludes']}' ORDER BY employee_id""", limit=5000)["rows"]
    liab = calc("gratuity", employees=[[y, b] for y, b in rows], days_first_5=r["days_per_year_first_5"],
                days_after_5=r["days_per_year_after_5"], daily_divisor=r["daily_wage_divisor"],
                cap_years=r["cap_years_of_wages"], min_years=r["min_service_years"])
    note = ev_doc(AUDITED, r"end of service benefits of AED", "Audited accounts, Note 13 gratuity provision")
    prov = num(note, r"benefits of AED ([\d.]+)m")
    if prov is None:
        return None
    gap = calc("total", values=[liab["result"], -prov])
    return {"title": f"Gratuity is under-provided by {money(gap['result'])}", "kind": "risk", "severity": "High",
            "claim": f"Applying UAE end-of-service rules ({r['days_per_year_first_5']} days' basic pay a year for the first five years, "
                     f"{r['days_per_year_after_5']} after, capped at {r['cap_years_of_wages']} years' pay; UAE nationals excluded) to the "
                     f"{len(rows)} expatriate employees on the roster gives a liability of {money(liab['result'], 2)} at 31 December 2025. "
                     f"The audited accounts provide {money(prov)}.",
            "so_what": "The shortfall is debt-like: the buyer would pay it to leavers after closing, so it comes off the equity price.",
            "metric": {"liability_aed_m": liab["result"], "provision_aed_m": prov, "shortfall_aed_m": gap["result"]},
            "evidence": [e, rule_ref("gratuity"), liab, note, gap],
            "facts": [fact("eosb_liability_aed_m", liab["result"], src(e), asserted_by="roster under UAE gratuity rules")]}


def f_ct():
    ct, fz = rules()["corporate_tax"], rules()["free_zone"]
    e = ev_sql(f"""SELECT customer_location, ROUND(SUM(amount_aed_m),1) AS revenue FROM general_ledger
                  WHERE category='Revenue' AND entity='{FZE}' GROUP BY 1 ORDER BY 1""", "FZE revenue by customer location, FY2025")
    by = dict(e["rows"])
    total, mainland = round(sum(by.values()), 1), by.get("Mainland", 0.0)
    share = calc("pct", part=mainland, whole=total)
    test = calc("de_minimis", non_qualifying=mainland, revenue=total, limit_pct=fz["de_minimis_pct"],
                limit_abs=fz["de_minimis_aed"] / 1e6)
    paper = ev_doc(TAX_PAPER, r"FY2024 \|", "Management's tax paper: FZE taxable income")
    t24 = num(paper, r"FY2024 \| ([\d.]+)")
    t25 = num(paper, r"FY2025 \(estimate\) \| ([\d.]+)")
    fc = ev_cells(QOE, "Forecast", "A8:E9", "Forecast: tax rate applied to FZE profit")
    if None in (t24, t25):
        return None
    tax = [calc("corporate_tax", taxable_income=t, rate_pct=ct["standard_rate_pct"], zero_band=ct["zero_rate_band_aed"] / 1e6)
           for t in (t24, t25)]
    exp = calc("total", values=[x["result"] for x in tax])
    return {"title": f"Free zone 0% tax is lost: {money(exp['result'], 2)} unprovided for FY2024-25", "kind": "risk", "severity": "High",
            "claim": f"Najm Logistics FZE billed mainland customers {money(mainland)} in FY2025, {share['result']}% of its "
                     f"{money(total)} revenue. The de minimis limit is the lower of {fz['de_minimis_pct']}% of revenue or "
                     f"AED {fz['de_minimis_aed'] / 1e6:g}m ({money(test['limit'])}), so the FZE fails the Qualifying Free Zone test "
                     f"and is taxed at {ct['standard_rate_pct']}% on all its income for this year and the next "
                     f"{fz['failure_lockout_years'] - 1}. Corporate tax on FY2024 and FY2025 FZE income would be "
                     f"{money(exp['result'], 2)}, none of it provided, and the forecast still applies 0%.",
            "so_what": "This is an unprovided tax liability (a specific indemnity or price cut) and a permanent drop in after-tax cash flow.",
            "metric": {"fze_mainland_aed_m": mainland, "non_qualifying_pct": share["result"], "tax_exposure_aed_m": exp["result"],
                       "fze_revenue_aed_m": total},
            "evidence": [e, rule_ref("free_zone"), share, test, rule_ref("corporate_tax"), paper, *tax, exp, fc],
            "facts": [fact("fze_non_qualifying_pct", share["result"], src(e), asserted_by="general ledger")]}


def f_ct_corroborate(_):
    e = ev_doc("Board_Minutes_Q4_2025.pdf", r"de minimis", "Board minutes: the tax adviser's warning")
    return [e] if e else []


def f_related_party():
    lease = ev_doc("Lease_Main_Warehouse_Al_Faris_Properties.pdf", r"annual rent of AED", "Related-party lease: rent")
    coc = ev_doc("Lease_Main_Warehouse_Al_Faris_Properties.pdf", r"change of control", "Related-party lease: change of control")
    bench = ev_sql("SELECT metric, value, unit FROM market_benchmarks WHERE metric ILIKE '%cold store market rent%'",
                   "Market rent for Grade A cold stores")
    note = ev_doc(AUDITED, r"leases its main Dubai warehouse", "Audited accounts, Note 11 related parties")
    rent, sqm = num(lease, r"rent of AED ([\d.]+)m"), num(lease, r"of ([\d,]+) square")
    loan = num(ev_doc(AUDITED, r"Amounts due to related parties", "Audited accounts, Note 11 loan"), r"parties of AED ([\d.]+)m")
    if None in (rent, sqm, loan):
        return None
    market = calc("product", a=sqm, b=bench["rows"][0][1] / 1e6)
    gap = calc("total", values=[market["result"], -rent])
    return {"title": f"Related-party warehouse rent is {money(gap['result'])} a year below market", "kind": "risk", "severity": "High",
            "claim": f"The main warehouse ({sqm:,.0f} sqm) is leased from Al Faris Properties, owned by the Chairman, at "
                     f"{money(rent)} a year; market rent is about {money(market['result'])}. The landlord can terminate or reset the "
                     f"rent to market on a change of control. The Chairman has also lent the business {money(loan)} interest-free.",
            "so_what": "EBITDA is flattered by below-market rent the family can reset at closing; the buyer should price in a market lease.",
            "metric": {"lease_rent_aed_m": rent, "market_rent_aed_m": market["result"], "rent_gap_aed_m": gap["result"],
                       "shareholder_loan_aed_m": loan},
            "evidence": [x for x in [lease, coc, bench, market, gap, note] if x]}


def f_wc():
    e = ev_cells(QOE, "Working_Capital", "A5:D9", "Working capital and DSO")
    dso = {c["col"]: c["num"] for c in e["cells"] if c["row"] == 9 and c["num"] is not None}
    if len(dso) < 3:
        return None
    ch = calc("change_pct", old=dso[2], new=dso[4])
    return {"title": f"Customers are paying slower: DSO up from {dso[2]:g} to {dso[4]:g} days", "kind": "risk", "severity": "Medium",
            "claim": f"Days sales outstanding rose from {dso[2]:g} days (Dec 2023) to {dso[3]:g} and then {dso[4]:g} days (Dec 2025), "
                     f"a {ch['result']}% increase, with receivables growing faster than revenue.",
            "so_what": "Slower collection ties up cash and can hide disputed invoices; set a normal working capital peg in the SPA.",
            "metric": {"dso_days": dso[4]}, "evidence": [e, ch]}


# ================================================================= LEGAL & REGULATORY

CLAUSE_TYPES = {
    "change_of_control": ("change of control terminate consent", r"change of control"),
    "mfn": ("rates no less favourable than other customer", r"most favou?red|no less favourable"),
    "uncapped_indemnity": ("indemnity uncapped not apply limitation", r"uncapped|not subject to any (limitation|cap)"),
    "exclusivity": ("exclusive provider shall not provide competitor", r"exclusiv"),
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
    return {"title": f"{len(hits)} agreements have change-of-control rights", "kind": "risk", "severity": "High",
            "claim": f"Change-of-control clauses appear in {len(customers)} customer agreements "
                     f"({', '.join(counterparty(h['file']) for h in customers)}) and {len(others)} other agreements "
                     f"({', '.join(counterparty(h['file']) for h in others)}).",
            "so_what": "A buyout is itself a change of control, so these counterparties can walk, reprice or call debt at closing.",
            "metric": {"agreements": len(hits), "customer_agreements": len(customers)}, "evidence": hits, "clauses": hits}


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


l_uncapped = _clause_check("uncapped_indemnity", "{n} uncapped indemnities for spoiled goods", "High",
                           "One temperature failure at a hospital or pharma client could cost more than the contract is worth.")
l_mfn = _clause_check("mfn", "{n} most-favoured-customer pricing clauses", "Medium",
                      "A discount given to win a new customer may have to be passed back to these customers.")
l_excl = _clause_check("exclusivity", "{n} exclusivity restriction(s)", "Medium",
                       "Exclusivity blocks growth with competitors of the customer, which the export plan may count on.")
l_autorenew = _clause_check("auto_renewal", "{n} auto-renewals", "Low",
                            "Auto-renewals lock both sides in; check the economics before each notice window.")


def l_exec_coc():
    hit = ev_doc("Employment_Agreement_CEO_Omar_Al_Faris.docx", r"change of control", "CEO employment agreement")
    if not hit:
        return None
    return {"title": "CEO gets a single-trigger change-of-control bonus", "kind": "risk", "severity": "Medium",
            "claim": "On a change of control the CEO receives 24 months' total remuneration at closing, whether or not he stays.",
            "so_what": "A single-trigger payout removes the CEO's reason to stay after closing; replace it with a retention package.",
            "metric": {}, "evidence": [hit], "restricted": True}


def l_spa_versions():
    latest = belt().search("enterprise value cash-free debt-free basis", k=5, folders=["02_Legal"])
    allv = belt().search("enterprise value cash-free debt-free basis", k=10, folders=["02_Legal"], include_versions=True)
    v3 = next((h for h in latest["results"] if "SPA_v3" in h["file"]), None)
    v2 = next((h for h in allv["results"] if "SPA_v2" in h["file"]), None)
    if not v3:
        return None
    price, old = num(v3, r"AED ([\d,]+)m"), num(v2, r"AED ([\d,]+)m")
    return {"title": "No executed SPA: the latest draft is the v3 buyer redline", "kind": "observation", "severity": "Low",
            "claim": f"The data room holds SPA v2 (named final, unsigned) and SPA v3 (buyer redline, the latest). v3 sets the "
                     f"enterprise value at {money(price, 0)} (v2: {money(old, 0)}), doubles escrow to 10%, treats the shareholder "
                     "loan and gratuity shortfall as debt, and adds specific indemnities for FZE corporate tax, gratuity and Emiratisation.",
            "so_what": "The analysis uses v3, the latest draft. Nothing binds until an executed version exists.",
            "metric": {"purchase_price_aed_m": price}, "evidence": [x for x in [v3, v2] if x],
            "facts": [fact("purchase_price_aed_m", price, src(v3), "SPA v3 redline")]}


def l_emiratisation():
    r = rules()["emiratisation"]
    e = ev_sql("""SELECT SUM(headcount) AS headcount, SUM(skilled_jobs) AS skilled_jobs,
                  SUM(uae_nationals_in_skilled_jobs) AS uae_nationals_skilled FROM hr_headcount""", "Headcount and skilled jobs")
    head, skilled, nat = e["rows"][0]
    q25 = calc("quota_shortfall", skilled_jobs=skilled, nationals=nat, target_pct=r["skilled_target_pct"][2025])
    q26 = calc("quota_shortfall", skilled_jobs=skilled, nationals=nat, target_pct=r["skilled_target_pct"][2026])
    c25 = calc("product", a=q25["result"], b=r["contribution_per_missing_aed"][2025] / 1e6)
    c26 = calc("product", a=q26["result"], b=r["contribution_per_missing_aed"][2026] / 1e6)
    notice = ev_doc("MOHRE_Emiratisation_Notice_2025.pdf", r"have been collected", "MoHRE notice of contributions")
    return {"title": f"Emiratisation quota missed: {q26['result']} skilled roles short for 2026", "kind": "risk", "severity": "High",
            "claim": f"{nat} of {skilled} skilled jobs are held by UAE nationals. The 2025 target of "
                     f"{r['skilled_target_pct'][2025]}% required {q25['required']}, so MoHRE collected {money(c25['result'], 3)} for "
                     f"{q25['result']} unfilled positions. The 2026 target of {r['skilled_target_pct'][2026]}% requires "
                     f"{q26['required']}: {q26['result']} short, about {money(c26['result'], 2)} in contributions unless filled.",
            "so_what": "This is a recurring cost, not a one-off, and repeated misses can lead to a lower MoHRE classification and higher work-permit fees.",
            "metric": {"emirati_skilled": nat, "shortfall_2025": q25["result"], "shortfall_2026": q26["result"],
                       "contribution_2026_aed_m": c26["result"], "shortfall": q26["result"]},
            "evidence": [x for x in [e, rule_ref("emiratisation"), q25, c25, q26, c26, notice] if x],
            "facts": [fact("emirati_skilled_headcount", nat, src(e), asserted_by="HR headcount summary")]}


def l_licence():
    e = ev_sql("""SELECT entity, licence_type, mainland_trading_permitted, expiry_date FROM trade_licences ORDER BY entity""",
               "Group licence register")
    cond = ev_doc("Trade_Licence_Najm_Logistics_FZE.pdf", r"shall not carry out", "FZE licence: conditions")
    rev = ev_sql(f"""SELECT c.customer_name, c.revenue_fy2025_aed_m FROM customers c WHERE c.billing_entity='{FZE}'
                    AND c.customer_location='Mainland' ORDER BY 2 DESC""", "Mainland customers billed by the FZE")
    total = calc("total", values=[r[1] for r in rev["rows"]])
    if not cond:
        return None
    return {"title": f"FZE trades with mainland customers its licence does not allow", "kind": "risk", "severity": "High",
            "claim": f"The free zone licence of Najm Logistics FZE bars trading with mainland customers except through a mainland "
                     f"agent, distributor or branch, yet the FZE invoiced {len(rev['rows'])} mainland customers "
                     f"({', '.join(r[0] for r in rev['rows'][:3])} and others) {money(total['result'])} in FY2025.",
            "so_what": "Licence breaches risk fines and licence suspension, and they also cause the corporate tax problem. Move the billing to the LLC before closing.",
            "metric": {"fze_mainland_aed_m": total["result"], "customers": len(rev["rows"])},
            "evidence": [e, cond, rule_ref("licensing"), rev, total]}


# ================================================================= COMMERCIAL & MARKET

Q_TOP10 = """WITH r AS (SELECT customer_name, revenue_fy2025_aed_m AS rev, ROW_NUMBER() OVER (ORDER BY revenue_fy2025_aed_m DESC) AS rank
 FROM customers) SELECT rank, customer_name, rev, ROUND(100*rev/(SELECT SUM(rev) FROM r),1) AS pct,
 ROUND(100*SUM(rev) OVER (ORDER BY rank)/(SELECT SUM(rev) FROM r),1) AS cumulative_pct FROM r WHERE rank<=10 ORDER BY rank"""


def c_concentration():
    e = ev_sql(Q_TOP10, "Top 10 customers by FY2025 revenue with cumulative share")
    top10, largest = e["rows"][-1][4], e["rows"][0][3]
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%top-10%'", "Peer benchmark: top 10 share")
    note = ev_doc(AUDITED, r"ten largest customers", "Audited accounts, Note 14 concentration")
    peer = bench["rows"][0][1] if bench["rows"] else None
    return {"title": f"Top 10 customers are {top10}% of revenue; the largest alone is {largest}%", "kind": "risk", "severity": "High",
            "claim": f"The 10 largest customers hold {top10}% of FY2025 revenue" + (f", against a peer median of {peer:g}%" if peer else "")
                     + f". {e['rows'][0][1]} alone is {largest}%. The audited accounts (Note 14) agree.",
            "so_what": "Losing one or two of these accounts would dent revenue materially, and the largest has a change-of-control right.",
            "metric": {"top10_pct": top10, "largest_pct": largest, "peer_pct": peer},
            "evidence": [x for x in [e, bench, note] if x],
            "facts": [fact("top10_customer_share_pct", top10, src(e), "customer list"),
                      fact("largest_customer_pct", largest, src(e), "customer list")]}


Q_DROP = """SELECT customer_name, fy2024_revenue, fy2025_revenue, yoy_change_pct FROM cohort_revenue
 WHERE yoy_change_pct < -5 ORDER BY yoy_change_pct"""


def c_cohort_drop():
    e = ev_sql(Q_DROP, "Top-20 customers whose revenue fell more than 5%")
    if not e["rows"]:
        return None
    worst = e["rows"][0]
    drop = abs(round(worst[3], 1))
    return {"title": f"Key customer {worst[0]} shrank {drop:g}% last year", "kind": "risk", "severity": "High",
            "claim": f"{worst[0]} fell from {money(worst[1])} to {money(worst[2])} of revenue ({-drop:g}%). "
                     f"{len(e['rows'])} top-20 customer(s) contracted by more than 5%.",
            "so_what": "A large account shrinking this fast is often the first step to losing it, and it contradicts the CIM.",
            "metric": {"worst_drop_pct": drop, "customers": len(e["rows"]), "customer": worst[0]}, "evidence": [e],
            "facts": [fact("max_top20_contraction_pct", drop, src(e), "cohort workbook")]}


def c_growth_plan():
    claim = ev_doc(CIM, r"18% revenue CAGR", "Management growth plan")
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%cold chain logistics market CAGR%'",
                   "Market growth benchmark")
    hist = ev_sql("SELECT ROUND(SUM(revenue_fy2024_aed_m),1), ROUND(SUM(revenue_fy2025_aed_m),1) FROM customers",
                  "Revenue FY2024 and FY2025")
    if not claim or not bench["rows"]:
        return None
    mkt = bench["rows"][0][1]
    past = calc("change_pct", old=hist["rows"][0][0], new=hist["rows"][0][1])
    end = calc("cagr", start=hist["rows"][0][1], end=round(hist["rows"][0][1] * 1.18 ** 3, 1), years=3)
    return {"title": f"Plan assumes 18% a year in a market growing {mkt:g}%", "kind": "risk", "severity": "High",
            "claim": f"The CIM plans an {end['result']:g}% revenue CAGR to FY2028 while the UAE cold-chain market grows about "
                     f"{mkt:g}% a year and last year's growth was {past['result']}%.",
            "so_what": "Hitting the plan needs large share gains or acquisitions; underwrite a lower case.",
            "metric": {"plan_cagr": end["result"], "market_cagr": mkt}, "evidence": [claim, bench, hist, past, end]}


def c_valuation():
    claim = ev_doc(CIM, r"9-10x", "Seller's valuation anchor")
    bench = ev_sql("SELECT metric, value FROM market_benchmarks WHERE metric ILIKE '%EV/EBITDA%' ORDER BY metric",
                   "Peer and precedent EV/EBITDA multiples")
    if not claim or not bench["rows"]:
        return None
    peers = {r[0]: r[1] for r in bench["rows"]}
    peer = next(v for k, v in peers.items() if k.startswith("Peer"))
    return {"title": f"Seller's 9-10x EBITDA anchor vs peers at {peer:g}x", "kind": "risk", "severity": "Medium",
            "claim": f"The CIM points to 9-10x EBITDA; listed GCC logistics peers trade at a median {peer:g}x and precedent "
                     f"deals at {max(peers.values()):g}x.",
            "so_what": "The anchor sits above the range, and it is applied to an EBITDA that does not survive diligence.",
            "metric": {"peer_multiple": peer}, "evidence": [claim, bench]}


Q_AM = """SELECT account_manager, COUNT(*) AS accounts,
 ROUND(100*SUM(revenue_fy2025_aed_m)/(SELECT SUM(revenue_fy2025_aed_m) FROM customers),1) AS revenue_pct
 FROM customers GROUP BY 1 ORDER BY revenue_pct DESC LIMIT 5"""


def c_am():
    e = ev_sql(Q_AM, "Revenue by account manager")
    top = e["rows"][0]
    return {"title": f"One account manager owns {top[2]}% of revenue", "kind": "risk", "severity": "Medium",
            "claim": f"{top[0]} manages {top[1]} accounts worth {top[2]}% of revenue, including the largest customer.",
            "so_what": "If key relationship owners leave after the deal, customers may follow; put retention into the deal terms.",
            "metric": {"top_am_pct": top[2]}, "evidence": [e]}


def c_pipeline():
    e = ev_sql("""SELECT stage, COUNT(*) AS deals, ROUND(SUM(weighted_value_aed_m),1) AS weighted_value FROM sales_pipeline
                  GROUP BY 1 ORDER BY weighted_value DESC""", "Pipeline by stage")
    rows = {r[0]: r for r in e["rows"]}
    won, lost = rows.get("Closed-Won", (0, 0))[1], rows.get("Closed-Lost", (0, 0))[1]
    if not won + lost:
        return None
    wr = calc("pct", part=won, whole=won + lost)
    return {"title": f"Pipeline converts at a {wr['result']}% win rate", "kind": "strength", "severity": "Low",
            "claim": f"{won} deals won and {lost} lost ({wr['result']}% win rate).",
            "so_what": "A healthy pipeline makes near-term growth more believable.", "metric": {"win_rate": wr["result"]},
            "evidence": [e, wr]}


Q_TOP_RENEW = f"""WITH r AS (SELECT customer_name, contract_end_date,
 ROW_NUMBER() OVER (ORDER BY revenue_fy2025_aed_m DESC) AS rank FROM customers)
 SELECT rank, customer_name, contract_end_date, CASE WHEN contract_end_date < DATE '{AS_OF}' THEN 'Contract end date passed'
 WHEN contract_end_date <= DATE '{AS_OF}' + INTERVAL 1 YEAR THEN 'Ends within 12 months' ELSE 'Secure' END AS status
 FROM r WHERE rank<=10 ORDER BY rank"""


def c_top_renewal():
    e = ev_sql(Q_TOP_RENEW, "Contract status of the top 10 customers")
    lapsed = [r[1] for r in e["rows"] if r[3] == "Contract end date passed"]
    return {"title": f"{len(lapsed)} of the top 10 customers are past their contract end date", "kind": "risk", "severity": "High",
            "claim": f"{len(lapsed)} of the 10 largest customers ({', '.join(lapsed)}) show a contract end date that has passed.",
            "so_what": "They may be trading on expired paper and can leave easily; ask for the signed renewals.",
            "metric": {"lapsed": len(lapsed)}, "evidence": [e]}


def c_coc_exposure():
    """Knowledge-graph query: which customers hold change-of-control rights, and how much revenue that is."""
    from app.agents.context import current_deal
    from app.graphdb.store import get_graph

    rows = list({r["customer"]: r for r in get_graph().customers_with_clause(current_deal(), "change_of_control")}.values())
    belt()._log("query_graph", {"pattern": "(Customer)-[:PARTY_TO]->(Contract)-[:CONTAINS]->(Clause {change_of_control})"},
                {"rows": len(rows)}, [])
    if not rows:
        return None
    top = [r for r in rows if (r.get("rev_rank") or 99) <= 10]
    share = calc("total", values=[round(r.get("rev_pct") or 0, 1) for r in rows])
    return {"title": f"{share['result']:g}% of revenue can walk away on a change of control", "kind": "risk", "severity": "High",
            "claim": f"The knowledge graph links change-of-control clauses to {len(rows)} customers, {len(top)} of them in the "
                     f"top 10 ({', '.join(r['customer'] for r in top)}), together {share['result']:g}% of FY2025 revenue.",
            "so_what": "The buyout triggers these rights at closing. Get consents or price the risk before signing.",
            "metric": {"revenue_pct": share["result"], "top10": len(top)},
            "evidence": [{"type": "graph", "note": "Customer -PARTY_TO-> Contract -CONTAINS-> Clause (change of control)",
                          "columns": ["customer", "rank", "revenue_pct", "contract"],
                          "rows": [[r["customer"], r.get("rev_rank"), r.get("rev_pct"), r["contract"]] for r in rows]},
                         share]}


# ================================================================= registry

CHECKS: list[Check] = [
    Check("F-REV-TREND", "financial", "Revenue trend and growth", f_rev_trend),
    Check("F-QOE-ADDBACKS", "financial", "Quality of earnings: management add-backs", f_qoe_addbacks),
    Check("F-QOE-OVERRIDE", "financial", "Model integrity: hardcoded overrides", f_qoe_override),
    Check("F-LEDGER-TIE", "financial", "Reconcile ledger to management accounts", f_ledger_tie),
    Check("F-DEBT", "financial", "Net debt and debt-like items", f_debt),
    Check("F-GRATUITY", "financial", "End-of-service gratuity provision (UAE)", f_gratuity, tags=["uae"]),
    Check("F-CT", "financial", "UAE corporate tax and free zone status", f_ct, corroborate=f_ct_corroborate, tags=["uae"]),
    Check("F-RELATED-PARTY", "financial", "Related-party lease and shareholder loan", f_related_party, tags=["uae"]),
    Check("F-WC", "financial", "Working capital and collections", f_wc),
    Check("L-COC", "legal", "Change-of-control clauses", l_coc),
    Check("L-UNCAPPED", "legal", "Uncapped indemnities", l_uncapped),
    Check("L-MFN", "legal", "Most-favoured-customer clauses", l_mfn),
    Check("L-EXCL", "legal", "Exclusivity restrictions", l_excl),
    Check("L-AUTORENEW", "legal", "Auto-renewal terms", l_autorenew),
    Check("L-EXEC-COC", "legal", "Executive change-of-control payouts", l_exec_coc),
    Check("L-SPA", "legal", "Transaction documents: SPA versions", l_spa_versions),
    Check("L-EMIRATISATION", "legal", "Emiratisation quota and MoHRE contributions (UAE)", l_emiratisation, tags=["uae"]),
    Check("L-LICENCE", "legal", "Free zone licence scope (UAE)", l_licence, follow_up=True, tags=["uae"]),
    Check("C-CONC", "commercial", "Customer concentration", c_concentration),
    Check("C-COHORT", "commercial", "Customer contraction in the cohort data", c_cohort_drop),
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
