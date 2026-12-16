"""The data room: spreadsheets loaded into DuckDB, PDFs split into searchable chunks.

`build_dataroom()` is idempotent and is called on app start-up if the DuckDB
file is missing or older than the source files.
"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import duckdb
import pandas as pd

from app.config import get_settings

log = logging.getLogger(__name__)
_lock = threading.Lock()

# Plain-language labels used by the Intake Analyst and the UI.
TABLE_LABELS: dict[str, str] = {
    "departments": "Departments and budgets",
    "employees": "Employee roster",
    "salary_records": "Salary records",
    "customers": "Customer list with ARR",
    "products_services": "Products and services catalogue",
    "incidents": "Incident log",
    "vendors": "Vendor register",
    "financial_transactions": "General ledger (quarterly)",
    "training_compliance": "Compliance training records",
    "assets_licenses": "IT assets and licences",
    "customer_contracts": "Customer contracts",
    "sales_pipeline": "Sales pipeline",
    "product_feature_adoption": "Product feature adoption",
    "audit_findings": "Audit findings",
    "oncall_rotations": "On-call rotations",
}

_OVERRIDES = {
    "05_Products_Services.xlsx": "products_services",
    "08_Financial_Transactions.xlsx": "financial_transactions",
    "09_Training_Compliance.xlsx": "training_compliance",
    "10_Assets_Licenses.xlsx": "assets_licenses",
}


def _table_name(filename: str) -> str:
    if filename in _OVERRIDES:
        return _OVERRIDES[filename]
    return re.sub(r"^\d+_", "", Path(filename).stem).lower()


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [re.sub(r"[\s\-]+", "_", str(c).strip().lower()) for c in df.columns]
    # Normalise any column whose name says it is a date into a real DATE.
    for c in df.columns:
        if c.endswith("_date") or c in {"reported_date", "resolved_date"}:
            df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    return df


def _data_sheet(path: Path) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    names = [n for n in wb.sheetnames if n.strip().lower() != "schema_notes"]
    return names[0] if names else wb.sheetnames[0]


def _chunk_pdf(path: Path, max_chars: int = 900) -> list[dict]:
    from pypdf import PdfReader

    chunks: list[dict] = []
    reader = PdfReader(str(path))
    for page_no, page in enumerate(reader.pages, start=1):
        text = re.sub(r"[ \t]+", " ", page.extract_text() or "")
        # Split on blank-ish lines / sentence ends, then pack into ~max_chars windows.
        sentences = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
        buf = ""
        for s in sentences:
            if len(buf) + len(s) > max_chars and buf:
                chunks.append({"doc": path.name, "page": page_no, "text": buf.strip()})
                buf = ""
            buf += s + " "
        if buf.strip():
            chunks.append({"doc": path.name, "page": page_no, "text": buf.strip()})
    return chunks


def _needs_rebuild(db: Path, sources: list[Path]) -> bool:
    if not db.exists():
        return True
    mtime = db.stat().st_mtime
    return any(p.stat().st_mtime > mtime for p in sources)


def build_dataroom(force: bool = False) -> Path:
    s = get_settings()
    s.work_dir.mkdir(parents=True, exist_ok=True)
    xlsx = sorted(p for p in s.structured_dir.glob("*.xlsx") if "README" not in p.name.upper())
    pdfs = sorted(s.unstructured_dir.glob("*.pdf"))
    with _lock:
        if not force and not _needs_rebuild(s.dataroom_db, xlsx + pdfs):
            return s.dataroom_db
        log.info("Building data room DuckDB at %s", s.dataroom_db)
        tmp = s.dataroom_db.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        con = duckdb.connect(str(tmp))
        try:
            for p in xlsx:
                df = _clean(pd.read_excel(p, sheet_name=_data_sheet(p), engine="openpyxl"))
                con.register("staging", df)
                con.execute(f'CREATE OR REPLACE TABLE "{_table_name(p.name)}" AS SELECT * FROM staging')
                con.unregister("staging")
            rows = [c for p in pdfs for c in _chunk_pdf(p)]
            con.execute("CREATE OR REPLACE TABLE doc_chunks (chunk_id INTEGER, doc VARCHAR, page INTEGER, text VARCHAR)")
            con.executemany(
                "INSERT INTO doc_chunks VALUES (?, ?, ?, ?)",
                [(i, r["doc"], r["page"], r["text"]) for i, r in enumerate(rows)],
            )
        finally:
            con.close()
        tmp.replace(s.dataroom_db)
    return s.dataroom_db


def connect() -> duckdb.DuckDBPyConnection:
    """Read-only connection to the data room. Agents can never write to it."""
    return duckdb.connect(str(build_dataroom()), read_only=True)


def table_inventory() -> list[dict]:
    with connect() as con:
        names = [r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main' ORDER BY 1").fetchall()]
        out = []
        for n in names:
            if n == "doc_chunks":
                continue
            rows = con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
            cols = [r[0] for r in con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name=? ORDER BY ordinal_position", [n]).fetchall()]
            out.append({"table": n, "label": TABLE_LABELS.get(n, n), "rows": rows, "columns": cols})
        return out


def document_inventory() -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT doc, MAX(page), COUNT(*) FROM doc_chunks GROUP BY 1 ORDER BY 1").fetchall()
    return [{"doc": d, "pages": p, "chunks": c} for d, p, c in rows]


def schema_text() -> str:
    """Compact schema for LLM prompts."""
    return "\n".join(f"{t['table']}({', '.join(t['columns'])})" for t in table_inventory())
