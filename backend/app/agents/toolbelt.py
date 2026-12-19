"""Every tool an agent calls goes through the ToolBelt, which:

  - enforces the caller's role (permissions at retrieval time),
  - records the call in the hash-chained audit log, and
  - adds a ToolCall node to the context graph with READ edges to the
    document versions it touched.

The current ToolBelt lives in a context variable, so playbook checks can call
`ev_sql(...)`, `ev_doc(...)`, `ev_cells(...)` and `calc(...)` without passing
it around, and every number still ends up traceable.
"""
from __future__ import annotations

import contextvars
import hashlib
from functools import lru_cache

from app.config import deal_cache
from typing import Any

from app.graphdb.store import get_graph
from app.memory.store import get_memory, new_id
from app.tools import calc as calc_mod
from app.tools.cells import read_cells
from app.tools.sql import run_sql
from app.vdr import retrieval
from app.vdr.acl import DEFAULT_ROLE

_belt: contextvars.ContextVar["ToolBelt | None"] = contextvars.ContextVar("belt", default=None)


@deal_cache(maxsize=16)
def _paths() -> dict[str, str]:
    from app.vdr.ingest import connect

    with connect() as con:
        return {f: p for f, p in con.execute("SELECT file, path FROM documents").fetchall()}


def doc_node(deal_id: str, file: str, path: str | None = None, **props) -> str:
    """One Document node per data-room file, keyed by its path in the room."""
    path = _paths().get(file) or path or file
    key = hashlib.sha1(path.encode()).hexdigest()[:10]
    return get_graph().node(deal_id, "Document", key, name=file, path=path, **props)


class ToolBelt:
    def __init__(self, deal_id: str, run_id: str, agent: str, task_uid: str | None = None, role: str = DEFAULT_ROLE):
        self.deal_id, self.run_id, self.agent, self.role, self.task_uid = deal_id, run_id, agent, role, task_uid
        self.last_call: str | None = None
        self.calls: list[str] = []

    def __enter__(self):
        self._tok = _belt.set(self)
        return self

    def __exit__(self, *exc):
        _belt.reset(self._tok)  # graph writes are flushed once per agent step, not per tool call

    def _log(self, tool: str, inputs: dict, outputs: dict, docs: list[dict]) -> str:
        entry = get_memory().append_audit(self.deal_id, self.run_id, self.agent, tool, inputs, outputs,
                                          [{"file": d.get("file"), "path": d.get("path"), "status": d.get("status"),
                                            "version": d.get("version")} for d in docs])
        g = get_graph()
        uid = g.node(self.deal_id, "ToolCall", new_id("call"), name=f"{self.agent}: {tool}", tool=tool, agent=self.agent,
                     audit_seq=entry["seq"], audit_hash=entry["hash"][:16], summary=str(inputs)[:300])
        if self.task_uid:
            g.edge(self.task_uid, "CALLED", uid)
        for d in docs:
            if d.get("file"):
                g.edge(uid, "READ", doc_node(self.deal_id, d["file"], d.get("path")), status=d.get("status") or "")
        self.last_call = uid
        self.calls.append(uid)
        return uid

    # --------------------------------------------------------------- tools
    def sql(self, sql: str, limit: int = 200) -> dict:
        res = run_sql(sql, limit=limit, role=self.role)
        res["call_uid"] = self._log("sql", {"sql": " ".join(sql.split())}, {"rows": res["row_count"]}, res["sources"])
        return res

    def search(self, query: str, **kw) -> dict:
        res = retrieval.search(query, role=self.role, **kw)
        res["call_uid"] = self._log("search", {"query": query, **{k: v for k, v in kw.items() if v}},
                                    {"found": res["found"], "hits": len(res["results"])}, res["results"])
        return res

    def find(self, file: str, pattern: str) -> dict | None:
        hit = retrieval.find_sentence(file, pattern, role=self.role)
        self._log("find", {"file": file, "pattern": pattern}, {"found": bool(hit)}, [hit] if hit else [])
        return hit

    def cells(self, file: str, sheet: str, rng: str) -> dict:
        res = read_cells(file, sheet, rng, role=self.role)
        res["call_uid"] = self._log("read_cells", {"file": file, "sheet": sheet, "range": rng},
                                    {"cells": len(res["cells"])}, [res["citation"]])
        return res

    def calc(self, name: str, **kwargs: Any) -> dict:
        res = calc_mod.calc(name, **kwargs)
        self._log("calc", {"name": name, **{k: v for k, v in kwargs.items() if k != "items"}},
                  {"result": res["result"]}, [])
        return res


def belt() -> ToolBelt:
    b = _belt.get()
    if b is None:  # outside a run (e.g. a quick script): an unlogged belt
        b = ToolBelt("adhoc", "adhoc", "system")
    return b


# ------------------------------------------------------------------ evidence helpers used by the playbook

def ev_sql(sql: str, note: str, limit: int = 10) -> dict:
    res = belt().sql(sql, limit=limit)
    return {"type": "sql", "note": note, "sql": " ".join(sql.split()), "columns": res["columns"], "rows": res["rows"],
            "sources": [{"file": s["file"], "path": s["path"], "table": s["table"], "access": s["access"]} for s in res["sources"]]}


def ev_doc(file: str, pattern: str, note: str) -> dict | None:
    hit = belt().find(file, pattern)
    return {**hit, "note": note} if hit else None


def ev_search(query: str, note: str, **kw) -> dict | None:
    res = belt().search(query, k=1, **kw)
    if not res["found"]:
        return None
    return {**res["results"][0], "note": note}


def ev_cells(file: str, sheet: str, rng: str, note: str) -> dict:
    res = belt().cells(file, sheet, rng)
    return {**res["citation"], "note": note, "cells": res["cells"]}


def calc(name: str, **kwargs) -> dict:
    return belt().calc(name, **kwargs)


def records(sql: str) -> list[dict]:
    res = belt().sql(sql)
    return [dict(zip(res["columns"], r)) for r in res["rows"]]


def scalar(sql: str):
    res = belt().sql(sql, limit=1)
    return res["rows"][0][0] if res["rows"] else None
