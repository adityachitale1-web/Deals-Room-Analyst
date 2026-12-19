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
  facts        canonical facts (key, value, unit, period) with a source pointer
  discrepancies  automatic conflicts between facts with the same key
  questions    the Q&A tracker: follow-up questions for the seller
  audit_log    append-only, hash-chained record of every agent action
  approvals    the human sign-off on the latest IC memo (pending, approved, sent back)
  episodes     episodic memory: one row per run (review, question, seller round, upload),
               with its goal, outcome and a snapshot of the result; never cleared by a new run
  graph_nodes / graph_edges   local copy of the knowledge and context graphs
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
CREATE TABLE IF NOT EXISTS facts (
  deal_id VARCHAR, fact_id VARCHAR, run_id VARCHAR, key VARCHAR, label VARCHAR, entity VARCHAR, period VARCHAR,
  value DOUBLE, unit VARCHAR, kind VARCHAR, asserted_by VARCHAR, agent VARCHAR, source JSON, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS discrepancies (
  deal_id VARCHAR, disc_id VARCHAR, run_id VARCHAR, key VARCHAR, label VARCHAR, fact_a VARCHAR, fact_b VARCHAR,
  value_a DOUBLE, value_b DOUBLE, unit VARCHAR, delta DOUBLE, severity VARCHAR, summary VARCHAR, status VARCHAR,
  finding_id VARCHAR, question_id VARCHAR, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS questions (
  deal_id VARCHAR, question_id VARCHAR, run_id VARCHAR, question VARCHAR, category VARCHAR, priority VARCHAR,
  owner VARCHAR, source VARCHAR, linked_id VARCHAR, status VARCHAR, answer VARCHAR, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS audit_log (
  deal_id VARCHAR, seq BIGINT, ts TIMESTAMP, run_id VARCHAR, agent VARCHAR, action VARCHAR, inputs JSON,
  outputs JSON, docs_read JSON, prev_hash VARCHAR, hash VARCHAR);
CREATE TABLE IF NOT EXISTS graph_nodes (uid VARCHAR PRIMARY KEY, deal_id VARCHAR, label VARCHAR, graph VARCHAR, props JSON);
CREATE TABLE IF NOT EXISTS graph_edges (src VARCHAR, rel VARCHAR, dst VARCHAR, deal_id VARCHAR, props JSON);
CREATE TABLE IF NOT EXISTS episodes (
  episode_id VARCHAR PRIMARY KEY, deal_id VARCHAR, run_id VARCHAR, kind VARCHAR, goal VARCHAR, started_at TIMESTAMP,
  finished_at TIMESTAMP, status VARCHAR, summary VARCHAR, details JSON);
CREATE TABLE IF NOT EXISTS approvals (
  deal_id VARCHAR PRIMARY KEY, run_id VARCHAR, status VARCHAR, decided_by VARCHAR, note VARCHAR,
  requested_at TIMESTAMP, decided_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS finding_feedback (
  feedback_id VARCHAR PRIMARY KEY, deal_id VARCHAR, run_id VARCHAR, finding_id VARCHAR, check_id VARCHAR, title VARCHAR,
  severity VARCHAR, verdict VARCHAR, comment VARCHAR, reviewer VARCHAR, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS interviews (
  interview_id VARCHAR PRIMARY KEY, person VARCHAR, role VARCHAR, firm_type VARCHAR, held_on VARCHAR, quote VARCHAR,
  pain_points VARCHAR, what_changed VARCHAR, consent_to_quote BOOLEAN, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS llm_usage (
  deal_id VARCHAR, run_id VARCHAR, model VARCHAR, tier VARCHAR, input_tokens BIGINT, output_tokens BIGINT,
  cache_read_tokens BIGINT, cache_write_tokens BIGINT, seconds DOUBLE, cost_usd DOUBLE, created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS events (
  deal_id VARCHAR, run_id VARCHAR, seq INTEGER, ts TIMESTAMP, type VARCHAR, agent VARCHAR, payload JSON);
"""

_JSON_COLS = {"metric", "evidence", "meta", "breakdown", "questions", "payload", "source", "inputs", "outputs",
              "docs_read", "props", "details"}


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
        self._persist = path is None  # only the server's own store is synced to permanent storage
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
                    if k in _JSON_COLS and isinstance(v, str) and (v[:1] in ("{", "[", '"') or v in ("null", "true", "false")):
                        d[k] = json.loads(v)
                    elif isinstance(v, (dt.datetime, dt.date)):
                        d[k] = v.isoformat()
                out.append(d)
            return out

    def _exec(self, sql: str, params: list | None = None) -> None:
        with self._lock:
            self._con.execute(sql, params or [])
        if self._persist:
            from app import storage

            storage.push(get_settings().memory_db)

    def snapshot(self, dest) -> None:
        """A consistent copy of the database file, for permanent storage."""
        import shutil

        with self._lock:
            self._con.execute("CHECKPOINT")
            shutil.copyfile(get_settings().memory_db, dest)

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
        for t in ("work_items", "findings", "debate", "memo", "events", "facts", "discrepancies", "questions", "approvals"):
            self._exec(f"DELETE FROM {t} WHERE deal_id=?", [deal_id])

    # ---------- deleting a deal ----------
    def purge_deal(self, deal_id: str) -> dict:
        """Remove every row about a deal (findings, memo, timeline, audit trail, graphs, usage, feedback...).
        Returns the run ids it held, so their LangGraph checkpoints can be deleted too, and row counts."""
        runs = {r["run_id"] for t in ("episodes", "events", "findings") for r in
                self._rows(f"SELECT DISTINCT run_id FROM {t} WHERE deal_id=?", [deal_id]) if r["run_id"]}
        counts = {}
        tables = [r["table_name"] for r in self._rows(
            "SELECT table_name FROM information_schema.columns WHERE column_name='deal_id' GROUP BY table_name")]
        for t in tables:
            n = self._rows(f"SELECT COUNT(*) AS n FROM {t} WHERE deal_id=?", [deal_id])[0]["n"]
            if n:
                self._exec(f"DELETE FROM {t} WHERE deal_id=?", [deal_id])
                counts[t] = n
        return {"run_ids": sorted(runs), "rows": counts}

    # ---------- model usage (cost and speed per review) ----------
    def add_usage(self, deal_id, run_id, model, tier, inp, out, cache_read, cache_write, seconds, cost) -> None:
        self._exec("INSERT INTO llm_usage VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   [deal_id, run_id, model, tier, inp, out, cache_read, cache_write, seconds, cost, _now()])

    def usage(self, deal_id: str) -> list[dict]:
        return self._rows("SELECT * FROM llm_usage WHERE deal_id=? ORDER BY created_at", [deal_id])

    # ---------- practitioner feedback (kept across reviews) ----------
    def add_feedback(self, deal_id: str, finding: dict, verdict: str, comment: str, reviewer: str) -> None:
        """One reviewer verdict per finding: a newer verdict from the same reviewer replaces the older one."""
        self._exec("DELETE FROM finding_feedback WHERE finding_id=? AND reviewer=?", [finding["finding_id"], reviewer])
        self._exec("INSERT INTO finding_feedback VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   [new_id("fb"), deal_id, finding["run_id"], finding["finding_id"], finding["check_id"], finding["title"],
                    finding["severity"], verdict, comment, reviewer, _now()])

    def feedback(self, deal_id: str | None = None) -> list[dict]:
        if deal_id:
            return self._rows("SELECT * FROM finding_feedback WHERE deal_id=? ORDER BY created_at", [deal_id])
        return self._rows("SELECT * FROM finding_feedback ORDER BY created_at")

    def add_interview(self, rec: dict) -> None:
        self._exec("INSERT INTO interviews VALUES (?,?,?,?,?,?,?,?,?,?)",
                   [new_id("iv"), rec.get("person", ""), rec.get("role", ""), rec.get("firm_type", ""), rec.get("held_on", ""),
                    rec.get("quote", ""), rec.get("pain_points", ""), rec.get("what_changed", ""),
                    bool(rec.get("consent_to_quote")), _now()])

    def interviews(self) -> list[dict]:
        return self._rows("SELECT * FROM interviews ORDER BY created_at")

    # ---------- human approval of the IC memo ----------
    def request_approval(self, deal_id: str, run_id: str) -> None:
        self._exec("DELETE FROM approvals WHERE deal_id=?", [deal_id])
        self._exec("INSERT INTO approvals VALUES (?,?,'pending',NULL,NULL,?,NULL)", [deal_id, run_id, _now()])

    def decide_approval(self, deal_id: str, status: str, by: str, note: str) -> None:
        self._exec("UPDATE approvals SET status=?, decided_by=?, note=?, decided_at=? WHERE deal_id=?",
                   [status, by, note, _now(), deal_id])

    def approval(self, deal_id: str) -> dict | None:
        r = self._rows("SELECT * FROM approvals WHERE deal_id=?", [deal_id])
        return r[0] if r else None

    # ---------- episodes (episodic memory) ----------
    def add_episode(self, deal_id: str, run_id: str, kind: str, goal: str) -> str:
        eid = new_id("ep")
        self._exec("INSERT INTO episodes VALUES (?,?,?,?,?,?,NULL,'running','',?)",
                   [eid, deal_id, run_id, kind, goal, _now(), json.dumps({})])
        return eid

    def finish_episode(self, episode_id: str, status: str, summary: str, details: dict) -> None:
        self._exec("UPDATE episodes SET finished_at=?, status=?, summary=?, details=? WHERE episode_id=?",
                   [_now(), status, summary, json.dumps(details, default=str), episode_id])

    def episodes(self, deal_id: str, kind: str | None = None) -> list[dict]:
        sql = "SELECT * FROM episodes WHERE deal_id=?" + (" AND kind=?" if kind else "") + " ORDER BY started_at"
        return self._rows(sql, [deal_id, kind] if kind else [deal_id])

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
        return [r["payload"] for r in self._rows("SELECT payload FROM events WHERE deal_id=? ORDER BY ts, seq", [deal_id])]


    # ---------- facts, discrepancies, Q&A tracker ----------
    def add_fact(self, deal_id: str, run_id: str, f: dict) -> dict:
        row = {"deal_id": deal_id, "fact_id": new_id("fact"), "run_id": run_id, "key": f["key"], "label": f.get("label", f["key"]),
               "entity": f.get("entity") or "target", "period": f.get("period"), "value": float(f["value"]),
               "unit": f.get("unit", ""), "kind": f.get("kind", "data"), "asserted_by": f.get("asserted_by", "data room"),
               "agent": f.get("agent"), "source": json.dumps(f.get("source", {})), "created_at": _now()}
        self._exec("INSERT INTO facts VALUES (" + ",".join(["?"] * len(row)) + ")", list(row.values()))
        return self._rows("SELECT * FROM facts WHERE fact_id=?", [row["fact_id"]])[0]

    def facts(self, deal_id: str, key: str | None = None) -> list[dict]:
        if key:
            return self._rows("SELECT * FROM facts WHERE deal_id=? AND key=? ORDER BY created_at", [deal_id, key])
        return self._rows("SELECT * FROM facts WHERE deal_id=? ORDER BY key, created_at", [deal_id])

    def add_discrepancy(self, deal_id: str, run_id: str, d: dict) -> dict:
        row = {"deal_id": deal_id, "disc_id": new_id("disc"), "run_id": run_id, **{k: d.get(k) for k in (
            "key", "label", "fact_a", "fact_b", "value_a", "value_b", "unit", "delta", "severity", "summary")},
               "status": "open", "finding_id": d.get("finding_id"), "question_id": None, "created_at": _now()}
        self._exec("INSERT INTO discrepancies VALUES (" + ",".join(["?"] * len(row)) + ")", list(row.values()))
        return self._rows("SELECT * FROM discrepancies WHERE disc_id=?", [row["disc_id"]])[0]

    def update_discrepancy(self, disc_id: str, **fields) -> None:
        sets = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE discrepancies SET {sets} WHERE disc_id=?", list(fields.values()) + [disc_id])

    def discrepancies(self, deal_id: str) -> list[dict]:
        return self._rows("SELECT * FROM discrepancies WHERE deal_id=? ORDER BY created_at", [deal_id])

    def add_question(self, deal_id: str, run_id: str, q: dict) -> dict:
        dup = self._rows("SELECT * FROM questions WHERE deal_id=? AND question=?", [deal_id, q["question"]])
        if dup:
            return dup[0]
        row = {"deal_id": deal_id, "question_id": new_id("q"), "run_id": run_id, "question": q["question"],
               "category": q.get("category", "General"), "priority": q.get("priority", "Medium"), "owner": q.get("owner"),
               "source": q.get("source", "finding"), "linked_id": q.get("linked_id"), "status": "open", "answer": None,
               "created_at": _now()}
        self._exec("INSERT INTO questions VALUES (" + ",".join(["?"] * len(row)) + ")", list(row.values()))
        return self._rows("SELECT * FROM questions WHERE question_id=?", [row["question_id"]])[0]

    def get_question(self, question_id: str) -> dict | None:
        rows = self._rows("SELECT * FROM questions WHERE question_id=?", [question_id])
        return rows[0] if rows else None

    def update_question(self, question_id: str, **fields) -> dict | None:
        sets = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE questions SET {sets} WHERE question_id=?", list(fields.values()) + [question_id])
        return self.get_question(question_id)

    def questions(self, deal_id: str) -> list[dict]:
        return self._rows("""SELECT * FROM questions WHERE deal_id=? ORDER BY
            CASE priority WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END, created_at""", [deal_id])

    # ---------- audit trail (append-only, hash-chained) ----------
    def append_audit(self, deal_id: str, run_id: str, agent: str, action: str, inputs: dict, outputs: dict,
                     docs_read: list) -> dict:
        import hashlib

        with self._lock:
            last = self._con.execute("SELECT seq, hash FROM audit_log WHERE deal_id=? ORDER BY seq DESC LIMIT 1",
                                     [deal_id]).fetchone()
            seq, prev = (last[0] + 1, last[1]) if last else (1, "genesis")
            ts = _now()
            body = json.dumps([deal_id, seq, ts.isoformat(), run_id, agent, action, inputs, outputs, docs_read, prev],
                              sort_keys=True, default=str)
            h = hashlib.sha256(body.encode()).hexdigest()
            self._con.execute("INSERT INTO audit_log VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              [deal_id, seq, ts, run_id, agent, action, json.dumps(inputs, default=str),
                               json.dumps(outputs, default=str), json.dumps(docs_read, default=str), prev, h])
        return {"seq": seq, "hash": h, "prev_hash": prev, "ts": ts.isoformat(), "agent": agent, "action": action}

    def audit_log(self, deal_id: str, limit: int = 2000) -> list[dict]:
        return self._rows("SELECT * FROM audit_log WHERE deal_id=? ORDER BY seq LIMIT ?", [deal_id, limit])

    def verify_audit(self, deal_id: str) -> dict:
        import hashlib

        rows = self._rows("SELECT * FROM audit_log WHERE deal_id=? ORDER BY seq", [deal_id])
        prev = "genesis"
        for r in rows:
            body = json.dumps([r["deal_id"], r["seq"], r["ts"], r["run_id"], r["agent"], r["action"], r["inputs"],
                               r["outputs"], r["docs_read"], prev], sort_keys=True, default=str)
            if r["prev_hash"] != prev or hashlib.sha256(body.encode()).hexdigest() != r["hash"]:
                return {"intact": False, "broken_at": r["seq"], "entries": len(rows)}
            prev = r["hash"]
        return {"intact": True, "entries": len(rows), "head": prev}

    # ---------- graph local copy ----------
    def upsert_graph_node(self, uid: str, label: str, props: dict) -> None:
        self._exec("INSERT OR REPLACE INTO graph_nodes VALUES (?,?,?,?,?)",
                   [uid, props.get("deal_id"), label, props.get("graph"), json.dumps(props, default=str)])

    def upsert_graph_edge(self, src: str, rel: str, dst: str, props: dict) -> None:
        self._exec("DELETE FROM graph_edges WHERE src=? AND rel=? AND dst=?", [src, rel, dst])
        deal = src.split(":")[1] if ":" in src else None
        self._exec("INSERT INTO graph_edges VALUES (?,?,?,?,?)", [src, rel, dst, deal, json.dumps(props, default=str)])

    def graph_nodes(self) -> list[dict]:
        return self._rows("SELECT * FROM graph_nodes")

    def graph_edges(self) -> list[dict]:
        return self._rows("SELECT * FROM graph_edges")

    def delete_graph(self, deal_id: str, graph: str | None = None) -> None:
        if graph:
            uids = [r["uid"] for r in self._rows("SELECT uid FROM graph_nodes WHERE deal_id=? AND graph=?", [deal_id, graph])]
        else:
            uids = [r["uid"] for r in self._rows("SELECT uid FROM graph_nodes WHERE deal_id=?", [deal_id])]
        for u in uids:
            self._exec("DELETE FROM graph_edges WHERE src=? OR dst=?", [u, u])
            self._exec("DELETE FROM graph_nodes WHERE uid=?", [u])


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
