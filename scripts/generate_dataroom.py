"""Build the TechNova virtual data room (VDR) used by the demo.

It does two things:
  1. Re-files the original TechNova spreadsheets and PDFs into deal-room folders.
  2. Generates the documents a real buy-side data room has but the original
     set lacked: audited accounts with footnotes, a QoE workbook with formulas,
     customer / supplier / lease / debt agreements, SPA drafts, an NDA (and a
     duplicate of it), a management presentation, a cohort sheet, market
     benchmarks, a tax summary and executive employment agreements.

Every generated file carries planted diligence issues. `eval/planted_flags.yaml`
lists them, and the eval checks the agents find them.

    python scripts/generate_dataroom.py          # writes data/dataroom/
"""
from __future__ import annotations

import random
import shutil
from pathlib import Path

import openpyxl
from docx import Document
from docx.shared import Pt
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
SRC_XLSX = ROOT / "data" / "source" / "structured"
SRC_PDF = ROOT / "data" / "source" / "unstructured"
OUT = ROOT / "data" / "dataroom"

FOLDERS = {
    "financials": "01_Financials",
    "legal": "02_Legal",
    "commercial": "03_Commercial",
    "tax": "04_Tax",
    "hr": "05_HR",
    "compliance": "06_Compliance_and_Security",
    "corporate": "07_Corporate",
}

# Original files -> folder
REFILE = {
    "08_Financial_Transactions.xlsx": "financials",
    "TechNova_Q4_Financial_Report.pdf": "financials",
    "11_Customer_Contracts.xlsx": "legal",
    "TechNova_Vendor_Contracts.pdf": "legal",
    "04_Customers.xlsx": "commercial",
    "12_Sales_Pipeline.xlsx": "commercial",
    "13_Product_Feature_Adoption.xlsx": "commercial",
    "05_Products_Services.xlsx": "commercial",
    "TechNova_Product_Roadmap_2026.pdf": "commercial",
    "TechNova_Sales_Comp_Plan_FY25_26.pdf": "commercial",
    "02_Employees.xlsx": "hr",
    "03_Salary_Records.xlsx": "hr",
    "09_Training_Compliance.xlsx": "hr",
    "15_OnCall_Rotations.xlsx": "hr",
    "TechNova_Salary_Structure.pdf": "hr",
    "TechNova_Training_Compliance.pdf": "hr",
    "TechNova_OnCall_Runbook.pdf": "hr",
    "14_Audit_Findings.xlsx": "compliance",
    "06_Incidents.xlsx": "compliance",
    "07_Vendors.xlsx": "compliance",
    "10_Assets_Licenses.xlsx": "compliance",
    "TechNova_ISMS_Policy.pdf": "compliance",
    "TechNova_Security_Incident_Report.pdf": "compliance",
    "TechNova_AI_Governance_Framework.pdf": "compliance",
    "TechNova_DR_BCP_Plan.pdf": "compliance",
    "TechNova_IT_Asset_Policy.pdf": "compliance",
    "TechNova_Platform_Architecture.pdf": "compliance",
    "01_Departments.xlsx": "corporate",
    "TechNova_Board_Minutes_Q4.pdf": "corporate",
    "TechNova_DRHP_Draft.pdf": "corporate",
}

SS = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=SS["Heading1"], fontSize=15, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=SS["Heading2"], fontSize=12, spaceBefore=8, spaceAfter=4)
BODY = ParagraphStyle("b", parent=SS["BodyText"], fontSize=9.5, leading=12.5)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=8, leading=10, textColor=colors.HexColor("#444444"))


def folder(key: str, *sub: str) -> Path:
    p = OUT / FOLDERS[key]
    for s in sub:
        p = p / s
    p.mkdir(parents=True, exist_ok=True)
    return p


def pdf(path: Path, story: list, pagesize=A4) -> None:
    SimpleDocTemplate(str(path), pagesize=pagesize, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=16 * mm, bottomMargin=16 * mm, title=path.stem).build(story)


def tbl(rows: list[list], widths=None, header=True) -> Table:
    t = Table(rows, colWidths=widths, hAlign="LEFT")
    style = [("FONTSIZE", (0, 0), (-1, -1), 8.5), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
             ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (-1, -1), "RIGHT")]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    t.setStyle(TableStyle(style))
    return t


def header(title: str, meta: str) -> list:
    return [Paragraph(title, H1), Paragraph(meta, SMALL), Spacer(1, 6)]


def docx(path: Path, title: str, meta: str, sections: list[tuple[str, list[str]]], tables: list[tuple[str, list[list]]] = ()):
    d = Document()
    d.styles["Normal"].font.size = Pt(10)
    d.add_heading(title, 0)
    d.add_paragraph(meta)
    for heading, paras in sections:
        d.add_heading(heading, level=1)
        for p in paras:
            d.add_paragraph(p)
    for caption, rows in tables:
        d.add_heading(caption, level=1)
        t = d.add_table(rows=len(rows), cols=len(rows[0]))
        t.style = "Table Grid"
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                t.cell(i, j).text = str(v)
    d.save(str(path))


# ------------------------------------------------------------------ financials

def audited_accounts():
    story = header("TechNova Inc. — Audited Financial Statements FY2024-25",
                   "Document date: 2025-06-30 | Status: Executed (signed audit report) | Auditor: Deloitte Haskins & Sells LLP | All figures INR crores")
    story += [Paragraph("1. Statement of Profit and Loss", H2), tbl([
        ["Line item", "FY2023-24", "FY2024-25"],
        ["Revenue from operations", "2,048.6", "2,571.4"],
        ["Cost of revenue", "(706.8)", "(843.4)"],
        ["Gross profit", "1,341.8", "1,728.0"],
        ["Operating expenses (excl. D&A)", "(905.2)", "(1,150.1)"],
        ["EBITDA", "436.6", "577.9"],
        ["Depreciation and amortisation", "(61.4)", "(78.2)"],
        ["Finance costs", "(1.2)", "(6.9)"],
        ["Profit before tax", "374.0", "492.8"],
        ["Tax expense", "(94.3)", "(124.2)"],
        ["Profit after tax", "279.7", "368.6"],
    ], [90 * mm, 35 * mm, 35 * mm])]
    story += [Paragraph("2. Balance Sheet (as at 31 March)", H2), tbl([
        ["Line item", "31-Mar-2024", "31-Mar-2025"],
        ["Cash and cash equivalents", "702.5", "811.9"],
        ["Trade receivables", "377.1", "421.6"],
        ["Capitalised development costs (Note 9)", "6.1", "20.3"],
        ["Total assets", "1,842.0", "2,214.7"],
        ["Trade payables", "142.8", "166.3"],
        ["Deferred revenue", "388.2", "472.5"],
        ["Long-term borrowings (Note 7)", "0.0", "85.0"],
        ["Total equity", "1,219.6", "1,402.4"],
    ], [90 * mm, 35 * mm, 35 * mm])]
    story += [Paragraph("3. Cash Flow Summary", H2), tbl([
        ["Line item", "FY2023-24", "FY2024-25"],
        ["Cash from operations", "361.2", "468.7"],
        ["Capital expenditure (incl. capitalised development)", "(92.4)", "(131.5)"],
        ["Proceeds from borrowings", "0.0", "85.0"],
        ["Net change in cash", "201.8", "109.4"],
    ], [90 * mm, 35 * mm, 35 * mm])]
    story += [Paragraph("4. Notes to the financial statements", H2)]
    notes = [
        "Note 7 — Borrowings. In February 2025 the Company drew a term loan of INR 85.0 crores under its facility with HDFC Bank "
        "(see Facility Agreement). The loan is repayable in 2029 and is classified as long-term borrowing. The facility contains "
        "a change-of-control event of default and a net debt to EBITDA covenant.",
        "Note 9 — Capitalised development costs. During the year the Company capitalised INR 14.2 crores of AI model development "
        "costs under Ind AS 38. The auditor has drawn attention to the judgement involved; had these costs been expensed, profit "
        "after tax would have been lower by approximately INR 10.3 crores.",
        "Note 12 — Revenue concentration. The ten largest customers accounted for 47.9% of revenue (FY2023-24: 44.1%). "
        "No single customer exceeded 7% of revenue.",
        "Note 15 — Contingent liabilities. The Company has received a transfer pricing order of INR 38.0 crores relating to "
        "FY2021-22 intra-group services, and a GST show-cause notice of INR 6.2 crores. The Company has appealed both; no "
        "provision has been recognised.",
        "Note 18 — Share-based payments. ESOP expense of INR 41.6 crores was recognised in operating expenses.",
    ]
    story += [Paragraph(n, BODY) for n in notes]
    pdf(folder("financials") / "Audited_Financial_Statements_FY2024-25.pdf", story)


def qoe_workbook():
    wb = openpyxl.Workbook()
    bold = Font(bold=True)
    inp = PatternFill("solid", fgColor="FFF2CC")

    ws = wb.active
    ws.title = "Summary"
    ws.append(["TechNova — Quality of Earnings (management case) FY2025-26", None, None])
    ws.append(["Document date: 2026-03-20 | Status: Management draft | INR crores", None, None])
    ws.append([])
    ws.append(["Item", "FY2025-26", "Source"])
    ws.append(["Revenue", "=Adjustments!B5", "General ledger"])
    ws.append(["Reported EBITDA", "=Adjustments!B6", "Management accounts"])
    ws.append(["Total add-backs", "=Adjustments!B15", "Adjustments tab"])
    # PLANTED: hardcoded override. Should be =B6+B7 (= 811.47) but is typed as 842.0
    ws.append(["Adjusted EBITDA (management)", 842.0, "Adjustments tab"])
    ws.append(["Adjusted EBITDA margin", "=B8/B5", None])
    for c in ws[4]:
        c.font = bold

    ad = wb.create_sheet("Adjustments")
    ad.append(["EBITDA bridge FY2025-26", None, None, None])
    ad.append(["INR crores", None, None, None])
    ad.append([])
    ad.append(["Line", "Amount", "Support reference", "Category"])
    ad.append(["Revenue", 3130.5, "Ledger: financial_transactions, category Revenue", "Input"])
    ad.append(["Reported EBITDA", 720.0, "Q4 report and management accounts", "Input"])
    ad.append([])
    ad.append(["Add-backs", None, None, None])
    ad.append(["ESOP expense (non-cash)", 44.1, "Note 18 style disclosure; ESOP register", "Non-cash"])
    ad.append(["IPO legal and advisory costs", 8.87, "Ledger: subcategory IPO Legal Counsel, 4 quarters", "One-off"])
    ad.append(["INC-2025-0847 remediation", 8.5, "Board minutes Q4: approved INR 8.5 cr security spend", "One-off"])
    # PLANTED: unsupported add-backs
    ad.append(["Founder salary normalisation", 6.0, None, "Normalisation"])
    ad.append(["Cloud cost optimisation (run-rate savings)", 24.0, None, "Pro forma"])
    ad.append([])
    ad.append(["Total add-backs", "=SUM(B9:B13)", None, None])
    ad.append(["Adjusted EBITDA", "=B6+B15", None, None])
    ad.append([])
    ad.append(["Diligence note: AI development costs of 14.2 capitalised (see audited Note 9) are not reversed here.", None, None, None])
    for c in ad[4]:
        c.font = bold
    for r in (5, 6, 9, 10, 11, 12, 13):
        ad.cell(r, 2).fill = inp

    fc = wb.create_sheet("Forecast")
    fc.append(["Revenue forecast (management case)", None, None, None, None, None])
    fc.append(["INR crores; growth applied to prior quarter", None, None, None, None, None])
    fc.append([])
    fc.append(["Quarter", "Q4 FY26 (actual)", "Q1 FY27", "Q2 FY27", "Q3 FY27", "Q4 FY27"])
    fc.append(["QoQ growth", None, 0.05, 0.05, 0.05, 0.05])
    # PLANTED: Q3 FY27 is a typed number instead of =D6*(1+E5) (which is ~980.8)
    fc.append(["Revenue", 847.3, "=B6*(1+C5)", "=C6*(1+D5)", 1065.0, "=E6*(1+F5)"])
    fc.append(["FY2026-27 total", None, None, None, None, "=SUM(C6:F6)"])
    for c in fc[4]:
        c.font = bold

    nwc = wb.create_sheet("Working_Capital")
    nwc.append(["Net working capital trend", None, None, None])
    nwc.append(["INR crores", None, None, None])
    nwc.append([])
    nwc.append(["Item", "31-Mar-2024", "31-Mar-2025", "31-Mar-2026"])
    nwc.append(["Trade receivables", 377.1, 421.6, 498.4])
    nwc.append(["Trade payables", 142.8, 166.3, 171.9])
    nwc.append(["Deferred revenue", 388.2, 472.5, 489.7])
    nwc.append(["Net working capital", "=B5-B6-B7", "=C5-C6-C7", "=D5-D6-D7"])
    nwc.append(["DSO (days)", 67, 60, 58])
    for c in nwc[4]:
        c.font = bold
    wb.save(str(folder("financials") / "QoE_Workbook_FY2025-26.xlsx"))


# ------------------------------------------------------------------ legal

CLAUSES = {
    "coc": ("Change of Control. If the Supplier undergoes a change of control (including the acquisition of more than 50% of its "
            "voting shares by any person), the Customer may terminate this Agreement on 30 days' written notice without penalty "
            "and shall be entitled to a pro-rata refund of prepaid fees."),
    "mfn": ("Most Favoured Customer. The Supplier warrants that the fees charged to the Customer are no less favourable than those "
            "offered to any other customer of comparable size; if more favourable terms are offered, they shall apply to the "
            "Customer retroactively from the date first offered."),
    "uncapped": ("Indemnity. The Supplier shall indemnify the Customer against all losses arising from any breach of data protection "
                 "obligations or infringement of third-party intellectual property. The limitation of liability in clause 11 shall "
                 "not apply to this indemnity, which is uncapped."),
    "exclusive": ("Exclusivity. For the Term, the Supplier shall not provide the Platform to any other manufacturing-sector customer "
                  "headquartered in North America, without the Customer's prior written consent."),
    "autorenew": ("Renewal. This Agreement renews automatically for successive 36-month terms unless either party gives notice of "
                  "non-renewal at least 12 months before the end of the then-current term."),
}

STANDARD = [
    ("1. Services", ["The Supplier (TechNova Inc.) shall provide access to the Nova Platform and related support services as set "
                     "out in the Order Form."]),
    ("2. Fees and payment", ["Fees are payable annually in advance within 45 days of invoice. Prices are confidential."]),
    ("11. Limitation of liability", ["Except as stated otherwise, each party's aggregate liability shall not exceed the fees paid in "
                                     "the 12 months preceding the claim."]),
    ("14. Governing law", ["This Agreement is governed by the laws of India; courts at Bengaluru have exclusive jurisdiction."]),
]

CUSTOMER_MSAS = [
    # (customer, file stem, date, status, clauses, fmt)
    ("Ember Retail", "MSA_Ember_Retail_2024", "2024-04-23", "Executed", ["coc"], "pdf"),
    ("Beacon Logistics", "MSA_Beacon_Logistics_2022", "2022-05-04", "Executed", ["mfn", "autorenew"], "docx"),
    ("Nimbus Telecom", "MSA_Nimbus_Telecom_2020", "2020-07-05", "Executed", ["coc"], "pdf"),
    ("Crescent Media", "MSA_Crescent_Media_2020", "2020-05-07", "Executed", ["coc", "mfn"], "pdf"),
    ("Atlas Telecom", "MSA_Atlas_Telecom_2023", "2023-10-23", "Executed", ["uncapped"], "docx"),
    ("Summit Industries", "MSA_Summit_Industries_2022", "2022-01-28", "Executed", ["exclusive"], "pdf"),
    ("Nova Systems", "MSA_Nova_Systems_2020", "2020-01-10", "Executed", ["autorenew"], "docx"),
    ("Zenith Capital", "MSA_Zenith_Capital_2021", "2021-11-22", "Executed", ["coc"], "pdf"),
]


def agreement(path: Path, title: str, meta: str, parties: str, clauses: list[tuple[str, str]], fmt: str):
    sections = [("Parties", [parties])] + STANDARD[:2] + [(h, [t]) for h, t in clauses] + STANDARD[2:]
    if fmt == "docx":
        docx(path.with_suffix(".docx"), title, meta, sections)
        return
    story = header(title, meta)
    for h, paras in sections:
        story.append(Paragraph(h, H2))
        story += [Paragraph(p, BODY) for p in paras]
    pdf(path.with_suffix(".pdf"), story)


def legal_docs():
    cust = folder("legal", "Customer_Agreements")
    names = {"coc": "9. Change of control", "mfn": "6. Pricing protection", "uncapped": "10. Indemnities",
             "exclusive": "4. Exclusivity", "autorenew": "3. Term and renewal"}
    for customer, stem, date, status, keys, fmt in CUSTOMER_MSAS:
        agreement(cust / stem, f"Master Subscription Agreement — {customer}",
                  f"Document date: {date} | Status: {status} | Counterparty: {customer}",
                  f"TechNova Inc. (the Supplier) and {customer} (the Customer).",
                  [(names[k], CLAUSES[k]) for k in keys], fmt)

    sup = folder("legal", "Supplier_Agreements")
    agreement(sup / "Integration_Partner_Agreement_VendorConnect", "Integration Partner Agreement — VendorConnect Solutions",
              "Document date: 2023-08-14 | Status: Executed | Counterparty: VendorConnect Solutions",
              "TechNova Inc. and VendorConnect Solutions (the Partner).",
              [("7. Data access", "The Partner shall receive API credentials with export permissions to the Analytics Engine."),
               ("10. Indemnities", "TechNova shall indemnify the Partner against all third-party claims arising from use of the "
                                   "Platform. This indemnity is not subject to any cap.")], "pdf")
    agreement(sup / "Cloud_Services_Agreement_AWS", "Cloud Services Agreement — Amazon Web Services",
              "Document date: 2024-03-01 | Status: Executed | Counterparty: AWS",
              "TechNova Inc. and Amazon Web Services India Pvt Ltd.",
              [("3. Commitment", "TechNova commits to USD 4.2 million annual spend through March 2027."),
               ("9. Assignment", "Neither party may assign this agreement without consent, except to an affiliate or a successor "
                                 "in a change of control.")], "pdf")

    lease = folder("legal", "Leases")
    agreement(lease / "Lease_Bengaluru_HQ", "Lease Deed — Bengaluru Headquarters (Prestige Tech Park)",
              "Document date: 2022-09-01 | Status: Executed | Counterparty: Prestige Estates",
              "Prestige Estates Projects Ltd. (Lessor) and TechNova Inc. (Lessee).",
              [("5. Term and rent", "Term of 9 years with a lock-in of 5 years; monthly rent INR 1.85 crores, escalating 5% annually."),
               ("12. Change of control", "Any change in the controlling shareholding of the Lessee requires the Lessor's prior written "
                                         "consent, failing which the Lessor may terminate this Lease on 90 days' notice.")], "pdf")

    debt = folder("legal", "Debt")
    agreement(debt / "Facility_Agreement_HDFC_Bank", "Facility Agreement — HDFC Bank Ltd.",
              "Document date: 2025-01-15 | Status: Executed | Counterparty: HDFC Bank",
              "HDFC Bank Ltd. (Lender) and TechNova Inc. (Borrower).",
              [("2. Facilities", "Term loan of INR 85 crores (drawn February 2025, repayable 2029) and a revolving credit facility of "
                                 "INR 200 crores (undrawn)."),
               ("18. Financial covenants", "The Borrower shall maintain net debt to EBITDA below 1.5x and an interest cover above 4.0x, "
                                          "tested quarterly."),
               ("21. Change of control", "A change of control of the Borrower is an Event of Default. On an Event of Default the Lender "
                                         "may cancel the facilities and declare all outstanding amounts immediately due.")], "pdf")

    tx = folder("legal", "Transaction_Documents")
    base_spa = [("Parties", ["Project Nova BidCo (the Buyer) and the shareholders of TechNova Inc. (the Sellers)."])]
    docx(tx / "SPA_v3_final.docx", "Share Purchase Agreement — Project Nova (v3 final)",
         "Document date: 2026-01-20 | Status: Draft (marked final, unsigned) | Version: 3",
         base_spa + [("2. Consideration", ["The purchase price is INR 9,000 crores on a cash-free, debt-free basis."]),
                     ("7. Escrow", ["5% of the purchase price is held in escrow for 12 months."]),
                     ("9. Indemnity cap", ["The Sellers' aggregate liability for warranty claims is capped at 10% of the purchase price."])])
    docx(tx / "SPA_v4_redline.docx", "Share Purchase Agreement — Project Nova (v4 redline)",
         "Document date: 2026-03-18 | Status: Redline (Buyer comments) | Version: 4 | Supersedes: SPA_v3_final",
         base_spa + [("2. Consideration", ["The purchase price is INR 8,600 crores on a cash-free, debt-free basis "
                                           "[Buyer: reduced from INR 9,000 crores following diligence]."]),
                     ("7. Escrow", ["10% of the purchase price is held in escrow for 18 months [Buyer: increased from 5%]."]),
                     ("9. Indemnity cap", ["The Sellers' aggregate liability for warranty claims is capped at 15% of the purchase price."]),
                     ("9A. Specific indemnity", ["The Sellers shall indemnify the Buyer in full for the transfer pricing dispute "
                                                 "(INR 38.0 crores) and the GST notice disclosed in Note 15 of the audited accounts."])])
    nda_story = header("Non-Disclosure Agreement — Project Nova",
                       "Document date: 2025-11-03 | Status: Executed | Counterparty: Project Nova BidCo")
    nda_story += [Paragraph("Each party shall keep the other's Confidential Information confidential for 3 years. Clean-team "
                            "information (customer-level pricing and individual compensation) may be shared only with the named "
                            "clean-team members listed in Schedule 2.", BODY)]
    pdf(tx / "NDA_Project_Nova_signed.pdf", nda_story)
    shutil.copy(tx / "NDA_Project_Nova_signed.pdf", tx / "NDA_Project_Nova_signed (1).pdf")  # PLANTED duplicate


# ------------------------------------------------------------------ commercial

def cohort_and_benchmarks(customers: list[dict]) -> float:
    rnd = random.Random(7)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cohort_ARR"
    ws.append(["Customer ARR by fiscal year (INR lakhs) — Document date: 2026-04-05 | Status: Final"])
    ws.append(["customer_name", "tier", "fy2023_24_arr", "fy2024_25_arr", "fy2025_26_arr", "yoy_change_pct"])
    total_prev = total_now = 0.0
    for i, c in enumerate(customers, start=3):
        now = c["arr_inr_lakhs"]
        if c["customer_name"] == "Crescent Media":
            prev = round(now / 0.69, 2)   # PLANTED: top-10 account down 31%
        elif c["customer_name"] == "Nova Systems":
            prev = round(now / 0.88, 2)   # down 12%
        else:
            prev = round(now / (1 + rnd.uniform(0.04, 0.26)), 2)
        older = round(prev / (1 + rnd.uniform(0.05, 0.3)), 2)
        ws.append([c["customer_name"], c["tier"], older, prev, now, f"=ROUND((E{i}-D{i})/D{i}*100,1)"])
        total_prev += prev
        total_now += now
    wb.save(str(folder("commercial") / "Cohort_Retention_FY24-FY26.xlsx"))
    nrr = round(100 * total_now / total_prev, 1)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Benchmarks"
    ws.append(["Market and peer benchmarks — Document date: 2026-02-28 | Status: Final | Source: analyst compilation"])
    ws.append(["metric", "value", "unit", "note"])
    ws.append(["India enterprise analytics SaaS market growth (3-yr CAGR)", 19.0, "%", "Range 17-22%"])
    ws.append(["Peer median EV / ARR (listed SaaS, India and US)", 7.5, "x", "Range 6-9x"])
    ws.append(["Peer median net revenue retention", 112.0, "%", None])
    ws.append(["Peer median EBITDA margin", 18.0, "%", None])
    ws.append(["Peer median top-10 customer share", 32.0, "%", None])
    wb.save(str(folder("commercial") / "Market_Benchmarks.xlsx"))
    return nrr


def management_presentation(nrr_actual: float):
    story = []
    slides = [
        ("Project Nova — Management Presentation", ["Confidential Information Memorandum | Document date: 2026-02-10 | Status: Final",
                                                    "TechNova: India's leading AI analytics platform."]),
        ("Growth story", ["Revenue FY2025-26: INR 3,130 crores, up 22% year on year.",
                          "We plan to grow revenue at a 35% CAGR over the next three years, well ahead of the market.",
                          "Net revenue retention of 125% shows customers expand every year."]),
        ("A diversified, loyal customer base", ["Our top 10 customers are only 38% of revenue.",
                                                "No top-20 customer has contracted by more than 5% in any year.",
                                                "Gross churn below 2%."]),
        ("Profitability", ["Adjusted EBITDA of INR 842 crores (26.9% margin) after normal-course adjustments.",
                           "Zero long-term debt and INR 892 crores of cash."]),
        ("Valuation perspective", ["Comparable transactions support 10-12x ARR."]),
    ]
    for i, (title, bullets) in enumerate(slides):
        story.append(Paragraph(f"Slide {i + 1}: {title}", H1))
        story += [Paragraph("• " + b, ParagraphStyle("big", parent=BODY, fontSize=13, leading=18)) for b in bullets]
        if i < len(slides) - 1:
            story.append(PageBreak())
    pdf(folder("commercial") / "Management_Presentation_CIM.pdf", story, pagesize=landscape(A4))


# ------------------------------------------------------------------ tax and HR

def tax_and_hr():
    story = header("TechNova Inc. — Tax Summary FY2025-26", "Document date: 2026-03-15 | Status: Final | Prepared by: Group Tax")
    story += [Paragraph("Open tax matters", H2), tbl([
        ["Matter", "Authority", "Amount (INR cr)", "Status"],
        ["Transfer pricing adjustment FY2021-22", "Income Tax Dept.", "38.0", "Appeal pending before CIT(A)"],
        ["GST input credit show-cause notice", "GST Council", "6.2", "Reply filed"],
        ["Singapore permanent establishment review", "IRAS", "Not quantified", "Information request received"],
    ], [70 * mm, 35 * mm, 28 * mm, 45 * mm])]
    story += [Paragraph("Effective tax rate FY2025-26: 25.2%. No provision is held for the matters above.", BODY)]
    pdf(folder("tax") / "Tax_Summary_FY2025-26.pdf", story)

    hr = folder("hr", "Employment_Agreements")
    docx(hr / "Employment_Agreement_CEO_Rajesh_Sharma.docx", "Employment Agreement — Rajesh Sharma (Chairman and MD)",
         "Document date: 2023-04-01 | Status: Executed | Access: HR restricted",
         [("Compensation", ["Annual CTC of INR 4.8 crores plus performance bonus."]),
          ("Change of control", ["On a change of control the Executive receives a bonus of 2x annual CTC and all unvested ESOPs vest "
                                 "immediately (single trigger)."]),
          ("Non-compete", ["12 months after cessation of employment."])])
    docx(hr / "Employment_Agreement_CFO_Arun_Patel.docx", "Employment Agreement — Arun Patel (CFO)",
         "Document date: 2022-07-01 | Status: Executed | Access: HR restricted",
         [("Compensation", ["Annual CTC of INR 2.6 crores."]),
          ("Change of control", ["Unvested ESOPs vest if employment is terminated within 12 months of a change of control (double trigger)."])])


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for name, key in REFILE.items():
        src = SRC_XLSX / name if name.endswith(".xlsx") else SRC_PDF / name
        shutil.copy(src, folder(key) / name)
    shutil.copy(SRC_XLSX / "00_README_and_Schema.xlsx", folder("corporate") / "00_README_and_Schema.xlsx")

    wb = openpyxl.load_workbook(SRC_XLSX / "04_Customers.xlsx", read_only=True)
    ws = wb[[n for n in wb.sheetnames if n != "Schema_Notes"][0]]
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(h).strip().lower() for h in rows[0]]
    customers = [dict(zip(hdr, r)) for r in rows[1:] if r[0] is not None]
    customers = [c for c in customers if c.get("account_status") != "Churned"]

    audited_accounts()
    qoe_workbook()
    legal_docs()
    nrr = cohort_and_benchmarks(customers)
    management_presentation(nrr)
    tax_and_hr()
    files = [p for p in OUT.rglob("*") if p.is_file()]
    print(f"Data room written to {OUT}: {len(files)} files. Cohort NRR = {nrr}%")


if __name__ == "__main__":
    main()
