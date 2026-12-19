"""Read-only SQL over the data room's tabular files, with table-level permissions.

Every result carries the source documents it read, so a number in a finding
can always be traced back to the file (and the Verifier can re-run it).
"""
from __future__ import annotations

import datetime as dt
import decimal
import re
from functools import lru_cache

from app.config import deal_cache

from app.vdr.acl import DEFAULT_ROLE, allowed
from app.vdr.ingest import connect

_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|copy|pragma|install|load|export)\b", re.I)


class SQLError(ValueError):
    pass


class PermissionDenied(SQLError, PermissionError):
    pass


def _jsonable(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, float):
        return round(v, 4)
    return v


@deal_cache(maxsize=16)
def table_sources() -> dict[str, dict]:
    with connect() as con:
        rows = con.execute("""SELECT a.table_name, a.doc_id, a.access, d.file, d.path FROM table_acl a
                              JOIN documents d USING (doc_id)""").fetchall()
    return {t: {"doc_id": d, "access": a, "file": f, "path": p} for t, d, a, f, p in rows}


def tables_in(sql: str) -> list[str]:
    words = set(re.findall(r"[a-z_][a-z0-9_]*", sql.lower()))
    return sorted(t for t in table_sources() if t in words)


def run_sql(sql: str, limit: int = 200, role: str = DEFAULT_ROLE) -> dict:
    """Run one read-only SELECT. Returns {columns, rows, row_count, sources}."""
    stmt = sql.strip().rstrip(";")
    if ";" in stmt or not re.match(r"^\s*(select|with)\b", stmt, re.I) or _FORBIDDEN.search(stmt):
        raise SQLError("Only a single read-only SELECT statement is allowed.")
    used = tables_in(stmt)
    blocked = [t for t in used if not allowed(role, table_sources()[t]["access"])]
    if blocked:
        raise PermissionDenied(f"Restricted for role '{role}': {', '.join(blocked)}")
    with connect() as con:
        try:
            cur = con.execute(stmt)
        except Exception as e:  # noqa: BLE001
            raise SQLError(str(e)) from e
        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(limit)
    return {
        "columns": cols,
        "rows": [[_jsonable(v) for v in r] for r in rows],
        "row_count": len(rows),
        "sources": [{"table": t, **table_sources()[t]} for t in used],
    }


def scalar(sql: str, role: str = DEFAULT_ROLE):
    res = run_sql(sql, limit=1, role=role)
    return res["rows"][0][0] if res["rows"] else None


def records(sql: str, limit: int = 200, role: str = DEFAULT_ROLE) -> list[dict]:
    res = run_sql(sql, limit, role=role)
    return [dict(zip(res["columns"], r)) for r in res["rows"]]


def schema_text(role: str = DEFAULT_ROLE) -> str:
    with connect() as con:
        out = []
        for t, src in sorted(table_sources().items()):
            if not allowed(role, src["access"]):
                continue
            cols = [r[0] for r in con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name=? ORDER BY ordinal_position", [t]).fetchall()]
            out.append(f"{t}({', '.join(cols)})  -- from {src['file']}")
    return "\n".join(out)
