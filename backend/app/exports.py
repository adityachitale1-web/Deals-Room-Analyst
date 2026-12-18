"""Exports in the formats a deal team already works in: the IC memo as Word, and a diligence tracker
workbook (red flags ranked by money at stake, the seller request list, contradicted claims and
reviewer verdicts) as Excel."""
from __future__ import annotations

import io
import re
from datetime import date

from app.memory.store import get_memory
from app.rules import deal

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*)")


def _runs(par, text: str) -> None:
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            par.add_run(part[1:-1]).italic = True
        else:
            par.add_run(part)


def memo_docx(deal_id: str) -> bytes | None:
    """The IC memo (markdown) as a Word document, with a draft/approval line and the sources list."""
    from docx import Document
    from docx.shared import Pt

    mem = get_memory()
    memo = mem.memo(deal_id)
    if not memo:
        return None
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10.5)
    ap = mem.approval(deal_id) or {}
    status = {"approved": f"Approved by {ap.get('decided_by')}", "sent_back": "Sent back for rework",
              "pending": "Draft awaiting approval"}.get(ap.get("status"), "Draft")
    lines = memo["markdown"].splitlines()
    table: list[list[str]] = []

    def flush_table():
        if not table:
            return
        rows = [r for r in table if not re.fullmatch(r"[\s|:-]+", "|".join(r))]
        t = doc.add_table(rows=len(rows), cols=max(len(r) for r in rows))
        t.style = "Light Grid Accent 1"
        for i, r in enumerate(rows):
            for j, cell in enumerate(r):
                t.cell(i, j).text = ""
                _runs(t.cell(i, j).paragraphs[0], cell.strip())
        table.clear()

    first = True
    for ln in lines:
        if ln.strip().startswith("|"):
            table.append(ln.strip().strip("|").split("|"))
            continue
        flush_table()
        if not ln.strip():
            continue
        h = re.match(r"^(#{1,4})\s+(.*)", ln)
        b = re.match(r"^(\s*)[-*]\s+(.*)", ln)
        if h:
            doc.add_heading(h.group(2), level=0 if len(h.group(1)) == 1 else min(len(h.group(1)) - 1, 3))
            if first:
                p = doc.add_paragraph()
                p.add_run(f"{status} · generated {date.today():%d %b %Y} by the Deal Room Analyst team").italic = True
                first = False
        elif b:
            p = doc.add_paragraph(style="List Bullet 2" if len(b.group(1)) >= 2 else "List Bullet")
            _runs(p, b.group(2))
        else:
            _runs(doc.add_paragraph(), ln.strip())
    flush_table()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def tracker_xlsx(deal_id: str) -> bytes:
    """Diligence tracker: Red flags (ranked by money at stake), Seller requests, Contradicted claims, Reviewer verdicts."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from app import stake
    from app.charts import chart_data

    mem = get_memory()
    memo = mem.memo(deal_id)
    cur = deal()["currency"]
    fs = [f for f in mem.findings(deal_id) if f["status"] == "verified" and (not memo or f["run_id"] == memo["run_id"])]
    ranked = stake.ranked(fs, (chart_data(deal_id) or {}).get("price_bridge"))
    verdicts = {}
    for v in mem.feedback(deal_id):
        verdicts.setdefault(v["finding_id"], []).append(f"{v['reviewer']}: {v['verdict']}" + (f" ({v['comment']})" if v.get("comment") else ""))
    wb = Workbook()
    sheets = {
        "Red flags": (["Rank", "Severity", "Finding", "Workstream", f"Money at stake ({cur}m)", "Type", "How it was priced",
                       "Detail", "So what", "Sources", "Reviewer verdicts"],
                      [[i, f["severity"], f["title"], f["category"], (f["stake"] or {}).get("amount_m"), (f["stake"] or {}).get("kind", "not quantified"),
                        (f["stake"] or {}).get("method", ""), f["claim"], f.get("so_what") or "",
                        "; ".join(sorted({str(e.get("file")) for e in (f.get("evidence") or []) if e.get("file")})),
                        "; ".join(verdicts.get(f["finding_id"], []))] for i, f in enumerate(ranked, 1)]),
        "Seller requests": (["#", "Priority", "Workstream", "Request", "Raised by", "Status", "Seller answer"],
                            [[i, q.get("priority"), q.get("category"), q["question"], q.get("owner"), q.get("status"), q.get("answer") or ""]
                             for i, q in enumerate(mem.questions(deal_id), 1)]),
        "Contradicted claims": (["What", "Seller said", "Evidence shows", "Unit", "Severity", "Status", "Summary"],
                                [[d.get("label"), d.get("value_a"), d.get("value_b"), d.get("unit"), d.get("severity"), d.get("status"),
                                  d.get("summary")] for d in mem.discrepancies(deal_id)]),
        "Reviewer verdicts": (["Finding", "Check", "Severity", "Reviewer", "Verdict", "Comment", "When"],
                              [[v["title"], v["check_id"], v["severity"], v["reviewer"], v["verdict"], v.get("comment") or "",
                                str(v["created_at"])[:16]] for v in mem.feedback(deal_id)]),
    }
    head_fill = PatternFill("solid", fgColor="1F3A5F")
    for n, (name, (head, rows)) in enumerate(sheets.items()):
        ws = wb.active if n == 0 else wb.create_sheet()
        ws.title = name
        ws.append(head)
        for r in rows:
            ws.append(r)
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), head_fill
        for col in ws.columns:
            width = min(60, max(10, *(len(str(c.value or "")) for c in col[:50])))
            ws.column_dimensions[col[0].column_letter].width = width
            for c in col[1:]:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
