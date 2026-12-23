"""Wording checks: sentences in any document that a deal team should read before a price is agreed.

The playbook's other checks need a mapped spreadsheet or a known document type. These read every line of every
latest document, whatever it is called, and pull out the wording that changes price, terms or the decision: a customer
that may leave when the company is sold, an approval that has lapsed, a claim nobody insures, money still owed for an
old acquisition. They never interpret: the finding is the seller's own sentence with its page or cells, and a person
decides. A line is dropped when the same document says the matter is settled.

They were added after the simulated user test of 23 Dec 2026 (eval/simulated_users), where the fixed checks missed most
of the problems hidden in two data rooms written by people who had never seen this app.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from functools import partial

from app.agents.toolbelt import belt, ev_cells
from app.rules import deal
from app.tools import grid
from app.vdr.acl import allowed
from app.vdr.ingest import connect

MAX_HITS = 8
SETTLED = r"settled|withdrawn|cancelled|discharged|released|repaid in full|accepted in full|has been paid|fully paid|dismissed"
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})|(\d{1,2})(?:st|nd|rd|th)?[ -]([A-Za-z]{3,9})[ -,]+(\d{4}|\d{2})\b"
                  r"|([A-Za-z]{3,9}) (\d{1,2}),? (\d{4})")


@dataclass
class Line:
    file: str
    text: str
    ev: dict
    kind: str          # sentence | row
    context: str = ""  # the whole table a row came from


def _dates(text: str) -> list[dt.date]:
    out = []
    for m in DATE.finditer(text):
        y, mo, d, d2, mon, y2, mon3, d3, y3 = m.groups()
        try:
            if y:
                out.append(dt.date(int(y), int(mo), int(d)))
                continue
            name, day, yr = (mon, d2, y2) if mon else (mon3, d3, y3)
            k = MONTHS.get(name[:3].lower())
            if k:
                yr = int(yr)
                out.append(dt.date(yr + 2000 if yr < 100 else yr, k, int(day)))
        except ValueError:
            continue
    return out


def _as_of() -> dt.date:
    try:
        return dt.date.fromisoformat(str(deal().get("as_of"))[:10])
    except ValueError:
        return dt.date.today()


def _table_rows(text: str) -> list[str]:
    """Table text back into rows: a cell that wraps in a PDF spills onto the next line, so lines are joined until a
    row has as many cells as the table is wide."""
    raw = (text or "").split("\n")
    wide = max((x.count("|") for x in raw), default=0)
    rows: list[str] = []
    for x in raw:
        if rows and ("|" not in x or rows[-1].count("|") + x.count("|") <= wide):
            rows[-1] += " " + x
        else:
            rows.append(x)
    return rows


def lines() -> list[Line]:
    """Every sentence, table row and spreadsheet row of the latest documents this role may read."""
    role = belt().role
    out: list[Line] = []
    with connect() as con:
        rows = con.execute("""SELECT d.file, d.path, d.kind, d.access, d.status, d.version, b.block_id, b.page, b.section, b.kind, b.text
                              FROM documents d JOIN blocks b USING (doc_id)
                              WHERE d.is_latest AND d.duplicate_of IS NULL ORDER BY d.file, b.seq""").fetchall()
        books = con.execute("SELECT file, access FROM documents WHERE kind='xlsx' AND is_latest AND duplicate_of IS NULL").fetchall()
    for file, path, kind, access, status, version, bid, page, section, bkind, text in rows:
        if kind == "xlsx" or not allowed(role, access):
            continue
        parts = _table_rows(text) if bkind == "table" else re.split(r"(?<=[.;!?])\s+(?=[A-Z(\"“])", text or "")
        for s in parts:
            s = re.sub(r"\s+", " ", s).strip()   # a PDF breaks "change of / control" over two lines
            if len(s) > 25:
                out.append(Line(file, s, {"type": "doc", "file": file, "path": path, "page": page, "section": section or "document",
                                          "block_id": bid, "quote": s[:600], "status": status, "version": version},
                                "row" if bkind == "table" else "sentence", text if bkind == "table" else ""))
    for file, access in books:
        if not allowed(role, access):
            continue
        sheets: dict[str, str] = {}
        for (sheet, r), cells in grid._rows(file).items():
            sheets[sheet] = sheets.get(sheet, "") + " " + " ".join(str(v) for _c, n, _a, _f, v in cells if n is None and v is not None)[:300]
        for (sheet, r), cells in grid._rows(file).items():
            texts = [str(v) for _c, _n, _a, _f, v in cells if v is not None]
            s = " | ".join(texts)
            if len(s) > 25 and any(n is None for _c, n, *_ in cells):
                out.append(Line(file, s, {"cells": (file, sheet, f"{cells[0][2]}:{cells[-1][2]}")}, "row", sheets[sheet]))
    return out


def _evidence(x: Line, note: str) -> dict:
    if "cells" in x.ev:
        f, sheet, rng = x.ev["cells"]
        return ev_cells(f, sheet, rng, note)
    return {**x.ev, "note": note}


def scan(pattern: str, title: str, one: str, severity: str, so_what: str, *, unless: str | None = None, test=None,
         settled: bool = False, closed_by: str | None = None, skip_files: str | None = None):
    """Build a finding from every line that matches `pattern`; None when nothing does. One line per document.
    `settled` drops a line that says it is settled; `closed_by` drops a document with another line saying so."""
    rx, no = re.compile(pattern, re.I), re.compile(unless, re.I) if unless else None
    every = lines()
    closed = {x.file for x in every if closed_by and re.search(closed_by, x.text, re.I)}
    hits: dict[str, Line] = {}
    for x in every:
        if x.file in hits or x.file in closed or not rx.search(x.text) or (no and no.search(x.text)) or (test and not test(x)):
            continue
        if skip_files and re.search(skip_files, x.file, re.I):
            continue
        if settled and re.search(SETTLED, x.text, re.I):
            continue
        hits[x.file] = x
    if not hits:
        return None
    found = list(hits.values())[:MAX_HITS]
    belt()._log("scan_wording", {"pattern": title}, {"hits": len(hits)}, [{"file": x.file} for x in found])
    n = len(hits)
    return {"title": (one if n == 1 else title.format(n=n)) + (f": {found[0].file.rsplit('.', 1)[0]}" if n == 1 else ""),
            "kind": "risk", "severity": severity,
            "claim": "\n\n".join(f"**{x.file}:** \"{x.text[:420]}{'…' if len(x.text) > 420 else ''}\"" for x in found)
                     + ("" if n <= MAX_HITS else f"\n\nand {n - MAX_HITS} more documents."),
            "so_what": so_what, "metric": {"documents": n}, "evidence": [_evidence(x, one) for x in found]}


# ----------------------------------------------------------------- tests that need more than a pattern

def _expired(x: Line) -> bool:
    if not re.search(r"expir|valid (?:to|until)|renew|lapse", x.text + " " + x.context, re.I):
        return False
    ds = _dates(x.text)
    return bool(ds) and max(ds) < _as_of() and len(x.text) < 600


def _third_party_owner(x: Line) -> bool:
    """A registered right whose owner cell names nobody that shares a word with the target company."""
    names = {w for w in re.findall(r"[a-z]{4,}", str(deal().get("target") or "").lower())
             if w not in {"limited", "company", "holdings", "group", "services", "precision", "components", "industries"}}
    cells = [c.strip() for c in x.text.split("|")]
    status = any(re.fullmatch(r"registered|in force|granted|pending|active|issued", c, re.I) for c in cells)
    people = [c for c in cells if re.fullmatch(r"(?:(?:Dr|Mr|Mrs|Ms)\.? )?[A-Z][a-z]+(?: [A-Z]\.?)?(?: [A-Z][a-z]+(?:-[A-Z][a-z]+)?){1,2}", c)
              and not any(w in c.lower() for w in names)]
    return x.kind == "row" and status and bool(people)


SHARE = r"(?:\d\d ?(?:%|per cent|percent)|(?:\w+[- ]?){1,2}(?:percent|per cent) \(\d\d ?%\)|half|a majority)"   # "50%" or "fifty percent (50%)"
OWNERSHIP = (r"change (?:of|in) (?:control|ownership)|acquir\w+ control|(?:hold|own|acquire|control)s?\b.{0,60}(?:more than |at least |over )?" + SHARE +
             r".{0,40}(?:shares?|stock|voting|ownership|equity|interest)|cease[sd]? to (?:own|hold|control|be (?:owned|controlled))|"
             r"(?:transfer|sale|disposal|acquisition|acquires?) .{0,40}(?:more than|majority|\d\d ?(?:%|per cent|percent)).{0,60}(?:shares?|voting|equity|stock|capital)|"
             r"(?:direct or indirect|directly or indirectly).{0,60}(?:control|ownership).{0,60}(?:change|transfer)")
RIGHT = r"terminat|\bend (?:this|the)|cancel|consent|repay|prepay|accelerat|increase|adjust|reset|revis|lapse|payable|default"
TITLE_RE = r"licen[cs]e|approval|permit|certificat|registration|accreditation|authori[sz]ation|consent order"

WORDING: list[tuple] = [
    # (id, owner, title shown in the plan, question, run)
    ("W-OWNERSHIP", "legal", "Terms that change when the company is sold", "Which of these counterparties have been approached about the sale, and what is their position?",
     partial(scan, rf"(?=.*(?:{OWNERSHIP}))(?=.*(?:{RIGHT}))", "{n} documents give someone rights when the company is sold",
             "Someone gains rights when the company is sold", "High",
             "This deal triggers these terms. Get consent or a waiver before signing, or take the lost revenue, higher cost or repayment off the price.",
             unless=r"^\W*\"?change (?:of|in) control\"? means", skip_files=r"share purchase|\bspa\b|purchase agreement")),
    ("W-LEAVING", "commercial", "Customers or contracts that are ending", "Which customers have given notice or are out to tender, and what is in the forecast for them?",
     partial(scan, r"(?:will not|does not (?:intend|wish|propose) to|not to|decided against|no intention (?:to|of)|declin\w+ to) (?:be )?(?:renew|extend)|notice of (?:non-renewal|termination)|"
                   r"(?:served|given|gave|received) (?:\w+ ){0,3}notice.{0,40}(?:terminat|end|non-renew)|"
                   r"(?:bring|bringing|take|taking|move|moving) .{0,40}(?:in[- ]house)|(?:selected|chosen|appointed|awarded .{0,30}to) (?:another|a different|a new|an alternative) (?:provider|supplier|contractor|vendor)|re-?source .{0,50}(?:another|alternative|second) (?:supplier|source)|dual[- ]sourc",
             "{n} documents say a customer or contract is ending", "A customer or contract is ending", "High",
             "Revenue that is leaving should not be in the earnings or the forecast the price is built on.",
             skip_files=r"share purchase|\bspa\b|purchase agreement",
             unless=r"^no |has not|have not|unless either party|if either party|may give|shall give|not less than \w+ (?:months|days)")),
    ("W-LAPSED", "legal", "Licences, approvals and permits past their date", "Provide the current certificate for each approval that has passed its date.",
     partial(scan, TITLE_RE, "{n} documents list an approval past its expiry date", "An approval is past its expiry date", "High",
             "Work done without a valid approval can be stopped or fined, and the revenue behind it is at risk.",
             test=_expired,
             unless=r"renewed (?:on|to|until)|extended (?:to|until)")),
    ("W-UNINSURED", "legal", "Claims without insurance or a provision", "For each open claim, provide the insurer's position and the provision held.",
     partial(scan, r"(?:insurer|policy|cover|claim|underwriter).{0,120}(?:declin\w+|refus\w+|den(?:y|ied)|exclud\w+|not (?:covered|respond)|outside (?:the )?(?:policy|cover)|reserv\w+ (?:its|their|all) rights?)|"
                   r"(?:declin\w+|den(?:y|ied)|refus\w+).{0,40}(?:cover|indemnity|coverage)|no provision (?:has been|is|was|had been)|not (?:been )?provided for|uninsured",
             "{n} documents mention a claim that is not insured or not provided for", "A claim is not insured or not provided for", "High",
             "The company, and so the buyer, pays this itself. Treat it as debt or get a specific indemnity.", settled=True,
             skip_files=r"share purchase|\bspa\b|purchase agreement")),
    ("W-DEMAND", "legal", "Demands and notices from an authority", "Provide all correspondence with the authority and any payment made.",
     partial(scan, r"(?:underpaid|post-clearance|(?:notice|letter) of (?:violation|assessment|demand|deficiency)|demand (?:note|for payment)|enforcement (?:action|notice|order)|consent order|"
                   r"notice of (?:proposed )?(?:penalty|adjustment|violation)|penalt(?:y|ies) (?:of|assessed|imposed|payable))",
             "{n} documents show a demand or notice from an authority", "An authority has made a demand", "High",
             "An open demand is a debt-like item, and it often leads to more years being examined.", settled=True,
             closed_by=r"(?:assessment|penalt\w+|demand|notice|order)\b.{0,60}(?:cancelled|withdrawn|discharged|set aside|annulled|\bclosed)",
             unless=r"no (?:notice|penalt|demand|assessment)|shall|liquidated")),
    ("W-FAILED", "legal", "Failed tests, inspections and recalls", "What has been sold, what has been stopped, and who has been told?",
     partial(scan, r"(?:result|conclusion|verdict|overall|test|sample|clause|inspection|audit)\b.{0,80}\b(?:fail(?:ed|s|ure)?|non-?complian\w+|does not (?:comply|conform|meet))\b|"
                   r"\bfail(?:ed|s) (?:the |to (?:meet|comply|conform))|risk of (?:electric shock|fire|injury)|product recall|stop[- ]sale|exceed\w* (?:the )?(?:permitted|permit|discharge|action) (?:limit|level)s?",
             "{n} documents record a failed test or inspection", "A test or inspection failed", "High",
             "A safety or compliance failure can stop sales and lead to a recall, a fine or claims.",
             unless=r"\bif\b|shall|\bmay\b|exclud|no (?:failure|recall)|fails to (?:pay|perform|remedy)")),
    ("W-DEFERRED", "financial", "Money still owed for earlier deals", "List every deferred, contingent or retained payment still due, and where it sits in net debt.",
     partial(scan, r"(?:remaining|balance of|outstanding|second|final).{0,60}\bis (?:payable|due).{0,60}(?:sellers?|vendors?)\b|(?:deferred|contingent|retained|outstanding) (?:purchase )?(?:consideration|purchase price|payment)|earn-?out|seller note|vendor loan|(?:second|final) instal?ment",
             "{n} documents mention money still owed for an earlier purchase", "Money is still owed for an earlier purchase", "Medium",
             "Check it is in the debt schedule. If it is missing, it comes off the price.", settled=True, skip_files=r"draft|project .*(?:spa|agreement)", unless=r"^(?:any|no) ")),
    ("W-REVENUE", "financial", "Rebates and sales that can be reversed", "Show the accrual for each rebate and the sales still inside a return period at the year end.",
     partial(scan, r"sale or return|(?:right|entitled|may) (?:to )?return .{0,60}(?:unsold|goods|product|stock)|unsold (?:goods|stock|product|units)|"
                   r"(?:volume|retrospective|annual|year-end) (?:rebate|discount|credit)|(?:rebate|credit note|credit) (?:of|equal to) .{0,30}(?:%|per cent|percent)|bill[- ]and[- ]hold|chargeback",
             "{n} documents contain rebates or return rights", "A contract contains a rebate or return right", "Medium",
             "Compare with the accounts: a rebate that was earned but not booked, or sales that can still come back, overstates earnings.")),
    ("W-PRICE-RISE", "commercial", "Cost increases already agreed", "Is each agreed price rise in the budget and the forecast?",
     partial(scan, r"(?:price|rate|rent|fee|tariff|premium|surcharge)s?\b.{0,120}\b(?:increas|ris|step|uplift)\w*.{0,60}?(?:\d+(?:\.\d+)? ?(?:%|per cent|percent)|(?:[A-Z]{3}|[$£€]) ?\d)",
             "{n} documents contain an agreed price or rent increase", "A price or rent increase is already agreed", "Medium",
             "Check each one is in the budget. If it is not, forecast earnings are too high.",
             unless=r"pro forma|run[- ]rate|annualised|revenue|turnover|like-for-like|sales (?:grew|rose|increased)|growth", skip_files=r"memorandum|minutes|budget|accounts")),
    ("W-BREAK", "legal", "Landlord and lessor rights to end early", "Has the landlord said whether it will use its right to end the lease?",
     partial(scan, r"(?:landlord|lessor) (?:may|shall be entitled to|can|is entitled to|has the right to) .{0,80}(?:terminat|determin|end|bring .{0,20} to an end|recover possession|break)|(?:landlord|lessor) (?:intends|wishes) to (?:demolish|redevelop|reconstruct|sell|occupy)",
             "{n} leases let the landlord end early", "The landlord can end the lease early", "High",
             "A key site could be lost before the lease end date the seller quotes.",
             unless=r"fail|breach|days late|unlawful|unpaid|insolven|arrear|default|damage|destr")),
    ("W-OWNER", "legal", "Rights registered to someone other than the company", "Provide the assignment or licence for each right held in another name.",
     partial(scan, r"registered|in force|granted|pending|active|issued", "{n} documents list rights held in a person's name", "A registered right is held in a person's name", "High",
             "The buyer would not own it. Make transfer to the company a condition of closing.", test=_third_party_owner,
             unless=r"ordinary|shares|director|salary|notice period")),
    ("W-UNPAID", "legal", "Working time that may be unpaid", "Provide time records and pay for the periods described, and the effect on hourly pay.",
     partial(scan, r"(?:unpaid|not (?:be )?paid|no (?:additional |extra )?pay(?:ment)?|without (?:additional |extra )?pay|not (?:count(?:ed)?|treated) as (?:paid|working) (?:time|hours)|before (?:the )?(?:shift|opening|clock)|misclassif|exempt from overtime|independent contractor).{0,200}",
             "{n} documents describe working time that may be unpaid", "Working time may be unpaid", "Medium",
             "Unpaid time can take pay below the legal minimum and create back pay and penalties for past years.",
             test=lambda x: bool(re.search(r"employee|colleague|staff|worker|shift|overtime|wage|hour", x.text, re.I)),
             unless=r"no employee|unpaid[- ]leave|unpaid (?:invoice|amount|rent|sum|fee|balance|tax)|parental|sabbatical")),
]
