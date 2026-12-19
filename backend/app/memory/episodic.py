"""Episodic memory: dated records of what the team did and how it turned out.

Every review, question, seller round and upload is one episode with its goal,
start and end time, status, a one-line summary and a snapshot of the outcome.
Episodes are never cleared by a new run, so the team can say what changed since
the last review.
"""
from __future__ import annotations

import re

from app.memory.procedural import used
from app.memory.store import get_memory

REVIEW_AGENTS = ["librarian", "deal_lead", "financial", "legal", "commercial", "red_team", "guardrails", "judge", "memo"]


def start(deal_id: str, run_id: str, kind: str, goal: str) -> str:
    return get_memory().add_episode(deal_id, run_id, kind, goal)


def _documents() -> list[dict]:
    """The data room as it stood for this review: file, content hash and type, so the next review can say what is new."""
    try:
        from app.vdr.ingest import connect

        with connect() as con:
            rows = con.execute("SELECT file, path, sha256, doc_type FROM documents ORDER BY path").fetchall()
        return [{"file": f, "path": p, "sha": (h or "")[:16], "doc_type": t} for f, p, h, t in rows]
    except Exception:  # noqa: BLE001
        return []


def doc_changes(before: list[dict] | None, after: list[dict] | None) -> dict:
    """New, changed and removed documents between two reviews (matched by path, compared by content hash)."""
    if before is None or after is None:
        return {"new": [], "changed": [], "removed": []}
    a = {d["path"]: d for d in before}
    b = {d["path"]: d for d in after}
    return {"new": [b[p] for p in b if p not in a], "changed": [b[p] for p in b if p in a and a[p]["sha"] != b[p]["sha"]],
            "removed": [a[p] for p in a if p not in b]}


def snapshot(deal_id: str) -> dict:
    """The outcome of the deal's current analysis, small enough to keep forever."""
    mem = get_memory()
    fs = [f for f in mem.findings(deal_id) if f.get("status") not in ("rejected", "superseded")]
    memo = mem.memo(deal_id) or {}
    sev = {s: sum(1 for f in fs if f.get("severity") == s) for s in ("High", "Medium", "Low")}
    return {"score": memo.get("score"), "recommendation": memo.get("recommendation"), "severity": sev,
            "findings": [{"title": f["title"], "severity": f["severity"], "owner": f.get("owner"),
                          "check_id": f.get("check_id"),
                          "files": sorted({e.get("file") for e in f.get("evidence") or [] if e.get("file")})} for f in fs],
            "documents": _documents(),
            "discrepancies": len(mem.discrepancies(deal_id)),
            "open_questions": sum(1 for q in mem.questions(deal_id) if q["status"] in ("open", "reopened"))}


def finish_review(episode_id: str, deal_id: str, status: str, error: str | None = None) -> None:
    snap = snapshot(deal_id) if status == "complete" else {}
    if status == "complete":
        s = snap["severity"]
        summary = (f"Review complete: score {snap['score']}/100, {snap['recommendation']}; "
                   f"{s['High']} High, {s['Medium']} Medium, {s['Low']} Low findings.")
    else:
        summary = f"Review failed: {error or 'unknown error'}"[:300]
    if status == "complete":
        from app.agents import model_cache

        snap["model_reads"] = model_cache.stats(reset=True)
        prev = [e for e in get_memory().episodes(deal_id, "review") if e["status"] == "complete"
                and (e.get("details") or {}).get("documents") is not None]
        if prev:
            ch = doc_changes(prev[-1]["details"]["documents"], snap.get("documents"))
            snap["doc_changes"] = ch
            touched = {d["file"] for d in ch["new"] + ch["changed"]}
            if touched:
                summary += f" {len(ch['new'])} new and {len(ch['changed'])} changed documents since the last review."
            snap["findings_on_new_docs"] = [f["title"] for f in snap["findings"] if touched & set(f.get("files") or [])]
    get_memory().finish_episode(episode_id, status, summary, {**snap, "procedures": used(REVIEW_AGENTS)})
    _mirror(deal_id)


def finish(episode_id: str, status: str, summary: str, details: dict | None = None, agents: list[str] | None = None) -> None:
    mem = get_memory()
    mem.finish_episode(episode_id, status, summary[:500], {**(details or {}), "procedures": used(agents or [])})
    ep = next((e for e in mem._rows("SELECT deal_id FROM episodes WHERE episode_id=?", [episode_id])), None)
    if ep:
        _mirror(ep["deal_id"])


def _mirror(deal_id: str) -> None:
    from app.agents.trace import sync_memory_safe

    sync_memory_safe(deal_id)


def compare_reviews(deal_id: str) -> dict | None:
    """What changed between the last two completed reviews."""
    done = [e for e in get_memory().episodes(deal_id, "review") if e["status"] == "complete"]
    if len(done) < 2:
        return None
    a, b = done[-2]["details"] or {}, done[-1]["details"] or {}
    ta = {f["title"]: f for f in a.get("findings", [])}
    tb = {f["title"]: f for f in b.get("findings", [])}
    return {"previous": done[-2], "latest": done[-1],
            "score_change": (b.get("score") or 0) - (a.get("score") or 0) if a.get("score") is not None else None,
            "new": [tb[t] for t in tb if t not in ta], "gone": [ta[t] for t in ta if t not in tb],
            "docs": doc_changes(a.get("documents"), b.get("documents")),
            "findings_on_new_docs": b.get("findings_on_new_docs") or [], "model_reads": b.get("model_reads") or {}}


HISTORY = re.compile(r"\b(what changed|changed since|since (the )?(last|previous) (review|run)|last review|previous review|"
                     r"past (runs|reviews)|earlier (runs|reviews)|history of (the )?(review|run)s?|how many (times|reviews|runs))\b", re.I)


def answer_history(deal_id: str) -> str:
    eps = get_memory().episodes(deal_id)
    if not eps:
        return "There is no record of earlier runs for this deal yet."
    reviews = [e for e in eps if e["kind"] == "review"]
    lines = [f"I have {len(eps)} recorded episodes for this deal, including {len(reviews)} full reviews.", ""]
    for e in reviews[-5:]:
        lines.append(f"- **{str(e['started_at'])[:16].replace('T', ' ')} UTC**: {e['summary'] or e['status']}")
    cmp = compare_reviews(deal_id)
    if cmp:
        lines += ["", "**Since the previous review:**"]
        if cmp["score_change"] is not None:
            lines.append(f"- Score moved by {cmp['score_change']:+d} points.")
        lines.append(f"- {len(cmp['new'])} new findings" + (": " + "; ".join(f["title"] for f in cmp["new"][:5]) if cmp["new"] else "."))
        lines.append(f"- {len(cmp['gone'])} findings no longer raised" + (": " + "; ".join(f["title"] for f in cmp["gone"][:5]) if cmp["gone"] else "."))
        dc = cmp["docs"]
        if dc["new"] or dc["changed"] or dc["removed"]:
            lines.append(f"- Documents: {len(dc['new'])} new, {len(dc['changed'])} changed, {len(dc['removed'])} removed"
                         + (": " + "; ".join(d["file"] for d in (dc["new"] + dc["changed"])[:5]) if dc["new"] or dc["changed"] else "."))
    elif len(reviews) < 2:
        lines += ["", "Run the review again after new documents or seller answers arrive and I can tell you what changed."]
    return "\n".join(lines)
