"""Seller Q&A loop: the seller's answers come back in and can close or reopen issues.

Every unresolved discrepancy, missing document and open risk already sits in
the Q&A tracker as a question for the seller. When the seller answers:

  1. the answer is logged against its question (and in the deal timeline, so
     later meetings and Ask-bar questions can recall it);
  2. the Data Room Librarian files any attached documents into the right
     folder of the data room, re-indexes it and updates the request list and
     the knowledge graph;
  3. the specialists re-run the checks the new documents touch (a new
     contract can add a change-of-control clause; the guardrails re-verify);
  4. the Red Team reviews each answer against the data, never on trust:
       closed          the answer agrees with the data room (the seller concedes)
                       or supplies every requested document
       reopened        the answer restates the original claim, or the seller's
                       own attachment contradicts it
       needs evidence  an assertion with no document behind it
       partial         some of the requested documents arrived, not all
  5. the Deal Lead rewrites the IC memo with the new status of every issue.

Each review is written to the knowledge graph as a SellerAnswer node that
RESOLVES or REOPENS the Issue it answers, so the history of the negotiation
is part of the deal's memory.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import yaml

from app.agents.context import emit, pace
from app.agents.toolbelt import ToolBelt
from app.config import get_settings
from app.graphdb.store import get_graph
from app.memory.facts import _differs, fmt_value
from app.memory.store import get_memory
from app.rules import deal

AGENT = "red_team"
NUM = re.compile(r"(?:AED\s*)?(\d+(?:\.\d+)?)\s*(m\b|million|%)", re.I)

# Where the Librarian files a document the seller sends, by what it is.
FILING = [
    (r"master services agreement|renewal letter|customer agreement", "02_Legal/Customer_Agreements"),
    (r"\blease\b", "02_Legal/Leases"),
    (r"loan|facility|waiver", "02_Legal/Debt"),
    (r"licen[cs]e", "02_Legal/Licences"),
    (r"corporate tax|\bvat\b|tax registration", "04_Tax"),
    (r"emiratisation|mohre|payroll|\bwps\b|employee|gratuity", "05_HR"),
    (r"board|minutes|shareholder", "07_Corporate"),
]


def _numbers(text: str) -> list[tuple[float, str]]:
    return [(float(v), "%" if u == "%" else "m") for v, u in NUM.findall(text or "")]


def _text_of(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        import pdfplumber

        with pdfplumber.open(str(path)) as pdf:
            return "\n".join(p.extract_text() or "" for p in pdf.pages)
    if path.suffix.lower() == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(str(path)).paragraphs)
    return path.read_text(errors="ignore")


def file_document(src: Path) -> dict:
    """The Librarian's classification of an incoming upload, by content."""
    text = _text_of(src)
    head = text[:600].lower()
    folder = next((f for rx, f in FILING if re.search(rx, head)), "07_Corporate")
    dest = get_settings().uploads_dir / folder / src.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dest)
    return {"file": src.name, "folder": folder, "path": f"{folder}/{src.name}", "text": text}


def _reindex() -> None:
    from app.vdr import retrieval
    from app.vdr.ingest import build_vdr

    build_vdr(force=True)
    retrieval.reset()


def _resolve(deal_id: str, about: str | None, question_id: str | None) -> tuple[dict | None, list[dict]]:
    """The question an answer responds to, and the discrepancies behind it."""
    mem = get_memory()
    qs = mem.questions(deal_id)
    if question_id:
        q = mem.get_question(question_id)
    else:
        q = None
        discs = [d for d in mem.discrepancies(deal_id) if d["key"] == about]
        if discs:
            q = mem.get_question(discs[0]["question_id"]) if discs[0]["question_id"] else None
        if not q:
            q = next((x for x in qs if x["linked_id"] == about or (about and about.lower() in x["question"].lower())), None)
    if not q:
        return None, []
    discs = [d for d in mem.discrepancies(deal_id) if d["question_id"] == q["question_id"]]
    if discs and not discs[0]["key"].startswith("qualitative:"):  # one answer covers every claim of the same fact
        discs = [d for d in mem.discrepancies(deal_id) if d["key"] == discs[0]["key"]]
    return q, discs


def _review(deal_id: str, q: dict, discs: list[dict], answer: str, filed: list[dict], missing_now: list[str]) -> tuple[str, str]:
    """(outcome, reason). Deterministic rules; the data room always wins over an assertion."""
    mem = get_memory()
    said = _numbers(answer)
    # 1. The seller's own attachment contradicts the answer.
    for doc in filed:
        in_doc = _numbers(doc["text"])
        said_m = [v for v, u in said if u == "m"]
        doc_m = [v for v, u in in_doc if u == "m"]
        if said_m and doc_m and not any(abs(a - b) < 0.05 for a in said_m for b in doc_m):
            return "reopened", (f"The seller's own document ({doc['file']}) says {', '.join(f'AED {v:g}m' for v in doc_m[:2])}, "
                                f"not {', '.join(f'AED {v:g}m' for v in said_m[:2])} as the answer states.")
    # 2. A missing-document request.
    if q["source"] == "librarian":
        if filed and not missing_now:
            return "closed", f"Received and filed: {', '.join(d['path'] for d in filed)}."
        if filed:
            return "partial", (f"Received and filed: {', '.join(d['path'] for d in filed)}. Still missing: {', '.join(missing_now)}.")
        return "needs_evidence", "No document was attached."
    # 3. A numeric discrepancy: compare the answer's numbers with the data and with the original claim.
    numeric = [d for d in discs if not d["key"].startswith("qualitative:")]
    if numeric:
        d = numeric[0]
        unit = "%" if d["unit"] == "%" else "m"
        vals = [v for v, u in said if u == unit] or [v for v, _ in said]
        if any(not _differs(d["key"], v, d["value_b"]) for v in vals):
            return "closed", (f"The seller now agrees with the data room ({fmt_value(d['value_b'], d['unit'])}). "
                              "The discrepancy is closed; the underlying risk stays in the memo.")
        if any(not _differs(d["key"], v, d["value_a"]) for v in vals) or not vals:
            return "reopened", (f"The answer restates the original figure without new evidence; the data room still shows "
                                f"{fmt_value(d['value_b'], d['unit'])}.")
        return "reopened", (f"The answer gives a new figure ({vals[0]:g}) that matches neither the claim nor the data "
                            f"({fmt_value(d['value_b'], d['unit'])}); supporting schedules are needed.")
    # 4. A qualitative point: assertions need documents.
    if filed:
        return "closed", f"Supported by {', '.join(d['path'] for d in filed)}."
    reason = "An assertion with no document behind it. Supporting records are needed before this can be closed."
    f = mem.get_finding(discs[0]["finding_id"]) if discs and discs[0].get("finding_id") else None
    hired = re.search(r"hired (\d+)", answer, re.I)
    if f and hired and (f.get("metric") or {}).get("shortfall") is not None:
        left = f["metric"]["shortfall"] - int(hired.group(1))
        reason += f" Even if confirmed, {left} skilled positions would still be short of the 2026 target."
    return "needs_evidence", reason


def review_answers(deal_id: str, run_id: str, answers: list[dict], *, sender: str = "Seller", date: str | None = None,
                   base_dir: Path | None = None, role: str | None = None) -> dict:
    """Process one round of seller answers. Each answer: {about | question_id, answer, attachments?}."""
    from app.agents import guardrails
    from app.agents.librarian import run_librarian
    from app.agents.memo import write_memo
    from app.agents.playbook import BY_ID
    from app.agents.specialists import _clauses_to_graph

    mem, g = get_memory(), get_graph()
    base_dir = base_dir or get_settings().seller_responses_dir
    emit("agent_status", AGENT, status="working", detail=f"Reviewing {len(answers)} seller answers")

    # 1-2. Log answers and file attachments.
    staged = []
    filed_any = False
    for a in answers:
        q, discs = _resolve(deal_id, a.get("about"), a.get("question_id"))
        if not q:
            emit("seller_answer_unmatched", AGENT, about=a.get("about"), answer=a["answer"])
            continue
        mem.update_question(q["question_id"], answer=a["answer"], status="answered")
        mem.add_timeline(deal_id, "seller_answer", a["answer"], speaker=sender,
                         meta={"question_id": q["question_id"], "question": q["question"], "date": date})
        emit("seller_answer", AGENT, question=mem.get_question(q["question_id"]), answer=a["answer"], sender=sender)
        filed = []
        for rel in a.get("attachments") or []:
            src = Path(rel) if Path(rel).is_absolute() else base_dir / rel
            doc = file_document(src)
            filed.append(doc)
            filed_any = True
            emit("document_filed", "librarian", file=doc["file"], folder=doc["folder"], question_id=q["question_id"])
        staged.append((a, q, discs, filed))
        pace()

    # 3. Re-index, re-triage and re-run the checks the new documents touch.
    triage = None
    rerun: list[str] = []
    last_run = next((f["run_id"] for f in reversed(mem.findings(deal_id)) if not f["run_id"].startswith("ask")), run_id)
    if filed_any:
        _reindex()
        triage = run_librarian(deal_id, last_run, ask=False)
        rerun = ["L-COC", "L-MFN", "L-UNCAPPED", "L-EXCL", "L-AUTORENEW", "C-COC-EXPOSURE"] if any(
            "Customer_Agreements" in d["folder"] for _, _, _, fl in staged for d in fl) else []
        for cid in rerun:
            check = BY_ID[cid]
            old = next((f for f in mem.findings(deal_id) if f["check_id"] == cid and f["status"] != "dropped"), None)
            if not old:
                continue
            kw = {"role": role} if role else {}
            with ToolBelt(deal_id, last_run, check.owner, **kw):
                draft = check.run()
            if not draft:
                continue
            if draft["title"] != old["title"]:
                upd = mem.update_finding(old["finding_id"], title=draft["title"], claim=draft["claim"], metric=draft["metric"],
                                         evidence=draft["evidence"], severity=draft["severity"], status="open")
                if draft.get("clauses"):
                    _clauses_to_graph(deal_id, upd, draft["clauses"])
                emit("finding_updated", check.owner, finding=upd, reason="Re-run after the seller's documents were filed",
                     before=old["title"])
        g.flush()
        guardrails.check(deal_id, last_run)

    # 4. Review each answer.
    missing_now = (triage or {}).get("missing_msas", [])
    outcomes = {"closed": 0, "reopened": 0, "needs_evidence": 0, "partial": 0}
    for a, q, discs, filed in staged:
        pace()
        with ToolBelt(deal_id, last_run, AGENT):
            outcome, reason = _review(deal_id, q, discs, a["answer"], filed, missing_now)
        outcomes[outcome] += 1
        mem.update_question(q["question_id"], status=outcome)
        mem.add_timeline(deal_id, "seller_review", reason, speaker="Red Team",
                         meta={"question_id": q["question_id"], "outcome": outcome, "date": date})
        for d in discs:
            mem.update_discrepancy(d["disc_id"], status={"closed": "resolved", "reopened": "reopened"}.get(outcome, d["status"]))
        uid = g.node(deal_id, "SellerAnswer", q["question_id"], name=f"Seller answer: {outcome.replace('_', ' ')}",
                     answer=a["answer"][:400], outcome=outcome, reason=reason, date=date or "")
        for d in discs:
            g.edge(uid, {"closed": "RESOLVES", "reopened": "REOPENS"}.get(outcome, "ANSWERS"), g.node(deal_id, "Issue", d["disc_id"]))
        for doc in filed:
            from app.agents.toolbelt import doc_node

            g.edge(uid, "ATTACHES", doc_node(deal_id, doc["file"], doc["path"]))
        if outcome in ("reopened", "needs_evidence"):
            follow = (f"Follow-up: {reason}" if outcome == "reopened" else
                      f"Please provide supporting documents for your answer: \"{a['answer'][:160]}\"")
            mem.add_question(deal_id, last_run, {"question": follow, "category": "Follow-up", "priority": q["priority"],
                                                 "owner": AGENT, "source": "seller_review", "linked_id": q["question_id"]})
        emit("answer_reviewed", AGENT, question=mem.get_question(q["question_id"]), outcome=outcome, reason=reason,
             discrepancies=[d["disc_id"] for d in discs])
    g.flush()
    emit("agent_status", AGENT, status="done",
         detail=", ".join(f"{v} {k.replace('_', ' ')}" for k, v in outcomes.items() if v) or "No answers matched")

    # 5. The Deal Lead rewrites the memo.
    memo = write_memo(deal_id, last_run)
    return {"outcomes": outcomes, "rerun": rerun, "memo": {k: memo[k] for k in ("score", "recommendation", "qa")}}


def load_round(path: Path | None = None) -> dict:
    path = path or get_settings().seller_responses_dir / "round_1.yaml"
    return yaml.safe_load(path.read_text())


def reset_uploads() -> None:
    shutil.rmtree(get_settings().uploads_dir, ignore_errors=True)
    _reindex()


__all__ = ["review_answers", "load_round", "reset_uploads", "file_document", "deal"]
