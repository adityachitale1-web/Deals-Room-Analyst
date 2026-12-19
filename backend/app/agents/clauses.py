"""Contract clause extraction into the knowledge graph (Legal & Contract Risk agent).

For every latest contract in the room, the agent extracts the clauses a buyer prices:
change of control (with its effect), assignment, termination for convenience, liability cap,
uncapped indemnity, exclusivity, most-favoured-customer pricing, auto-renewal, governing law
and term. Each clause gets a verified quote and a page.

With a model, the contract is read in pieces and each clause is extracted to a fixed schema
(present / effect / detail / quote); a clause found in any piece counts as present. Without a
model, sentence patterns do the same job, so the graph is built either way.

Quotes go through the same fidelity check as findings; a clause whose quote does not match the
source is kept in the register as "unverified" and is not written to the graph.

Graph:  (Customer|Counterparty)-[:PARTY_TO]->(Contract)-[:CONTAINS]->(Clause {clause_type, effect,
        detail, text, citation, verified, extracted_by})
Register: <deal work dir>/clauses.json, shown in the dashboards.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.memory.procedural import sop
from app.agents.context import emit
from app.agents.toolbelt import belt, doc_node
from app.agents.verify import quote_check
from app.config import get_settings
from app.graphdb.store import get_graph
from app.llm import ask_json, llm_available
from app.vdr.acl import allowed
from app.vdr.ingest import connect

CHECK_ID = "L-CLAUSES"
TITLE = "Extract key clauses from every contract into the knowledge graph"
CONTRACTS = ["customer_contract", "supplier_contract", "lease", "debt_agreement", "shareholder_loan",
             "employment_agreement", "licence", "spa"]

# clause type -> (label, sentence pattern for the offline extractor)
TYPES: dict[str, tuple[str, str]] = {
    "change_of_control": ("Change of control", r"change (?:of|in) control"),
    "assignment": ("Assignment", r"\bassign(?:ment|ed|s)?\b.{0,80}\b(?:consent|without|not)\b|\bnot\b.{0,40}\bassign"),
    "termination_convenience": ("Termination for convenience",
                                r"terminat\w+ .{0,60}(?:for convenience|for any reason|without cause|at any time)"),
    "liability_cap": ("Liability cap", r"(?:aggregate|total) liability.{0,120}(?:shall not exceed|limited to|capped)|"
                                       r"liability .{0,60}(?:shall not exceed|is limited to|capped at)"),
    "uncapped_indemnity": ("Uncapped indemnity", r"uncapped|not subject to any (?:limitation|cap)|unlimited liability"),
    "exclusivity": ("Exclusivity", r"exclusiv(?!e jurisdiction)|shall not (?:provide|supply|sell|license)\b.{0,60}\b(?:to )?any competitor|"
                                   r"not (?:to )?(?:provide|supply|sell) .{0,60}competitors? of the customer|"
                                   r"(?:purchas|buy|sourc|procur|obtain|order)\w*\b.{0,80}\b(?:solely|exclusively) from|sole (?:and exclusive )?(?:supplier|provider|source)"),
    "mfn": ("Most-favoured-customer pricing", r"most favou?red|no less favou?rable"),
    "auto_renewal": ("Auto-renewal", r"renew(?:s|ed)? automatically|automatically renew|auto-renew"),
    "governing_law": ("Governing law", r"govern(?:ed|ing) (?:by )?(?:the )?laws?"),
    "term": ("Term and expiry", r"\b(?:initial )?term of\b|\bexpir(?:es|y)\b|\bcommenc\w+ on\b"),
}
EFFECTS = [("payment to an executive", r"bonus|severance|accelerated vesting|\bvest"), ("termination right", r"terminat"), ("consent required", r"consent|approv"),
           ("repayment or acceleration", r"repay|prepay|accelerat|due and payable|event of default"),
           ("price change", r"price|rate|fee"), ("notice only", r"notif|notice")]
CHUNK = 12000


def _effect(text: str) -> str:
    t = text.lower()
    return next((name for name, rx in EFFECTS if re.search(rx, t)), "other")


def _contracts(role: str) -> list[dict]:
    with connect() as con:
        rows = con.execute(f"""SELECT d.file, d.path, d.doc_type, d.counterparty, d.access, d.status, d.version,
                                      b.block_id, b.page, b.kind, b.text
                               FROM documents d JOIN blocks b USING (doc_id)
                               WHERE d.is_latest AND d.duplicate_of IS NULL
                                 AND d.doc_type IN ({','.join('?' * len(CONTRACTS))})
                               ORDER BY d.file, b.seq""", CONTRACTS).fetchall()
    out: dict[str, dict] = {}
    for file, path, dtype, party, access, status, version, bid, page, kind, text in rows:
        if not allowed(role, access):
            continue
        d = out.setdefault(file, {"file": file, "path": path, "doc_type": dtype, "counterparty": party,
                                  "status": status, "version": version, "blocks": []})
        d["blocks"].append({"id": bid, "page": page, "kind": kind, "text": text or ""})
    return list(out.values())


def _sentences(b: dict) -> list[str]:
    return b["text"].split("\n") if b["kind"] == "table" else re.split(r"(?<=[.;!?])\s+", b["text"])


def _offline(d: dict) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for b in d["blocks"]:
        for s in _sentences(b):
            s = s.strip()
            if len(s) < 40 or not re.search(r"\b(shall|may|will|must|is|are|has|have|terminat\w*|renew\w*|govern\w*)\b", s, re.I):
                continue  # headings and fragments are not clauses
            for t, (_, rx) in TYPES.items():
                if t in found or not re.search(rx, s, re.I):
                    continue
                found[t] = {"present": True, "quote": s[:500], "block": b["id"],
                            "effect": _effect(s) if t == "change_of_control" else None, "detail": None}
    return found


SCHEMA = {t: {"present": "true|false", "effect": "for change_of_control only: termination right | consent required | "
              "repayment or acceleration | price change | notice only | other", "detail": "short: who, how long, how much",
              "block": "block id", "quote": "exact sentence"} for t in TYPES}


def _llm(d: dict) -> dict[str, dict]:
    """Clauses read by the model, reused from an earlier run when the contract's text has not changed."""
    from app.agents import model_cache

    k = model_cache.key("clauses", d["file"], "\n".join(f"{b['id']}|{b['text']}" for b in d["blocks"]))
    hit = model_cache.get("clauses", k)
    if hit is not None:
        return hit
    found = _llm_read(d)
    model_cache.put("clauses", k, found)
    return found


def _llm_read(d: dict) -> dict[str, dict]:
    pieces, cur, size = [], [], 0
    for b in d["blocks"]:
        if cur and size + len(b["text"]) > CHUNK:
            pieces.append(cur)
            cur, size = [cur[-1]], len(cur[-1]["text"])
        cur.append(b)
        size += len(b["text"])
    if cur:
        pieces.append(cur)
    system = sop("legal") + ("You are the Legal & Contract Risk agent on a due-diligence team. From this contract excerpt, extract the "
              "clauses below. For each clause type present, copy ONE sentence EXACTLY as the quote and give its block id. "
              "Mark present false when the excerpt does not contain it; never guess.\n"
              f"Return {{\"clauses\": {json.dumps(SCHEMA)}}} with only the clause types you can quote.")
    found: dict[str, dict] = {}
    for p in pieces[:6]:
        text = f"CONTRACT: {d['file']} (counterparty: {d['counterparty'] or 'unknown'})\n" + "\n".join(
            f"[{b['id']} | page {b['page'] or '-'}] {b['text']}" for b in p)
        out = (ask_json(system, text) or {}).get("clauses") or {}
        for t, c in out.items():
            if t not in TYPES or not isinstance(c, dict) or str(c.get("present")).lower() not in ("true", "1", "yes"):
                continue
            if t in found and found[t].get("verified_hint"):
                continue  # present beats absent; the first quoted piece wins
            found[t] = {"present": True, "quote": str(c.get("quote") or "")[:500], "block": str(c.get("block") or ""),
                        "effect": c.get("effect") if t == "change_of_control" else None,
                        "detail": (str(c.get("detail"))[:200] if c.get("detail") else None), "verified_hint": True}
    return found


def extract(deal_id: str, role: str) -> dict:
    docs = _contracts(role)
    use_llm = llm_available()
    b = belt()
    for d in docs:
        b._log("extract_clauses", {"file": d["file"], "method": "model" if use_llm else "patterns"},
               {"blocks": len(d["blocks"])}, [{"file": d["file"], "path": d["path"], "status": d["status"],
                                               "version": d["version"]}])
    emit("extracting_clauses", "legal", contracts=len(docs), method="model" if use_llm else "patterns")
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_llm if use_llm else _offline, docs))
    g = get_graph()
    register, n_ok, n_bad = [], 0, 0
    for d, found in zip(docs, results):
        if use_llm:  # the model may miss a clause the patterns catch; patterns fill those gaps
            for t, c in _offline(d).items():
                found.setdefault(t, {**c, "by": "patterns"})
        k = g.node(deal_id, "Contract", d["file"], file=d["file"], counterparty=d["counterparty"] or "")
        g.edge(k, "DOCUMENTED_IN", doc_node(deal_id, d["file"], d["path"]))
        blocks = {x["id"]: x for x in d["blocks"]}
        for t, c in found.items():
            blk = blocks.get(c.get("block", "").strip("[] ")) or next(
                (x for x in d["blocks"] if c["quote"][:60].lower() in x["text"].lower()), None)
            ev = {"type": "doc", "file": d["file"], "page": blk["page"] if blk else None,
                  "block_id": blk["id"] if blk else None, "quote": c["quote"]}
            chk = quote_check(ev)
            row = {"file": d["file"], "counterparty": d["counterparty"], "doc_type": d["doc_type"], "clause_type": t,
                   "clause": TYPES[t][0], "effect": c.get("effect"), "detail": c.get("detail"), "quote": c["quote"],
                   "page": ev["page"], "verified": chk["ok"], "check": chk["how"] if chk["ok"] else chk["detail"],
                   "extracted_by": c.get("by") or ("model" if use_llm else "patterns")}
            register.append(row)
            if not chk["ok"]:
                n_bad += 1
                continue
            n_ok += 1
            cl = g.node(deal_id, "Clause", f"{t}:{d['file']}", name=TYPES[t][0], clause_type=t, effect=c.get("effect") or "",
                        detail=c.get("detail") or "", text=c["quote"][:400], verified=True,
                        extracted_by=row["extracted_by"], citation={"file": d["file"], "page": ev["page"]})
            g.edge(k, "CONTAINS", cl)
    g.flush()
    path = Path(get_settings().deal_work_dir) / "clauses.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"method": "model" if use_llm else "patterns", "contracts": len(docs),
                                "clauses": register}, indent=1, default=str))
    return {"contracts": len(docs), "clauses": n_ok, "unverified": n_bad, "method": "model" if use_llm else "patterns",
            "by_type": {t: sum(1 for r in register if r["clause_type"] == t and r["verified"]) for t in TYPES}}


def register() -> dict:
    p = Path(get_settings().deal_work_dir) / "clauses.json"
    return json.loads(p.read_text()) if p.exists() else {"method": None, "contracts": 0, "clauses": []}
