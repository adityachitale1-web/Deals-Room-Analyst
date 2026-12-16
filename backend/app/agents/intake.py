"""Intake Analyst: maps the data room and lists what is missing.

A real data room associate checks the files against a standard due-diligence
request list before the specialists start. Missing items become questions for
management in the memo.
"""
from __future__ import annotations

from app.agents.context import emit, pace
from app.data.dataroom import document_inventory, table_inventory

AGENT = "intake"

# Standard due-diligence request list: (item, how we recognise it in the room)
REQUEST_LIST: list[tuple[str, str, str]] = [
    ("Audited financial statements (3 years)", "doc", "Audited_Financials"),
    ("Quarterly management accounts", "doc", "Financial_Report"),
    ("General ledger", "table", "financial_transactions"),
    ("Customer list with revenue", "table", "customers"),
    ("Customer contracts", "table", "customer_contracts"),
    ("Sales pipeline", "table", "sales_pipeline"),
    ("Employee roster and compensation", "table", "salary_records"),
    ("Cap table and ESOP register", "doc", "Cap_Table"),
    ("Board minutes", "doc", "Board_Minutes"),
    ("Audit findings tracker", "table", "audit_findings"),
    ("Security incident log", "table", "incidents"),
    ("Information security policy", "doc", "ISMS_Policy"),
    ("Vendor register and key contracts", "table", "vendors"),
    ("Tax filings and open tax disputes", "doc", "Tax"),
    ("Litigation and legal claims summary", "doc", "Litigation"),
    ("Debt and financing agreements", "doc", "Debt"),
    ("Insurance policies", "doc", "Insurance"),
    ("Product roadmap", "doc", "Product_Roadmap"),
]


def run_intake(deal_id: str) -> dict:
    emit("agent_status", AGENT, status="working", detail="Mapping the data room")
    tables = table_inventory()
    docs = document_inventory()
    pace()
    table_names = {t["table"] for t in tables}
    doc_names = " ".join(d["doc"] for d in docs)
    present, missing = [], []
    for item, kind, key in REQUEST_LIST:
        ok = key in table_names if kind == "table" else key.lower() in doc_names.lower()
        (present if ok else missing).append(item)
    result = {
        "tables": [{"table": t["table"], "label": t["label"], "rows": t["rows"]} for t in tables],
        "documents": docs,
        "present": present,
        "missing": missing,
        "coverage_pct": round(100 * len(present) / len(REQUEST_LIST)),
    }
    emit("intake_done", AGENT, **result)
    emit("agent_status", AGENT, status="done",
         detail=f"{len(tables)} spreadsheets, {len(docs)} documents; {len(missing)} standard items missing")
    return result
