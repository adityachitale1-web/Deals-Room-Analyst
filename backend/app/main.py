"""FastAPI app: the deal workspace API plus (optionally) the built frontend."""
from __future__ import annotations

import io
import json
import logging

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import iterate_in_threadpool

from app.agents.playbook import CHECKS, OWNERS
from app.agents.trace import AGENT_NAMES
from app.charts import chart_data
from app.config import REPO_ROOT, get_settings
from app.data.meetings import ingest_meeting_text
from app.graphdb.store import get_graph
from app.llm import llm_available
from app.memory.store import get_memory
from app.rules import available_packs, deal, rules
from app import workspace
from app.orchestration.runner import RUNS, active_run, start_ask, start_run, start_seller_review
from app.tools.cells import read_cells
from app.vdr.acl import DEFAULT_ROLE, ROLE_LABELS, ROLES, _access_by_file, finding_access, visible
from app.vdr.ingest import build_vdr, connect

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Deal Room Analyst", version="4.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def _startup() -> None:
    from app.agents.seller_qa import reset_uploads

    workspace.activate(deal()["deal_id"])
    reset_uploads()  # each server start begins from the seller's original data room


class RunIn(BaseModel):
    role: str | None = None


class AskIn(BaseModel):
    question: str
    role: str | None = None


class MeetingIn(BaseModel):
    text: str
    title: str | None = None
    date: str | None = None


def _deal_or_404(deal_id: str) -> dict:
    d = get_memory().get_deal(deal_id)
    if not d:
        raise HTTPException(404, f"Unknown deal {deal_id}")
    if deal_id != deal()["deal_id"]:
        raise HTTPException(409, f"{deal_id} is not the open deal. Open it first.")
    return d


def _role(role: str | None) -> str:
    if role and role not in ROLES:
        raise HTTPException(400, f"Unknown role {role}")
    return role or DEFAULT_ROLE


def _redact(findings: list[dict], role: str) -> list[dict]:
    """Findings drawn from documents a role may not see are shown as restricted stubs."""
    by_file = _access_by_file()
    out = []
    for f in findings:
        acc = finding_access(f, by_file)
        if visible(f, role, by_file):
            out.append({**f, "access": acc})
        else:
            out.append({k: f[k] for k in ("finding_id", "run_id", "owner", "check_id", "category", "status", "severity")}
                       | {"title": "Restricted finding", "claim": f"Visible to the clean team only ({acc}).", "so_what": "",
                          "evidence": [], "metric": {}, "kind": "restricted", "confidence": f["confidence"], "access": acc})
    return out


@app.get("/api/health")
def health() -> dict:
    s = get_settings()
    return {"ok": True, "llm": llm_available(), "model": s.openai_model_name if llm_available() else None,
            "mode": "llm" if llm_available() else "offline", "graph": get_graph().status()}


@app.get("/api/team")
def team() -> dict:
    roles = {
        "deal_lead": "Breaks a question into sub-tasks, routes them, runs the gap loop, merges the memo",
        "librarian": "Files uploads, checks the request list, finds duplicates and superseded drafts, builds the knowledge graph",
        "financial": "Statements, QoE add-backs, working capital, net debt and debt-like items, tax, related parties; all maths in deterministic tools",
        "legal": "Change of control, uncapped indemnities, exclusivity, MFN, auto-renewals, and local licences and regulation from the rule pack",
        "commercial": "Tests the deck's growth story against concentration, cohorts, pipeline and market benchmarks",
        "red_team": "Tests the seller's claims (CIM, accounts, meeting transcripts) against the data, and reviews the seller's answers",
        "guardrails": "Checks every citation, matches every quote to its source (figures and negations intact) and re-runs every query and calculation before anything is shown",
        "judge": "Cross-examines every High finding, assuming it is wrong; upholds, downgrades or rejects it",
    }
    from app.agents.playbook import active_checks

    active = {c.id for c in active_checks()}
    return {"agents": [{"id": k, "name": AGENT_NAMES[k], "role": v} for k, v in roles.items()],
            "playbook": [{"id": c.id, "owner": c.owner, "agent": OWNERS[c.owner], "title": c.title, "follow_up": c.follow_up}
                         for c in CHECKS if c.id in active],
            "roles": [{"id": k, "label": v} for k, v in ROLE_LABELS.items()]}


@app.get("/api/dataroom")
def dataroom(role: str | None = None) -> dict:
    role = _role(role)
    with connect() as con:
        cur = con.execute("""SELECT doc_id, path, file, folder, category, kind, family, version, status, status_raw,
                             CAST(doc_date AS VARCHAR) AS doc_date, counterparty, title, access, pages, duplicate_of,
                             superseded_by, is_latest FROM documents ORDER BY folder, path""")
        cols = [c[0] for c in cur.description]
        docs = [dict(zip(cols, r)) for r in cur.fetchall()]
        ov = con.execute("""SELECT d.file, o.sheet, o.cell, o.typed_value, o.expected_formula, o.expected_value, o.reason
                            FROM overrides o JOIN documents d USING (doc_id)""").fetchall()
    for d in docs:
        d["visible"] = d["access"] in ROLES[role]
    return {"documents": docs, "overrides": [dict(zip(["file", "sheet", "cell", "typed_value", "expected_formula",
                                                       "expected_value", "reason"], r)) for r in ov], "role": role}


@app.get("/api/dataroom/cells")
def cells(file: str, sheet: str, range: str, role: str | None = None) -> dict:  # noqa: A002
    try:
        return read_cells(file, sheet, range, _role(role))
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e


@app.get("/api/dataroom/blocks")
def blocks(file: str, page: int | None = None, role: str | None = None) -> dict:
    """Text blocks of a document (with bounding boxes) for the citation viewer."""
    role = _role(role)
    with connect() as con:
        d = con.execute("SELECT doc_id, access FROM documents WHERE file=?", [file]).fetchone()
        if not d:
            raise HTTPException(404, "Unknown file")
        if d[1] not in ROLES[role]:
            raise HTTPException(403, f"{file} is restricted for role '{role}'")
        q = "SELECT page, kind, section, text, bbox FROM blocks WHERE doc_id=?" + (" AND page=?" if page else "") + " ORDER BY page, seq"
        rows = con.execute(q, [d[0]] + ([page] if page else [])).fetchall()
    return {"file": file, "blocks": [dict(zip(["page", "kind", "section", "text", "bbox"], r)) for r in rows]}


@app.get("/api/deals")
def list_deals() -> list[dict]:
    """Every deal the analyst can open: bundled samples and deals created from uploads."""
    mem = {d["deal_id"]: d for d in get_memory().list_deals()}
    return [d | {"analysed": bool(get_memory().memo(d["deal_id"]))} | {"mandate": (mem.get(d["deal_id"]) or {}).get("mandate")}
            for d in workspace.list_deals()]


@app.get("/api/packs")
def packs() -> dict:
    """Deal types, jurisdictions and sectors the agents have rule packs for."""
    return available_packs()


@app.get("/api/deal")
def active_deal() -> dict:
    d = deal()
    return {k: d.get(k) for k in ("deal_id", "name", "deal_type", "jurisdiction", "sector", "currency", "as_of", "buyer",
                                  "target", "pack_names")}


@app.post("/api/deals")
async def create_deal(name: str = Form(...), target: str = Form(""), buyer: str = Form(""),
                      deal_type: str = Form("buyout"), jurisdiction: str = Form("generic"), sector: str = Form(""),
                      currency: str = Form("USD"), as_of: str = Form(""), fiscal_year_end: str = Form(""),
                      mandate: str = Form(""), files: list[UploadFile] = File(default=[]),
                      meetings: list[UploadFile] = File(default=[])) -> dict:
    """The upload section: a deal profile plus any documents, spreadsheets or zip archives."""
    if active_run_any():
        raise HTTPException(409, "An analysis is running. Wait for it to finish.")
    if not files:
        raise HTTPException(400, "Upload at least one document or a zip of the data room")
    prof = {"name": name, "target": target or name, "buyer": buyer, "deal_type": deal_type, "jurisdiction": jurisdiction,
            "sector": sector, "currency": currency.upper(), "as_of": as_of, "fiscal_year_end": fiscal_year_end,
            "mandate": mandate}
    up = [(f.filename or "file", await f.read()) for f in files]
    mt = [(f.filename or "meeting.md", await f.read()) for f in meetings]
    out = workspace.create_deal(prof, up, mt)
    return out | {"map": workspace.deal_map()}


@app.post("/api/deals/{deal_id}/activate")
def activate_deal(deal_id: str) -> dict:
    if active_run_any():
        raise HTTPException(409, "An analysis is running. Wait for it to finish.")
    try:
        return workspace.activate(deal_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/deal-map")
def deal_map() -> dict:
    """How the Data Room Mapper read the active deal: document types and column mappings."""
    return workspace.deal_map()


class MapOverrideIn(BaseModel):
    documents: dict[str, str] = {}
    datasets: dict[str, dict] = {}


@app.post("/api/deal-map")
def fix_deal_map(body: MapOverrideIn) -> dict:
    return workspace.save_overrides(body.model_dump())


def active_run_any() -> bool:
    return any(not r.done.is_set() for r in RUNS.values())


@app.get("/api/deals/{deal_id}")
def deal_snapshot(deal_id: str, role: str | None = None) -> dict:
    role = _role(role)
    mem = get_memory()
    deal = _deal_or_404(deal_id)
    run = active_run(deal_id)
    events = mem.events(deal_id)
    full_run = (mem.memo(deal_id) or {}).get("run_id")
    triage = next((e for e in reversed(events) if e.get("type") == "triage"), None)
    return {
        "deal": deal,
        "plan": mem.work_items(deal_id),
        "findings": _redact(mem.findings(deal_id), role),
        "debates": mem.debates(deal_id),
        "timeline": mem.timeline(deal_id),
        "memo": mem.memo(deal_id),
        "triage": triage,
        "events": [e for e in events if e.get("run_id") == full_run] if full_run else events,
        "active_run": run.run_id if run and not run.done.is_set() else None,
        "role": role,
    }


@app.post("/api/deals/{deal_id}/run")
def run_deal(deal_id: str, body: RunIn | None = None) -> dict:
    _deal_or_404(deal_id)
    return {"run_id": start_run(deal_id, role=_role(body.role if body else None)).run_id}


@app.post("/api/deals/{deal_id}/ask")
def ask(deal_id: str, body: AskIn) -> dict:
    _deal_or_404(deal_id)
    if not body.question.strip():
        raise HTTPException(400, "Empty question")
    return {"run_id": start_ask(deal_id, body.question.strip(), role=_role(body.role)).run_id}


class SellerAnswerIn(BaseModel):
    question_id: str
    answer: str


class SellerRoundIn(BaseModel):
    answers: list[SellerAnswerIn]
    sender: str = "Seller"
    role: str | None = None


@app.post("/api/deals/{deal_id}/seller-answers")
def seller_answers(deal_id: str, body: SellerRoundIn) -> dict:
    """Answers typed into the Q&A tracker. The Red Team reviews each against the data room."""
    _deal_or_404(deal_id)
    if not body.answers:
        raise HTTPException(400, "No answers")
    answers = [{"question_id": a.question_id, "answer": a.answer.strip()} for a in body.answers if a.answer.strip()]
    return {"run_id": start_seller_review(deal_id, answers, sender=body.sender, role=_role(body.role)).run_id}


@app.post("/api/deals/{deal_id}/seller-answers/sample")
def seller_answers_sample(deal_id: str, body: RunIn | None = None) -> dict:
    """Feed in the seller's first round of answers (seller_responses/round_1.yaml), with its documents."""
    from app.agents.seller_qa import load_round

    _deal_or_404(deal_id)
    try:
        r = load_round()
    except FileNotFoundError as e:
        raise HTTPException(404, "This deal has no sample seller answers. Type answers in the Q&A tracker instead.") from e
    return {"run_id": start_seller_review(deal_id, r["answers"], sender=r.get("from", "Seller"), date=r.get("date"),
                                          role=_role(body.role if body else None)).run_id}


@app.get("/api/rules")
def rule_pack() -> dict:
    """The jurisdiction rule pack the agents apply, with its public sources."""
    return {"deal": {k: deal().get(k) for k in ("deal_id", "name", "jurisdiction", "currency", "as_of", "buyer", "target",
                                                "pack_names")},
            "rules": rules()}


@app.get("/api/deals/{deal_id}/timeline")
def timeline(deal_id: str) -> list[dict]:
    """Meeting transcripts, Ask-bar exchanges and seller answers, in order."""
    _deal_or_404(deal_id)
    return get_memory().timeline(deal_id)


@app.post("/api/deals/{deal_id}/meetings")
def add_meeting(deal_id: str, body: MeetingIn) -> dict:
    _deal_or_404(deal_id)
    return ingest_meeting_text(deal_id, body.text, title=body.title, date=body.date)


@app.get("/api/deals/{deal_id}/facts")
def facts(deal_id: str) -> dict:
    _deal_or_404(deal_id)
    mem = get_memory()
    return {"facts": mem.facts(deal_id), "discrepancies": mem.discrepancies(deal_id)}


@app.get("/api/deals/{deal_id}/questions")
def questions(deal_id: str) -> list[dict]:
    _deal_or_404(deal_id)
    return get_memory().questions(deal_id)


@app.get("/api/deals/{deal_id}/questions.xlsx")
def questions_xlsx(deal_id: str):
    """Q&A tracker export in the format a seller's advisers expect."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    _deal_or_404(deal_id)
    mem = get_memory()
    discs = {d["disc_id"]: d for d in mem.discrepancies(deal_id)}
    wb = Workbook()
    ws = wb.active
    ws.title = "Q&A tracker"
    head = ["#", "Priority", "Category", "Question", "Raised by", "Linked to", "Context", "Status", "Seller response"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3A5F")
    for i, q in enumerate(mem.questions(deal_id), 1):
        ctx = discs.get(q["linked_id"], {}).get("summary", "") if q["linked_id"] else ""
        ws.append([i, q["priority"], q["category"], q["question"], AGENT_NAMES.get(q["owner"], q["owner"]),
                   q["linked_id"] or "", ctx, q["status"], q["answer"] or ""])
    for col, w in zip("ABCDEFGHI", [5, 10, 20, 80, 26, 22, 70, 10, 40]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{deal_id}_QA_tracker.xlsx"'})


@app.get("/api/deals/{deal_id}/audit")
def audit(deal_id: str, limit: int = 500) -> dict:
    _deal_or_404(deal_id)
    mem = get_memory()
    return {"entries": mem.audit_log(deal_id, limit), "verification": mem.verify_audit(deal_id)}


@app.get("/api/deals/{deal_id}/graph")
def graph(deal_id: str, kind: str = "knowledge", limit: int = 400) -> dict:
    _deal_or_404(deal_id)
    if kind not in ("knowledge", "context"):
        raise HTTPException(400, "kind is knowledge or context")
    return get_graph().subgraph(deal_id, kind, limit)


@app.get("/api/deals/{deal_id}/charts")
def charts(deal_id: str) -> dict:
    _deal_or_404(deal_id)
    return chart_data(deal_id)


@app.get("/api/deals/{deal_id}/clauses")
def clause_register(deal_id: str) -> dict:
    """Contract clauses the Legal agent extracted into the knowledge graph."""
    from app.agents.clauses import register

    _deal_or_404(deal_id)
    return register()


@app.get("/api/deals/{deal_id}/interactions")
def interactions(deal_id: str) -> dict:
    """Agent interaction graph: who handed what to whom, built from shared deal memory."""
    from app.interactions import agent_interactions

    _deal_or_404(deal_id)
    return agent_interactions(deal_id)


@app.get("/api/deals/{deal_id}/memo.md", response_class=PlainTextResponse)
def memo_md(deal_id: str) -> str:
    m = get_memory().memo(deal_id)
    if not m:
        raise HTTPException(404, "No memo yet. Run the analysis first.")
    return m["markdown"]


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str, start: int = 0):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "Unknown run")

    def gen():
        for ev in run.stream(start):
            if ev is None:
                yield {"event": "ping", "data": "{}"}
            else:
                yield {"event": "agent", "data": json.dumps(ev, default=str)}
        yield {"event": "end", "data": "{}"}

    return EventSourceResponse(iterate_in_threadpool(gen()))


# Serve the built frontend (frontend/dist) when present, so one process runs the demo.
_DIST = REPO_ROOT / "frontend" / "dist"
if _DIST.exists():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = _DIST / path
        return FileResponse(f if path and f.is_file() else _DIST / "index.html")
