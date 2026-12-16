"""Starts analysis runs in a background thread and fans their events out to
any number of listeners (the SSE stream in the browser, tests, the CLI)."""
from __future__ import annotations

import logging
import queue
import threading
from typing import Iterator

from app.agents.context import set_context
from app.graph.team import EMITTERS, TEAM_GRAPH
from app.memory.store import get_memory, new_id

log = logging.getLogger(__name__)


class Run:
    def __init__(self, deal_id: str, run_id: str):
        self.deal_id, self.run_id = deal_id, run_id
        self.events: list[dict] = []
        self.done = threading.Event()
        self._cond = threading.Condition()

    def emit(self, ev: dict) -> None:
        with self._cond:
            ev = {**ev, "seq": len(self.events), "run_id": self.run_id}
            self.events.append(ev)
            get_memory().add_event(self.deal_id, self.run_id, ev["seq"], ev)
            self._cond.notify_all()

    def stream(self, start: int = 0, timeout: float = 15.0) -> Iterator[dict | None]:
        """Yield events from `start`; yields None as a keep-alive when idle."""
        i = start
        while True:
            with self._cond:
                if i >= len(self.events) and not self.done.is_set():
                    self._cond.wait(timeout)
                batch = self.events[i:]
            if batch:
                for ev in batch:
                    yield ev
                i += len(batch)
            elif self.done.is_set():
                return
            else:
                yield None


RUNS: dict[str, Run] = {}
_ACTIVE: dict[str, str] = {}  # deal_id -> run_id
_lock = threading.Lock()


def active_run(deal_id: str) -> Run | None:
    rid = _ACTIVE.get(deal_id)
    return RUNS.get(rid) if rid else None


def start_run(deal_id: str, mandate: str, *, background: bool = True) -> Run:
    with _lock:
        cur = active_run(deal_id)
        if cur and not cur.done.is_set():
            return cur
        mem = get_memory()
        mem.reset_analysis(deal_id)
        run = Run(deal_id, new_id("run"))
        RUNS[run.run_id] = run
        _ACTIVE[deal_id] = run.run_id
        EMITTERS[run.run_id] = run.emit

    def work():
        set_context(deal_id, run.emit)
        mem = get_memory()
        mem.set_deal_status(deal_id, "running")
        run.emit({"type": "run_started", "agent": "deal_lead", "mandate": mandate})
        try:
            TEAM_GRAPH.invoke({"deal_id": deal_id, "run_id": run.run_id, "mandate": mandate, "drafted": []},
                              {"recursion_limit": 60})
            mem.set_deal_status(deal_id, "complete")
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            log.exception("Run failed")
            mem.set_deal_status(deal_id, "failed")
            run.emit({"type": "run_failed", "agent": "deal_lead", "error": str(e)})
        finally:
            run.done.set()
            with run._cond:
                run._cond.notify_all()
            EMITTERS.pop(run.run_id, None)

    if background:
        threading.Thread(target=work, daemon=True, name=f"run-{run.run_id}").start()
    else:
        work()
    return run


def start_ask(deal_id: str, question: str, *, background: bool = True) -> Run:
    """Ask-bar questions stream through the same event mechanism as a full run."""
    from app.agents.ask import answer_question

    run = Run(deal_id, new_id("ask"))
    RUNS[run.run_id] = run

    def work():
        set_context(deal_id, run.emit)
        try:
            answer_question(deal_id, question)
        except Exception as e:  # noqa: BLE001
            log.exception("Ask failed")
            run.emit({"type": "run_failed", "agent": "deal_lead", "error": str(e)})
        finally:
            run.done.set()
            with run._cond:
                run._cond.notify_all()

    if background:
        threading.Thread(target=work, daemon=True, name=f"ask-{run.run_id}").start()
    else:
        work()
    return run
