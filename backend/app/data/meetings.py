"""Load meeting transcripts (data/meetings/*.md) into the deal timeline.

Each file has a small front-matter header and lines like
`**Speaker (Role):** what they said`. Each utterance becomes one timeline
entry, so agents can search and cite exactly who said what, and when.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import yaml

from app.config import get_settings
from app.memory.store import get_memory

_LINE = re.compile(r"^\*\*(?P<speaker>[^*]+?):\*\*\s*(?P<text>.+)$")


def parse_meeting(text: str) -> tuple[dict, list[dict]]:
    meta: dict = {}
    body = text
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        meta = yaml.safe_load(fm) or {}
    turns = []
    for line in body.splitlines():
        m = _LINE.match(line.strip())
        if m:
            turns.append({"speaker": m.group("speaker").strip(), "text": m.group("text").strip()})
    return meta, turns


def ingest_meeting_text(deal_id: str, text: str, *, title: str | None = None,
                        date: str | None = None, meeting_no: int | None = None) -> dict:
    mem = get_memory()
    meta, turns = parse_meeting(text)
    if not turns:  # plain notes: one entry per non-empty paragraph
        turns = [{"speaker": "Notes", "text": p.strip()} for p in re.split(r"\n\s*\n", text) if p.strip()]
    no = meeting_no or meta.get("meeting_no") or mem.next_meeting_no(deal_id)
    title = title or meta.get("title") or f"Meeting {no}"
    d = date or meta.get("date")
    ts = dt.datetime.combine(dt.date.fromisoformat(str(d)), dt.time(10, 0)) if d else None
    for i, t in enumerate(turns):
        mem.add_timeline(deal_id, "meeting", t["text"], speaker=t["speaker"], meeting_no=int(no),
                         meeting_title=title, ts=(ts + dt.timedelta(minutes=i)) if ts else None,
                         meta={"date": str(d) if d else None, "turn": i})
    return {"meeting_no": int(no), "title": title, "date": str(d) if d else None, "turns": len(turns)}


def ingest_sample_meetings(deal_id: str) -> list[dict]:
    mem = get_memory()
    out = []
    for p in sorted(Path(get_settings().meetings_dir).glob("*.md")):
        meta, _ = parse_meeting(p.read_text())
        no = int(meta.get("meeting_no", 0)) or None
        if no and mem.has_meeting(deal_id, no):
            continue
        out.append(ingest_meeting_text(deal_id, p.read_text()))
    return out
