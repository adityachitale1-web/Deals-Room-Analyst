"""Open reading pass: a specialist reads its documents and reports issues no playbook check covers.

The playbook checks stay as the floor. On top of them each specialist reads every relevant
document in its own domain, in page-ordered pieces, and the model reports material findings
with verbatim quotes. Map, merge, resolve:

  map      each piece (about 9,000 characters, one block of overlap) is read on its own,
           with the titles the playbook already produced so the model looks for something new
  merge    quotes are checked against the source as they arrive (unsupported quotes are dropped,
           and a finding with no supported quote is dropped); findings from different pieces
           that describe the same issue are merged, keeping the highest severity and all quotes
  resolve  where merged pieces disagree on severity, one more model call settles it

Every document read is logged through the ToolBelt (audit trail, context graph READ edges),
and the drafts then go through the Red Team, the Guardrails and the Judge like any other finding.
Needs a model; offline the pass is skipped and the playbook alone runs.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

from app.memory.procedural import sop
from app.agents.context import emit
from app.agents.playbook import OWNERS
from app.agents.toolbelt import belt
from app.agents.verify import quote_check
from app.llm import ask_json, llm_available
from app.rules import deal
from app.vdr.acl import allowed
from app.vdr.ingest import connect
from app.vdr.retrieval import tokenize

CHECK_ID = "READ"
TITLE = "Read every {domain} document for issues the checklist does not cover"
DOMAIN = {"financial": "financial and tax", "legal": "legal, HR and regulatory", "commercial": "commercial"}
# Which documents each specialist reads, by the Librarian's document type, then by folder category.
TYPES = {
    # disjoint, so two specialists never report the same passage
    "financial": {"audited_accounts", "management_accounts", "tax_paper", "gratuity_schedule", "insurance", "board_minutes"},
    "legal": {"spa", "customer_contract", "supplier_contract", "lease", "debt_agreement", "licence", "employment_agreement",
              "regulator_notice", "litigation_summary", "shareholder_loan", "nda"},
    "commercial": {"cim", "market_benchmarks"},
}
CATEGORIES = {"financial": {"Financials", "Tax"}, "legal": {"Legal", "HR", "Corporate"}, "commercial": {"Commercial"}}
CHUNK = 9000
MAX_PIECES = 14       # per specialist per run, to bound cost and time
WORKERS = 4


def _docs(owner: str, role: str) -> list[dict]:
    with connect() as con:
        rows = con.execute("""SELECT d.file, d.path, d.doc_type, d.category, d.access, d.status, d.version,
                                     b.block_id, b.page, b.kind, b.text
                              FROM documents d JOIN blocks b USING (doc_id)
                              WHERE d.is_latest AND d.duplicate_of IS NULL AND d.kind <> 'spreadsheet'
                              ORDER BY d.file, b.seq""").fetchall()
    docs: dict[str, dict] = {}
    for file, path, dtype, cat, access, status, version, bid, page, kind, text in rows:
        if not (dtype in TYPES[owner] or (not dtype and cat in CATEGORIES[owner])):
            continue
        if not allowed(role, access):
            continue
        d = docs.setdefault(file, {"file": file, "path": path, "doc_type": dtype, "status": status, "version": version,
                                   "blocks": []})
        d["blocks"].append({"id": bid, "page": page, "kind": kind, "text": text or ""})
    rank = {t: i for i, t in enumerate(sorted(TYPES[owner]))}
    return sorted(docs.values(), key=lambda d: (rank.get(d["doc_type"], 99), d["file"]))


def _pieces(docs: list[dict]) -> list[dict]:
    out = []
    for d in docs:
        cur, size = [], 0
        for b in d["blocks"]:
            if cur and size + len(b["text"]) > CHUNK:
                out.append({"doc": d, "blocks": cur})
                cur, size = [cur[-1]], len(cur[-1]["text"])  # one block of overlap
            cur.append(b)
            size += len(b["text"])
        if cur:
            out.append({"doc": d, "blocks": cur})
    return out


def _render(p: dict) -> str:
    lines = [f"FILE: {p['doc']['file']}"]
    for b in p["blocks"]:
        lines.append(f"[{b['id']} | page {b['page'] or '-'}] {b['text']}")
    return "\n".join(lines)


def _context_line() -> str:
    """Deal-type, sector and country context from the packs: what to measure and what trouble looks like."""
    d = deal()
    parts = []
    if d.get("kpis"):
        parts.append("Metrics that matter for this kind of deal: " + "; ".join(d["kpis"][:14]) + ".")
    if d.get("red_flags"):
        parts.append("Typical red flags to watch for: " + "; ".join(d["red_flags"][:14]) + ".")
    return (" ".join(parts) + "\n") if parts else ""


def _system(owner: str, known: list[str]) -> str:
    d = deal()
    return sop(owner) + (
        f"You are the {OWNERS[owner]} on a {d['pack_names']['deal_type'].lower()} due-diligence team "
        f"({d['pack_names'].get('jurisdiction') or 'no country rules'}; money in {d['currency']}). Read the document "
        "excerpt and report MATERIAL issues a buyer must know: risks that could change price, structure or the decision, "
        "and important strengths. Ignore boilerplate. The checklist already covers these topics, so do not repeat them: "
        + json.dumps(known[:40]) + ".\n"
        + _context_line() +
        "Rules: every finding needs at least one quote copied EXACTLY from the excerpt (verbatim, 10 to 60 words) with "
        "the block id it came from. Use only numbers that appear in your quotes and do no arithmetic. If nothing is "
        "material, return an empty list. severity is High, Medium or Low; kind is risk, strength or observation.\n"
        'Return {"findings":[{"title":"...","severity":"...","kind":"...","claim":"one or two sentences",'
        '"so_what":"why it matters and what to do","quotes":[{"block":"<block id>","quote":"<exact text>"}]}]}')


def _map(owner: str, piece: dict, system: str) -> tuple[list[dict], int]:
    from app.agents import model_cache

    text = _render(piece)
    k = model_cache.key("read", owner, text)
    out = model_cache.get("read", k)
    if out is None:  # only new or changed text goes to the model; unchanged pieces reuse the earlier reading
        out = ask_json(system, text) or {}
        if out:
            model_cache.put("read", k, out)
    blocks = {b["id"]: b for b in piece["blocks"]}
    found, lost = [], 0
    for f in (out.get("findings") or [])[:6]:
        if not isinstance(f, dict) or not f.get("title"):
            continue
        ev, dropped = [], 0
        for q in (f.get("quotes") or [])[:4]:
            b = blocks.get(str(q.get("block", "")).strip("[] ")) or (piece["blocks"][0] if len(blocks) == 1 else None)
            text = str(q.get("quote") or "").strip()
            if not text:
                continue
            if b is None:  # model gave no usable block id: find the block that contains the quote
                b = next((x for x in piece["blocks"] if text[:60].lower() in x["text"].lower()), None)
            if b is None:
                dropped += 1
                continue
            e = {"type": "doc", "file": piece["doc"]["file"], "path": piece["doc"]["path"], "page": b["page"],
                 "block_id": b["id"], "kind": b["kind"], "status": piece["doc"]["status"],
                 "version": piece["doc"]["version"], "quote": text[:500], "note": "Quoted by the reading pass"}
            if quote_check(e)["ok"]:
                ev.append(e)
            else:
                dropped += 1
        lost += dropped
        if not ev:
            continue
        found.append({"title": str(f["title"])[:160],
                      "severity": f.get("severity") if f.get("severity") in ("High", "Medium", "Low") else "Medium",
                      "kind": f.get("kind") if f.get("kind") in ("risk", "strength", "observation") else "risk",
                      "claim": str(f.get("claim") or "")[:800], "so_what": str(f.get("so_what") or "")[:600],
                      "evidence": ev, "dropped_quotes": dropped, "pieces": 1})
    return found, lost


def _similar(a: dict, b: dict) -> bool:
    ta, tb = set(tokenize(a["title"])), set(tokenize(b["title"]))
    j = len(ta & tb) / max(1, len(ta | tb))
    qa = {(e["file"], e.get("block_id")) for e in a["evidence"]}
    qb = {(e["file"], e.get("block_id")) for e in b["evidence"]}
    return j >= 0.5 or (j >= 0.3 and bool(qa & qb))


SEV = {"High": 3, "Medium": 2, "Low": 1}


def _merge(found: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for f in found:
        m = next((x for x in merged if _similar(x, f)), None)
        if not m:
            merged.append({**f, "severities": {f["severity"]}})
            continue
        seen = {(e["file"], e.get("block_id"), e["quote"]) for e in m["evidence"]}
        m["evidence"] += [e for e in f["evidence"] if (e["file"], e.get("block_id"), e["quote"]) not in seen]
        m["severities"].add(f["severity"])
        m["pieces"] += 1
        m["dropped_quotes"] += f["dropped_quotes"]
        if SEV[f["severity"]] > SEV[m["severity"]]:
            m.update(severity=f["severity"], claim=f["claim"] or m["claim"], so_what=f["so_what"] or m["so_what"])
    return merged


def _resolve(owner: str, f: dict) -> None:
    """Pieces disagreed on severity: one model call settles it from the combined quotes."""
    out = ask_json(
        sop(owner) + f"You are the {OWNERS[owner]}. Different parts of the data room were read separately and rated this issue "
        f"differently ({', '.join(sorted(f['severities']))}). Using only the quotes, decide the right severity.",
        json.dumps({"title": f["title"], "claim": f["claim"], "quotes": [e["quote"] for e in f["evidence"]]})
        + '\nReturn {"severity":"High|Medium|Low","why":"..."}')
    if out and out.get("severity") in SEV:
        f["severity"] = out["severity"]
        f["resolved"] = out.get("why") or "Severity settled across pieces"


def read_domain(owner: str, known_titles: list[str], role: str) -> tuple[list[dict], dict]:
    """Returns (drafts, stats). Drafts look like playbook drafts (title, claim, so_what, severity, kind, evidence)."""
    if not llm_available():
        return [], {"skipped": "no model key: the reading pass needs a model, so only the playbook ran"}
    docs = _docs(owner, role)
    pieces = _pieces(docs)[:MAX_PIECES]
    b = belt()
    for d in docs:  # one audited read per document, so the audit trail and the graph show what was read
        if any(p["doc"] is d for p in pieces):
            b._log("read_document", {"file": d["file"], "purpose": "open reading pass"},
                   {"blocks": len(d["blocks"])}, [{"file": d["file"], "path": d["path"], "status": d["status"],
                                                   "version": d["version"]}])
    system = _system(owner, known_titles)
    emit("reading", owner, documents=len({p["doc"]["file"] for p in pieces}), pieces=len(pieces))
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        mapped = list(ex.map(lambda p: _map(owner, p, system), pieces))
    found = [f for fs, _ in mapped for f in fs]
    lost = sum(n for _, n in mapped)
    merged = _merge(found)
    known = [set(tokenize(t)) for t in known_titles]
    drafts = []
    for f in merged:
        tf = set(tokenize(f["title"]))
        if any(len(tf & k) / max(1, len(tf | k)) >= 0.5 for k in known):
            continue  # the checklist already has it
        if len(f["severities"]) > 1:
            _resolve(owner, f)
        files = sorted({e["file"] for e in f["evidence"]})
        drafts.append({"title": f["title"], "severity": f["severity"], "kind": f["kind"], "claim": f["claim"],
                       "so_what": f["so_what"], "evidence": f["evidence"],
                       "metric": {"source": "reading pass", "pieces": f["pieces"], "files": files,
                                  "dropped_quotes": f["dropped_quotes"], "resolved": f.get("resolved")}})
    stats = {"documents": len(docs), "pieces": len(pieces), "raw": len(found), "merged": len(merged),
             "new": len(drafts), "dropped_quotes": lost}
    return drafts, stats


def is_reading_item(w: dict) -> bool:
    return (w.get("check_id") or "") == CHECK_ID or bool(re.match(r"^Read every .* document", w.get("title") or ""))
