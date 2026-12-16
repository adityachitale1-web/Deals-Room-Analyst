"""Read-only SQL over the data room. Every finding keeps the SQL that produced
its numbers, so the Verifier can re-run it and the UI can show it."""
from __future__ import annotations

import datetime as dt
import decimal
import re

from app.data.dataroom import connect

_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|copy|pragma|install|load|export)\b", re.I)


class SQLError(ValueError):
    pass


def _jsonable(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, float):
        return round(v, 4)
    return v


def run_sql(sql: str, limit: int = 200) -> dict:
    """Run a single SELECT/WITH statement. Returns {columns, rows, row_count}."""
    stmt = sql.strip().rstrip(";")
    if ";" in stmt or not re.match(r"^\s*(select|with)\b", stmt, re.I) or _FORBIDDEN.search(stmt):
        raise SQLError("Only a single read-only SELECT statement is allowed.")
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
    }


def scalar(sql: str):
    res = run_sql(sql, limit=1)
    return res["rows"][0][0] if res["rows"] else None


def records(sql: str, limit: int = 200) -> list[dict]:
    res = run_sql(sql, limit)
    return [dict(zip(res["columns"], r)) for r in res["rows"]]
