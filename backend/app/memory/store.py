"""Shared deal memory.

One DuckDB file holds the memory for every deal. It is keyed by deal, not by
chat session, which is how the team can answer a question in meeting 3 about
something said in meeting 1. Tables:

  deals        one row per deal (mandate, status, score)
  work_items   the Deal Lead's plan, round by round
  findings     the findings board (owner, evidence, confidence, status)
  debate       every Red Team challenge and how it was settled
  timeline     meetings, questions and answers, with date and speaker
  memo         the latest IC memo per deal
  events       the full event stream of each run (for replaying the UI)
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import uuid
from typing import Any

import duckdb

from app.config import get_settings

_SCHEMA = """
CREATE TABLE IF NOT EXISTS deals (
  deal_id VARCHAR PRIMARY KEY, name VARCHAR, target VARCHAR, mandate VARCHAR,
  status VARCHAR, created_at TIMESTAMP, updated_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS work_items (
  deal_id VARCHAR, item_id VARCHAR, run_id VARCHAR, owner VARCHAR, title VARCHAR,
  check_id VARCHAR, source VARCHAR, plan_round INTEGER, status VARCHAR, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS findings (
  deal_id VARCHAR, finding_id VARCHAR, run_id VARCHAR, owner VARCHAR, check_id VARCHAR,
  title VARCHAR, category VARCHAR, kind VARCHAR, severity VARCHAR, claim VARCHAR, so_what VARCHAR,
  metric JSON, evidence JSON, confidence DOUBLE, status VARCHAR, status_reason VARCHAR,
  rt_reviewed BOOLEAN, rework_count INTEGER, created_at TIMESTAMP, updated_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS debate (
  deal_id VARCHAR, debate_id VARCHAR, run_id VARCHAR, round INTEGER, challenger VARCHAR,
  target_owner VARCHAR, finding_id VARCHAR, kind VARCHAR, message VARCHAR, evidence JSON,
  outcome VARCHAR, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS timeline (
  deal_id VARCHAR, entry_id VARCHAR, ts TIMESTAMP, kind VARCHAR, meeting_no INTEGER,
  meeting_title VARCHAR, speaker VARCHAR, text VARCHAR, meta JSON);
CREATE TABLE IF NOT EXISTS memo (
  deal_id VARCHAR PRIMARY KEY, run_id VARCHAR, markdown VARCHAR, score INTEGER,
  recommendation VARCHAR, breakdown JSON, questions JSON, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS events (
  deal_id VARCHAR, run_id VARCHAR, seq INTEGER, ts TIMESTAMP, type VARCHAR, agent VARCHAR, payload JSON);
"""

_JSON_COLS = {"metric", "evidence", "meta", "breakdown", "questions", "payload"}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


class DealMemory:
    """Thread-safe wrapper: one connection, one lock. Agents run in parallel
    threads, so every read and write goes through the lock."""

    def __init__(self, path: str | None = None):
        s = get_settings()
        s.work_dir.mkdir(parents=True, exist_ok=True)
        self._con = duckdb.connect(path or str(s.memory_db))
        self._lock = threading.RLock()
        self._con.execute(_SCHEMA)

    # ---------- helpers ----------
    def _rows(self, sql: str, params: list | None = None) -> list[dict]:
        with self._lock:
            cur = self._con.execute(sql, params or [])
            cols = [d[0] for d in cur.description]
            out = []
            for r in cur.fetchall():
                d = dict(zip(cols, r))
                for k, v in d.items():
                    if k in _JSON_COLS and isinstance(v, str):
                        d[k] = json.loads(v)
                    elif isinstance(v, (dt.datetime, dt.date)):
                        d[k] = v.isoformat()
                out.append(d)
            return out

    def _exec(self, sql: str, params: list | None = None) -> None:
        with self._lock:
            self._con.execute(sql, params or [])

    # ---------- deals ----------
    def upsert_deal(self, deal_id: str, name: str, target: str, mandate: str) -> dict:
        if self.get_deal(deal_id):
            self._exec("UPDATE deals SET name=?, target=?, mandate=?, updated_at=? WHERE deal_id=?",
                       [name, target, mandate, _now(), deal_id])
        else:
            self._exec("INSERT INTO deals VALUES (?,?,?,?,?,?,?)",
                       [deal_id, name, target, mandate, "new", _now(), _now()])
        return self.get_deal(deal_id)  # type: ignore[return-value]

    def set_deal_status(self, deal_id: str, status: str) -> None:
        self._exec("UPDATE deals SET status=?, updated_at=? WHERE deal_id=?", [status, _now(), deal_id])

    def get_deal(self, deal_id: str) -> dict | None:
        rows = self._rows("SELECT * FROM deals WHERE deal_id=?", [deal_id])
        return rows[0] if rows else None

    def list_deals(self) -> list[dict]:
        return self._rows("SELECT * FROM deals ORDER BY created_at")

    def reset_analysis(self, deal_id: str) -> None:
        """Clear the previous run's analysis but keep the deal timeline (meetings, Q&A)."""
        for t in ("work_items", "findings", "debate", "memo", "events"):
            self._exec(f"DELETE FROM {t} WHERE deal_id=?", [deal_id])

    # ---------- plan ----------
    def add_work_item(self, deal_id: str, run_id: str, owner: str, title: str, check_id: str | None,
                      source: str, plan_round: int) -> dict:
        item = {"deal_id": deal_id, "item_id": new_id("wi"), "run_id": run_id, "owner": owner, "title": title,
                "check_id": check_id, "source": source, "plan_round": plan_round, "status": "assigned",
                "created_at": _now()}
        self._exec("INSERT INTO work_items VALUES (?,?,?,?,?,?,?,?,?,?)", list(item.values()))
        item["created_at"] = item["created_at"].isoformat()
        return item

    def set_work_item_status(self, item_id: str, status: str) -> None:
        self._exec("UPDATE work_items SET status=? WHERE item_id=?", [status, item_id])

    def work_items(self, deal_id: str) -> list[dict]:
        return self._rows("SELECT * FROM work_items WHERE deal_id=? ORDER BY plan_round, created_at", [deal_id])

    # ---------- findings ----------
    def add_finding(self, deal_id: str, run_id: str, f: dict) -> dict:
        row = {
            "deal_id": deal_id, "finding_id": f.get("finding_id") or new_id("f"), "run_id": run_id,
            "owner": f["owner"], "check_id": f.get("check_id"), "title": f["title"],
            "category": f.get("category", "General"), "kind": f.get("kind", "risk"),
            "severity": f.get("severity", "Medium"), "claim": f.get("claim", ""), "so_what": f.get("so_what", ""),
            "metric": json.dumps(f.get("metric", {})), "evidence": json.dumps(f.get("evidence", [])),
            "confidence": float(f.get("confidence", 0.5)), "status": f.get("status", "open"),
            "status_reason": f.get("status_reason"), "rt_reviewed": False, "rework_count": 0,
            "created_at": _now(), "updated_at": _now(),
        }
        self._exec("INSERT INTO findings VALUES (" + ",".join(["?"] * len(row)) + ")", list(row.values()))
        return self.get_finding(row["finding_id"])  # type: ignore[return-value]

    def update_finding(self, finding_id: str, **fields: Any) -> dict:
        if not fields:
            return self.get_finding(finding_id)  # type: ignore[return-value]
        sets, vals = [], []
        for k, v in fields.items():
            sets.append(f"{k}=?")
            vals.append(json.dumps(v) if k in _JSON_COLS else v)
        sets.append("updated_at=?")
        vals.append(_now())
        self._exec(f"UPDATE findings SET {', '.join(sets)} WHERE finding_id=?", vals + [finding_id])
        return self.get_finding(finding_id)  # type: ignore[return-value]

    def get_finding(self, finding_id: str) -> dict | None:
        rows = self._rows("SELECT * FROM findings WHERE finding_id=?", [finding_id])
        return rows[0] if rows else None

    def findings(self, deal_id: str, status: str | None = None) -> list[dict]:
        if status:
            return self._rows("SELECT * FROM findings WHERE deal_id=? AND status=? ORDER BY created_at", [deal_id, status])
        return self._rows("SELECT * FROM findings WHERE deal_id=? ORDER BY created_at", [deal_id])

    # ---------- debate ----------
    def add_debate(self, deal_id: str, run_id: str, round_no: int, challenger: str, target_owner: str,
                   finding_id: str | None, kind: str, message: str, evidence: list | None = None) -> dict:
        row = [deal_id, new_id("d"), run_id, round_no, challenger, target_owner, finding_id, kind, message,
               json.dumps(evidence or []), "pending", _now()]
        self._exec("INSERT INTO debate VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", row)
        return self._rows("SELECT * FROM debate WHERE debate_id=?", [row[1]])[0]

    def settle_debate(self, debate_id: str, outcome: str) -> None:
        self._exec("UPDATE debate SET outcome=? WHERE debate_id=?", [outcome, debate_id])

    def debates(self, deal_id: str) -> list[dict]:
        return self._rows("SELECT * FROM debate WHERE deal_id=? ORDER BY created_at", [deal_id])

    # ---------- timeline ----------
    def add_timeline(self, deal_id: str, kind: str, text: str, *, speaker: str | None = None,
                     meeting_no: int | None = None, meeting_title: str | None = None,
                     ts: dt.datetime | None = None, meta: dict | None = None) -> dict:
        row = [deal_id, new_id("t"), ts or _now(), kind, meeting_no, meeting_title, speaker, text, json.dumps(meta or {})]
        self._exec("INSERT INTO timeline VALUES (?,?,?,?,?,?,?,?,?)", row)
        return self._rows("SELECT * FROM timeline WHERE entry_id=?", [row[1]])[0]

    def timeline(self, deal_id: str) -> list[dict]:
        return self._rows("SELECT * FROM timeline WHERE deal_id=? ORDER BY ts, entry_id", [deal_id])

    def has_meeting(self, deal_id: str, meeting_no: int) -> bool:
        return bool(self._rows("SELECT 1 FROM timeline WHERE deal_id=? AND meeting_no=? LIMIT 1", [deal_id, meeting_no]))

    def next_meeting_no(self, deal_id: str) -> int:
        r = self._rows("SELECT COALESCE(MAX(meeting_no),0)+1 AS n FROM timeline WHERE deal_id=?", [deal_id])
        return int(r[0]["n"])

    # ---------- memo ----------
    def save_memo(self, deal_id: str, run_id: str, markdown: str, score: int, recommendation: str,
                  breakdown: dict, questions: list) -> None:
        self._exec("DELETE FROM memo WHERE deal_id=?", [deal_id])
        self._exec("INSERT INTO memo VALUES (?,?,?,?,?,?,?,?)",
                   [deal_id, run_id, markdown, score, recommendation, json.dumps(breakdown), json.dumps(questions), _now()])

    def memo(self, deal_id: str) -> dict | None:
        rows = self._rows("SELECT * FROM memo WHERE deal_id=?", [deal_id])
        return rows[0] if rows else None

    # ---------- events ----------
    def add_event(self, deal_id: str, run_id: str, seq: int, ev: dict) -> None:
        self._exec("INSERT INTO events VALUES (?,?,?,?,?,?,?)",
                   [deal_id, run_id, seq, _now(), ev.get("type"), ev.get("agent"), json.dumps(ev)])

    def events(self, deal_id: str) -> list[dict]:
        return [r["payload"] for r in self._rows("SELECT payload FROM events WHERE deal_id=? ORDER BY seq", [deal_id])]


_memory: DealMemory | None = None
_mem_lock = threading.Lock()


def get_memory() -> DealMemory:
    global _memory
    with _mem_lock:
        if _memory is None:
            _memory = DealMemory()
        return _memory


def set_memory(mem: DealMemory | None) -> None:
    """Used by tests to swap in a fresh in-memory store."""
    global _memory
    with _mem_lock:
        _memory = mem
