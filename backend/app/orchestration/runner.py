"""Starts team runs in a background thread and fans their events out to any
number of listeners (the SSE stream in the browser, tests, the CLI)."""
from __future__ import annotations

import logging
import threading
import time
from typing import Iterator

from app.agents.context import set_context
from app.graphdb.store import get_graph
from app.memory.store import get_memory, new_id
from app.orchestration.team import EMITTERS, TEAM_GRAPH

log = logging.getLogger(__name__)


class Run:
    def __init__(self, deal_id: str, run_id: str, kind: str = "full"):
        self.deal_id, self.run_id, self.kind = deal_id, run_id, kind
        self.events: list[dict] = []
        self.done = threading.Event()
        self._cond = threading.Condition()
        self.started_at = time.time()
        self.finished_at: float | None = None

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
                yield from batch
                i += len(batch)
            elif self.done.is_set():
                return
            else:
                yield None

    def finish(self) -> None:
        self.finished_at = time.time()
        self.done.set()
        with self._cond:
            self._cond.notify_all()
        EMITTERS.pop(self.run_id, None)


RUNS: dict[str, Run] = {}
_ACTIVE: dict[str, str] = {}  # deal_id -> run_id of the running full review
_lock = threading.Lock()


def active_run(deal_id: str) -> Run | None:
    rid = _ACTIVE.get(deal_id)
    return RUNS.get(rid) if rid else None


def _invoke(run: Run, state: dict) -> None:
    TEAM_GRAPH.invoke({"deal_id": run.deal_id, "run_id": run.run_id, "drafted": [], **state}, {"recursion_limit": 80})
    _sync_interactions(run.deal_id)


def _sync_interactions(deal_id: str) -> None:
    """Write the agent interaction graph (who handed what to whom) into the context graph."""
    from app.interactions import sync_to_graph

    try:
        sync_to_graph(deal_id)
    except Exception as e:  # noqa: BLE001  (a drawing aid must never fail a run)
        log.warning("Could not sync agent interactions: %s", e)
        get_graph().flush()


def start_run(deal_id: str, *, role: str | None = None, background: bool = True) -> Run:
    with _lock:
        cur = active_run(deal_id)
        if cur and not cur.done.is_set():
            return cur
        mem = get_memory()
        mem.reset_analysis(deal_id)
        get_graph().clear_deal(deal_id)
        run = Run(deal_id, new_id("run"))
        RUNS[run.run_id] = run
        _ACTIVE[deal_id] = run.run_id
        EMITTERS[run.run_id] = run.emit

    def work():
        set_context(deal_id, run.emit)
        mem = get_memory()
        mem.set_deal_status(deal_id, "running")
        run.emit({"type": "run_started", "agent": "deal_lead", "mode": "full"})
        try:
            _invoke(run, {"question": None, "role": role})
            mem.set_deal_status(deal_id, "complete")
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            log.exception("Run failed")
            mem.set_deal_status(deal_id, "failed")
            run.emit({"type": "run_failed", "agent": "deal_lead", "error": str(e)})
        finally:
            run.finish()

    if background:
        threading.Thread(target=work, daemon=True, name=f"run-{run.run_id}").start()
    else:
        work()
    return run


def start_ask(deal_id: str, question: str, *, role: str | None = None, background: bool = True) -> Run:
    """Ask-bar questions stream through the same event mechanism as a full run."""
    from app.agents.ask import answer_from_memory, answer_out_of_scope, answer_seller_questions, route

    run = Run(deal_id, new_id("ask"), kind="ask")
    RUNS[run.run_id] = run
    EMITTERS[run.run_id] = run.emit

    def work():
        set_context(deal_id, run.emit)
        try:
            r = route(question)
            if r == "recall":
                answer_from_memory(deal_id, question, role)
            elif r == "out_of_scope":
                answer_out_of_scope(deal_id, question)
            elif r == "seller_questions":
                answer_seller_questions(deal_id, question)
            else:
                get_memory().add_timeline(deal_id, "question", question, speaker="Deal team")
                run.emit({"type": "ask_received", "agent": "deal_lead", "question": question})
                run.emit({"type": "ask_routed", "agent": "deal_lead", "route": "team"})
                _invoke(run, {"question": question, "role": role})
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            log.exception("Ask failed")
            run.emit({"type": "run_failed", "agent": "deal_lead", "error": str(e)})
        finally:
            run.finish()

    if background:
        threading.Thread(target=work, daemon=True, name=f"ask-{run.run_id}").start()
    else:
        work()
    return run


def start_seller_review(deal_id: str, answers: list[dict], *, sender: str = "Seller", date: str | None = None,
                        role: str | None = None, background: bool = True) -> Run:
    """A round of seller answers: filed, checked against the data, and folded back into the memo."""
    from app.agents.seller_qa import review_answers

    run = Run(deal_id, new_id("qa"), kind="seller_qa")
    RUNS[run.run_id] = run
    EMITTERS[run.run_id] = run.emit

    def work():
        set_context(deal_id, run.emit)
        run.emit({"type": "run_started", "agent": "red_team", "mode": "seller_qa", "answers": len(answers)})
        try:
            out = review_answers(deal_id, run.run_id, answers, sender=sender, date=date, role=role)
            _sync_interactions(deal_id)
            run.emit({"type": "seller_review_finished", "agent": "red_team", **out})
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            log.exception("Seller review failed")
            run.emit({"type": "run_failed", "agent": "red_team", "error": str(e)})
        finally:
            run.finish()

    if background:
        threading.Thread(target=work, daemon=True, name=f"qa-{run.run_id}").start()
    else:
        work()
    return run
