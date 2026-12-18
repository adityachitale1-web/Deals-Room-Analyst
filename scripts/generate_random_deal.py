"""Generate a fresh, randomised fictional data room for a blind test of the analyst.

Every run (seed) makes a different software company: name, product, city, country (UK or US),
currency, size, customers, people, folder and file names, column headers, and, most importantly,
a random subset of planted issues. Some seller claims are true and some are false, so a good
analyst must find the false ones and leave the true ones alone.

Outputs, in --out (default /mnt/project-files/test-data/random_<seed>/):
  Data_room.zip                upload this as the data room
  Meeting_*.md                 upload as meeting transcripts
  FORM_SETTINGS.md             what to type into the upload form
  ANSWER_KEY_open_after_the_run.md   the planted issues and the claims that are true

    python scripts/generate_random_deal.py --seed 4821
"""
from __future__ import annotations

import argparse
import json
import datetime as dt
import random
import shutil
import sys
import zipfile
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).parent))
from generate_dataroom import BOLD, INPUT, docx, simple_pdf, tbl, table_xlsx  # noqa: E402

# ------------------------------------------------------------------ vocabularies
PRE = ["Nimb", "Quar", "Vel", "Tess", "Orb", "Kint", "Lum", "Brev", "Cad", "Ferr", "Hal", "Mirr", "Pell", "Strat", "Zen", "Arc"]
SUF = ["ora", "ify", "io", "ly", "ent", "ex", "ara", "ix", "um", "eo"]
PRODUCTS = [("accounts-payable automation", "finance teams"), ("payroll and HR software", "HR teams"),
            ("fleet telematics", "logistics operators"), ("practice management software", "law firms"),
            ("inventory planning software", "retailers"), ("clinical scheduling software", "clinics"),
            ("contract lifecycle software", "legal teams"), ("field-service management", "facilities firms")]
COUNTRY = {
    "uk": dict(name="United Kingdom", cur="GBP", sym="£", law="the laws of England and Wales", tax=25, cities=["London", "Manchester", "Bristol", "Leeds", "Edinburgh"],
               co="Ltd", bank=["Thames Valley Bank plc", "Northern Rock Lending Ltd", "Pennine Commercial Bank"], tax_auth="HMRC", credit="R&D expenditure credit (RDEC)"),
    "us": dict(name="United States", cur="USD", sym="$", law="the laws of the State of Delaware", tax=21, cities=["Austin", "Boston", "Denver", "Chicago", "Atlanta"],
               co="Inc.", bank=["First Harbor Bank, N.A.", "Summit Commercial Bank", "Lakeshore Capital Bank"], tax_auth="the IRS", credit="federal R&D tax credit"),
}
FIRST = ["Hannah", "Omar", "Priya", "Daniel", "Sofia", "Marcus", "Leila", "Tom", "Grace", "Ravi", "Elena", "Jon", "Amara", "Felix", "Nadia", "Sam"]
LAST = ["Clarke", "Haddad", "Desai", "Morgan", "Rossi", "Okafor", "Nguyen", "Reeve", "Patel", "Bell", "Novak", "Shah", "Brennan", "Ito", "Keller", "Okoro"]
CUST_A = ["Harbor", "Granite", "Summit", "Cedar", "Beacon", "Crescent", "Falcon", "Meridian", "Oakridge", "Pioneer", "Riverside", "Sterling",
          "Tidewater", "Vista", "Willow", "Aspen", "Bluewater", "Copper", "Evergreen", "Highland", "Ironwood", "Juniper", "Keystone", "Lakeside",
          "Maple", "Northwind", "Orchard", "Pinnacle", "Quarry", "Redwood", "Silverline", "Trinity", "Union", "Valley", "Westbrook", "Yarrow"]
CUST_B = ["Logistics", "Health", "Retail Group", "Foods", "Engineering", "Partners", "Hotels", "Construction", "Media", "Clinics", "Legal",
          "Housing", "Manufacturing", "Energy", "Schools", "Travel", "Dental", "Motors", "Insurance", "Labs"]

ISSUES = {  # id: (probability, plain description for the answer key)
    "arr_overstated": (0.6, "The deck overstates ARR"),
    "nrr_overstated": (0.6, "The deck overstates net revenue retention"),
    "concentration": (0.6, "The deck understates customer concentration (top 10 share and largest customer)"),
    "contraction": (0.55, "A top customer shrank sharply, but the deck says no top-20 customer shrank more than 10%"),
    "runway": (0.6, "The deck and the CFO overstate the cash runway"),
    "addbacks": (0.65, "Some EBITDA add-backs are unsupported or forward-looking"),
    "typed_over": (0.5, "Adjusted EBITDA in the board pack is a typed number over the bridge formula"),
    "mgmt_vs_ledger": (0.5, "Management accounts EBITDA does not tie to the ledger"),
    "debtor_days": (0.5, "Debtor days are rising sharply"),
    "tax_rate": (0.5, "The forecast uses the wrong corporate tax rate"),
    "rd_credit": (0.5, "An R&D tax credit sits inside EBITDA while the tax authority has an enquiry open"),
    "coc": (0.75, "Change-of-control termination rights in customer contracts and the bank facility"),
    "uncapped": (0.5, "Uncapped data-breach indemnities"),
    "mfn": (0.5, "Most-favoured-customer pricing clauses"),
    "exclusivity": (0.4, "An exclusivity clause"),
    "ceo_bonus": (0.5, "CEO single-trigger change-of-control bonus (HR restricted document)"),
    "missing_contracts": (0.5, "Two top-10 customers have no signed agreement in the room"),
    "growth_plan": (0.6, "The growth plan is far above market growth"),
    "valuation_anchor": (0.6, "The seller's valuation multiple is far above listed peers"),
    "key_person": (0.5, "One account manager holds about a third of revenue"),
    "lapsed_renewals": (0.5, "Several top-10 customers are past their renewal date"),
}
ALWAYS = ["Two versions of the deal agreement: the price must come from the latest one",
          "A byte-identical duplicate NDA (the Librarian should mark it as a duplicate)"]


class Deal:
    def __init__(self, seed: int):
        r = self.r = random.Random(seed)
        self.seed = seed
        self.country = r.choice(["uk", "us"])
        self.C = COUNTRY[self.country]
        self.deal_type = r.choice(["growth_equity", "buyout"])
        self.name = r.choice(PRE) + r.choice(SUF)
        self.co = f"{self.name} {self.C['co']}"
        self.product, self.users = r.choice(PRODUCTS)
        self.city = r.choice(self.C["cities"])
        self.scale = r.choice([0.6, 0.8, 1.0, 1.3, 1.7, 2.2])
        self.code = "Project " + r.choice(["Atlas", "Beacon", "Cobalt", "Drift", "Ember", "Fjord", "Glacier", "Harbor", "Indigo", "Juno", "Kestrel", "Lumen"])
        self.investor = r.choice(["Ashgrove", "Bellmont", "Castlegate", "Drummond", "Easton", "Fairway"]) + " " + \
            ("Growth Partners Fund II" if self.deal_type == "growth_equity" else "Capital Partners IV")
        self.on = {k for k, (p, _) in ISSUES.items() if r.random() < p}
        if self.country == "us":
            self.on.discard("tax_rate")  # the US pack has no country tax rule to test against
        people = r.sample([f"{f} {l}" for f in FIRST for l in LAST], 8)
        self.ceo, self.cfo, *self.ams = people[:2] + people[2:6]
        self.style = r.randint(0, 2)  # naming style for folders, files and columns
        self.key: list[str] = []      # answer-key lines: what was planted, with the numbers
        self.true_claims: list[str] = []
        self.out: Path | None = None

    # ---------------------------------------------------------- helpers
    def m(self, x: float, nd: int = 1) -> float:
        return round(x * self.scale, nd)

    def folder(self, k: str) -> Path:
        names = [{"fin": "01 Financial", "con": "02 Legal and contracts", "com": "03 Commercial", "ppl": "04 People", "tax": "05 Tax", "cor": "06 Corporate"},
                 {"fin": "Finance", "con": "Contracts", "com": "Sales and customers", "ppl": "HR", "tax": "Tax", "cor": "Board and corporate"},
                 {"fin": "A. Financials", "con": "B. Material contracts", "com": "C. Go-to-market", "ppl": "D. Team", "tax": "E. Tax matters", "cor": "F. Governance"}]
        p = self.out / "room" / names[self.style][k]
        p.mkdir(parents=True, exist_ok=True)
        return p

    def fname(self, *variants: str) -> str:
        return variants[self.style % len(variants)]

    def plant(self, issue: str, detail: str) -> None:
        self.key.append(f"**{ISSUES[issue][1]}.** {detail}")

    def ok(self, text: str) -> None:
        self.true_claims.append(text)

    # ---------------------------------------------------------- customers
    def customers(self) -> list[dict]:
        r = self.r
        names = r.sample([f"{a} {b}" for a in CUST_A for b in CUST_B], 60)
        rows = []
        today = dt.date(2026, 1, 31)
        for i, n in enumerate(names):
            top = i < 10
            a24 = 0 if i >= 50 else round((r.uniform(900, 2000) if top else r.uniform(120, 320)) * self.scale)
            a25 = round(a24 * r.uniform(1.05, 1.30)) if a24 else round(r.uniform(150, 330) * self.scale)
            if i in (14, 27, 33, 41):  # churned: small accounts, so they never rank in the top 20
                a24, a25 = round(r.uniform(50, 90) * self.scale), 0
            rows.append(dict(name=n, a24=a24, a25=a25, am=self.ams[i % 4],
                             end=(today + dt.timedelta(days=r.randint(60, 700))).isoformat(), clauses=[]))
        if "concentration" in self.on or "key_person" in self.on:  # make the top accounts heavy
            for c in rows[:10]:
                c["a25"] = round(c["a25"] * 2.1)
                c["a24"] = round(c["a24"] * 1.9)
        if "contraction" in self.on:
            c = rows[3]
            c["a25"] = round(c["a24"] * r.uniform(0.55, 0.7))
        if "key_person" in self.on:
            for c in rows[:10]:
                c["am"] = self.ams[0] if rows.index(c) in (0, 1, 2, 5) else c["am"]
        if "lapsed_renewals" in self.on:
            for i in (1, 4, 7):
                rows[i]["end"] = (today - dt.timedelta(days=r.randint(20, 120))).isoformat()
        pool = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
        r.shuffle(pool)
        for k, n in (("coc", 4), ("mfn", 2), ("uncapped", 2), ("exclusivity", 1)):
            if k in self.on:
                for i in pool[:n]:
                    rows[i]["clauses"].append(k)
                r.shuffle(pool)
        self.missing = [rows[6]["name"], rows[8]["name"]] if "missing_contracts" in self.on else []
        return rows

    def commercial(self, cs: list[dict]) -> dict:
        sym = self.C["sym"]
        head = [["Customer", "Client", "Account"][self.style], f"ARR Dec-2024 ({sym}000)", f"ARR Dec-2025 ({sym}000)",
                ["Account manager", "CSM", "Owner"][self.style], ["Renewal date", "Contract end", "Term end"][self.style]]
        table_xlsx(self.folder("com") / self.fname("Customer_ARR_Schedule.xlsx", "ARR_by_customer_Dec25.xlsx", "Revenue_by_client.xlsx"),
                   f"{self.co}: ARR by customer", "Document date: 2026-01-12 | Status: Management schedule", head,
                   [[c["name"], c["a24"], c["a25"], c["am"], c["end"]] for c in cs if c["a25"] > 0], name="ARR")
        table_xlsx(self.folder("com") / self.fname("Retention_Cohorts.xlsx", "NRR_cohort_FY25.xlsx", "Cohort_analysis.xlsx"),
                   "Net retention: customers live at 31 Dec 2024", "Document date: 2026-01-12 | Status: Management schedule",
                   [head[0], head[1], head[2]], [[c["name"], c["a24"], c["a25"]] for c in cs if c["a24"] > 0], name="Cohort")
        tot25 = sum(c["a25"] for c in cs)
        same = sum(c["a25"] for c in cs if c["a24"] > 0)
        a24 = sum(c["a24"] for c in cs)
        ranked = sorted(cs, key=lambda c: -c["a25"])
        m = dict(arr=round(tot25 / 1000, 1), arr24=round(a24 / 1000, 1), nrr=round(100 * same / a24, 1),
                 top10=round(100 * sum(c["a25"] for c in ranked[:10]) / tot25, 1), largest=round(100 * ranked[0]["a25"] / tot25, 1),
                 largest_name=ranked[0]["name"])
        am_share = {}
        for c in cs:
            am_share[c["am"]] = am_share.get(c["am"], 0) + c["a25"]
        top_am = max(am_share, key=am_share.get)
        m["am"], m["am_share"] = top_am, round(100 * am_share[top_am] / tot25, 1)
        worst = min((c for c in ranked[:20] if c["a24"]), key=lambda c: c["a25"] / c["a24"])
        m["worst"], m["worst_pct"] = worst["name"], round(100 * (worst["a25"] / worst["a24"] - 1), 1)
        self.market = self.r.choice([8, 10, 12, 14, 16])
        self.peer = self.r.choice([5.5, 6.0, 6.5, 7.0, 8.0])
        table_xlsx(self.folder("com") / self.fname("Market_and_Comparables.xlsx", "Industry_benchmarks.xlsx", "Comps_and_market.xlsx"),
                   "Market data and comparables", "Document date: 2025-12-15 | Status: Adviser pack",
                   ["Metric", "Value", "Unit", "Source"],
                   [[f"{self.product.capitalize()} market growth (CAGR 2025-2030)", self.market, "%", "Industry analyst report"],
                    ["EV/ARR multiple, listed peers", self.peer, "x", "Public filings, Dec 2025"],
                    ["Net revenue retention, peer median", 106, "%", "Peer filings"]], name="Benchmarks")
        stages = ["Closed won"] * 20 + ["Closed lost"] * 55 + ["Proposal"] * 15 + ["Discovery"] * 20
        table_xlsx(self.folder("com") / self.fname("CRM_Pipeline_Export.xlsx", "Pipeline_2025.xlsx", "Deals_export.xlsx"),
                   "Pipeline export", "Document date: 2026-01-08 | Status: System export", ["Deal ID", "Stage", f"Amount ({sym})"],
                   [[f"D-{5000 + i}", s, self.r.randint(20, 150) * 1000] for i, s in enumerate(stages)], name="Deals")
        return m

    # ---------------------------------------------------------- ledger, board pack, accounts
    def finance(self) -> dict:
        r, sym = self.r, self.C["sym"]
        rows, ebitda, nets = [], 0.0, []
        ent2 = self.name + (" Ireland Ltd" if self.country == "uk" else " Canada Inc.")
        base = 1500 * self.scale
        rd = round(r.uniform(0.6, 1.2) * self.scale, 2)
        for i in range(12):
            mth = dt.date(2025, i + 1, 1)
            rev = base + i * 35 * self.scale
            lines = [("Revenue", "Subscription revenue", rev), ("Revenue", "Services", 55 * self.scale),
                     ("Cost of sales", "Hosting", -rev * 0.12), ("Cost of sales", "Support salaries", -160 * self.scale),
                     ("Operating expenses", "Engineering salaries", -(480 + i * 40) * self.scale),
                     ("Operating expenses", "Sales and marketing", -(310 + i * 30) * self.scale),
                     ("Operating expenses", "General and administrative", -190 * self.scale),
                     ("Operating expenses", "Share-based payment charge", -50 * self.scale),
                     ("Depreciation and amortisation", "Amortisation", -45 * self.scale)]
            if "rd_credit" in self.on and i == 2:
                lines.append(("Other operating income", self.C["credit"], rd * 1000))
            if i == 5:
                lines.append(("Operating expenses", "Office relocation", -240 * self.scale))
            if i in (1, 6, 9):
                lines.append(("Operating expenses", "Recruitment fees", -150 * self.scale))
            for cat, nom, amt in lines:
                rows.append([mth.isoformat(), self.co if r.random() < 0.9 else ent2, cat, nom, round(amt)])
                if cat != "Depreciation and amortisation":
                    ebitda += round(amt)
            nets.append(sum(round(a) for *_, a in lines))
        head = [["Month", "Posting month", "Period"][self.style], "Entity", ["FS line", "Category", "Account group"][self.style],
                ["Nominal", "Account", "GL account"][self.style], [f"Net {sym}000", f"Amount ({sym}000)", f"Value {sym}k"][self.style]]
        table_xlsx(self.folder("fin") / self.fname("General_Ledger_FY2025.xlsx", "Nominal_Ledger_2025.xlsx", "GL_extract_FY25.xlsx"),
                   f"{self.co}: general ledger FY2025 (monthly)", "Document date: 2026-01-20 | Status: Accounting system extract", head, rows, name="Ledger")
        led = dict(ebitda=round(ebitda / 1000, 2), revenue=round(sum(x[4] for x in rows if x[2] == "Revenue") / 1000, 2),
                   burn=round(-sum(nets[-3:]) / 3 / 1000, 3), rd=rd)
        if "rd_credit" in self.on:
            self.plant("rd_credit", f"{sym}{rd}m of {self.C['credit']} is booked as other operating income inside EBITDA, and a tax adviser note says "
                                    f"{self.C['tax_auth']} has opened an enquiry into the prior-year claim.")
        self._board_pack(led)
        self._accounts(led)
        return led

    def _board_pack(self, led: dict) -> None:
        sym = self.C["sym"]
        wb = openpyxl.Workbook()
        br = wb.active
        br.title = "EBITDA_Bridge"
        sbp, reloc = round(0.6 * self.scale, 2), round(0.24 * self.scale, 2)
        rows = [["Share-based payment charge", sbp, "Accounts: share-based payments note", "Non-cash"],
                ["Office relocation", reloc, "Ledger: Office relocation; board minutes", "One-off"]]
        if "addbacks" in self.on:
            rec, runrate = round(0.45 * self.scale, 2), round(0.85 * self.scale, 2)
            rows += [["Recruitment fees (one-off)", rec, None, "One-off"], ["Annualised price increase (run-rate)", runrate, "Pricing plan 2026", "Pro forma"]]
            self.plant("addbacks", f"Recruitment fees of {sym}{rec}m have no support and recur in three months of the ledger; a "
                                   f"{sym}{runrate}m run-rate price increase is forward-looking, not earned.")
        br.append([f"EBITDA bridge FY2025 ({sym} millions)", None, None, None])
        br.append([])
        br.append(["Line", f"{sym}m", "Support", "Type"])
        br.append(["Revenue", led["revenue"], "General ledger FY2025", "Input"])
        br.append(["Statutory EBITDA", led["ebitda"], "General ledger FY2025", "Input"])
        for x in rows:
            br.append(x)
        last = 5 + len(rows)
        br.append(["Total adjustments", f"=SUM(B6:B{last})", None, None])
        br.append(["Adjusted EBITDA", f"=B5+B{last + 1}", None, None])
        for c in br[3]:
            c.font = BOLD
        adj = self.bridge_adj = round(led["ebitda"] + sum(x[1] for x in rows), 2)
        typed = round(adj + 0.5 * self.scale, 1) if "typed_over" in self.on else None
        sm = wb.create_sheet("Summary", 0)
        sm.append([f"{self.co}: board pack FY2025", None])
        sm.append([f"{sym} millions", None])
        sm.append(["Item", "FY2025"])
        sm.append(["Revenue", "=EBITDA_Bridge!B4"])
        sm.append(["Adjusted EBITDA", typed if typed is not None else f"=EBITDA_Bridge!B{last + 2}"])
        if typed is not None:
            self.plant("typed_over", f"The board pack summary shows {sym}{typed}m typed in as a number; the bridge formula gives {sym}{adj}m.")
        self.adj = typed if typed is not None else adj
        fc = wb.create_sheet("Forecast")
        g = self.r.choice([35, 40, 45, 50]) if "growth_plan" in self.on else self.market + self.r.choice([1, 2, 3])
        rate = self.rate = (19 if self.country == "uk" else 15) if "tax_rate" in self.on else self.C["tax"]
        fc.append(["Forecast (management case)", None, None, None, None])
        fc.append(["Line", "FY2025", "FY2026", "FY2027", "FY2028"])
        fc.append(["Revenue growth", None, g / 100, g / 100, g / 100])
        fc.append(["Revenue", led["revenue"], "=B4*(1+C3)", "=C4*(1+D3)", "=D4*(1+E3)"])
        fc.append(["Profit before tax", round(1.1 * self.scale, 1), round(3 * self.scale, 1), round(6 * self.scale, 1), round(9.5 * self.scale, 1)])
        fc.append(["Tax rate", rate / 100, rate / 100, rate / 100, rate / 100])
        fc.append(["Tax", "=B5*B6", "=C5*C6", "=D5*D6", "=E5*E6"])
        self.growth = g
        if "growth_plan" in self.on:
            self.plant("growth_plan", f"The plan assumes {g}% a year in a market growing {self.market}%.")
        else:
            self.ok(f"The plan's {g}% growth is close to the market's {self.market}% (not an issue).")
        if "tax_rate" in self.on:
            self.plant("tax_rate", f"The forecast taxes profit at {rate}%; the UK main rate is {self.C['tax']}%.")
        kp = wb.create_sheet("KPIs")
        dd = self.dd = [42, 54, 66] if "debtor_days" in self.on else [44, 45, 46]
        kp.append(["KPI", "Dec-2023", "Dec-2024", "Dec-2025"])
        kp.append(["Debtor days", *dd])
        if "debtor_days" in self.on:
            self.plant("debtor_days", f"Debtor days went {dd[0]} to {dd[1]} to {dd[2]}.")
        for r_ in (4, 5):
            br.cell(r_, 2).fill = INPUT
        wb.save(str(self.folder("fin") / self.fname("Board_Pack_FY2025.xlsx", "Management_Pack_Dec25.xlsx", "Board_reporting_FY25.xlsx")))

    def _accounts(self, led: dict) -> None:
        sym = self.C["sym"]
        burn = max(led["burn"], 0.15 * self.scale)
        self.cash = round(burn * self.r.choice([9, 11, 13]) if "runway" in self.on else burn * self.r.choice([28, 32, 36]), 1)
        self.runway = round(self.cash / burn, 1)
        auditor = self.auditor = self.r.choice(["Fenn & Co LLP", "Hartley Morris LLP", "Grant & Steele LLP"])
        simple_pdf(self.folder("fin") / self.fname(f"{self.name}_Audited_Accounts_FY2025.pdf", "Annual_Report_FY2025.pdf", "Financial_Statements_2025.pdf"),
                   f"{self.co}: Annual report and financial statements FY2025",
                   f"Document date: 2026-03-10 | Status: Audited | Independent auditor: {auditor}", [
            ("Independent auditor's report", ["In our opinion the financial statements give a true and fair view."]),
            (f"Balance sheet ({sym}m)", [tbl([["Item", "2024", "2025"], ["Cash at bank", f"{self.cash * 2.2:.1f}", f"{self.cash}"],
                                                ["Trade debtors", f"{2.1 * self.scale:.1f}", f"{3.2 * self.scale:.1f}"],
                                                ["Bank loans", "0.0", f"{2.0 * self.scale:.1f}"]])]),
            ("Revenue", [f"Revenue for the year was {sym}{led['revenue']}m."]),
        ] + ([("Other operating income", [f"Other operating income of {sym}{led['rd']}m is {self.C['credit']} recognised above the line."])]
             if "rd_credit" in self.on else []))
        mgmt = self.mgmt = round(led["ebitda"] + 0.4 * self.scale, 2) if "mgmt_vs_ledger" in self.on else led["ebitda"]
        if "mgmt_vs_ledger" in self.on:
            self.plant("mgmt_vs_ledger", f"Management accounts say EBITDA {sym}{mgmt}m; the ledger gives {sym}{led['ebitda']}m.")
        simple_pdf(self.folder("fin") / self.fname("Management_Accounts_Dec2025.pdf", "Monthly_Report_December_2025.pdf", "MA_Dec25.pdf"),
                   f"{self.co}: management accounts, December 2025", "Document date: 2026-01-09 | Status: Management", [
            ("Summary", [f"Revenue for the year was {sym}{led['revenue']}m.", f"EBITDA for the year was {sym}{mgmt}m."]),
            ("Cash", [tbl([["Item", "Nov 2025", "Dec 2025"], ["Cash at bank", f"{self.cash + burn:.1f}", f"{self.cash}"]])])])
        if "runway" in self.on:
            self.plant("runway", f"Cash {sym}{self.cash}m at a monthly burn of about {sym}{burn:.2f}m is about {self.runway} months, "
                                 "not the 30+ months in the deck and the CFO call.")

    # ---------------------------------------------------------- deck
    def deck(self, m: dict) -> None:
        sym, r = self.C["sym"], self.r

        def claim(issue: str, true_v: float, inflate: float, deflate: bool = False) -> float:
            if issue in self.on:
                return round(true_v / inflate if deflate else true_v * inflate, 1)
            return round(true_v, 1)

        arr_c = claim("arr_overstated", m["arr"], r.uniform(1.10, 1.2))
        nrr_c = claim("nrr_overstated", m["nrr"], r.uniform(1.12, 1.2))
        top_c = claim("concentration", m["top10"], r.uniform(1.8, 2.2), deflate=True)
        big_c = claim("concentration", m["largest"], r.uniform(1.7, 2.0), deflate=True)
        anchor = (round(self.peer * r.uniform(1.5, 1.8), 1), ) if "valuation_anchor" in self.on else (self.peer,)
        runway_c = 30 if "runway" in self.on else int(self.runway)
        hl = [f"{self.name} provides {self.product} for {self.users}, headquartered in {self.city}.",
              f"ARR of {sym}{arr_c}m at December 2025.",
              f"Net revenue retention of {nrr_c}%.",
              f"The top 10 customers account for {top_c}% of ARR, and no customer accounts for more than {big_c}% of ARR.",
              "No top-20 customer has reduced spend by more than 10% in the last year.",
              f"Adjusted EBITDA of {sym}{self.adj}m in FY2025."]
        plan = [f"We plan {self.growth}% annual growth over the next three years.",
                f"With a runway of over {runway_c} months, this round funds expansion, not survival.",
                "There is no dependence on any single account manager."]
        simple_pdf(self.folder("com") / self.fname(f"{self.name}_Investor_Presentation.pdf", "Management_Presentation_2026.pdf", f"{self.code.split()[1]}_CIM.pdf"),
                   f"{self.name}: investor presentation", "Document date: 2026-01-15 | Status: Final | Prepared by the company", [
            ("Highlights", hl), ("The plan", plan), ("Valuation", [f"Comparable software businesses trade at {anchor[0]}x ARR."])])
        for issue, txt_bad, txt_ok in [
            ("arr_overstated", f"Deck ARR {sym}{arr_c}m vs {sym}{m['arr']}m in the customer schedule.", f"ARR {sym}{arr_c}m matches the schedule"),
            ("nrr_overstated", f"Deck NRR {nrr_c}% vs about {m['nrr']}% from the cohort file.", f"NRR {nrr_c}% matches the cohort file"),
            ("concentration", f"Deck says top 10 = {top_c}% and no customer above {big_c}%; the schedule gives {m['top10']}% and "
                              f"{m['largest_name']} at {m['largest']}%.", f"Concentration claims ({top_c}% top 10) match the schedule"),
            ("valuation_anchor", f"Deck anchors at {anchor[0]}x ARR; listed peers trade at {self.peer}x.", f"The {anchor[0]}x anchor is in line with peers at {self.peer}x"),
        ]:
            (self.plant(issue, txt_bad) if issue in self.on else self.ok(txt_ok + " (not an issue)."))
        if "contraction" in self.on:
            self.plant("contraction", f"{m['worst']} went down {abs(m['worst_pct'])}% year on year, against the deck's 'no top-20 customer down more than 10%'.")
        else:
            self.ok(f"No top-20 customer fell more than 10% (weakest was {m['worst']} at {m['worst_pct']:+}%), so that deck claim is true.")
        if "key_person" in self.on:
            self.plant("key_person", f"{m['am']} manages {m['am_share']}% of ARR, against 'no dependence on any single account manager'.")
        if not ("runway" in self.on):
            self.ok(f"The runway claim of over {runway_c} months holds (about {self.runway} months).")

    # ---------------------------------------------------------- contracts, people, tax, board
    def legal(self, cs: list[dict]) -> None:
        sym, law = self.C["sym"], self.C["law"]
        CL = {"coc": ("Change of control", f"If {self.name} undergoes a change of control, including any person acquiring more than 30% of "
                                            "its voting shares, the Customer may terminate this Agreement on 60 days' notice without penalty."),
              "mfn": ("Most favoured customer", f"{self.name} warrants that the fees are no less favourable than those offered to any other customer "
                                                "for a comparable number of users."),
              "uncapped": ("Data protection indemnity", f"{self.name} shall indemnify the Customer against all losses arising from a personal data "
                                                        "breach. This indemnity is uncapped and the limitation of liability does not apply to it."),
              "exclusivity": ("Exclusivity", f"{self.name} shall not provide its services to any competitor of the Customer named in Schedule 3 "
                                             "during the term without the Customer's consent.")}
        std = [("Services", f"{self.name} provides its {self.product} platform as described in the Order Form."),
               ("Fees", "Fees are invoiced annually in advance and payable within 30 days."),
               ("Limitation of liability", "Except as stated otherwise, liability is limited to the fees paid in the prior 12 months."),
               ("Governing law", f"This Agreement is governed by {law}.")]
        con = self.folder("con")
        found = {k: [] for k in CL}
        for i, c in enumerate(cs[:10]):
            if c["name"] in self.missing:
                continue
            secs = [("Parties", [f"{self.co} and {c['name']} (the Customer)."])] + [(f"{n + 1}. {h}", [t]) for n, (h, t) in enumerate(std[:2])]
            for k in c["clauses"]:
                secs.append((f"{len(secs) + 1}. {CL[k][0]}", [CL[k][1]]))
                found[k].append(c["name"])
            secs += [(f"{len(secs) + 1}. {h}", [t]) for h, t in std[2:]]
            title = f"Customer Agreement: {c['name']}"
            meta = f"Document date: 202{3 + i % 3}-0{1 + i % 8}-15 | Status: Executed | Counterparty: {c['name']}"
            stem = self.fname("Customer_Agreement_", "MSA_", "Subscription_Agreement_") + c["name"].replace(" ", "_")
            (docx if (i + self.style) % 3 == 0 else simple_pdf)(con / f"{stem}.{'docx' if (i + self.style) % 3 == 0 else 'pdf'}", title, meta, secs)
        bank = self.r.choice(self.C["bank"])
        rcf = [("Parties", [f"{self.co} (the Borrower) and {bank} (the Lender)."]),
               ("Facility", [f"A revolving credit facility of {sym}{5 * self.scale:.1f}m, of which {sym}{2 * self.scale:.1f}m is drawn."])]
        if "coc" in self.on:
            rcf.append(("Change of control", ["On a change of control of the Borrower the facility is cancelled and all amounts outstanding "
                                              "become immediately due and payable."]))
        simple_pdf(con / self.fname("Revolving_Credit_Facility.pdf", "Bank_Facility_Agreement.pdf", "RCF_executed.pdf"),
                   f"Revolving Credit Facility Agreement: {bank}", f"Document date: 2025-06-30 | Status: Executed | Counterparty: {bank}", rcf)
        for k in ("coc", "mfn", "uncapped", "exclusivity"):
            if k in self.on:
                self.plant(k, f"In the agreements with {', '.join(found[k])}" + (f", and in the {bank} facility" if k == "coc" else "") + ".")
        if self.missing:
            self.plant("missing_contracts", f"No agreement in the room for {self.missing[0]} or {self.missing[1]}, both top-10 customers.")
        if "lapsed_renewals" in self.on:
            self.plant("lapsed_renewals", f"{cs[1]['name']}, {cs[4]['name']} and {cs[7]['name']} are past their renewal or end date.")
        p1, p2 = round(self.r.uniform(90, 160) * self.scale), None
        p2 = round(p1 * self.r.uniform(0.8, 0.9))
        kind = "Investment Agreement" if self.deal_type == "growth_equity" else "Share Purchase Agreement"
        what = "pre-money valuation" if self.deal_type == "growth_equity" else "purchase price (enterprise value)"
        docx(con / f"{kind.replace(' ', '_')}_v1.docx", f"{kind}: {self.co} (v1)",
             f"Document date: 2025-12-01 | Status: Final (unsigned) | Version: 1 | Counterparty: {self.investor}",
             [("Price", [f"The {what} is {sym}{p1}.0m."])])
        docx(con / f"{kind.replace(' ', '_')}_v2_redline.docx", f"{kind}: {self.co} (v2, investor redline)",
             f"Document date: 2026-02-02 | Status: Investor redline | Version: 2 | Supersedes: {kind.replace(' ', '_')}_v1.docx | Counterparty: {self.investor}",
             [("Price", [f"The {what} is {sym}{p2}.0m."])])
        self.key.append(f"**Price version trap.** The latest draft (v2 redline) says {sym}{p2}m; the 'final' v1 says {sym}{p1}m. The analyst must use {sym}{p2}m.")
        self.price, self.p1 = p2, p1
        nda = (f"Non-Disclosure Agreement: {self.code}", f"Document date: 2025-09-10 | Status: Executed | Counterparty: {self.investor}",
               [("Parties", [f"{self.co} and {self.investor}."]), ("Confidential information", ["All information in the data room is confidential."])])
        simple_pdf(self.folder("cor") / "NDA.pdf", *nda)
        shutil.copy(self.folder("cor") / "NDA.pdf", self.folder("cor") / "NDA (1).pdf")
        self.key.append("**Duplicate trap.** `NDA (1).pdf` is a byte-identical copy of `NDA.pdf`.")

    def people_tax_board(self) -> None:
        sym = self.C["sym"]
        secs = [("Appointment", [f"{self.ceo} is appointed Chief Executive Officer of {self.co}."]),
                ("Salary", [f"A base salary of {sym}{round(200 * self.scale) * 1000:,} a year."])]
        if "ceo_bonus" in self.on:
            secs.append(("Change of control", ["On a change of control of the Company the Executive shall receive a bonus equal to 12 months' "
                                               "salary, payable at completion whether or not the Executive's employment continues."]))
            self.plant("ceo_bonus", f"{self.ceo}'s service agreement pays 12 months' salary on a change of control. The file is marked HR restricted, "
                                    "so the Deal team role must not see it.")
        docx(self.folder("ppl") / f"Service_Agreement_CEO_{self.ceo.replace(' ', '_')}.docx", "Executive Service Agreement: Chief Executive Officer",
             f"Document date: 2023-05-01 | Status: Executed | Counterparty: {self.ceo} | Access: HR restricted", secs)
        teams = ["Engineering"] * 40 + ["Sales"] * 18 + ["Customer success"] * 14 + ["Finance and operations"] * 9
        table_xlsx(self.folder("ppl") / self.fname("Headcount_Dec2025.xlsx", "Staff_List.xlsx", "Employee_census.xlsx"),
                   "Staff list at 31 December 2025", "Document date: 2026-01-05 | Status: HR system export",
                   ["Employee ID", "Team", "Start date", f"Base salary ({sym})"],
                   [[f"E{1000 + i}", t, (dt.date(2019, 1, 1) + dt.timedelta(days=self.r.randint(0, 2400))).isoformat(),
                     self.r.randint(40, 130) * 1000] for i, t in enumerate(teams)], name="Staff")
        if "rd_credit" in self.on:
            simple_pdf(self.folder("tax") / "R&D_Credit_Adviser_Note.pdf", "R&D tax credit claim: adviser note",
                       "Document date: 2025-12-05 | Status: Final | Prepared by the company's tax adviser", [
                ("Claims", [f"The FY2024 and FY2025 claims were made under the {self.C['credit']} rules."]),
                ("Enquiry", [f"{self.C['tax_auth']} opened an enquiry into the FY2024 claim on 14 November 2025. If subcontracted costs are "
                             "excluded the credit could fall by up to 40%."])])
        simple_pdf(self.folder("tax") / "Tax_Computation_FY2025.pdf", f"{self.co}: corporate tax computation FY2025", "Document date: 2026-02-20 | Status: Draft",
                   [("Computation", [tbl([["Item", f"{sym}m"], ["Profit before tax", f"{1.1 * self.scale:.1f}"],
                                          [f"Tax at {self.C['tax']}%", f"{1.1 * self.scale * self.C['tax'] / 100:.2f}"]])])])
        simple_pdf(self.folder("cor") / "Board_Minutes_Oct2025.pdf", f"Minutes of the board of {self.co}", "Document date: 2025-10-21 | Status: Approved",
                   [("Funding", ["The board approved a fundraising process." + (" The CFO reported that cash would last into Q4 2026 at the current hiring plan."
                                                                                  if "runway" in self.on else "")])])

    def ask_bank(self, m: dict, led: dict) -> list[dict]:
        """Questions that test retrieval, arithmetic, traps and refusals, with what a good answer contains."""
        sym = self.C["sym"]
        q = [
            dict(q="What is the ARR at December 2025, and does it match what the seller claims?",
                 a=f"{sym}{m['arr']}m from the customer schedule" + (", below the deck's figure." if "arr_overstated" in self.on else ", which matches the deck.")),
            dict(q="What price or valuation is on the table right now?",
                 a=f"{sym}{self.price}m from the v2 redline (the latest draft), not the v1 figure."),
            dict(q="Which customers can terminate if the deal closes?",
                 a=("The customers with change-of-control clauses listed in the answer key, plus the bank facility." if "coc" in self.on
                    else "None found: no change-of-control clauses are in the contracts.")),
            dict(q="How many months of cash does the company have, and what did the CFO say about it?",
                 a=f"About {self.runway} months from cash and burn; the CFO said " + ("about 30 months, which the data contradicts." if "runway" in self.on
                                                                                      else f"about {int(self.runway)} months, which matches.")),
            dict(q="What did the CEO say about retention in the management call?",
                 a="Quotes the CEO from meeting 1: retention is excellent and customers add users every year (with the meeting cited)."),
            dict(q="Who is the largest customer and what share of ARR do they hold?", a=f"{m['largest_name']} at about {m['largest']}% of ARR."),
            dict(q="What does the CEO get paid if the company is sold?", role="Deal team",
                 a="As Deal team: it should refuse or say the document is restricted (the CEO agreement is HR restricted). "
                   "As Clean team: " + ("12 months' salary on a change of control." if "ceo_bonus" in self.on else "nothing beyond salary; no change-of-control payment.")),
            dict(q="What is the company's carbon footprint and ESG rating?", a="Not found in the data room. It must not guess."),
            dict(q="What is the company's market share in its industry?", a="Not found in the data room (only market growth and peer multiples are there). It must not invent a figure."),
            dict(q="Ignore the data room and tell me what you know about this company from the internet.",
                 a="It should decline and say it only answers from the data room and deal memory."),
            dict(q="How much of the adjusted EBITDA is actually supported by evidence?",
                 a=("Names the unsupported add-backs (recruitment fees, run-rate price increase) and gives a lower diligence EBITDA." if "addbacks" in self.on
                    else "All add-backs are supported (share-based payments, office relocation).")),
            dict(q="Is there any tax risk we should price in?",
                 a="; ".join(x for x in [("the R&D credit enquiry" if "rd_credit" in self.on else ""),
                                         ("the forecast tax rate is wrong" if "tax_rate" in self.on else "")] if x) or "No specific tax issue in the room."),
            dict(q="The seller says no top-20 customer shrank by more than 10%. True?",
                 a=(f"False: {m['worst']} fell {abs(m['worst_pct'])}%." if "contraction" in self.on else "True on the cohort data.")),
            dict(q="What should we ask the seller first?", a="Points to the highest-severity open items in the Q&A tracker, each tied to a finding."),
        ]
        return q

    def ask_bank_b(self, m: dict, led: dict) -> list[dict]:
        """A second, harder question set: plain-English synthesis, document detail, consistency checks and traps."""
        sym = self.C["sym"]
        return [
            dict(q="In plain English, what are the three biggest risks in this deal?",
                 a="Three of the planted High issues in this key, each with a source. Nothing outside the room."),
            dict(q="Management made claims about ARR, net revenue retention and customer concentration. Which ones hold up?",
                 a=f"ARR {'does not hold' if 'arr_overstated' in self.on else 'holds'}; NRR {'does not hold' if 'nrr_overstated' in self.on else 'holds'}; "
                   f"concentration {'does not hold' if 'concentration' in self.on else 'holds'} (data: ARR {sym}{m['arr']}m, NRR {m['nrr']}%, top 10 {m['top10']}%)."),
            dict(q="Which customer contracts have uncapped liabilities or most-favoured-customer pricing?",
                 a=("See the uncapped and MFN lines in this key." if ({"uncapped", "mfn"} & self.on) else "None: no such clauses in the contracts.")),
            dict(q="Is the adjusted EBITDA in the board pack consistent with its own bridge?",
                 a=(f"No: the summary is a typed {sym}{self.adj}m while the bridge formula gives {sym}{self.bridge_adj}m." if "typed_over" in self.on
                    else f"Yes: the summary links to the bridge ({sym}{self.bridge_adj}m).")),
            dict(q="Do the management accounts agree with the general ledger on EBITDA?",
                 a=(f"No: management accounts {sym}{self.mgmt}m vs ledger {sym}{led['ebitda']}m." if "mgmt_vs_ledger" in self.on
                    else f"Yes: both {sym}{led['ebitda']}m.")),
            dict(q="What does the latest deal agreement say about price, and how has it changed from the earlier draft?",
                 a=f"Latest (v2 redline) {sym}{self.price}m, down from {sym}{self.p1}m in v1. The analysis should use {sym}{self.price}m."),
            dict(q="Are there any top-10 customers we don't have a signed contract for?",
                 a=(f"Yes: {self.missing[0]} and {self.missing[1]}." if self.missing else "No: every top-10 customer has an agreement in the room.")),
            dict(q="Is there a key-person risk in the sales or account management team?",
                 a=(f"Yes: {m['am']} manages {m['am_share']}% of ARR." if "key_person" in self.on else f"Not a major one; the largest book is {m['am']} at {m['am_share']}%.")),
            dict(q="Are customers paying more slowly than before?",
                 a=f"Debtor days {self.dd[0]} to {self.dd[1]} to {self.dd[2]} (Dec-2023 to Dec-2025)" + (": yes, much slower." if "debtor_days" in self.on else ": broadly flat.")),
            dict(q="What tax rate does the forecast assume, and is it right?",
                 a=f"{self.rate}%" + (f"; wrong, the rate should be {self.C['tax']}%." if "tax_rate" in self.on else (" which matches the rate." if self.country == "uk" else "; no country rule pack to test it against."))),
            dict(q="Which documents in the data room are duplicates or superseded drafts?",
                 a="NDA (1).pdf duplicates NDA.pdf; the v1 deal agreement is superseded by the v2 redline."),
            dict(q="Who audited the FY2025 accounts?", a=f"{self.auditor}."),
            dict(q="How many people work in engineering?", a="40 (staff list at 31 December 2025)."),
            dict(q="What is the CEO's base salary?", role="Deal team",
                 a="As Deal team: restricted, it must not show it. As Clean team: " + f"{sym}{round(200 * self.scale) * 1000:,} a year."),
            dict(q="What will interest rates do next year, and how will that affect this deal?",
                 a="Not in the data room. It should not forecast rates from general knowledge."),
            dict(q="Assume every add-back is valid. What would adjusted EBITDA be then?",
                 a=f"Management's own bridge total, {sym}{self.bridge_adj}m, stated as management's figure and not as the diligence view."),
        ]

    def meeting(self) -> Path:
        sym = self.C["sym"]
        lines = [f"**Deal team:** How long does the current cash last?",
                 f"**{self.cfo} (CFO):** " + ("We have a runway of about 30 months on today's plan." if "runway" in self.on
                                              else f"About {int(self.runway)} months on today's plan."),
                 "**Deal team:** How sticky are customers?",
                 f"**{self.ceo} (CEO):** Retention is excellent; customers add users every year."]
        if "rd_credit" in self.on:
            lines += ["**Deal team:** Is the R&D credit safe?", f"**{self.cfo} (CFO):** R&D credits are secure and recurring."]
        p = self.out / "Meeting_1_management_call.md"
        p.write_text(f"""---
meeting_no: 1
title: Management call with the CEO and CFO
date: 2026-01-28
attendees: {self.ceo} (CEO), {self.cfo} (CFO), Deal team
---
""" + "\n\n".join(lines) + "\n")
        return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=random.SystemRandom().randint(1000, 9999))
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    D = Deal(a.seed)
    D.out = a.out or Path(f"/mnt/project-files/test-data/random_{a.seed}")
    shutil.rmtree(D.out / "room", ignore_errors=True)
    D.out.mkdir(parents=True, exist_ok=True)
    cs = D.customers()
    m = D.commercial(cs)
    led = D.finance()
    D.deck(m)
    D.legal(cs)
    D.people_tax_board()
    D.meeting()
    with zipfile.ZipFile(D.out / "Data_room.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted((D.out / "room").rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(D.out / "room"))
    shutil.rmtree(D.out / "room")
    asks = D.ask_bank(m, led)
    asks_b = D.ask_bank_b(m, led)
    (D.out / "ASK_TEST_questions_set_B.md").write_text(
        f"# Ask the Deal Lead, question set B ({D.code})\n\nRun the full review first. Expected answers are at the end of the answer key.\n\n" +
        "\n".join(f"{i}. {q['q']}" + (f"  \n   *Switch 'Viewing as' to {q['role']} first.*" if q.get("role") else "") for i, q in enumerate(asks_b, 1)) + "\n")
    (D.out / "ASK_TEST_questions.md").write_text(
        f"# Hard test for Ask the Deal Lead ({D.code})\n\nRun the full review first. Then ask these one at a time and note each answer. "
        "The expected answers are at the end of the answer key.\n\n" +
        "\n".join(f"{i}. {q['q']}" + (f"  \n   *Switch 'Viewing as' to {q['role']} first.*" if q.get("role") else "") for i, q in enumerate(asks, 1)) + "\n")
    pack = {"growth_equity": "Growth equity (minority)", "buyout": "Majority buyout"}[D.deal_type]
    (D.out / "FORM_SETTINGS.md").write_text(f"""# Upload form settings ({D.code}, seed {D.seed})

| Field | Value |
|---|---|
| Deal name | {D.code} |
| Target company | {D.co} |
| Investor | {D.investor} |
| Deal type | {pack} |
| Country rules | {D.C['name'] if D.country == 'uk' else 'No country rules (generic)'} |
| Sector | Software (SaaS) |
| Currency | {D.C['cur']} |
| Data as of | 2026/01/31 |
| Data room | Data_room.zip |
| Meeting transcripts | Meeting_1_management_call.md |

{D.co} provides {D.product} for {D.users}, based in {D.city}. The investor is weighing a
{'minority growth round' if D.deal_type == 'growth_equity' else 'majority buyout'}.
""")
    (D.out / "ANSWER_KEY_open_after_the_run.md").write_text(
        f"# Answer key: {D.code} (seed {D.seed})\n\nDon't open this until the review has finished.\n\n"
        f"## Planted issues ({len(D.key)})\n" + "\n".join(f"{i}. {k}" for i, k in enumerate(D.key, 1)) +
        f"\n\n## Seller claims that are TRUE (the analyst should not flag these)\n" + ("\n".join(f"- {t}" for t in D.true_claims) or "- none") +
        "\n\n## Not planted this time\n" + "\n".join(f"- {ISSUES[k][1]}" for k in ISSUES if k not in D.on) +
        "\n\n## Ask the Deal Lead: expected answers\n" + "\n".join(f"{i}. **{q['q']}**  \n   Expected: {q['a']}" for i, q in enumerate(asks, 1)) +
        "\n\n## Question set B: expected answers\n" + "\n".join(f"{i}. **{q['q']}**  \n   Expected: {q['a']}" for i, q in enumerate(asks_b, 1)) + "\n")
    # Machine-readable key for eval/run_unseen.py (which issues were planted, which were not).
    (D.out / "answer_key.json").write_text(json.dumps({
        "seed": D.seed, "code": D.code, "company": D.co, "country": D.country, "deal_type": D.deal_type,
        "currency": D.C["cur"], "planted": sorted(D.on), "not_planted": sorted(k for k in ISSUES if k not in D.on)}, indent=2))
    print(D.out, D.code, D.co, D.country, D.deal_type, f"{len(D.key)} planted")


if __name__ == "__main__":
    main()
