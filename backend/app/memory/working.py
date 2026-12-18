"""Working memory: the short-term scratchpad for what is happening right now.

Two parts:
  * the live scratchpad of a run: its goal, the plan, and the latest note from
    each agent, built from the run's events and dropped when the run ends (the
    outcome moves to episodic memory);
  * the conversation window for Ask the Deal Lead: the last few exchanges, used
    to understand follow-ups such as "and for FY24?" or "why is that?".
"""
from __future__ import annotations

import datetime as dt
import re
import threading

from app.memory.store import get_memory

WINDOW = 3            # exchanges kept in the conversation window
FRESH_MIN = 60        # a follow-up must come within this many minutes of the last question

_lock = threading.Lock()
_pads: dict[str, dict] = {}   # run_id -> scratchpad


def open_pad(run_id: str, deal_id: str, kind: str, goal: str) -> None:
    with _lock:
        _pads[run_id] = {"run_id": run_id, "deal_id": deal_id, "kind": kind, "goal": goal,
                         "plan": [], "notes": {}, "steps": 0}


def note(run_id: str, ev: dict) -> None:
    with _lock:
        pad = _pads.get(run_id)
        if not pad:
            return
        pad["steps"] += 1
        t = ev.get("type", "")
        if t == "plan" or ev.get("assignments"):
            pad["plan"] = [f"{k}: {len(v) if isinstance(v, list) else v}" for k, v in (ev.get("assignments") or {}).items()]
        text = ev.get("title") or ev.get("detail") or ev.get("message") or ev.get("rationale") or t.replace("_", " ")
        if ev.get("agent"):
            pad["notes"][ev["agent"]] = str(text)[:160]


def close_pad(run_id: str) -> dict | None:
    with _lock:
        return _pads.pop(run_id, None)


def pads(deal_id: str) -> list[dict]:
    with _lock:
        return [dict(p) for p in _pads.values() if p["deal_id"] == deal_id]


def conversation(deal_id: str, n: int = WINDOW) -> list[dict]:
    """The last n question and answer pairs, oldest first."""
    turns = [t for t in get_memory().timeline(deal_id) if t["kind"] in ("question", "answer")]
    pairs, q = [], None
    for t in turns:
        if t["kind"] == "question":
            q = t
        elif q:
            pairs.append({"question": q["text"], "answer": t["text"], "at": q.get("ts") or q.get("date")})
            q = None
    return pairs[-n:]


FOLLOW = re.compile(r"^\s*(and|also|what about|how about|same for|same but|why|so|then|ok(ay)?,?|but)\b", re.I)
PRONOUN = re.compile(r"\b(it|that|this|they|them|those|these|he|she|his|her|their)\b", re.I)


def _recent(at: str | None) -> bool:
    if not at:
        return True
    try:
        t = dt.datetime.fromisoformat(str(at))
    except ValueError:
        return True
    return (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - t).total_seconds() < FRESH_MIN * 60


def resolve_followup(deal_id: str, question: str) -> tuple[str, str | None]:
    """If the question leans on the last exchange, return it with that topic carried over."""
    conv = conversation(deal_id, 1)
    if not conv or not _recent(conv[-1].get("at")):
        return question, None
    words = re.findall(r"[a-z0-9]+", question.lower())
    if FOLLOW.search(question) or (len(words) <= 7 and PRONOUN.search(question)):
        prev = re.sub(r" \(follow-up to: .*\)$", "", conv[-1]["question"])
        return f"{question} (follow-up to: {prev})", prev
    return question, None
