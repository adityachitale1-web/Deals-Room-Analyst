"""Guardrails: the gate between the Red Team and the Deal Lead.

Not an agent with opinions, a set of hard rules every finding must pass
before a person sees it:

  1. Pinpoint citations. Every evidence item must point at a file plus a
     page, sheet and cell range, or a SQL query with its source tables,
     or a deterministic calculation with its formula. A finding with no
     citable evidence is withheld.
  2. Reproducibility. Every SQL query is re-run and must return the same
     rows; every calculation is recomputed from its inputs.
  3. Versions. A citation to a superseded or duplicate document is flagged
     unless the finding is explicitly about versions.
  4. Quote fidelity. Every quote is matched against the cited document; a close match passes
     only if its figures and negations are intact. Quotes that fail are removed; a finding left
     without a citable source is withheld. Model-written claims must use only figures that
     appear in their evidence.
  5. Confidence. Scored from the number and independence of sources and
     the outcome of the Red Team's challenges.
"""
from __future__ import annotations

from app.agents.context import emit, pace
from app.agents.trace import finding_node
from app.agents.verify import claim_numbers, clear_cache, quote_check
from app.graphdb.store import get_graph
from app.memory.store import get_memory
from app.tools import calc as calc_mod
from app.tools.sql import SQLError, run_sql
from app.vdr.ingest import connect

AGENT = "guardrails"


def _cited(e: dict) -> bool:
    t = e.get("type")
    if t == "sql":
        return bool(e.get("sql")) and bool(e.get("sources"))
    if t == "calc":
        return bool(e.get("formula"))
    if t == "cells":
        return bool(e.get("file") and e.get("sheet") and e.get("range"))
    if t in ("doc", "search"):
        return bool(e.get("file") and (e.get("page") or e.get("section")))
    if t in ("meeting", "compare", "graph", "follow_up", "gap", "rule"):
        return True
    return bool(e.get("file"))


def _reproduces(e: dict) -> bool:
    try:
        res = run_sql(e["sql"], limit=max(len(e.get("rows") or []), 10))
    except (SQLError, PermissionError):
        return False
    key = lambda r: [str(v) for v in r]  # noqa: E731
    n = len(e.get("rows") or [])
    return sorted(res["rows"][:n], key=key) == sorted(e.get("rows") or [], key=key)


def _recomputes(e: dict) -> bool:
    try:
        again = calc_mod.recompute(e)
    except Exception:  # noqa: BLE001
        return False
    return abs(float(again["result"]) - float(e["result"])) < 1e-6


def _stale_files() -> set[str]:
    with connect() as con:
        return {r[0] for r in con.execute("SELECT file FROM documents WHERE NOT is_latest OR duplicate_of IS NOT NULL").fetchall()}


def _confidence(f: dict, contradicted: bool, reproduced: bool, unresolved: bool) -> float:
    files = {e.get("file") for e in f["evidence"] if e.get("file")}
    kinds = {e.get("type") for e in f["evidence"] if e.get("type") in ("sql", "doc", "search", "cells", "meeting", "graph")}
    c = 0.55 + 0.07 * min(len(files) - 1, 3) + 0.06 * max(len(kinds) - 1, 0)
    c += 0.1 if reproduced else 0
    c += 0.07 if contradicted else 0
    c -= 0.15 if unresolved else 0
    return round(max(0.3, min(c, 0.97)), 2)


def check(deal_id: str, run_id: str) -> dict:
    mem = get_memory()
    todo = [f for f in mem.findings(deal_id) if f["run_id"] == run_id and f["status"] == "open"]
    emit("agent_status", AGENT, status="working", detail=f"Checking citations and re-running numbers for {len(todo)} findings")
    debates = mem.debates(deal_id)
    stale = _stale_files()
    counts = {"passed": 0, "withheld": 0, "warnings": 0}
    clear_cache()
    for f in todo:
        pace()
        ev = f["evidence"]
        checked = [(e, quote_check(e)) for e in ev]
        bad_quotes = [(e, c) for e, c in checked if not c["ok"]]
        close = sum(1 for _, c in checked if c["ok"] and c["how"] == "close")
        verbatim = sum(1 for _, c in checked if c["how"] == "verbatim")
        if bad_quotes:
            ev = [e for e, c in checked if c["ok"]]
            f = mem.update_finding(f["finding_id"], evidence=ev)
        model_written = str(f["check_id"]).startswith(("READ", "ADHOC"))
        loose = claim_numbers(f) if model_written else []
        uncited = [e for e in ev if not _cited(e)]
        sql_ev = [e for e in ev if e.get("type") == "sql"]
        calc_ev = [e for e in ev if e.get("type") == "calc"]
        reproduced = all(_reproduces(e) for e in sql_ev) and all(_recomputes(e) for e in calc_ev)
        old = sorted({e["file"] for e in ev if e.get("file") in stale and e.get("type") != "compare"})
        if old and f["check_id"] in ("L-SPA", "F-QOE-OVERRIDE"):
            old = []  # the version finding cites old drafts on purpose
        contradicted = any(d["finding_id"] == f["finding_id"] and d["kind"] == "contradiction" for d in debates)
        unresolved = any(d["finding_id"] == f["finding_id"] and d["kind"] == "weak_evidence" and
                         (d["outcome"] or "").startswith("unresolved") for d in debates)
        conf = _confidence(f, contradicted, reproduced and bool(sql_ev or calc_ev), unresolved)
        notes = []
        if bad_quotes and (not ev or len(uncited) == len(ev)):
            status, reason = "withheld", ("Quote check failed: " + "; ".join(c["detail"] for _, c in bad_quotes[:2])
                                          + ". Withheld rather than shown with a source that does not say this.")
        elif not ev or len(uncited) == len(ev):
            status, reason = "withheld", "No citable evidence: withheld rather than shown without a source."
        elif loose:
            status, reason = "withheld", (f"The claim uses figures ({', '.join(loose[:4])}) that are not in any cited "
                                          "source or calculation.")
        elif (sql_ev or calc_ev) and not reproduced:
            status, reason = "withheld", "A query or calculation did not reproduce on re-run."
        else:
            status = "verified"
            if sql_ev:
                notes.append(f"{len(sql_ev)} queries re-run and reproduced")
            if calc_ev:
                notes.append(f"{len(calc_ev)} calculations recomputed")
            n_cite = len([e for e in ev if e.get("file")])
            if n_cite:
                notes.append(f"{n_cite} pinpoint citations")
            if verbatim or close:
                notes.append(f"{verbatim + close} quotes matched to the source" + (f" ({close} close, figures intact)" if close else ""))
            if bad_quotes:
                notes.append(f"{len(bad_quotes)} quotes removed (did not match the source)")
            if contradicted:
                notes.append("held up against the seller's own statements")
            if old:
                notes.append(f"warning: cites a superseded or duplicate file ({', '.join(old)})")
                counts["warnings"] += 1
            reason = "; ".join(notes).capitalize() + "." if notes else "Checked."
        if f["kind"] == "gap":
            status, reason = "verified", "Explicit gap: not found in the data room."
        upd = mem.update_finding(f["finding_id"], status=status, status_reason=reason, confidence=conf)
        finding_node(deal_id, upd)
        counts["passed" if status == "verified" else "withheld"] += 1
        emit("verdict", AGENT, finding=upd, action="keep" if status == "verified" else "withhold")
    get_graph().flush()
    emit("agent_status", AGENT, status="done",
         detail=f"{counts['passed']} passed, {counts['withheld']} withheld, {counts['warnings']} version warnings")
    return counts
