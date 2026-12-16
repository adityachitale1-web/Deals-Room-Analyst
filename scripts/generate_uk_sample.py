"""Generate the second sample deal: a UK software growth-equity round (fictional).

Project Ledger: Northbridge Growth Partners Fund II leads a minority round in Ledgerly Ltd,
a London accounts-payable automation (SaaS) company. Figures in GBP.

This room deliberately looks nothing like the UAE sample: different folder names, file
names, column headers (ARR in GBP thousands, "Client", "CSM", "Nominal", "Net £000"),
deal type, country rules and sector. The engine code is the same; only the folder changes.

Planted issues (see data/samples/ledgerly_uk/expected_findings.yaml):
  ARR, NRR, concentration, churn and runway claims in the investor deck that the data contradicts;
  an R&D tax credit (RDEC) inside EBITDA while HMRC has an enquiry open; a forecast taxed at 19%
  instead of 25%; unsupported and forward-looking add-backs; a typed-over adjusted EBITDA;
  management accounts that do not tie to the ledger; rising debtor days; change-of-control,
  MFN, uncapped-indemnity, exclusivity and auto-renewal clauses; a CEO single-trigger bonus;
  two top-10 customers with no signed agreement; two drafts of the investment agreement; a duplicate NDA.

    python scripts/generate_uk_sample.py
"""
from __future__ import annotations

import datetime as dt
import random
import shutil
import sys
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).parent))
from generate_dataroom import BOLD, INPUT, docx, simple_pdf, tbl, table_xlsx  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEAL = ROOT / "data" / "samples" / "ledgerly_uk"
OUT = DEAL / "dataroom"
CO = "Ledgerly Ltd"
INVESTOR = "Northbridge Growth Partners Fund II"

FOLDERS = {"fin": "A - Finance", "con": "B - Contracts", "gtm": "C - Go to market", "ppl": "D - People",
           "tax": "E - Tax", "brd": "F - Board and corporate"}


def d(key: str) -> Path:
    p = OUT / FOLDERS[key]
    p.mkdir(parents=True, exist_ok=True)
    return p


# ------------------------------------------------------------------ customers (ARR in GBP thousands)
# (client, tier, country, ARR Dec-24, ARR Dec-25, CSM, renewal date, clauses)
TOP = [
    ("Harrow & Finch Retail", "Enterprise", "UK", 1900, 2430, "Tom Reeve", "2026-09-30", ["coc", "mfn"]),
    ("Northgate Logistics", "Enterprise", "UK", 1450, 1810, "Tom Reeve", "2025-12-31", ["coc", "autorenew"]),
    ("Calder Health Partners", "Enterprise", "UK", 1200, 1420, "Amira Shah", "2027-03-31", ["uncapped"]),
    ("Brightwell Retail Group", "Enterprise", "UK", 1980, 1230, "Tom Reeve", "2026-02-28", ["coc"]),
    ("Kestrel Engineering", "Mid-market", "UK", 820, 1050, "Amira Shah", "2026-11-30", ["autorenew"]),
    ("Sable Foods", "Mid-market", "Ireland", 760, 960, "Tom Reeve", "2025-10-31", []),   # PLANTED: no agreement in room
    ("Pemberton Legal LLP", "Mid-market", "UK", 640, 880, "Jon Bell", "2027-06-30", ["exclusive"]),
    ("Orchard Housing Trust", "Mid-market", "UK", 610, 790, "Jon Bell", "2026-04-30", []),  # PLANTED: no agreement
    ("Vantage Media", "Mid-market", "UK", 560, 720, "Amira Shah", "2027-01-31", ["mfn"]),
    ("Fenwick Construction", "Mid-market", "UK", 520, 690, "Tom Reeve", "2026-08-31", ["coc", "uncapped"]),
]
SMALL = ["Ashby Dental", "Bramble Nurseries", "Cobalt Architects", "Dovetail Joinery", "Elm Street Clinics", "Fable Studios",
         "Granite Lettings", "Hollins Accountancy", "Ivy Pharmacy", "Juniper Hotels", "Keel Marine", "Lark Breweries",
         "Marlow Opticians", "Nettle Cafes", "Oakham Schools", "Plover Travel", "Quill Publishing", "Rowan Care Homes",
         "Saffron Kitchens", "Thistle Florists", "Umber Interiors", "Vale Vets", "Willow Gyms", "Yarrow Farms",
         "Zephyr Cycles", "Alder Print", "Birch Recruitment", "Cedar Dental", "Damson Bakeries", "Ember Fitness",
         "Fir Tree Nurseries", "Gorse Garages", "Heather Salons", "Iris Clinics", "Jasmine Spas", "Kale Grocers",
         "Linden Lettings", "Maple Movers", "Nutmeg Delis", "Olive Opticians", "Poppy Prints", "Quince Coffee",
         "Reed Roofing", "Sorrel Solicitors", "Tansy Tailors", "Ulex Utilities", "Violet Venues", "Wren Workspace"]
CSMS = ["Amira Shah", "Jon Bell", "Priya Desai", "Leo Marsh"]


def customers(rng: random.Random) -> list[dict]:
    rows = [dict(name=n, tier=t, country=c, a24=a, a25=b, csm=m, end=e, clauses=k) for n, t, c, a, b, m, e, k in TOP]
    for i, n in enumerate(SMALL):
        new = i >= 36                      # 12 new logos in 2025
        churn = i in (3, 11, 19, 27)       # churned during 2025
        a24 = 0 if new else rng.randint(140, 330)
        a25 = rng.randint(180, 340) if new else (0 if churn else round(a24 * rng.uniform(0.78, 1.04)))
        rows.append(dict(name=n, tier="SMB", country="UK", a24=a24, a25=a25, csm=CSMS[i % 4],
                         end=f"202{6 + i % 2}-{1 + i % 12:02d}-28", clauses=[]))
    return rows


def arr_files(cs: list[dict]) -> dict:
    gtm = d("gtm")
    table_xlsx(gtm / "Customer_ARR_Schedule.xlsx", f"{CO}: ARR by client", "Document date: 2026-01-12 | Status: Management schedule",
               ["Client", "Plan tier", "Country", "ARR 31-Dec-2024 (£000)", "ARR 31-Dec-2025 (£000)", "CSM", "Renewal date"],
               [[c["name"], c["tier"], c["country"], c["a24"], c["a25"], c["csm"], c["end"]] for c in cs if c["a25"] > 0],
               name="ARR")
    table_xlsx(gtm / "Net_Retention_Cohorts_FY24_FY25.xlsx", "Net retention cohorts: clients live at 31 Dec 2024",
               "Document date: 2026-01-12 | Status: Management schedule",
               ["Account", "ARR 2024 (£000)", "ARR 2025 (£000)"],
               [[c["name"], c["a24"], c["a25"]] for c in cs if c["a24"] > 0], name="Cohort")
    a24 = sum(c["a24"] for c in cs) / 1000
    a25 = sum(c["a25"] for c in cs) / 1000
    same = sum(c["a25"] for c in cs if c["a24"] > 0) / 1000
    ranked = sorted((c["a25"] for c in cs), reverse=True)
    return {"arr24": a24, "arr25": a25, "nrr": round(100 * same / a24, 1), "top10": round(100 * sum(ranked[:10]) / sum(ranked), 1),
            "largest": round(100 * ranked[0] / sum(ranked), 1)}


def gtm_other(rng: random.Random) -> None:
    gtm = d("gtm")
    stages = ["Closed won"] * 18 + ["Closed lost"] * 62 + ["Proposal"] * 14 + ["Discovery"] * 21 + ["Negotiation"] * 6
    rows = [[f"D-{4100 + i}", rng.choice(["Retail", "Healthcare", "Professional services", "Logistics"]), s,
             rng.randint(25, 180) * 1000] for i, s in enumerate(stages)]
    table_xlsx(gtm / "HubSpot_Deals_Export_2025.xlsx", "Pipeline export (HubSpot)", "Document date: 2026-01-08 | Status: System export",
               ["Deal ID", "Industry", "Deal stage", "Amount (£)"], rows, name="Deals")
    table_xlsx(gtm / "Market_and_Comps_2025.xlsx", "Market data and comparables", "Document date: 2025-12-15 | Status: Adviser pack",
               ["Metric", "Value", "Unit", "Source"],
               [["UK AP automation market growth (CAGR 2025-2030)", 14, "%", "Industry analyst report"],
                ["EV/ARR multiple, listed UK and EU peers", 6.5, "x", "Public filings, Dec 2025"],
                ["Top-10 customer share of revenue, peer median", 22, "%", "Peer filings"],
                ["Net revenue retention, peer median", 108, "%", "Peer filings"]], name="Benchmarks")


def deck(m: dict) -> None:
    simple_pdf(d("gtm") / "Ledgerly_Investor_Presentation_Jan2026.pdf", "Ledgerly: Investor presentation",
               "Document date: 2026-01-15 | Status: Final | Prepared by the company for prospective investors", [
        ("Highlights", [
            "Ledgerly automates accounts payable for UK mid-market finance teams.",
            "ARR of £24.0m at December 2025, up 52% year on year.",
            "Net revenue retention of 118% shows customers expand every year.",
            "The top 10 customers account for 28% of ARR, and no customer accounts for more than 6% of ARR.",
            "No top-20 customer has reduced spend by more than 10% in the last year.",
            "Adjusted EBITDA of £4.6m in FY2025: profitable growth.",
        ]),
        ("The plan", [
            "We plan 45% annual growth over the next three years in a fast-growing market.",
            "With a runway of over 30 months, this round funds expansion, not survival.",
            "R&D credits are secure and recurring, supporting margins as we scale.",
            "There is no dependence on any single account manager: relationships are held by the team.",
        ]),
        ("Valuation", ["Comparable software businesses trade at 9-11x ARR."]),
    ])


# ------------------------------------------------------------------ ledger (GBP thousands, monthly)

def ledger(rng: random.Random) -> dict:
    rows = []
    months = [dt.date(2025, m, 1) for m in range(1, 13)]
    ebitda = 0.0
    net_by_month = []
    for i, mth in enumerate(months):
        rev = 1560 + i * 40
        lines = [
            ("Revenue", "Subscription revenue", rev),
            ("Revenue", "Implementation services", 60 + (i % 3) * 10),
            ("Cost of sales", "Hosting and infrastructure", -round(rev * 0.11)),
            ("Cost of sales", "Customer support salaries", -150 - i * 4),
            ("Operating expenses", "Engineering salaries", -470 - i * 42),
            ("Operating expenses", "Sales and marketing", -300 - i * 34),
            ("Operating expenses", "General and administrative", -185 - i * 5),
            ("Operating expenses", "Share-based payment charge", -52),
            ("Depreciation and amortisation", "Amortisation of development costs", -50),
        ]
        if mth.month == 3:
            lines.append(("Other operating income", "RDEC credit (R&D expenditure credit)", 1100))   # PLANTED
        if mth.month == 6:
            lines.append(("Operating expenses", "Office relocation", -250))
        if mth.month in (2, 5, 9):
            lines.append(("Operating expenses", "Recruitment fees", -160))
        for cat, nom, amt in lines:
            ent = "Ledgerly Ltd" if rng.random() < 0.9 else "Ledgerly Ireland Ltd"
            rows.append([mth.isoformat(), ent, cat, nom, amt])
            if cat != "Depreciation and amortisation":
                ebitda += amt
        net_by_month.append(sum(a for *_, a in lines))
    table_xlsx(d("fin") / "Nominal_Ledger_FY2025.xlsx", f"{CO}: nominal ledger FY2025 (monthly)",
               "Document date: 2026-01-20 | Status: Extract from Xero", ["Posting month", "Company", "FS line", "Nominal", "Net £000"],
               rows, name="Ledger")
    print("net by month (£k):", net_by_month)
    return {"ebitda": round(ebitda / 1000, 2), "burn3": round(-sum(net_by_month[-3:]) / 3 / 1000, 3),
            "revenue": round(sum(r[4] for r in rows if r[2] == "Revenue") / 1000, 2)}


def board_pack(led: dict) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([f"{CO}: Board pack FY2025, EBITDA bridge and forecast", None, None])
    ws.append(["Document date: 2026-01-22 | Status: Management draft | £ millions", None, None])
    ws.append([])
    ws.append(["Item", "FY2025", "Source"])
    ws.append(["Revenue", "=EBITDA_Bridge!B5", "Ledger"])
    ws.append(["Statutory EBITDA", "=EBITDA_Bridge!B6", "Ledger"])
    ws.append(["Total adjustments", "=EBITDA_Bridge!B13", "Bridge"])
    ws.append(["Adjusted EBITDA (management)", 4.6, "Bridge"])       # PLANTED: typed over =B6+B7
    ws.append(["Adjusted EBITDA margin", "=B8/B5", None])
    for c in ws[4]:
        c.font = BOLD

    br = wb.create_sheet("EBITDA_Bridge")
    br.append(["EBITDA bridge FY2025", None, None, None])
    br.append(["£ millions", None, None, None])
    br.append([])
    br.append(["Line", "£m", "Support", "Type"])
    br.append(["Revenue", led["revenue"], "Nominal ledger FY2025", "Input"])
    br.append(["Statutory EBITDA", led["ebitda"], "Nominal ledger FY2025", "Input"])
    br.append(["Adjustments", None, None, None])
    br.append(["Share-based payment charge", 0.62, "Accounts note 21", "Non-cash"])
    br.append(["Office relocation", 0.25, "Ledger: Office relocation; board minutes Jun 2025", "One-off"])
    br.append(["Recruitment fees (one-off)", 0.48, None, "One-off"])                  # PLANTED: no support
    br.append(["Annualised price increase (run-rate)", 0.9, "Pricing plan 2026", "Pro forma"])  # PLANTED: forward-looking
    br.append([])
    br.append(["Total adjustments", "=SUM(B8:B11)", None, None])
    br.append(["Adjusted EBITDA", "=B6+B13", None, None])
    for c in br[4]:
        c.font = BOLD
    for r in (5, 6, 8, 9, 10, 11):
        br.cell(r, 2).fill = INPUT

    fc = wb.create_sheet("Forecast")
    fc.append(["Forecast (management case)", None, None, None, None])
    fc.append(["£ millions", None, None, None, None])
    fc.append([])
    fc.append(["Line", "FY2025 (actual)", "FY2026", "FY2027", "FY2028"])
    fc.append(["ARR growth", None, 0.45, 0.45, 0.45])
    fc.append(["Revenue", led["revenue"], "=B6*(1+C5)", "=C6*(1+D5)", "=D6*(1+E5)"])
    fc.append(["Profit before tax", 1.2, 3.5, 6.8, 10.2])
    fc.append(["Tax rate", 0.19, 0.19, 0.19, 0.19])                                 # PLANTED: UK main rate is 25%
    fc.append(["Corporation tax", "=B7*B8", "=C7*C8", "=D7*D8", "=E7*E8"])
    for c in fc[4]:
        c.font = BOLD

    kp = wb.create_sheet("KPIs")
    kp.append(["Operating KPIs", None, None, None])
    kp.append(["", None, None, None])
    kp.append([])
    kp.append(["KPI", "Dec-2023", "Dec-2024", "Dec-2025"])
    kp.append(["Debtor days", 41, 52, 63])                                          # PLANTED: collections slowing
    kp.append(["Gross margin %", 0.79, 0.78, 0.77])
    for c in kp[4]:
        c.font = BOLD
    wb.save(str(d("fin") / "Board_Pack_FY2025.xlsx"))


def accounts(led: dict, m: dict) -> None:
    cash, burn = 2.6, led["burn3"]
    simple_pdf(d("fin") / "Ledgerly_Annual_Report_and_Accounts_FY2025.pdf", f"{CO}: Annual report and accounts FY2025",
               "Document date: 2026-03-10 | Status: Audited | Independent auditor: Fenn & Co LLP", [
        ("Independent auditor's report", ["In our opinion the financial statements give a true and fair view."]),
        ("Balance sheet (£m)", [tbl([["Item", "2024", "2025"], ["Cash at bank", "6.9", f"{cash}"], ["Trade debtors", "2.3", "3.4"],
                                     ["Bank loans", "0.0", "2.0"], ["Deferred revenue", "4.9", "6.6"]])]),
        ("Note 5: Customers", [f"The ten largest customers accounted for {m['top10']}% of revenue."]),
        ("Note 8: Other operating income", ["Other operating income of £1.1m is research and development expenditure credit (RDEC) "
                                            "recognised above the line."]),
        ("Note 21: Share-based payments", ["The share-based payment charge for the year was £0.62m."]),
    ])
    simple_pdf(d("fin") / "Management_Accounts_December_2025.pdf", f"{CO}: Monthly management accounts, December 2025",
               "Document date: 2026-01-09 | Status: Management", [
        ("Summary", [f"Revenue for the year was £{led['revenue']}m.",
                     f"EBITDA for the year was £{round(led['ebitda'] + 0.4, 2)}m.",                     # PLANTED: does not tie
                     "December was a record month for new bookings."]),
        ("Cash", [tbl([["Item", "Nov 2025", "Dec 2025"], ["Cash at bank", f"{cash + burn:.1f}", f"{cash}"]])]),
    ])


# ------------------------------------------------------------------ contracts

CL = {
    "coc": ("12. Change of control", "If Ledgerly undergoes a change of control, including any person acquiring more than 30% of "
            "its voting shares, the Customer may terminate this Agreement on 60 days' notice without penalty."),
    "mfn": ("7. Most favoured customer", "Ledgerly warrants that the subscription fees are no less favourable than those offered "
            "to any other customer for a comparable number of users."),
    "uncapped": ("10. Data protection indemnity", "Ledgerly shall indemnify the Customer against all losses arising from a "
                 "personal data breach. This indemnity is uncapped and the limitation in clause 11 does not apply to it."),
    "exclusive": ("4. Exclusivity", "Ledgerly shall be the Customer's exclusive accounts payable platform, and Ledgerly shall not "
                  "provide its services to any law firm in the Customer's top-50 competitor list without consent."),
    "autorenew": ("3. Term and renewal", "This Agreement renews automatically for successive 12-month terms unless either party "
                  "gives notice of non-renewal at least 90 days before expiry."),
}
STD = [("1. Services", "Ledgerly provides its accounts payable automation platform as described in the Order Form."),
       ("2. Fees", "Subscription fees are invoiced annually in advance and payable within 30 days."),
       ("11. Limitation of liability", "Except as stated otherwise, each party's liability is limited to the fees paid in the prior 12 months."),
       ("16. Governing law", "This Agreement is governed by the laws of England and Wales.")]


def contracts(cs: list[dict]) -> None:
    con = d("con")
    for i, c in enumerate(cs[:10]):
        if c["name"] in ("Sable Foods", "Orchard Housing Trust"):
            continue
        secs = [("Parties", [f"{CO} (Ledgerly) and {c['name']} (the Customer)."])] + [(h, [t]) for h, t in STD[:2]] + \
               [(CL[k][0], [CL[k][1]]) for k in c["clauses"]] + [(h, [t]) for h, t in STD[2:]]
        title = f"Customer Subscription Agreement — {c['name']}"
        meta = f"Document date: 202{3 + i % 3}-0{1 + i % 8}-15 | Status: Executed | Counterparty: {c['name']}"
        stem = "Subscription_Agreement_" + c["name"].replace(" & ", "_").replace(" ", "_")
        if i % 3 == 2:
            docx(con / f"{stem}.docx", title, meta, secs)
        else:
            simple_pdf(con / f"{stem}.pdf", title, meta, secs)
    simple_pdf(con / "Revolving_Credit_Facility_Thames_Valley_Bank.pdf", "Revolving Credit Facility Agreement — Thames Valley Bank",
               "Document date: 2025-06-30 | Status: Executed | Counterparty: Thames Valley Bank plc", [
        ("Parties", [f"{CO} (the Borrower) and Thames Valley Bank plc (the Lender)."]),
        ("2. Facility", ["A revolving credit facility of £5.0m. £2.0m is drawn at 31 December 2025."]),
        ("19. Change of control", ["On a change of control of the Borrower the facility is cancelled and all amounts outstanding "
                                   "become immediately due and payable."])])
    simple_pdf(con / "Office_Lease_Shoreditch.pdf", "Lease — 3rd floor, 21 Rivington Street, London",
               "Document date: 2024-02-01 | Status: Executed | Counterparty: Rivington Estates Ltd", [
        ("Parties", [f"Rivington Estates Ltd (the Landlord) and {CO} (the Tenant)."]),
        ("2. Rent", ["An annual rent of £0.42m for 6,000 square feet, reviewed in 2029."])])
    docx(con / "Investment_Agreement_v1.docx", f"Investment Agreement — {CO} Series B (v1)",
         f"Document date: 2025-12-01 | Status: Final (unsigned) | Version: 1 | Counterparty: {INVESTOR}", [
        ("Price", ["The pre-money valuation is £140.0m. The Investor subscribes £30.0m for Series B preferred shares."]),
        ("Protections", ["1x non-participating liquidation preference; standard anti-dilution."])])
    docx(con / "Investment_Agreement_v2_redline.docx", f"Investment Agreement — {CO} Series B (v2, investor redline)",
         f"Document date: 2026-02-02 | Status: Investor redline | Version: 2 | Supersedes: Investment_Agreement_v1.docx | "
         f"Counterparty: {INVESTOR}", [
        ("Price", ["The pre-money valuation is £120.0m. The Investor subscribes £30.0m for Series B preferred shares, in two tranches."]),
        ("Protections", ["1x non-participating liquidation preference; specific indemnity for any clawback of R&D tax credits."])])
    nda = ("Non-Disclosure Agreement — Project Ledger", f"Document date: 2025-09-10 | Status: Executed | Counterparty: {INVESTOR}",
           [("Parties", [f"{CO} and {INVESTOR}."]), ("3. Confidential information", ["All information in the data room is confidential."])])
    simple_pdf(d("brd") / "NDA_Northbridge.pdf", *nda)
    shutil.copy(d("brd") / "NDA_Northbridge.pdf", d("brd") / "NDA_Northbridge (1).pdf")       # PLANTED: duplicate


def people(rng: random.Random) -> None:
    ppl = d("ppl")
    docx(ppl / "Service_Agreement_CEO_Hannah_Clarke.docx", "Executive Service Agreement — Chief Executive Officer",
         "Document date: 2023-05-01 | Status: Executed | Counterparty: Hannah Clarke | Access: HR restricted", [
        ("1. Appointment", ["Hannah Clarke is appointed Chief Executive Officer of Ledgerly Ltd."]),
        ("4. Salary", ["A base salary of £210,000 a year."]),
        ("14. Change of control", ["On a change of control of the Company the Executive shall receive a bonus equal to 12 months' "
                                   "salary, payable at completion whether or not her employment continues."])])
    teams = ["Engineering"] * 52 + ["Sales"] * 21 + ["Customer success"] * 18 + ["Finance and operations"] * 11
    rows = [[f"E{1000 + i}", f"Employee {i + 1}", t, (dt.date(2019, 1, 1) + dt.timedelta(days=rng.randint(0, 2500))).isoformat(),
             rng.randint(38, 120) * 1000] for i, t in enumerate(teams)]
    table_xlsx(ppl / "Staff_List_Dec2025.xlsx", "Staff list at 31 December 2025", "Document date: 2026-01-05 | Status: HR system export",
               ["Employee ID", "Name", "Team", "Start date", "Base salary (£)"], rows, name="Staff")


def tax_and_board() -> None:
    simple_pdf(d("tax") / "RDEC_Claim_Adviser_Note_FY2024.pdf", "R&D tax credit claim: adviser note",
               "Document date: 2025-12-05 | Status: Final | Prepared by Calder Tax Advisory", [
        ("Claims", ["The FY2024 claim of £0.9m and the FY2025 claim of £1.1m were made under the merged R&D expenditure credit scheme."]),
        ("HMRC", ["HMRC opened an enquiry into the FY2024 claim on 14 November 2025, focusing on subcontracted development costs. "
                  "If the subcontracted costs are excluded the credit could fall by up to 40%."])])
    simple_pdf(d("tax") / "Corporation_Tax_Computation_FY2025.pdf", f"{CO}: Corporation tax computation FY2025",
               "Document date: 2026-02-20 | Status: Draft", [
        ("Computation", [tbl([["Item", "£m"], ["Profit before tax", "1.2"], ["Taxable profit", "1.3"], ["Corporation tax at 25%", "0.33"]])])])
    simple_pdf(d("brd") / "Board_Minutes_2025-10.pdf", f"Minutes of the meeting of the board of {CO}",
               "Document date: 2025-10-21 | Status: Approved", [
        ("Trading", ["The board noted that Brightwell Retail Group had reduced its licence count after its restructuring."]),
        ("Funding", ["The CFO reported cash would last into Q4 2026 at the current hiring plan; the board approved a Series B process."])])


def meetings() -> None:
    m = DEAL / "meetings"
    m.mkdir(parents=True, exist_ok=True)
    (m / "01_management_call.md").write_text("""---
meeting_no: 1
title: Management call with the CEO and CFO
date: 2026-01-28
attendees: Hannah Clarke (CEO), Sam Okoro (CFO), Deal team
---
**Deal team:** How long does the current cash last?

**Sam Okoro (CFO):** We have a runway of about 30 months on today's plan, so there is no pressure on this round.

**Deal team:** And retention?

**Hannah Clarke (CEO):** Net revenue retention is 118% and climbing. Customers add entities and users every year.

**Deal team:** The R&D credit is a big part of EBITDA. Is it safe?

**Sam Okoro (CFO):** R&D credits are secure and recurring; our adviser files the claim every year.
""")


def profile() -> None:
    (DEAL / "deal.yaml").write_text(f"""# Second sample deal: a UK software growth-equity round (fictional). Generated by scripts/generate_uk_sample.py.
deal_id: ledger
name: Project Ledger
deal_type: growth_equity
jurisdiction: uk
sector: saas
currency: GBP
as_of: "2026-01-31"
fiscal_year_end: "2025-12-31"
buyer: {INVESTOR}
target:
  name: {CO}
  short: Ledgerly
  description: London accounts-payable automation software for mid-market finance teams (SaaS).
mandate: >
  Lead a £30m Series B in {CO}. Test the ARR, retention and runway story, the quality of
  EBITDA, and the contract and tax risks, and say whether the pre-money valuation holds.
""")


def main() -> None:
    shutil.rmtree(DEAL, ignore_errors=True)
    rng = random.Random(11)
    cs = customers(rng)
    m = arr_files(cs)
    gtm_other(rng)
    deck(m)
    led = ledger(rng)
    board_pack(led)
    accounts(led, m)
    contracts(cs)
    people(rng)
    tax_and_board()
    meetings()
    profile()
    print({**m, **led}, "->", DEAL)


if __name__ == "__main__":
    main()
