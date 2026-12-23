"""Data room ingestion: the Librarian's parsing layer.

Every file in data/dataroom is parsed once into:

  documents   one row per file: folder, category, family, version, status,
              document date, counterparty, access tag, content hash
  blocks      layout-aware pieces: heading / paragraph / table / footnote,
              each with page and bounding box (PDF) or section (Word)
  cells       every spreadsheet cell with its value AND its formula
  overrides   typed numbers sitting where formulas should be
  SQL tables  tabular sheets loaded for the SQL tool, tagged with their
              source document so permissions follow the file

Everything goes into one DuckDB file. `build_vdr()` is idempotent.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from pathlib import Path

import duckdb
import pandas as pd

from app.config import get_settings
from app.tools.extract import unit_scale
from app.vdr.formulas import Workbook

log = logging.getLogger(__name__)
_lock = threading.Lock()

CATEGORY = {"01_Financials": "Financials", "02_Legal": "Legal", "03_Commercial": "Commercial", "04_Tax": "Tax",
            "05_HR": "HR", "06_Compliance_and_Security": "Compliance & Security", "07_Corporate": "Corporate"}

# Access tags are enforced at retrieval time (see app/vdr/acl.py). A document declares its own tag in its
# header line ("Access: Clean team" / "Access: HR restricted"); executive contracts are always HR restricted.


SCHEMA = """
CREATE OR REPLACE TABLE documents (doc_id VARCHAR, path VARCHAR, file VARCHAR, folder VARCHAR, category VARCHAR,
  kind VARCHAR, family VARCHAR, version INTEGER, status VARCHAR, status_raw VARCHAR, doc_date DATE,
  counterparty VARCHAR, title VARCHAR, access VARCHAR, sha256 VARCHAR, pages INTEGER, supersedes VARCHAR,
  duplicate_of VARCHAR, superseded_by VARCHAR, is_latest BOOLEAN, origin VARCHAR, doc_type VARCHAR);
CREATE OR REPLACE TABLE blocks (block_id VARCHAR, doc_id VARCHAR, seq INTEGER, kind VARCHAR, page INTEGER,
  bbox JSON, section VARCHAR, text VARCHAR, table_rows JSON);
CREATE OR REPLACE TABLE cells (doc_id VARCHAR, sheet VARCHAR, address VARCHAR, row INTEGER, col INTEGER,
  value VARCHAR, num DOUBLE, formula VARCHAR, label VARCHAR);
CREATE OR REPLACE TABLE overrides (doc_id VARCHAR, sheet VARCHAR, cell VARCHAR, label VARCHAR, typed_value DOUBLE,
  expected_formula VARCHAR, expected_value DOUBLE, reason VARCHAR);
CREATE OR REPLACE TABLE table_acl (table_name VARCHAR, doc_id VARCHAR, access VARCHAR);
CREATE OR REPLACE TABLE table_units (table_name VARCHAR, to_millions DOUBLE);
"""

META = re.compile(r"Document date:\s*(?P<date>\d{4}-\d{2}-\d{2})(?:\s*\|\s*Status:\s*(?P<status>[^|\n]+))?", re.I)
VERSION = re.compile(r"Version:\s*(\d+)", re.I)
SUPERSEDES = re.compile(r"Supersedes:\s*([A-Za-z0-9_.\-]+)", re.I)
COUNTERPARTY = re.compile(r"Counterparty:\s*(.+?)(?=\s*(?:\||\n|Parties\b|$))", re.I)


def _norm_status(raw: str | None, file: str) -> str:
    s = (raw or "").lower()
    if "redline" in s or "redline" in file.lower():
        return "redline"
    if "draft" in s:
        return "draft"
    if "unsigned" in s:
        return "final"
    if "executed" in s or "signed" in s or "signed" in file.lower():
        return "executed"
    if "final" in s:
        return "final"
    return "final"


def _family(file: str) -> tuple[str, int | None]:
    stem = Path(file).stem
    stem = re.sub(r"\s*\(\d+\)$", "", stem)  # "name (1)" copies
    m = re.search(r"_v(\d+)", stem, re.I)
    version = int(m.group(1)) if m else None
    fam = re.sub(r"_v\d+.*$", "", stem, flags=re.I)
    fam = re.sub(r"_(final|signed|redline|draft)$", "", fam, flags=re.I)
    return fam, version


def _doc_id(rel: str) -> str:
    return "doc_" + hashlib.sha1(rel.encode()).hexdigest()[:10]


def _parse_pdf(path: Path, doc_id: str) -> tuple[list[dict], int]:
    import pdfplumber

    out: list[dict] = []
    section = [None]
    with pdfplumber.open(str(path)) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            tables = page.find_tables()
            tboxes = [t.bbox for t in tables]
            for t in tables:
                rows = [[(c or "").strip() for c in r] for r in t.extract()]
                text = "\n".join(" | ".join(r) for r in rows)
                out.append({"kind": "table", "page": pno, "bbox": [round(x, 1) for x in t.bbox], "section": section[0],
                            "text": text, "table_rows": rows})
            lines = [l for l in page.extract_text_lines() if not any(
                b[0] - 1 <= l["x0"] and l["x1"] <= b[2] + 1 and b[1] - 1 <= l["top"] and l["bottom"] <= b[3] + 1 for b in tboxes)]
            sizes = sorted(round(l["chars"][0]["size"], 1) for l in lines if l["chars"]) or [9.5]
            body = sizes[len(sizes) // 2]
            para: list[dict] = []

            def flush():
                if not para:
                    return
                text = " ".join(l["text"].strip() for l in para).replace("(cid:127)", "•")
                size = round(para[0]["chars"][0]["size"], 1) if para[0]["chars"] else body
                kind = "heading" if size > body + 1 else ("footnote" if re.match(r"^Note \d+", text) else "paragraph")
                bbox = [round(min(l["x0"] for l in para), 1), round(min(l["top"] for l in para), 1),
                        round(max(l["x1"] for l in para), 1), round(max(l["bottom"] for l in para), 1)]
                if kind == "heading":
                    section[0] = text
                out.append({"kind": kind, "page": pno, "bbox": bbox, "section": section[0], "text": text, "table_rows": None})
                para.clear()

            prev = None
            for l in lines:
                size = round(l["chars"][0]["size"], 1) if l["chars"] else body
                new_para = (prev is None or l["top"] - prev["bottom"] > 4 or size > body + 1
                            or (prev["chars"] and round(prev["chars"][0]["size"], 1) > body + 1)
                            or l["text"].lstrip().startswith(("•", "Note ")))
                if new_para:
                    flush()
                para.append(l)
                prev = l
            flush()
        return out, len(pdf.pages)


def _parse_docx(path: Path) -> list[dict]:
    from docx import Document

    d = Document(str(path))
    out, section = [], None
    for p in d.paragraphs:
        t = p.text.strip()
        if not t:
            continue
        style = (p.style.name or "").lower()
        kind = "heading" if style.startswith(("heading", "title")) else "paragraph"
        if kind == "heading":
            section = t
        out.append({"kind": kind, "page": None, "bbox": None, "section": section, "text": t, "table_rows": None})
    for t in d.tables:
        rows = [[c.text.strip() for c in r.cells] for r in t.rows]
        out.append({"kind": "table", "page": None, "bbox": None, "section": section,
                    "text": "\n".join(" | ".join(r) for r in rows), "table_rows": rows})
    return out


def _header_row(raw: pd.DataFrame) -> int | None:
    """The first row whose cells are all text; failing that (a title above the table, blank header cells, extra
    columns), the first of the top 15 rows that is mostly text and has data under it."""
    for i in range(min(5, len(raw))):
        if raw.iloc[i].notna().all() and all(isinstance(v, str) for v in raw.iloc[i]):
            return i
    for i in range(min(15, len(raw) - 1)):
        row = raw.iloc[i]
        if sum(isinstance(v, str) for v in row) >= max(2, 0.6 * len(row)) and raw.iloc[i + 1:].notna().any(axis=None):
            return i
    return None


def _column_names(header) -> list[str]:
    """SQL-safe, unique column names; a blank header cell becomes col_<n>."""
    out: list[str] = []
    for n, c in enumerate(header, 1):
        base = re.sub(r"[^a-z0-9%]+", "_", "" if pd.isna(c) else str(c).strip().lower().replace("£", "gbp ")
                      .replace("$", "usd ").replace("€", "eur ")).strip("_") or f"col_{n}"
        name, k = base, 2
        while name in out:
            name, k = f"{base}_{k}", k + 1
        out.append(name)
    return out


def _load_sheet_table(con, path: Path, doc_id: str, access: str, wb: Workbook) -> None:
    """Load every tabular sheet into its own SQL table: the first keeps the file's name, the others add the sheet name.
    Values come from the formula-aware reader, so formula columns carry computed values."""
    if path.name.startswith("QoE_"):
        return
    stem = re.sub(r"[^a-z0-9]+", "_", re.sub(r"^\d+_", "", path.stem).lower()).strip("_")
    if stem[:1].isdigit():
        stem = "t_" + stem
    for k, sheet in enumerate(n for n in wb.sheets if n.strip().lower() != "schema_notes"):
        name = stem if k == 0 else f"{stem}__{re.sub(r'[^a-z0-9]+', '_', sheet.lower()).strip('_')}"
        _load_one_sheet(con, wb, sheet, name, doc_id, access)


def _load_one_sheet(con, wb: Workbook, sheet: str, name: str, doc_id: str, access: str) -> None:
    cells = [c for (sh, _), c in wb.cells.items() if sh == sheet]
    if not cells:
        return
    nrows, ncols = max(c.row for c in cells), max(c.col for c in cells)
    grid = [[None] * ncols for _ in range(nrows)]
    for c in cells:
        grid[c.row - 1][c.col - 1] = c.value
    raw = pd.DataFrame(grid)
    hdr_row = _header_row(raw)
    if hdr_row is None:
        return  # not a table (for example a form or a note); its cells are still indexed and searchable
    keep = [c for c in raw.columns if pd.notna(raw.iloc[hdr_row][c]) or raw.iloc[hdr_row + 1:][c].notna().any()]
    df = raw.iloc[hdr_row + 1:][keep].dropna(how="all").reset_index(drop=True)
    if len(keep) > 1:  # totals and section headings are layout, not records
        first_text = df.apply(lambda r: next((str(v) for v in r if isinstance(v, str)), ""), axis=1)
        df = df[~first_text.str.match(r"\s*(?:grand |sub-?)?total", case=False) & (df.notna().sum(axis=1) > 1)].reset_index(drop=True)
    if df.empty:
        return
    df.columns = _column_names(raw.iloc[hdr_row][keep])
    df = df.infer_objects()
    for c in df.columns:
        if c.endswith("_date"):
            df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
        elif df[c].dtype == object:
            num = pd.to_numeric(df[c], errors="coerce")
            if num.notna().sum() == df[c].notna().sum() and df[c].notna().any():
                df[c] = num
            else:
                df[c] = df[c].map(lambda v: None if v is None or v != v else str(v))
    top = " ".join(str(v) for r in range(hdr_row + 1) for v in raw.iloc[r] if isinstance(v, str))
    con.register("staging", df)
    con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM staging')
    con.unregister("staging")
    con.execute("INSERT INTO table_acl VALUES (?,?,?)", [name, doc_id, access])
    con.execute("INSERT INTO table_units VALUES (?,?)", [name, unit_scale(top)])


def _fill_formula_values(con, path: Path, doc_id: str, wb: Workbook) -> None:
    rows = []
    for (sheet, addr), c in wb.cells.items():
        v = c.value
        rows.append([doc_id, sheet, addr, c.row, c.col, None if v is None else str(v),
                     float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None,
                     c.formula, wb.label_for(sheet, addr)])
    df = pd.DataFrame(rows, columns=["doc_id", "sheet", "address", "row", "col", "value", "num", "formula", "label"])
    con.register("cells_df", df)
    con.execute("INSERT INTO cells SELECT * FROM cells_df")
    con.unregister("cells_df")
    for o in wb.overrides():
        con.execute("INSERT INTO overrides VALUES (?,?,?,?,?,?,?,?)",
                    [doc_id, o["sheet"], o["cell"], wb.label_for(o["sheet"], o["cell"]), float(o["typed_value"]),
                     o["expected_formula"], o["expected_value"], o["reason"]])


def _needs_rebuild(db: Path, files: list[Path]) -> bool:
    if not db.exists():
        return True
    m = db.stat().st_mtime
    marker = db.with_suffix(".files")
    listing = "\n".join(sorted(str(p) for p in files))
    if not marker.exists() or marker.read_text() != listing:  # a file was added or removed
        return True
    return any(p.stat().st_mtime > m for p in files) or Path(__file__).stat().st_mtime > m


HR_PATH = re.compile(r"employment[_ ]agreement|service[_ ]agreement|payroll|compensation|salar", re.I)


def build_vdr(force: bool = False) -> Path:
    s = get_settings()
    # The seller's data room, plus documents the seller sent later in answer to the Q&A tracker
    # (filed by the Librarian into the same folder structure under the uploads directory).
    roots = [(s.dataroom_dir, "data room"), (s.uploads_dir, "seller response")]
    found = [(p, root, origin) for root, origin in roots if root.exists()
             for p in sorted(root.rglob("*")) if p.is_file() and not p.name.startswith((".", "_deal_map", "~$"))]
    files = [p for p, _, _ in found]
    db = s.vdr_db
    with _lock:
        if not force and not _needs_rebuild(db, files):
            return db
        db.parent.mkdir(parents=True, exist_ok=True)
        tmp = db.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        con = duckdb.connect(str(tmp))
        con.execute(SCHEMA)
        try:
            for p, root, origin in found:
                rel = str(p.relative_to(root))
                top = rel.split("/")[0]
                doc_id = _doc_id(rel)
                access = "hr_restricted" if HR_PATH.search(rel) else "standard"
                blocks, pages, kind = [], None, p.suffix.lower().lstrip(".")
                if kind == "pdf":
                    blocks, pages = _parse_pdf(p, doc_id)
                elif kind == "docx":
                    blocks = _parse_docx(p)
                elif kind == "xlsx":
                    wb = Workbook(str(p))
                    first = [str(c.raw) for (sh, a), c in wb.cells.items() if c.row <= 2 and isinstance(c.raw, str)]
                    tag = " ".join(first).lower()
                    access = "hr_restricted" if "access: hr restricted" in tag else "clean_team" if "access: clean team" in tag else access
                    _fill_formula_values(con, p, doc_id, wb)
                    _load_sheet_table(con, p, doc_id, access, wb)
                    blocks = [{"kind": "paragraph", "page": None, "bbox": None, "section": wb.sheets[0],
                               "text": " ".join(first)[:600], "table_rows": None}]
                head = " ".join(b["text"] for b in [b for b in blocks if b["kind"] != "table"][:4])
                m = META.search(head)
                fam, ver = _family(p.name)
                vm = VERSION.search(head)
                cp = COUNTERPARTY.search(head)
                sup = SUPERSEDES.search(head)
                heads = [b for b in blocks if b["kind"] != "table"][:3]
                title = " ".join(b["text"] for b in heads[:2] if b["kind"] == "heading") if heads and heads[0]["kind"] == "heading" \
                    else p.stem.replace("_", " ")
                if "access: hr restricted" in head.lower():
                    access = "hr_restricted"
                elif "access: clean team" in head.lower():
                    access = "clean_team"
                con.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                    doc_id, rel, p.name, top, CATEGORY.get(top, "Other"), kind, fam,
                    int(vm.group(1)) if vm else ver, _norm_status(m.group("status") if m else None, p.name),
                    (m.group("status") or "").strip() if m else None, m.group("date") if m else None,
                    _short_party(cp.group(1)) if cp else None, title[:200], access,
                    hashlib.sha256(p.read_bytes()).hexdigest(), pages, sup.group(1).strip() if sup else None,
                    None, None, True, origin, None])
                for i, b in enumerate(blocks):
                    con.execute("INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?)", [
                        f"{doc_id}:{i}", doc_id, i, b["kind"], b.get("page"), json.dumps(b.get("bbox")),
                        b.get("section"), b["text"], json.dumps(b.get("table_rows"))])
            _link_versions(con)
            from app.llm import llm_available
            from app.vdr.mapper import build_map
            build_map(con, s.dataroom_dir, s.deal_work_dir, use_llm=llm_available())
        finally:
            con.close()
        tmp.replace(db)
        db.with_suffix(".files").write_text("\n".join(sorted(str(p) for p in files)))
    return db


def _link_versions(con) -> None:
    """Duplicates (same bytes) and version chains (same family, different version or date)."""
    docs = con.execute("SELECT doc_id, file, family, version, doc_date, sha256 FROM documents ORDER BY length(file), file").fetchall()
    seen: dict[str, str] = {}
    for doc_id, file, fam, ver, date, sha in docs:
        if sha in seen:
            con.execute("UPDATE documents SET duplicate_of=?, is_latest=false WHERE doc_id=?", [seen[sha], doc_id])
        else:
            seen[sha] = doc_id
    fams = con.execute("""SELECT family, list(doc_id ORDER BY COALESCE(version,0), doc_date) FROM documents
                          WHERE duplicate_of IS NULL GROUP BY 1 HAVING COUNT(*) > 1""").fetchall()
    for _, ids in fams:
        for older, newer in zip(ids, ids[1:]):
            con.execute("UPDATE documents SET superseded_by=?, is_latest=false WHERE doc_id=?", [newer, older])


def connect() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(build_vdr()), read_only=True)


def _short_party(s: str) -> str:
    """Counterparty name only: stop before the first sentence of body text that follows it."""
    s = re.split(r"\s+(?:Each|The|This|In|Licensed|Notice|Price|Renewal|Entities|Parties)\b", s.strip(), maxsplit=1)[0]
    return s.rstrip(". ")[:60]
