"""Live agent interactions: the run's event stream turned into an ordered list of steps (who passed what to whom),
so the dashboard can draw the network forming in real time, or replay a finished run step by step.

Every step comes from an event the agents emitted into shared deal memory; nothing is simulated. The mapping:
  triage                Librarian -> Deal Lead       filed data room
  plan                  Deal Lead -> specialist      tasks assigned (one step per specialist)
  work_started          specialist (activity)        starts a task
  fact / discrepancy    agent -> Deal memory         fact recorded / conflict logged
  finding_drafted       specialist -> Red Team       finding sent to be challenged
  challenge             Red Team -> owner            challenge raised
  finding_reworked      specialist -> Red Team       reworked finding
  debate_settled        Red Team -> owner            challenge settled
  verdict               Guardrails -> Deal Lead      kept or withheld after citation and number checks
  judge_verdict         Judge -> Deal Lead (or owner when downgraded/rejected)
  coverage              Deal Lead -> specialists     follow-up round, when new items were added
  memo / approval       Deal Lead -> IC (person)     memo drafted, approval requested
  ask_received / answer Person -> Deal Lead -> Person
  seller_answer         Seller -> Red Team
"""
from __future__ import annotations

import json
from datetime import datetime

from app.agents.trace import AGENT_NAMES
from app.memory.store import get_memory

NODES = {  # id: (label, role, x, y) on a 0..1 canvas: lead on top with the checks that report to it, specialists
    # around shared memory in the middle, the Red Team below them
    "librarian": ("Data Room Librarian", "intake", 0.08, 0.08),
    "deal_lead": ("Deal Lead", "lead", 0.45, 0.08),
    "human": ("Deal team / IC", "person", 0.86, 0.08),
    "guardrails": ("Guardrails", "check", 0.70, 0.32),
    "judge": ("Judge", "check", 0.93, 0.40),
    "financial": ("Financial & QoE", "specialist", 0.10, 0.54),
    "memory": ("Shared deal memory", "memory", 0.45, 0.50),
    "commercial": ("Commercial & Market", "specialist", 0.78, 0.68),
    "legal": ("Legal & Contracts", "specialist", 0.24, 0.86),
    "red_team": ("Red Team", "check", 0.55, 0.90),
    "seller": ("Seller", "external", 0.04, 0.92),
}
SPECIALISTS = ("financial", "legal", "commercial")


def _short(s, n: int = 80) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _p(v):
    return json.loads(v) if isinstance(v, str) else (v or {})


def steps_from_events(events: list[dict]) -> list[dict]:
    """events: dicts with type, agent, seq, ts (datetime or str) and the payload fields."""
    out: list[dict] = []
    t0 = None

    def add(ev, src, dst, kind, label):
        nonlocal t0
        ts = ev.get("_ts")
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except ValueError:
                ts = None
        t = 0.0
        if isinstance(ts, datetime):
            t0 = t0 or ts
            t = (ts - t0).total_seconds()
        out.append({"i": len(out), "seq": ev.get("seq", 0), "t": round(t, 2), "src": src, "dst": dst, "kind": kind,
                    "label": _short(label)})

    owner_of: dict[str, str] = {}
    for ev in events:
        ty, ag = ev.get("type"), ev.get("agent")
        f = _p(ev.get("finding"))
        if f.get("finding_id") and f.get("owner"):
            owner_of[f["finding_id"]] = f["owner"]
        if ty == "triage":
            add(ev, "librarian", "deal_lead", "result", f"Filed {ev.get('documents')} documents; "
                f"{len(ev.get('missing') or [])} items missing from the request list")
        elif ty == "plan":
            items = ev.get("items") or []
            by: dict[str, int] = {}
            for it in items:
                o = (it or {}).get("owner")
                if o in SPECIALISTS:
                    by[o] = by.get(o, 0) + 1
            for o, n in by.items():
                add(ev, "deal_lead", o, "assign", f"Assigns {n} task{'s' if n != 1 else ''} (round {ev.get('round')})")
        elif ty == "work_started" and ag in NODES:
            add(ev, ag, ag, "work", f"Starts: {ev.get('title')}")
        elif ty == "fact" and ag in NODES:
            fa = _p(ev.get("fact"))
            add(ev, ag, "memory", "memory", f"Records {fa.get('label') or fa.get('key') or 'a fact'}: {fa.get('value')} "
                f"{fa.get('unit') or ''}".strip())
        elif ty == "discrepancy" and ag in NODES:
            d = _p(ev.get("discrepancy"))
            add(ev, ag, "memory", "conflict", f"Logs a conflict on {d.get('label') or d.get('key')}: {d.get('value_a')} vs "
                f"{d.get('value_b')} {d.get('unit') or ''}".strip())
        elif ty == "finding_drafted" and ag in SPECIALISTS:
            add(ev, ag, "red_team", "result", f"Sends finding: {f.get('title')}")
        elif ty == "challenge":
            d = _p(ev.get("debate"))
            tgt = d.get("target_owner") or f.get("owner") or owner_of.get(d.get("finding_id"), "deal_lead")
            add(ev, "red_team", tgt if tgt in NODES else "deal_lead", "challenge",
                f"Challenges ({d.get('kind') or 'review'}): {d.get('message') or f.get('title')}")
        elif ty == "finding_reworked" and ag in SPECIALISTS:
            add(ev, ag, "red_team", "result", f"Reworks: {f.get('title')}")
        elif ty == "debate_settled":
            tgt = owner_of.get(ev.get("finding_id"), "deal_lead")
            add(ev, "red_team", tgt if tgt in NODES else "deal_lead", "result", f"Settles: {ev.get('outcome')}")
        elif ty == "verdict":
            act = ev.get("action") or "keep"
            add(ev, "guardrails", "deal_lead", "result" if act == "keep" else "challenge",
                f"{'Keeps' if act == 'keep' else 'Withholds'}: {f.get('title')}")
        elif ty == "judge_verdict":
            v = ev.get("verdict") or "upheld"
            if v == "upheld":
                add(ev, "judge", "deal_lead", "result", f"Upholds: {f.get('title')}")
            else:
                o = f.get("owner") or "deal_lead"
                add(ev, "judge", o if o in NODES else "deal_lead", "challenge", f"{v.capitalize()}s: {f.get('title')}")
        elif ty == "coverage" and int(ev.get("new_items") or 0) > 0:
            for o in (ev.get("covered") or SPECIALISTS):
                if o in SPECIALISTS:
                    add(ev, "deal_lead", o, "assign", f"Follow-up round: {ev.get('new_items')} new items")
                    break
        elif ty == "memo":
            add(ev, "deal_lead", "human", "result", f"Drafts the IC memo: score {ev.get('score')}/100, "
                f"{ev.get('recommendation')}")
        elif ty == "approval_requested":
            add(ev, "deal_lead", "human", "assign", "Asks a person to approve the memo")
        elif ty in ("memo_approved", "memo_sent_back"):
            add(ev, "human", "deal_lead", "result", "Approves the memo" if ty == "memo_approved" else "Sends the memo back")
        elif ty == "ask_received":
            add(ev, "human", "deal_lead", "assign", f"Asks: {ev.get('question')}")
        elif ty == "answer":
            add(ev, "deal_lead", "human", "result", f"Answers with {len(ev.get('citations') or [])} citations")
        elif ty == "seller_answer":
            add(ev, "seller", "red_team", "result", "Seller answer to review")
    return out


def runs(deal_id: str, limit: int = 40) -> list[dict]:
    """Recent runs that involved the agents (full reviews, team questions, seller rounds), newest first."""
    rows = get_memory()._rows("""SELECT run_id, min(ts) AS started, count(*) AS n FROM events WHERE deal_id=?
                                 GROUP BY 1 HAVING count(*) > 3 ORDER BY 2 DESC LIMIT ?""", [deal_id, limit])
    return [{"run_id": r["run_id"], "kind": "full review" if r["run_id"].startswith("run") else
             "question" if r["run_id"].startswith("ask") else "seller answers", "started": r["started"], "events": r["n"]}
            for r in rows]


def live(deal_id: str, run_id: str) -> dict:
    rows = get_memory()._rows("SELECT seq, ts, type, agent, payload FROM events WHERE deal_id=? AND run_id=? ORDER BY ts, seq",
                              [deal_id, run_id])
    evs = []
    for r in rows:
        p = _p(r["payload"])
        evs.append({**p, "type": r["type"], "agent": r["agent"], "seq": r["seq"], "_ts": r["ts"]})
    done = any(e["type"] in ("run_finished", "run_failed", "graph_paused") for e in evs)
    used = {"deal_lead"} | {s["src"] for s in steps_from_events(evs)} | {s["dst"] for s in steps_from_events(evs)}
    nodes = [{"id": k, "label": v[0], "role": v[1], "x": v[2], "y": v[3]} for k, v in NODES.items()
             if k in used or k not in ("seller",)]
    return {"run_id": run_id, "done": done, "nodes": nodes, "steps": steps_from_events(evs),
            "names": {**AGENT_NAMES, **{k: v[0] for k, v in NODES.items()}}}
