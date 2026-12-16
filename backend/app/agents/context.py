"""Per-run context: which deal is being worked on, and the event emitter.

Agents call `emit()` to stream what they are doing to the UI. Context vars
are copied into the worker threads LangGraph uses for parallel branches.
"""
from __future__ import annotations

import contextvars
import time
from typing import Callable

from app.config import get_settings

_deal: contextvars.ContextVar[str] = contextvars.ContextVar("deal", default="")
_emitter: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar("emitter", default=None)


def set_context(deal_id: str, emitter: Callable[[dict], None] | None) -> None:
    _deal.set(deal_id)
    _emitter.set(emitter)


def current_deal() -> str:
    return _deal.get()


def emit(type_: str, agent: str, **payload) -> None:
    fn = _emitter.get()
    if fn:
        fn({"type": type_, "agent": agent, **payload})


def pace() -> None:
    """Short pause so a human can follow the live run in the UI."""
    d = get_settings().step_delay_s
    if d:
        time.sleep(d)
