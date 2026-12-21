"""Starts team runs in a background thread and fans their events out to any
number of listeners (the SSE stream in the browser, tests, the CLI)."""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from typing import Iterator

from app.agents.context import set_context
from app.graphdb.store import get_graph
from app.memory import episodic, working
from app.config import get_settings
from app.memory.store import get_memory, new_id
from app.orchestration.team import EMITTERS, TEAM_GRAPH

log = logging.getLogger(__name__)


class Run:
    def __init__(self, deal_id: str, run_id: str, kind: str = "full"):
        from app import usage

        usage.begin(deal_id, run_id)  # meter model calls against this run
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
            working.note(self.run_id, ev)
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
        working.close_pad(self.run_id)   # short-term memory ends with the task; the outcome is in the episode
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


NODE_AGENT = {"librarian": "librarian", "deal_lead_plan": "deal_lead", "specialist": "specialists", "red_team": "red_team",
              "rework_dispatch": "deal_lead", "guardrails": "guardrails", "judge": "judge", "deal_lead_review": "deal_lead",
              "deal_lead_memo": "deal_lead", "ic_approval": "human"}


def _config(run_id: str, deal_id: str = "", kind: str = "") -> dict:
    """thread_id keys the checkpoint; run_name, tags and metadata label the trace in LangSmith (if tracing is on)."""
    return {"configurable": {"thread_id": run_id}, "recursion_limit": 80,
            "run_name": f"Deal Room team: {kind or 'run'} ({deal_id or run_id})",
            "tags": ["deal-room-analyst", kind or "run"], "metadata": {"deal_id": deal_id, "run_id": run_id}}


def _stream(run: Run, payload) -> bool:
    """Run the LangGraph team, forwarding LangGraph's own step stream to the dashboard.
    Returns True if the graph paused for a human decision (an interrupt)."""
    paused = False
    for chunk in TEAM_GRAPH.stream(payload, _config(run.run_id, run.deal_id, run.kind), stream_mode="updates"):
        for node in chunk:
            if node == "__interrupt__":
                paused = True
                run.emit({"type": "graph_paused", "agent": "deal_lead", "node": "ic_approval",
                          "detail": "Waiting for a person to approve the IC memo"})
            else:
                run.emit({"type": "graph_step", "agent": NODE_AGENT.get(node, node), "node": node})
    _sync_interactions(run.deal_id)
    from app import storage

    storage.push(get_settings().work_dir / "checkpoints.sqlite")
    return paused


def _invoke(run: Run, state: dict) -> bool:
    return _stream(run, {"deal_id": run.deal_id, "run_id": run.run_id, "drafted": [], **state})


def decide_approval(deal_id: str, decision: str, *, by: str = "Deal team", note: str = "") -> dict:
    """Resume the paused LangGraph run from its checkpoint with the person's decision."""
    from langgraph.types import Command

    mem = get_memory()
    ap = mem.approval(deal_id)
    if not ap or ap["status"] != "pending":
        return {"ok": False, "reason": "Nothing is waiting for approval."}
    run = Run(deal_id, ap["run_id"], kind="approval")   # the resumed part streams as its own run; same checkpoint thread
    EMITTERS[run.run_id] = run.emit
    set_context(deal_id, run.emit)
    resumed = True
    try:
        if TEAM_GRAPH.get_state(_config(run.run_id)).next:
            _stream(run, Command(resume={"decision": decision, "by": by, "note": note}))
        else:
            resumed = False
    except Exception:  # noqa: BLE001  (checkpoint lost, e.g. after an app restart): record the decision directly
        log.exception("Could not resume the paused run")
        resumed = False
    if not resumed:
        status = "approved" if decision == "approve" else "sent_back"
        mem.decide_approval(deal_id, status, by, note)
        mem.append_audit(deal_id, run.run_id, "human", f"memo_{status}", {"by": by}, {"note": note, "resumed": False}, [])
    EMITTERS.pop(run.run_id, None)
    ap = mem.approval(deal_id)
    mem.set_deal_status(deal_id, "approved" if ap["status"] == "approved" else "sent_back")
    for e in reversed(mem.episodes(deal_id, "review")):
        if e["run_id"] == run.run_id:
            mem.finish_episode(e["episode_id"], e["status"], f"{e['summary']} IC memo {ap['status'].replace('_', ' ')} by {by}.",
                               {**(e["details"] or {}), "approval": ap})
            break
    from app.agents.trace import sync_memory_safe
    sync_memory_safe(deal_id)
    return {"ok": True, "status": ap["status"], "resumed_from_checkpoint": resumed}


def _sync_interactions(deal_id: str) -> None:
    """Write the agent interaction graph (who handed what to whom) into the context graph."""
    from app.interactions import sync_to_graph

    try:
        sync_to_graph(deal_id)
    except Exception as e:  # noqa: BLE001  (a drawing aid must never fail a run)
        log.warning("Could not sync agent interactions: %s", e)
        get_graph().flush()


# ---------------------------------------------------------------- capacity (many judges testing at once)
_REVIEW_SLOTS: threading.BoundedSemaphore | None = None
_ASK_SLOTS: threading.BoundedSemaphore | None = None
_ANSWERS: dict[tuple, list[dict]] = {}  # answer cache: identical question, same deal, role and review


def _slots() -> tuple[threading.BoundedSemaphore, threading.BoundedSemaphore]:
    global _REVIEW_SLOTS, _ASK_SLOTS
    if _REVIEW_SLOTS is None:
        s = get_settings()
        _REVIEW_SLOTS = threading.BoundedSemaphore(max(1, s.max_concurrent_reviews))
        _ASK_SLOTS = threading.BoundedSemaphore(max(1, s.max_concurrent_asks))
    return _REVIEW_SLOTS, _ASK_SLOTS


class Busy(RuntimeError):
    """The server is already running as many reviews as it allows, or a shared sample was reviewed moments ago."""


def reviews_running() -> int:
    return sum(1 for r in RUNS.values() if r.kind == "full" and not r.done.is_set())


def sample_cooldown_left(deal_id: str) -> int:
    """Minutes before a shared sample deal can be re-reviewed (0 = now). Stops visitors wiping each other's review."""
    from app import workspace

    info = next((d for d in workspace.list_deals() if d["deal_id"] == deal_id), {})
    if not info.get("sample"):
        return 0
    last = max((r.finished_at or 0 for r in RUNS.values() if r.deal_id == deal_id and r.kind == "full"), default=0)
    left = get_settings().sample_rerun_minutes * 60 - (time.time() - last)
    return max(0, int(left // 60) + 1) if last and left > 0 else 0


def _answer_key(deal_id: str, question: str, role: str | None) -> tuple:
    import re

    memo = get_memory().memo(deal_id) or {}
    q = re.sub(r"[^a-z0-9 ]", "", " ".join(question.lower().split()))
    return deal_id, role or "", q, str(memo.get("run_id"))


def start_run(deal_id: str, *, role: str | None = None, background: bool = True) -> Run:
    with _lock:
        cur = active_run(deal_id)
        if cur and not cur.done.is_set():
            return cur
        if background:
            if left := sample_cooldown_left(deal_id):
                raise Busy(f"This shared sample deal was reviewed a few minutes ago, so its finished review is shown. "
                           f"It can be re-run in about {left} min. Upload your own data room to run a fresh review now.")
            if reviews_running() >= get_settings().max_concurrent_reviews:
                raise Busy("The server is already running the most reviews it allows at once. Try again in a minute; "
                           "questions still work meanwhile.")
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
        goal = "Full due-diligence review of the data room"
        working.open_pad(run.run_id, deal_id, "review", goal)
        ep = episodic.start(deal_id, run.run_id, "review", goal)
        run.emit({"type": "run_started", "agent": "deal_lead", "mode": "full"})
        try:
            paused = _invoke(run, {"question": None, "role": role})
            mem.set_deal_status(deal_id, "awaiting_approval" if paused else "complete")
            episodic.finish_review(ep, deal_id, "complete")
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            log.exception("Run failed")
            mem.set_deal_status(deal_id, "failed")
            episodic.finish_review(ep, deal_id, "failed", str(e))
            run.emit({"type": "run_failed", "agent": "deal_lead", "error": str(e)})
        finally:
            run.finish()

    if background:
        threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True, name=f"run-{run.run_id}").start()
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
        from app.agents.ask import answer_definition, answer_history

        set_context(deal_id, run.emit)
        asked = question
        # Working memory: a follow-up ("and for FY24?") carries the topic of the last exchange.
        q, prev = working.resolve_followup(deal_id, asked)
        key = None if prev else _answer_key(deal_id, asked, role)
        if key and key in _ANSWERS:
            for ev in _ANSWERS[key]:
                run.emit({**{k: v for k, v in ev.items() if k not in ("seq", "run_id")}, "cached": True})
            run.emit({"type": "run_finished", "agent": "deal_lead", "cached": True})
            run.finish()
            return
        _, ask_slots = _slots()
        ask_slots.acquire()
        working.open_pad(run.run_id, deal_id, "ask", q)
        ep = episodic.start(deal_id, run.run_id, "ask", asked)
        if prev:
            run.emit({"type": "followup_resolved", "agent": "deal_lead", "detail": f"Follow-up to: {prev}"})
        r = "team"
        try:
            r = route(asked)
            if r == "team" and prev:
                r = route(q)
            if r == "recall":
                answer_from_memory(deal_id, q, role)
            elif r == "out_of_scope":
                answer_out_of_scope(deal_id, asked)
            elif r == "seller_questions":
                answer_seller_questions(deal_id, asked)
            elif r == "definition":
                answer_definition(deal_id, asked)
            elif r == "history":
                answer_history(deal_id, asked)
            else:
                get_memory().add_timeline(deal_id, "question", asked, speaker="Deal team")
                run.emit({"type": "ask_received", "agent": "deal_lead", "question": asked})
                run.emit({"type": "ask_routed", "agent": "deal_lead", "route": "team"})
                _invoke(run, {"question": q, "role": role})
            ans = next((e for e in reversed(run.events) if e.get("type") == "answer"), {})
            if key and ans.get("answer"):
                _ANSWERS[key] = [ans]
                if len(_ANSWERS) > 500:
                    _ANSWERS.pop(next(iter(_ANSWERS)))
            episodic.finish(ep, "complete", f"Answered via {r}: {str(ans.get('answer') or '')[:200]}",
                            {"route": r, "followup_to": prev, "citations": len(ans.get("citations") or [])},
                            ["ask", "memo"] + (["deal_lead", "financial", "legal", "commercial", "red_team", "guardrails",
                                                "judge"] if r == "team" else []))
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            episodic.finish(ep, "failed", f"Question failed: {e}", {"route": r})
            log.exception("Ask failed")
            run.emit({"type": "run_failed", "agent": "deal_lead", "error": str(e)})
        finally:
            ask_slots.release()
            run.finish()

    if background:
        threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True, name=f"ask-{run.run_id}").start()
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
        working.open_pad(run.run_id, deal_id, "seller_qa", f"Review {len(answers)} seller answers")
        ep = episodic.start(deal_id, run.run_id, "seller_round", f"Review {len(answers)} answers from {sender}")
        try:
            out = review_answers(deal_id, run.run_id, answers, sender=sender, date=date, role=role)
            _sync_interactions(deal_id)
            counts = {k: v for k, v in out.items() if isinstance(v, (int, float, str))}
            episodic.finish(ep, "complete", f"Seller round from {sender}: " +
                            ", ".join(f"{k} {v}" for k, v in counts.items())[:300], counts, ["librarian", "red_team"])
            run.emit({"type": "seller_review_finished", "agent": "red_team", **out})
            run.emit({"type": "run_finished", "agent": "deal_lead"})
        except Exception as e:  # noqa: BLE001
            log.exception("Seller review failed")
            episodic.finish(ep, "failed", f"Seller round failed: {e}")
            run.emit({"type": "run_failed", "agent": "red_team", "error": str(e)})
        finally:
            run.finish()

    if background:
        threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True, name=f"qa-{run.run_id}").start()
    else:
        work()
    return run
