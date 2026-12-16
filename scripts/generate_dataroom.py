"""Build the synthetic data room for the demo deal: a UAE private equity buyout.

The deal: Meridian Gulf Partners Fund III (a regional PE fund) is buying Najm
Cold Chain Group, a family-owned Dubai cold-chain logistics and food
distribution business with two entities:

  Najm Logistics FZE        free zone entity: warehouses, export, free zone clients
  Najm Distribution LLC     mainland entity: distribution to UAE retailers, hotels, hospitals

Everything is fictional. Amounts are AED millions unless stated otherwise.

The room carries planted diligence issues, listed in eval/planted_flags.yaml:
UAE-specific ones (free zone licence scope, corporate tax de minimis breach,
under-provided end-of-service gratuity, Emiratisation shortfall, related-party
lease and shareholder loan) and the usual buyout ones (inflated EBITDA
add-backs, hardcoded spreadsheet overrides, change-of-control clauses, customer
concentration, a shrinking key account, a stale SPA "final" draft, missing
contracts and a duplicate NDA).

It also writes the seller's first round of answers to the Q&A tracker
(data/seller_responses/), which the demo feeds back in.

    python scripts/generate_dataroom.py
"""
from __future__ import annotations

import datetime as dt
import random
import shutil
from pathlib import Path

import openpyxl
from docx import Document
from docx.shared import Pt
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "dataroom"
RESP = ROOT / "data" / "seller_responses"

FOLDERS = {"financials": "01_Financials", "legal": "02_Legal", "commercial": "03_Commercial", "tax": "04_Tax",
           "hr": "05_HR", "corporate": "07_Corporate"}

FY_END = dt.date(2025, 12, 31)
FZE, LLC = "Najm Logistics FZE", "Najm Distribution LLC"

SS = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=SS["Heading1"], fontSize=15, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=SS["Heading2"], fontSize=12, spaceBefore=8, spaceAfter=4)
BODY = ParagraphStyle("b", parent=SS["BodyText"], fontSize=9.5, leading=12.5)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=8, leading=10, textColor=colors.HexColor("#444444"))
BOLD = Font(bold=True)
INPUT = PatternFill("solid", fgColor="FFF2CC")


def folder(key: str, *sub: str, root: Path = OUT) -> Path:
    p = root / FOLDERS[key] if key in FOLDERS else root / key
    for s in sub:
        p = p / s
    p.mkdir(parents=True, exist_ok=True)
    return p


def pdf(path: Path, story: list) -> None:
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=16 * mm, title=path.stem).build(story)


def tbl(rows: list[list], widths=None) -> Table:
    t = Table(rows, colWidths=widths, hAlign="LEFT")
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8.5), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")),
                           ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]))
    return t


def header(title: str, meta: str) -> list:
    return [Paragraph(title, H1), Paragraph(meta, SMALL), Spacer(1, 6)]


def simple_pdf(path: Path, title: str, meta: str, sections: list[tuple[str, list]]) -> None:
    story = header(title, meta)
    for h, items in sections:
        story.append(Paragraph(h, H2))
        for it in items:
            story.append(it if not isinstance(it, str) else Paragraph(it, BODY))
    pdf(path, story)


def docx(path: Path, title: str, meta: str, sections: list[tuple[str, list[str]]]) -> None:
    d = Document()
    d.styles["Normal"].font.size = Pt(10)
    d.add_heading(title, 0)
    d.add_paragraph(meta)
    for h, paras in sections:
        d.add_heading(h, level=1)
        for p in paras:
            d.add_paragraph(p)
    d.save(str(path))


def sheet(ws, title: str, meta: str, header_row: list, rows: list[list]) -> None:
    ws.append([title] + [None] * (len(header_row) - 1))
    ws.append([meta] + [None] * (len(header_row) - 1))
    ws.append([])
    ws.append(header_row)
    for c in ws[4]:
        c.font = BOLD
    for r in rows:
        ws.append(r)


def table_xlsx(path: Path, title: str, meta: str, header_row: list, rows: list[list], name: str = "Data") -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = name
    sheet(ws, title, meta, header_row, rows)
    wb.save(str(path))


# ====================================================================== customers

# (name, segment, emirate, billing entity, location, FY2024, FY2025, account manager, contract end)
TOP = [
    ("Oasis Hypermarkets", "Retail", "Dubai", LLC, "Mainland", 92.0, 104.6, "Rashid Khan", "2026-06-30"),
    ("Medina Health Group", "Healthcare", "Abu Dhabi", LLC, "Mainland", 30.1, 34.2, "Leena Thomas", "2025-12-31"),
    ("Palm Hospitality Group", "Hospitality", "Dubai", LLC, "Mainland", 24.0, 27.9, "Leena Thomas", "2027-03-31"),
    ("Gulf Fresh Retail", "Retail", "Sharjah", FZE, "Mainland", 20.5, 23.4, "Rashid Khan", "2025-09-30"),
    ("Corniche Foods Trading", "Food trading", "Dubai", FZE, "Free zone", 18.2, 21.6, "Daniel Okafor", "2026-12-31"),
    ("Desert Rose Hotels", "Hospitality", "Ras Al Khaimah", LLC, "Mainland", 16.0, 18.3, "Leena Thomas", "2025-11-30"),
    ("Al Noor Supermarkets", "Retail", "Dubai", LLC, "Mainland", 14.9, 16.9, "Rashid Khan", "2027-06-30"),
    ("Harbour Seafood Exports", "Food trading", "Dubai", FZE, "Export", 13.0, 15.8, "Daniel Okafor", "2026-08-31"),
    ("SkyServe Catering", "Airline catering", "Dubai", FZE, "Free zone", 21.8, 14.4, "Daniel Okafor", "2026-01-31"),
    ("Crescent Pharma Distribution", "Pharma", "Dubai", LLC, "Mainland", 11.2, 13.7, "Maria Santos", "2027-12-31"),
]
# FZE customers on the mainland: their revenue is non-qualifying income for the free zone entity.
FZE_MAINLAND = [("Marina Mini Marts", "Retail", "Dubai", 5.2, 6.1), ("Bloom Bakeries", "Food service", "Dubai", 4.1, 4.8),
                ("Sahara Juice Co.", "Food service", "Sharjah", 3.3, 3.9), ("Seven Sands Cafes", "Food service", "Ajman", 2.2, 2.8)]
FZE_OTHER = ["Blue Dhow Exports", "Pearl Gate Trading", "Al Bahr Seafood", "Zayed Port Provisions", "Falcon Air Galley",
             "Gulf Spice Re-Export", "Indus Rice Traders", "Coral Bay Foods", "Silk Route Frozen", "Jebel Fresh Exports",
             "Lagoon Dairy Trading", "Atlas Meat Traders"]
LLC_OTHER = ["Harmony Clinics", "Skyline Hotels", "Dune Fitness Cafes", "Al Wasl Restaurants", "Emirates Pantry",
             "Kite Beach Kitchens", "Old Town Bakery", "Green Leaf Catering", "Golden Sands School Meals",
             "Wellspring Hospital", "Marsa Fish Market", "Sunrise Grocers", "Majlis Catering", "Nadia's Kitchens"]
AMS = ["Rashid Khan", "Leena Thomas", "Daniel Okafor", "Maria Santos", "Ahmed Saleh"]

REVENUE_FY25, REVENUE_FY24 = 489.0, 431.0
FZE_REVENUE_FY25 = 220.0


def build_customers(rng: random.Random) -> list[dict]:
    rows = []
    for (n, seg, em, ent, loc, a, b, am, end) in TOP:
        rows.append(dict(name=n, segment=seg, emirate=em, entity=ent, location=loc, fy24=a, fy25=b, am=am, end=end))
    for (n, seg, em, a, b) in FZE_MAINLAND:
        rows.append(dict(name=n, segment=seg, emirate=em, entity=FZE, location="Mainland", fy24=a, fy25=b,
                         am="Rashid Khan", end="2026-10-31"))
    fze_target = FZE_REVENUE_FY25 - sum(r["fy25"] for r in rows if r["entity"] == FZE)
    llc_target = REVENUE_FY25 - FZE_REVENUE_FY25 - sum(r["fy25"] for r in rows if r["entity"] == LLC)

    def spread(names, target, lo, hi):
        w = [rng.uniform(lo, hi) for _ in names]
        vals = [round(target * x / sum(w), 1) for x in w]
        vals[-1] = round(target - sum(vals[:-1]), 1)
        return vals

    for n, v in zip(FZE_OTHER, spread(FZE_OTHER, fze_target, 0.75, 1.25)):
        rows.append(dict(name=n, segment="Food trading", emirate="Dubai", entity=FZE,
                         location="Export" if rng.random() < 0.5 else "Free zone", fy24=0, fy25=v,
                         am=rng.choice(["Daniel Okafor", "Ahmed Saleh"]), end=f"2026-{rng.randint(4, 12):02d}-30"))
    for n, v in zip(LLC_OTHER, spread(LLC_OTHER, llc_target, 0.5, 1.5)):
        rows.append(dict(name=n, segment=rng.choice(["Food service", "Hospitality", "Healthcare", "Retail"]),
                         emirate=rng.choice(["Dubai", "Dubai", "Abu Dhabi", "Sharjah"]), entity=LLC, location="Mainland",
                         fy24=0, fy25=v, am=rng.choice(["Maria Santos", "Ahmed Saleh", "Leena Thomas"]),
                         end=f"2027-{rng.randint(1, 12):02d}-28"))
    # FY2024 for the "other" customers: shrink by a plausible growth rate, then scale to the audited FY2024 total.
    others = [r for r in rows if r["fy24"] == 0]
    fixed24 = sum(r["fy24"] for r in rows if r["fy24"])
    raw = [r["fy25"] / rng.uniform(1.02, 1.25) for r in others]
    scale = (REVENUE_FY24 - fixed24) / sum(raw)
    for r, x in zip(others, raw):
        r["fy24"] = round(min(x * scale, r["fy25"] * 1.04), 1)  # no "other" customer contracts by more than ~4%
    others[-1]["fy24"] = round(REVENUE_FY24 - (sum(r["fy24"] for r in rows) - others[-1]["fy24"]), 1)
    for i, r in enumerate(rows, 1):
        r["id"] = f"C{i:03d}"
    assert abs(sum(r["fy25"] for r in rows) - REVENUE_FY25) < 0.05
    assert abs(sum(r["fy24"] for r in rows) - REVENUE_FY24) < 0.05
    return rows


def commercial(customers: list[dict]) -> dict:
    f = folder("commercial")
    table_xlsx(f / "Customers.xlsx", "Najm Cold Chain Group — Customer list FY2024-FY2025",
               "Document date: 2026-01-31 | Status: Final | AED millions",
               ["customer_id", "customer_name", "segment", "emirate", "billing_entity", "customer_location",
                "revenue_fy2024_aed_m", "revenue_fy2025_aed_m", "account_manager", "contract_end_date"],
               [[c["id"], c["name"], c["segment"], c["emirate"], c["entity"], c["location"], c["fy24"], c["fy25"],
                 c["am"], dt.date.fromisoformat(c["end"])] for c in customers])

    # Cohort sheet: change is a formula, so the reader has to evaluate it.
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cohort"
    ranked = sorted(customers, key=lambda c: -c["fy25"])[:20]
    sheet(ws, "Customer cohort: revenue of the top 20 customers", "Document date: 2026-02-05 | Status: Final | AED millions",
          ["customer_name", "billing_entity", "fy2024_revenue", "fy2025_revenue", "yoy_change_pct"], [])
    for i, c in enumerate(sorted(ranked, key=lambda c: -c["fy24"]), start=5):
        ws.append([c["name"], c["entity"], c["fy24"], c["fy25"], f"=ROUND((D{i}-C{i})/C{i}*100,1)"])
    wb.save(str(f / "Cohort_Revenue_FY2024-FY2025.xlsx"))

    table_xlsx(f / "Market_Benchmarks.xlsx", "Market and peer benchmarks", "Document date: 2026-01-15 | Status: Final | Source: broker research",
               ["metric", "value", "unit", "source_note"],
               [["UAE cold chain logistics market CAGR 2025-2030", 7.5, "%", "Industry research, base case"],
                ["GCC food distribution market CAGR 2025-2030", 5.8, "%", "Industry research"],
                ["Peer median EV/EBITDA (listed GCC logistics)", 8.0, "x", "Six listed peers, LTM"],
                ["Precedent transactions median EV/EBITDA", 8.6, "x", "Five GCC logistics deals 2022-2025"],
                ["Peer median top-10 customer share", 38.0, "%", "Peer annual reports"],
                ["Grade A cold store market rent, Dubai", 200.0, "AED per sqm per year", "Broker rent survey 2025"],
                ["Dry warehouse market rent, Dubai", 95.0, "AED per sqm per year", "Broker rent survey 2025"]])

    rng = random.Random(11)
    stages = ["Qualified", "Proposal", "Negotiation", "Closed-Won", "Closed-Lost"]
    rows = []
    for i in range(1, 47):
        st = stages[0] if i <= 10 else stages[1] if i <= 19 else stages[2] if i <= 25 else stages[3] if i <= 37 else stages[4]
        val = round(rng.uniform(0.8, 9.0), 1)
        prob = {"Qualified": 0.2, "Proposal": 0.4, "Negotiation": 0.6, "Closed-Won": 1.0, "Closed-Lost": 0.0}[st]
        rows.append([f"OPP-{i:03d}", rng.choice(["Hospitality", "Retail", "Healthcare", "Food trading", "Pharma"]),
                     st, val, round(val * prob, 2)])
    table_xlsx(f / "Sales_Pipeline.xlsx", "Sales pipeline", "Document date: 2026-02-28 | Status: Final | AED millions annual value",
               ["opportunity_id", "segment", "stage", "annual_value_aed_m", "weighted_value_aed_m"], rows, name="Pipeline")

    simple_pdf(f / "Management_Presentation_CIM.pdf", "Najm Cold Chain Group — Confidential Information Memorandum",
               "Document date: 2025-10-20 | Status: Final | Prepared by management and the sell-side adviser", [
        ("1. Investment highlights", [
            "The UAE's leading independent cold-chain platform: 92,000 pallet positions across Dubai and Abu Dhabi, serving "
            "retail, hospitality, healthcare and airline catering.",
            "Adjusted EBITDA of AED 88m in FY2025, up from AED 71m in FY2024.",
            "Highly diversified customer base: no customer above 12% of revenue, and our top 10 customers account for 46% of revenue.",
            "Sticky relationships: no top-20 customer has reduced volumes by more than 5% in the last year.",
            "Conservative balance sheet with net debt of AED 29m.",
            "Fully compliant with Emiratisation targets and all UAE regulatory requirements.",
            "All related-party arrangements are on arm's-length terms."]),
        ("2. Growth plan", [
            "We plan an 18% revenue CAGR to 2028, driven by the new Abu Dhabi hub, pharma cold chain and export growth.",
            "The plan takes revenue from AED 489m in FY2025 to over AED 800m in FY2028."]),
        ("3. Valuation perspective", [
            "Comparable cold-chain platforms have changed hands at 9-10x EBITDA; we believe Najm merits the top of that range "
            "given its scale and growth."]),
    ])
    top10 = sum(c["fy25"] for c in ranked[:10])
    return {"top10_pct": round(100 * top10 / REVENUE_FY25, 1), "largest_pct": round(100 * ranked[0]["fy25"] / REVENUE_FY25, 1)}


# ====================================================================== financials

def ledger(customers: list[dict]) -> dict:
    """Monthly general ledger FY2025. Revenue by entity and channel ties to the customer list."""
    rng = random.Random(5)
    season = [0.078, 0.076, 0.082, 0.083, 0.081, 0.079, 0.08, 0.083, 0.085, 0.087, 0.091, 0.095]
    season = [s / sum(season) for s in season]
    lines: list[tuple[str, str, str, str, float]] = []  # entity, category, subcategory, channel, annual
    chans: dict[tuple[str, str], float] = {}
    for c in customers:
        chans[(c["entity"], c["location"])] = chans.get((c["entity"], c["location"]), 0) + c["fy25"]
    for (ent, loc), v in sorted(chans.items()):
        lines.append((ent, "Revenue", "Logistics and distribution services", loc, round(v, 3)))
    costs = [
        (FZE, "Cost of sales", "Direct logistics costs", 132.4), (LLC, "Cost of sales", "Direct logistics costs", 168.0),
        (FZE, "Staff costs", "Salaries and benefits", 33.1), (LLC, "Staff costs", "Salaries and benefits", 45.1),
        (FZE, "Rent", "Main warehouse lease (Al Faris Properties)", 4.4), (LLC, "Rent", "Abu Dhabi hub lease", 2.6),
        (LLC, "Rent", "Other premises", 2.8),
        (LLC, "Other operating expenses", "Pre-opening costs, Abu Dhabi hub", 4.1),
        (FZE, "Other operating expenses", "Warehouse relocation", 2.2),
        (LLC, "Other operating expenses", "MoHRE Emiratisation contributions", 0.756),
        (FZE, "Other operating expenses", "General and administrative", 16.0),
        (LLC, "Other operating expenses", "General and administrative", 13.544),
    ]
    for ent, cat, sub, amt in costs:
        lines.append((ent, cat, sub, "", -amt))
    rows = []
    for ent, cat, sub, ch, annual in lines:
        months = [round(annual * s * rng.uniform(0.97, 1.03), 3) for s in season]
        months[-1] = round(annual - sum(months[:-1]), 3)
        for m, v in enumerate(months, 1):
            rows.append([f"2025-{m:02d}", ent, cat, sub, ch or None, v])
    table_xlsx(folder("financials") / "General_Ledger_FY2025.xlsx", "General ledger FY2025 (monthly, by entity)",
               "Document date: 2026-01-20 | Status: Final | AED millions; costs negative",
               ["month", "entity", "category", "subcategory", "customer_location", "amount_aed_m"], rows, name="GL")
    ebitda = round(sum(l[4] for l in lines), 2)
    assert abs(ebitda - 64.0) < 0.01, ebitda
    return {"ebitda": ebitda, "fze_mainland": round(chans[(FZE, "Mainland")], 1)}


def audited(gratuity_provision: float, top: dict) -> None:
    simple_pdf(folder("financials") / "Audited_Financial_Statements_FY2025.pdf",
               "Najm Cold Chain Group — Audited Consolidated Financial Statements FY2025",
               "Document date: 2026-03-18 | Status: Executed (signed audit report) | Auditor: Al Majid & Co. Chartered Accountants | AED millions", [
        ("1. Consolidated statement of profit or loss", [tbl([
            ["Line item", "FY2024", "FY2025"], ["Revenue", "431.0", "489.0"], ["Cost of sales", "(270.9)", "(300.4)"],
            ["Staff costs", "(69.8)", "(78.2)"], ["Rent", "(8.9)", "(9.8)"], ["Other operating expenses", "(26.2)", "(36.6)"],
            ["EBITDA", "55.2", "64.0"], ["Depreciation and amortisation", "(18.6)", "(21.0)"],
            ["Finance costs", "(3.2)", "(4.1)"], ["Profit before tax", "33.4", "38.9"],
            ["Income tax expense (Note 16)", "(1.4)", "(1.9)"], ["Profit for the year", "32.0", "37.0"]], [90 * mm, 35 * mm, 35 * mm])]),
        ("2. Consolidated statement of financial position (31 December)", [tbl([
            ["Line item", "2024", "2025"], ["Cash and cash equivalents", "24.6", "31.0"], ["Trade receivables", "83.9", "112.0"],
            ["Property, plant and equipment", "188.4", "214.7"], ["Bank borrowings (Note 8)", "70.0", "60.0"],
            ["Due to related parties (Note 11)", "22.0", "22.0"],
            ["Employees' end of service benefits (Note 13)", "8.6", f"{gratuity_provision:.1f}"],
            ["Corporate tax payable", "1.4", "1.9"], ["Total equity", "171.3", "208.3"]], [90 * mm, 35 * mm, 35 * mm])]),
        ("3. Notes to the financial statements", [
            "Note 8 — Bank borrowings. The Group has a term loan of AED 60.0m from Gulf Crescent Bank (2024: AED 70.0m), "
            "repayable in quarterly instalments to 2030. The facility includes a change of control event of default and a "
            "net debt to EBITDA covenant of 2.5x.",
            "Note 11 — Related parties. The Group leases its main Dubai warehouse from Al Faris Properties LLC, a company owned "
            "by the Chairman, for AED 4.4m a year. Amounts due to related parties of AED 22.0m comprise an interest-free loan "
            "from the Chairman, Mr Khalid Al Faris, repayable on demand.",
            f"Note 13 — Employees' end of service benefits. The Group recognised a provision for employees' end of service "
            f"benefits of AED {gratuity_provision:.1f}m at 31 December 2025, based on management's estimate.",
            f"Note 14 — Customer concentration. The largest customer accounted for {top['largest_pct']}% of revenue and the ten "
            f"largest customers for {top['top10_pct']}% of revenue (2024: 61.0%).",
            "Note 16 — Income tax. Income tax relates to Najm Distribution LLC. No corporate tax has been recognised for Najm "
            "Logistics FZE on the basis that it is a Qualifying Free Zone Person. Management's assessment of the de minimis "
            "requirements is ongoing.",
            "Note 17 — Emiratisation. The Group paid contributions of AED 0.756m to the Ministry of Human Resources and "
            "Emiratisation in respect of 2025 targets.",
        ]),
    ])

    simple_pdf(folder("financials") / "Management_Accounts_Dec_2025.pdf", "Najm Cold Chain Group — Management accounts, December 2025",
               "Document date: 2026-01-12 | Status: Final | Prepared by the CFO | AED millions", [
        ("Full-year summary", [tbl([["Line item", "FY2025"], ["Revenue", "489.0"], ["EBITDA", "66.4"], ["EBITDA margin", "13.6%"]],
                                   [90 * mm, 35 * mm]),
                               "EBITDA for the year was AED 66.4m, ahead of budget. Emiratisation contributions and the year-end "
                               "gratuity true-up are shown below EBITDA as non-operating items."]),
    ])


def qoe_workbook() -> dict:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["Najm Cold Chain Group — Quality of Earnings (management case) FY2025", None, None])
    ws.append(["Document date: 2026-02-10 | Status: Management draft | AED millions", None, None])
    ws.append([])
    ws.append(["Item", "FY2025", "Source"])
    ws.append(["Revenue", "=Adjustments!B5", "General ledger"])
    ws.append(["Reported EBITDA", "=Adjustments!B6", "Audited accounts"])
    ws.append(["Total add-backs", "=Adjustments!B17", "Adjustments tab"])
    # PLANTED: hardcoded override. Should be =B6+B7 (= 85.76) but is typed as 88.0.
    ws.append(["Adjusted EBITDA (management)", 88.0, "Adjustments tab"])
    ws.append(["Adjusted EBITDA margin", "=B8/B5", None])
    for c in ws[4]:
        c.font = BOLD

    ad = wb.create_sheet("Adjustments")
    ad.append(["EBITDA bridge FY2025", None, None, None])
    ad.append(["AED millions", None, None, None])
    ad.append([])
    ad.append(["Line", "Amount", "Support reference", "Category"])
    ad.append(["Revenue", 489.0, "General ledger FY2025", "Input"])
    ad.append(["Reported EBITDA", 64.0, "Audited accounts FY2025", "Input"])
    ad.append([])
    ad.append(["Add-backs", None, None, None])
    ad.append(["Family shareholder salaries above market", 3.8, "Payroll extract and salary benchmark", "Normalisation"])
    ad.append(["Abu Dhabi hub pre-opening costs", 4.1, "Ledger: Pre-opening costs, Abu Dhabi hub", "One-off"])
    ad.append(["Warehouse relocation", 2.2, "Ledger: Warehouse relocation; board minutes Q2 2025", "One-off"])
    ad.append(["Emiratisation contributions (one-off)", 0.76, "Audited Note 17", "One-off"])
    # PLANTED: unsupported add-backs
    ad.append(["Gratuity true-up (one-off)", 2.4, None, "One-off"])
    ad.append(["Fleet maintenance catch-up", 3.5, None, "Non-recurring"])
    ad.append(["Route optimisation savings (run-rate)", 5.0, None, "Pro forma"])
    ad.append([])
    ad.append(["Total add-backs", "=SUM(B9:B15)", None, None])
    ad.append(["Adjusted EBITDA", "=B6+B17", None, None])
    for c in ad[4]:
        c.font = BOLD
    for r in (5, 6, 9, 10, 11, 12, 13, 14, 15):
        ad.cell(r, 2).fill = INPUT

    fc = wb.create_sheet("Forecast")
    fc.append(["Forecast (management case)", None, None, None, None])
    fc.append(["AED millions", None, None, None, None])
    fc.append([])
    fc.append(["Line", "FY2025 (actual)", "FY2026", "FY2027", "FY2028"])
    fc.append(["Revenue growth", None, 0.18, 0.18, 0.18])
    # PLANTED: FY2027 revenue typed instead of =C6*(1+D5) (which is ~680.9)
    fc.append(["Revenue", 489.0, "=B6*(1+C5)", 712.0, "=D6*(1+E5)"])
    fc.append(["Najm Logistics FZE profit before tax", 31.5, 35.0, 39.5, 44.0])
    fc.append(["Corporate tax rate applied to FZE profit", 0, 0, 0, 0])
    fc.append(["Corporate tax on FZE profit", "=B7*B8", "=C7*C8", "=D7*D8", "=E7*E8"])
    for c in fc[4]:
        c.font = BOLD

    wc = wb.create_sheet("Working_Capital")
    wc.append(["Net working capital trend", None, None, None])
    wc.append(["AED millions", None, None, None])
    wc.append([])
    wc.append(["Item", "31-Dec-2023", "31-Dec-2024", "31-Dec-2025"])
    wc.append(["Revenue", 386.0, 431.0, 489.0])
    wc.append(["Trade receivables", 61.4, 83.9, 112.0])
    wc.append(["Trade payables", 38.2, 44.0, 47.9])
    wc.append(["Net working capital", "=B6-B7", "=C6-C7", "=D6-D7"])
    wc.append(["DSO (days)", "=ROUND(B6/B5*365,0)", "=ROUND(C6/C5*365,0)", "=ROUND(D6/D5*365,0)"])
    for c in wc[4]:
        c.font = BOLD
    wb.save(str(folder("financials") / "QoE_Workbook_FY2025.xlsx"))
    return {}


# ====================================================================== HR

FIRST = ["Arjun", "Rahul", "Mohammed", "Ali", "Jose", "Mark", "Priya", "Anil", "Sunil", "Imran", "Bilal", "Ravi", "John",
         "Maria", "Fatima", "Omar", "Hassan", "Joseph", "Ramesh", "Kiran", "Samir", "Tariq", "Peter", "Grace", "Noor"]
LAST = ["Kumar", "Nair", "Hussain", "Khan", "Fernandes", "Pillai", "Reyes", "Thomas", "Ahmed", "Sharma", "Iqbal", "Das",
        "Mathew", "Cruz", "Rahman", "Joseph", "Menon", "Ali", "Santos", "Varghese"]
EMIRATI_FIRST = ["Ahmed", "Mariam", "Saeed", "Hessa", "Khalifa", "Aisha", "Rashed", "Fatma", "Hamdan", "Shamma",
                 "Majid", "Noura", "Sultan", "Alia", "Obaid"]
EMIRATI_LAST = ["Al Mazrouei", "Al Ketbi", "Al Shamsi", "Al Nuaimi", "Al Suwaidi", "Al Hammadi", "Al Dhaheri"]

DEPTS = [  # department, headcount, skilled jobs, basic salary range (skilled), basic range (other)
    ("Warehouse operations", 170, 28, (7000, 13000), (1800, 3200)),
    ("Transport and fleet", 120, 20, (7000, 12000), (2200, 3600)),
    ("Customer service", 34, 30, (6500, 12000), (3000, 4500)),
    ("Sales and key accounts", 22, 22, (12000, 28000), (4000, 6000)),
    ("Finance", 24, 24, (9000, 26000), (4000, 6000)),
    ("Quality and food safety", 20, 18, (8000, 16000), (3000, 4500)),
    ("IT", 12, 12, (10000, 22000), (4000, 6000)),
    ("HR and administration", 18, 8, (8000, 18000), (2500, 4000)),
]
EMIRATI_SKILLED = {"Finance": 2, "HR and administration": 2, "Sales and key accounts": 1}
EMIRATI_OTHER = {"HR and administration": 4, "Customer service": 4, "Warehouse operations": 2}


def gratuity_liability(rows: list[list], as_of: dt.date) -> float:
    """Same rule as backend/rulepacks/uae.yaml (UAE-EOSB); used only to set the planted provision."""
    total = 0.0
    for r in rows:
        if r[3] == "UAE National":
            continue
        years = (as_of - r[6]).days / 365.25
        if years < 1:
            continue
        basic = r[7]
        total += min(basic / 30 * (21 * min(years, 5) + 30 * max(years - 5, 0)), basic * 24)
    return total / 1e6


def hr() -> dict:
    rng = random.Random(7)
    rows = []
    eid = 1000
    for dept, n, skilled, sk_rng, ot_rng in DEPTS:
        em_sk, em_ot = EMIRATI_SKILLED.get(dept, 0), EMIRATI_OTHER.get(dept, 0)
        for i in range(n):
            eid += 1
            is_skilled = i < skilled
            emirati = (is_skilled and i < em_sk) or (not is_skilled and i - skilled < em_ot)
            if emirati:
                name = f"{rng.choice(EMIRATI_FIRST)} {rng.choice(EMIRATI_LAST)}"
                nat = "UAE National"
            else:
                name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                nat = "Expatriate"
            lo, hi = sk_rng if is_skilled else ot_rng
            basic = round(rng.uniform(lo, hi) / 50) * 50
            years = rng.choice([rng.uniform(0.3, 4), rng.uniform(3, 9), rng.uniform(6, 16), rng.uniform(8, 17)])
            join = FY_END - dt.timedelta(days=int(years * 365.25))
            rows.append([f"E{eid}", name, dept, nat, "Skilled (levels 1-3)" if is_skilled else "Other (levels 4-9)",
                         "Yes" if is_skilled else "No", join, basic])
    liability = gratuity_liability(rows, FY_END)
    provision = round(liability * 0.6, 1)  # PLANTED: under-provided by about 40%

    f = folder("hr")
    table_xlsx(f / "Employee_Roster.xlsx", "Employee roster with basic salaries (31 December 2025)",
               "Document date: 2026-01-15 | Status: Final | Access: HR restricted | AED per month",
               ["employee_id", "name", "department", "nationality_group", "mohre_skill_level", "skilled", "join_date",
                "basic_salary_aed_month"], rows, name="Roster")
    agg: dict[str, list] = {}
    for r in rows:
        a = agg.setdefault(r[2], [r[2], 0, 0, 0, 0])
        a[1] += 1
        a[2] += r[5] == "Yes"
        a[3] += r[5] == "Yes" and r[3] == "UAE National"
        a[4] += r[3] == "UAE National"
    table_xlsx(f / "HR_Headcount_Summary.xlsx", "Headcount by department (31 December 2025)",
               "Document date: 2026-01-15 | Status: Final", ["department", "headcount", "skilled_jobs",
                                                              "uae_nationals_in_skilled_jobs", "uae_nationals_total"],
               list(agg.values()), name="Headcount")
    skilled = sum(a[2] for a in agg.values())
    nationals_sk = sum(a[3] for a in agg.values())
    simple_pdf(f / "MOHRE_Emiratisation_Notice_2025.pdf", "Ministry of Human Resources and Emiratisation — Notice of contributions",
               "Document date: 2026-01-08 | Status: Final | Counterparty: MoHRE", [
        ("Notice", [f"Najm Distribution LLC and its group establishments (registered skilled workforce: {skilled}) did not meet "
                    f"the 2025 Emiratisation target of 8% of skilled jobs. UAE nationals in skilled jobs: {nationals_sk}. "
                    f"Required: {int(skilled * 0.08)}.",
                    f"Contributions of AED 108,000 for each of the {int(skilled * 0.08) - nationals_sk} unfilled positions, "
                    f"AED {108000 * (int(skilled * 0.08) - nationals_sk):,} in total, have been collected.",
                    "The 2026 target is 10% of skilled jobs; contributions for 2026 are AED 120,000 per unfilled position."]),
    ])
    docx(folder("hr", "Employment_Agreements") / "Employment_Agreement_CEO_Omar_Al_Faris.docx",
         "Employment Agreement — Chief Executive Officer",
         "Document date: 2023-01-01 | Status: Executed | Counterparty: Omar Al Faris | Access: HR restricted", [
        ("Parties", ["Najm Cold Chain Group and Omar Al Faris (the Executive)."]),
        ("Remuneration", ["Basic salary AED 95,000 per month plus housing allowance of AED 35,000 per month."]),
        ("12. Change of control", ["On a change of control of the Group the Executive shall receive a bonus equal to 24 months' "
                                   "total remuneration, payable at closing whether or not his employment continues."]),
    ])
    return {"provision": provision, "liability": round(liability, 2), "skilled": skilled, "nationals_skilled": nationals_sk,
            "headcount": len(rows)}


# ====================================================================== legal

STANDARD = [
    ("1. Services", ["The Supplier shall provide temperature-controlled storage, handling and distribution services as set "
                     "out in the Schedule of Services."]),
    ("2. Fees", ["Fees are invoiced monthly and payable within 60 days. Rates are confidential."]),
    ("11. Limitation of liability", ["Except as stated otherwise, each party's aggregate liability shall not exceed the fees "
                                     "paid in the 12 months preceding the claim."]),
    ("15. Governing law", ["This Agreement is governed by the laws of the Emirate of Dubai and the federal laws of the UAE; "
                           "the courts of Dubai have jurisdiction."]),
]
CLAUSES = {
    "coc": ("9. Change of control", "If the Supplier undergoes a change of control (including the acquisition of more than 50% "
            "of its shares by any person), the Customer may terminate this Agreement on 90 days' written notice without penalty."),
    "mfn": ("6. Pricing protection", "The Supplier warrants that the rates charged to the Customer are no less favourable than "
            "those offered to any other customer for comparable volumes; more favourable rates shall apply to the Customer "
            "from the date first offered."),
    "uncapped": ("10. Indemnities", "The Supplier shall indemnify the Customer against all losses arising from any temperature "
                 "excursion or contamination of goods in its custody. The limitation of liability in clause 11 shall not apply "
                 "to this indemnity, which is uncapped."),
    "exclusive": ("4. Exclusivity", "For the Term, the Supplier shall be the Customer's exclusive cold-chain provider and shall "
                  "not provide frozen seafood storage to any competitor of the Customer in the GCC without consent."),
    "autorenew": ("3. Term and renewal", "This Agreement renews automatically for successive 24-month terms unless either party "
                  "gives notice of non-renewal at least 6 months before expiry."),
}
MSAS = [  # customer, file stem, date, clauses, format
    ("Oasis Hypermarkets", "MSA_Oasis_Hypermarkets_2023", "2023-07-01", ["coc", "mfn", "autorenew"], "pdf"),
    ("Medina Health Group", "MSA_Medina_Health_Group_2022", "2022-12-15", ["coc", "uncapped"], "pdf"),
    ("Palm Hospitality Group", "MSA_Palm_Hospitality_Group_2024", "2024-04-01", ["autorenew"], "docx"),
    ("Corniche Foods Trading", "MSA_Corniche_Foods_Trading_2024", "2024-01-10", ["exclusive"], "pdf"),
    ("Al Noor Supermarkets", "MSA_Al_Noor_Supermarkets_2024", "2024-07-01", ["mfn"], "docx"),
    ("Harbour Seafood Exports", "MSA_Harbour_Seafood_Exports_2023", "2023-09-01", ["autorenew"], "pdf"),
    ("SkyServe Catering", "MSA_SkyServe_Catering_2023", "2023-02-01", ["coc"], "pdf"),
    ("Crescent Pharma Distribution", "MSA_Crescent_Pharma_Distribution_2024", "2024-12-01", ["uncapped"], "pdf"),
]  # PLANTED: no MSA for Gulf Fresh Retail or Desert Rose Hotels (both top 10)


def agreement(path: Path, title: str, meta: str, parties: str, clauses: list[tuple[str, str]], fmt: str,
              standard: bool = True) -> None:
    sections = [("Parties", [parties])] + (STANDARD[:2] if standard else []) + [(h, [t]) for h, t in clauses] + (
        STANDARD[2:] if standard else [])
    if fmt == "docx":
        docx(path.with_suffix(".docx"), title, meta, sections)
    else:
        simple_pdf(path.with_suffix(".pdf"), title, meta, [(h, list(p)) for h, p in sections])


def msa(dest: Path, customer: str, stem: str, date: str, keys: list[str], fmt: str, entity: str) -> None:
    agreement(dest / stem, f"Master Services Agreement — {customer}",
              f"Document date: {date} | Status: Executed | Counterparty: {customer}",
              f"{entity} (the Supplier) and {customer} (the Customer).", [CLAUSES[k] for k in keys], fmt)


def legal(customers: list[dict]) -> None:
    ent = {c["name"]: c["entity"] for c in customers}
    cust = folder("legal", "Customer_Agreements")
    for customer, stem, date, keys, fmt in MSAS:
        msa(cust, customer, stem, date, keys, fmt, ent[customer])

    sup = folder("legal", "Supplier_Agreements")
    agreement(sup / "Fleet_Lease_Agreement_Arabian_Reefer_Trucks", "Fleet Lease Agreement — Arabian Reefer Trucks",
              "Document date: 2024-05-01 | Status: Executed | Counterparty: Arabian Reefer Trucks",
              f"{LLC} (the Lessee) and Arabian Reefer Trucks LLC (the Lessor) for 140 refrigerated trucks.",
              [("8. Assignment and change of control", "The Lessee shall obtain the Lessor's prior written consent to any "
                "change of control; failing consent the Lessor may terminate and recover the vehicles.")], "pdf", standard=False)
    agreement(sup / "Refrigeration_Maintenance_Agreement_FrostTech", "Refrigeration Maintenance Agreement — FrostTech Services",
              "Document date: 2023-03-01 | Status: Executed | Counterparty: FrostTech Services",
              f"{FZE} and FrostTech Services FZCO.", [CLAUSES["autorenew"]], "pdf", standard=False)

    lease = folder("legal", "Leases")
    agreement(lease / "Lease_Main_Warehouse_Al_Faris_Properties", "Lease — Main Dubai Warehouse (related party)",
              "Document date: 2019-01-01 | Status: Executed | Counterparty: Al Faris Properties LLC",
              f"Al Faris Properties LLC (the Lessor), a company owned by Mr Khalid Al Faris, and {FZE} (the Lessee).",
              [("2. Premises and rent", "Cold store of 40,000 square metres at an annual rent of AED 4.4m (AED 110 per square "
                "metre), fixed until 2028."),
               ("7. Change of control", "The Lessor may terminate this lease on six months' notice if the Lessee undergoes a "
                "change of control, or may require the rent to be reset to market rates.")], "pdf", standard=False)
    agreement(lease / "Lease_Abu_Dhabi_Hub_Mussafah", "Lease — Abu Dhabi Hub, Mussafah",
              "Document date: 2024-11-01 | Status: Executed | Counterparty: Mussafah Logistics Park",
              f"Mussafah Logistics Park PJSC (the Lessor) and {LLC} (the Lessee).",
              [("2. Premises and rent", "Cold store of 13,000 square metres at an annual rent of AED 2.6m (AED 200 per square metre).")],
              "pdf", standard=False)

    debt = folder("legal", "Debt")
    agreement(debt / "Facility_Agreement_Gulf_Crescent_Bank", "Term Loan Facility Agreement — Gulf Crescent Bank",
              "Document date: 2023-06-30 | Status: Executed | Counterparty: Gulf Crescent Bank",
              "Najm Cold Chain Group (the Borrower) and Gulf Crescent Bank PJSC (the Lender).",
              [("2. Facility", "Term loan of AED 80m, repayable in quarterly instalments to June 2030."),
               ("21. Events of default", "It is an event of default if any person other than the Al Faris family acquires "
                "control of the Borrower (change of control). The Lender may then cancel the facility and declare all "
                "amounts immediately due.")], "pdf", standard=False)
    agreement(debt / "Shareholder_Loan_Agreement_Khalid_Al_Faris", "Shareholder Loan Agreement — Khalid Al Faris",
              "Document date: 2021-04-01 | Status: Executed | Counterparty: Khalid Al Faris",
              f"Mr Khalid Al Faris (the Lender) and {FZE} (the Borrower).",
              [("1. Loan", "Interest-free loan of AED 22.0m."),
               ("4. Repayment", "Repayable on demand, and in any event immediately on a change of control of the Borrower.")],
              "pdf", standard=False)

    tx = folder("legal", "Transaction_Documents")
    docx(tx / "SPA_v2_final.docx", "Share Purchase Agreement — Najm Cold Chain Group (v2)",
         "Document date: 2025-11-20 | Status: Final (unsigned) | Version: 2 | Counterparty: Meridian Gulf Partners Fund III", [
        ("Price", ["The enterprise value is AED 720m on a cash-free, debt-free basis."]),
        ("Escrow", ["5% of the price is held in escrow for 12 months."]),
        ("Indemnities", ["General indemnities capped at 10% of the price."])])
    docx(tx / "SPA_v3_redline.docx", "Share Purchase Agreement — Najm Cold Chain Group (v3, buyer redline)",
         "Document date: 2026-02-26 | Status: Buyer redline | Version: 3 | Supersedes: SPA_v2_final.docx | "
         "Counterparty: Meridian Gulf Partners Fund III", [
        ("Price", ["The enterprise value is AED 655m on a cash-free, debt-free basis. The shareholder loan and the "
                   "end-of-service gratuity shortfall are treated as debt."]),
        ("Escrow", ["10% of the price is held in escrow for 24 months."]),
        ("Indemnities", ["Specific indemnities for UAE corporate tax of Najm Logistics FZE for FY2024 and FY2025, "
                         "end-of-service gratuity and Emiratisation contributions. General cap 15% of the price."])])
    nda = ("Non-Disclosure Agreement — Project Najm", "Document date: 2025-08-02 | Status: Executed | Counterparty: Meridian Gulf Partners Fund III",
           "Najm Cold Chain Group and Meridian Gulf Partners Fund III.",
           [("3. Confidential information", "All information in the virtual data room is confidential."),
            ("8. Non-solicitation", "The Recipient shall not solicit any employee of the Group for 18 months.")])
    agreement(tx / "NDA_Meridian_Gulf", *nda, "pdf", standard=False)
    shutil.copy(tx / "NDA_Meridian_Gulf.pdf", tx / "NDA_Meridian_Gulf (1).pdf")  # PLANTED: duplicate

    lic = folder("legal", "Licences")
    simple_pdf(lic / "Trade_Licence_Najm_Logistics_FZE.pdf", "Free Zone Licence — Najm Logistics FZE",
               "Document date: 2025-08-14 | Status: Executed | Counterparty: Dubai Logistics Free Zone Authority", [
        ("Licensed activities", ["Cold storage and warehousing; Freight forwarding; General trading (import, export and re-export)."]),
        ("Conditions", ["The Licensee shall not carry out trading or service activity with customers in the UAE mainland "
                        "market except through a duly licensed mainland agent, distributor or branch."]),
        ("Validity", ["Valid until 14 August 2026."])])
    simple_pdf(lic / "Trade_Licence_Najm_Distribution_LLC.pdf", "Commercial Licence — Najm Distribution LLC",
               "Document date: 2025-05-02 | Status: Executed | Counterparty: Dubai Department of Economy and Tourism", [
        ("Licensed activities", ["Foodstuff trading; Refrigerated transport of goods; Cold store services."]),
        ("Validity", ["Valid until 2 May 2026."])])
    table_xlsx(lic / "Trade_Licences_Register.xlsx", "Group licence register", "Document date: 2026-01-10 | Status: Final",
               ["entity", "licence_type", "authority", "activities", "mainland_trading_permitted", "expiry_date"],
               [[FZE, "Free zone", "Dubai Logistics Free Zone Authority", "Cold storage; freight forwarding; general trading",
                 "No (only through a mainland agent, distributor or branch)", dt.date(2026, 8, 14)],
                [LLC, "Mainland commercial", "Dubai Department of Economy and Tourism",
                 "Foodstuff trading; refrigerated transport; cold store", "Yes", dt.date(2026, 5, 2)]], name="Licences")

    rows = []
    for c in sorted(customers, key=lambda c: -c["fy25"])[:12]:
        keys = next((m[3] for m in MSAS if m[0] == c["name"]), [])
        rows.append([c["name"], c["entity"], dt.date.fromisoformat(c["end"]), c["fy25"],
                     "Yes" if "coc" in keys else ("Unknown" if not keys and c["name"] in ("Gulf Fresh Retail", "Desert Rose Hotels") else "No"),
                     "Yes" if any(m[0] == c["name"] for m in MSAS) else "No",
                     "Volume-tiered rate card" if c["segment"] == "Retail" else "Pallet-day rate card"])
    table_xlsx(folder("legal") / "Customer_Contracts_Register.xlsx", "Customer contracts register (top 12)",
               "Document date: 2026-01-31 | Status: Final | Access: Clean team | AED millions",
               ["customer_name", "contracting_entity", "contract_end_date", "revenue_fy2025_aed_m", "change_of_control_consent",
                "signed_msa_on_file", "pricing_basis"], rows, name="Register")


# ====================================================================== tax and corporate

def tax_and_corporate(fze_mainland: float) -> None:
    simple_pdf(folder("tax") / "Corporate_Tax_Position_Paper.pdf", "Najm Cold Chain Group — UAE corporate tax position",
               "Document date: 2025-09-15 | Status: Final | Prepared by management", [
        ("1. Summary", ["Najm Logistics FZE is a Qualifying Free Zone Person (QFZP). Its non-qualifying revenue is estimated at "
                        "3.4% of total revenue, within the de minimis threshold, so no corporate tax is provided on FZE income.",
                        "Najm Distribution LLC is taxed at 9% on taxable income above AED 375,000."]),
        ("2. FZE taxable income", [tbl([["Period", "FZE taxable income (AED m)"], ["FY2024", "28.0"], ["FY2025 (estimate)", "31.5"]],
                                       [70 * mm, 50 * mm])]),
        ("3. Basis", ["Non-qualifying revenue counts spot sales to mainland walk-in customers only. Sales to mainland retail "
                      "chains are made under the FZE's general trading licence."]),
    ])
    simple_pdf(folder("corporate") / "Board_Minutes_Q4_2025.pdf", "Najm Cold Chain Group — Board minutes, Q4 2025",
               "Document date: 2025-12-09 | Status: Final", [
        ("3. Tax", ["The tax adviser cautioned that direct invoicing of mainland retail chains by Najm Logistics FZE may exceed "
                    "the de minimis threshold and put the FZE's 0% rate at risk for five years. Management to review; no change "
                    "made to billing in 2025."]),
        ("4. People", ["The HR Director reported that the 2025 Emiratisation target was not met and MoHRE contributions will "
                       "be charged. A hiring plan for 2026 is being prepared."]),
        ("5. Related parties", ["The Chairman confirmed the main warehouse rent will remain at AED 4.4m until 2028."]),
    ])
    simple_pdf(folder("corporate") / "Group_Structure_Chart.pdf", "Najm Cold Chain Group — Legal structure",
               "Document date: 2025-10-01 | Status: Final", [
        ("Entities", [f"{FZE}: free zone entity, licensed by the Dubai Logistics Free Zone Authority; owns the warehouse "
                      "operations and the export, free zone and part of the mainland customer base.",
                      f"{LLC}: mainland entity, licensed by the Dubai Department of Economy and Tourism; distribution to UAE "
                      "retailers, hotels and hospitals.",
                      "Both entities are 100% owned by the Al Faris family through Najm Holding Ltd."]),
    ])


# ====================================================================== seller responses (round 1)

def seller_responses(customers: list[dict]) -> None:
    if RESP.exists():
        shutil.rmtree(RESP)
    docs = RESP / "docs"
    docs.mkdir(parents=True)
    ent = {c["name"]: c["entity"] for c in customers}
    msa(docs, "Gulf Fresh Retail", "MSA_Gulf_Fresh_Retail_2022", "2022-10-01", ["coc", "mfn"], "pdf", ent["Gulf Fresh Retail"])
    simple_pdf(docs / "SkyServe_Renewal_Letter_2026.pdf", "Renewal letter — SkyServe Catering",
               "Document date: 2026-02-20 | Status: Executed | Counterparty: SkyServe Catering", [
        ("Renewal", ["SkyServe Catering renews the Master Services Agreement for 36 months from 1 February 2026.",
                     "The annual minimum volume commitment is reduced to AED 9.6m per annum, reflecting SkyServe's move of "
                     "two airline contracts to in-house storage.", "All other terms of the agreement are unchanged."])])
    (RESP / "round_1.yaml").write_text("""# The seller's first round of answers to the Q&A tracker (fictional).
# `about` says which open question each answer responds to: a fact key from the
# discrepancy log, a qualitative claim id, or a request-list item.
date: "2026-03-02"
from: "Priya Menon, CFO, for the seller"
answers:
  - about: eosb_liability_aed_m
    answer: "The provision of AED 10.9m was prepared by our finance team and is adequate. No further provision is needed."
  - about: "Signed contracts for the top 10 customers"
    answer: "Please find attached the signed agreement with Gulf Fresh Retail. The Desert Rose Hotels agreement is being located."
    attachments: [docs/MSA_Gulf_Fresh_Retail_2022.pdf]
  - about: fze_non_qualifying_pct
    answer: "Agreed. Mainland retail chains billed by the FZE came to AED 41.0m in FY2025, about 18.6% of FZE revenue. We moved that billing to Najm Distribution LLC from January 2026."
  - about: max_top20_contraction_pct
    answer: "The SkyServe dip was temporary. They renewed in February for three years at AED 14.5m a year, back to FY2024 levels."
    attachments: [docs/SkyServe_Renewal_Letter_2026.pdf]
  - about: "qualitative:cim-emiratisation"
    answer: "We hired 4 UAE nationals into skilled roles in January 2026 and are now compliant."
""")


# ====================================================================== main

def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    rng = random.Random(42)
    customers = build_customers(rng)
    top = commercial(customers)
    gl = ledger(customers)
    people = hr()
    audited(people["provision"], top)
    qoe_workbook()
    legal(customers)
    tax_and_corporate(gl["fze_mainland"])
    seller_responses(customers)
    files = sorted(p for p in OUT.rglob("*") if p.is_file())
    print(f"Wrote {len(files)} files to {OUT}")
    print({"top10_pct": top["top10_pct"], "largest_pct": top["largest_pct"], "fze_mainland": gl["fze_mainland"],
           "gratuity_liability": people["liability"], "provision": people["provision"], "skilled": people["skilled"],
           "nationals_skilled": people["nationals_skilled"], "headcount": people["headcount"]})


if __name__ == "__main__":
    main()
