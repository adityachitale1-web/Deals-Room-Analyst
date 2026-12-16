"""FastAPI app: the deal workspace API plus (optionally) the built frontend."""
from __future__ import annotations

import json
import logging

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import iterate_in_threadpool

from app.agents.playbook import CHECKS, OWNERS
from app.charts import chart_data
from app.config import REPO_ROOT, get_settings
from app.data.dataroom import build_dataroom, document_inventory, table_inventory
from app.data.meetings import ingest_meeting_text, ingest_sample_meetings
from app.graph.runner import RUNS, active_run, start_ask, start_run
from app.llm import llm_available
from app.memory.store import get_memory

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DEFAULT_DEAL = {
    "deal_id": "technova",
    "name": "Project Nova",
    "target": "TechNova Inc.",
    "mandate": ("We are considering a majority buyout of TechNova, an Indian SaaS analytics company preparing for an IPO. "
                "Assess revenue quality, customer risk, compliance exposure and people risk, test management's claims, "
                "and recommend whether to proceed."),
}

app = FastAPI(title="Deal Room Analyst", version="2.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def _startup() -> None:
    build_dataroom()
    mem = get_memory()
    if not mem.get_deal(DEFAULT_DEAL["deal_id"]):
        mem.upsert_deal(**DEFAULT_DEAL)
    ingest_sample_meetings(DEFAULT_DEAL["deal_id"])


class DealIn(BaseModel):
    deal_id: str
    name: str
    target: str
    mandate: str
    load_sample_meetings: bool = False


class RunIn(BaseModel):
    mandate: str | None = None


class AskIn(BaseModel):
    question: str


class MeetingIn(BaseModel):
    text: str
    title: str | None = None
    date: str | None = None


def _deal_or_404(deal_id: str) -> dict:
    d = get_memory().get_deal(deal_id)
    if not d:
        raise HTTPException(404, f"Unknown deal {deal_id}")
    return d


@app.get("/api/health")
def health() -> dict:
    s = get_settings()
    return {"ok": True, "llm": llm_available(), "model": s.openai_model_name if llm_available() else None,
            "mode": "llm" if llm_available() else "offline"}


@app.get("/api/team")
def team() -> dict:
    return {
        "agents": [
            {"id": "deal_lead", "name": "Deal Lead", "role": "Engagement manager: plans, assigns, decides"},
            {"id": "intake", "name": "Intake Analyst", "role": "Maps the data room, lists missing documents"},
            *[{"id": k, "name": v, "role": f"Specialist: {k}"} for k, v in OWNERS.items()],
            {"id": "red_team", "name": "Red Team", "role": "Skeptical partner: challenges every finding"},
            {"id": "verifier", "name": "Verifier", "role": "Re-runs the evidence; keeps, downgrades or drops"},
            {"id": "memo_writer", "name": "Memo Writer", "role": "Writes the IC memo, score and questions"},
        ],
        "playbook": [{"id": c.id, "owner": c.owner, "title": c.title, "follow_up": c.follow_up} for c in CHECKS],
    }


@app.get("/api/dataroom")
def dataroom() -> dict:
    return {"tables": table_inventory(), "documents": document_inventory()}


@app.get("/api/deals")
def list_deals() -> list[dict]:
    return get_memory().list_deals()


@app.post("/api/deals")
def create_deal(body: DealIn) -> dict:
    d = get_memory().upsert_deal(body.deal_id, body.name, body.target, body.mandate)
    if body.load_sample_meetings:
        ingest_sample_meetings(body.deal_id)
    return d


@app.get("/api/deals/{deal_id}")
def deal_snapshot(deal_id: str) -> dict:
    mem = get_memory()
    deal = _deal_or_404(deal_id)
    run = active_run(deal_id)
    events = mem.events(deal_id)
    intake = next((e for e in reversed(events) if e.get("type") == "intake_done"), None)
    return {
        "deal": deal,
        "plan": mem.work_items(deal_id),
        "findings": mem.findings(deal_id),
        "debates": mem.debates(deal_id),
        "timeline": mem.timeline(deal_id),
        "memo": mem.memo(deal_id),
        "intake": intake,
        "events": events,
        "active_run": run.run_id if run and not run.done.is_set() else None,
    }


@app.post("/api/deals/{deal_id}/run")
def run_deal(deal_id: str, body: RunIn) -> dict:
    deal = _deal_or_404(deal_id)
    mandate = body.mandate or deal["mandate"]
    if body.mandate:
        get_memory().upsert_deal(deal_id, deal["name"], deal["target"], body.mandate)
    run = start_run(deal_id, mandate)
    return {"run_id": run.run_id}


@app.post("/api/deals/{deal_id}/ask")
def ask(deal_id: str, body: AskIn) -> dict:
    _deal_or_404(deal_id)
    if not body.question.strip():
        raise HTTPException(400, "Empty question")
    return {"run_id": start_ask(deal_id, body.question.strip()).run_id}


@app.post("/api/deals/{deal_id}/meetings")
def add_meeting(deal_id: str, body: MeetingIn) -> dict:
    _deal_or_404(deal_id)
    return ingest_meeting_text(deal_id, body.text, title=body.title, date=body.date)


@app.get("/api/deals/{deal_id}/charts")
def charts(deal_id: str) -> dict:
    _deal_or_404(deal_id)
    return chart_data()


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
