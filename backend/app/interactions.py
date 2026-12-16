"""Agent interaction graph: who handed what to whom during the deal's runs.

Built from shared deal memory, so every line is backed by real records:
  Data Room Librarian -> Deal Lead     filed data room (triage events)
  Deal Lead -> specialist              tasks assigned (work_items)
  specialist -> Red Team               findings sent for challenge (findings)
  Red Team -> specialist               challenges raised (debate)
  Red Team -> Deal Lead                missed angles suggested (debate, missed_angle)
  specialist -> specialist             one agent's finding becomes another's follow-up task
  agent <-> agent                      conflicting facts in the discrepancy log (facts + discrepancies)
  Red Team -> Guardrails -> Deal Lead  findings checked, then kept or withheld (verdict events)
  Guardrails -> Judge -> Deal Lead     High findings cross-examined; downgrades and rejections go back to the owner
  Seller -> Red Team                   seller answers reviewed (seller Q&A events)

`sync_to_graph` writes the same edges into the context graph (Neo4j when
configured) as (:Agent)-[:INTERACTS_WITH {kind, count}]->(:Agent).
"""
from __future__ import annotations

from collections import defaultdict

from app.agents.trace import AGENT_NAMES
from app.memory.store import get_memory

AGENTS = ["deal_lead", "librarian", "financial", "legal", "commercial", "red_team", "guardrails", "judge"]
TIER = {"librarian": 0, "deal_lead": 0, "financial": 1, "legal": 1, "commercial": 1, "red_team": 2, "guardrails": 2,
        "judge": 2, "seller": 2}
NAMES = {**AGENT_NAMES, "seller": "Seller (Q&A answers)"}
SPECIALISTS = ("financial", "legal", "commercial")
# Fixed layout (0..1, y down) so the picture reads the same on every deal:
# lead on top, specialists in the middle, the checks below and to the right.
POS = {"librarian": (0.10, 0.08), "deal_lead": (0.47, 0.08), "financial": (0.14, 0.50), "legal": (0.47, 0.50),
       "commercial": (0.78, 0.50), "red_team": (0.40, 0.92), "guardrails": (0.72, 0.92), "judge": (0.95, 0.62),
       "seller": (0.08, 0.92)}
ROLE = {"deal_lead": "lead", "librarian": "intake", "financial": "specialist", "legal": "specialist",
        "commercial": "specialist", "red_team": "check", "guardrails": "check", "judge": "check", "seller": "external"}
GROUP = {"task": "assigns work", "missed_angle": "assigns work", "handoff": "assigns work",
         "finding": "hands over results", "triage": "hands over results", "verify": "hands over results",
         "verdict": "hands over results", "seller_answer": "hands over results",
         "challenge": "challenges", "conflict": "challenges", "judge_send": "hands over results",
         "judge_upheld": "hands over results", "judge_down": "challenges"}


def _short(s: str | None, n: int = 90) -> str:
    s = (s or "").strip().replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def agent_interactions(deal_id: str) -> dict:
    mem = get_memory()
    rows = mem._rows
    edges: dict[tuple, dict] = {}

    def add(src: str, dst: str, kind: str, label: str, count: int, examples: list[str] | None = None):
        if not count or src == dst:
            return
        e = edges.setdefault((src, dst, kind), {"source": src, "target": dst, "kind": kind, "label": label,
                                                 "count": 0, "examples": []})
        e["count"] += int(count)
        for x in examples or []:
            if x and x not in e["examples"] and len(e["examples"]) < 3:
                e["examples"].append(_short(x))

    ev = defaultdict(int)
    for r in rows("SELECT type, agent, count(*) AS n FROM events WHERE deal_id=? GROUP BY 1, 2", [deal_id]):
        ev[(r["type"], r["agent"])] += r["n"]

    add("librarian", "deal_lead", "triage", "hands over the filed data room", ev[("triage", "librarian")])

    for r in rows("""SELECT owner, source, count(*) AS n, list(title) AS titles FROM work_items
                     WHERE deal_id=? GROUP BY 1, 2""", [deal_id]):
        if r["owner"] in AGENTS:
            label = "assigns tasks"
            add("deal_lead", r["owner"], "task", label, r["n"], (r["titles"] or [])[:3])

    for r in rows("""SELECT owner, count(*) AS n, list(title) AS titles FROM findings
                     WHERE deal_id=? GROUP BY 1""", [deal_id]):
        if r["owner"] in SPECIALISTS:
            add(r["owner"], "red_team", "finding", "sends findings to be challenged", r["n"], (r["titles"] or [])[:3])

    for r in rows("""SELECT challenger, target_owner, kind, count(*) AS n, list(message) AS msgs FROM debate
                     WHERE deal_id=? GROUP BY 1, 2, 3""", [deal_id]):
        if r["kind"] == "judge":
            continue
        if r["kind"] == "missed_angle":
            add("red_team", "deal_lead", "missed_angle", "suggests missed angles", r["n"], (r["msgs"] or [])[:3])
        elif r["target_owner"] in AGENTS:
            add(r["challenger"] or "red_team", r["target_owner"], "challenge",
                "challenges findings", r["n"], (r["msgs"] or [])[:3])

    # Specialist-to-specialist handoffs: one agent's finding becomes another agent's follow-up task.
    owner_of = {r["check_id"]: r["owner"] for r in rows(
        "SELECT check_id, owner FROM work_items WHERE deal_id=? AND check_id IS NOT NULL", [deal_id])}
    for d in rows("SELECT target_owner, message, evidence FROM debate WHERE deal_id=? AND kind='missed_angle'",
                  [deal_id]):
        for ev_ in d["evidence"] or []:
            dst = owner_of.get((ev_ or {}).get("check_id"))
            if dst in AGENTS:
                add(d["target_owner"], dst, "handoff", "finding feeds a follow-up task", 1, [d["message"]])

    # Cross-agent links through shared memory: facts from two agents that disagree.
    for r in rows("""SELECT fa.agent AS a, fb.agent AS b, count(*) AS n, list(d.summary) AS s
                     FROM discrepancies d
                     JOIN facts fa ON fa.fact_id = d.fact_a AND fa.deal_id = d.deal_id
                     JOIN facts fb ON fb.fact_id = d.fact_b AND fb.deal_id = d.deal_id
                     WHERE d.deal_id=? GROUP BY 1, 2""", [deal_id]):
        if r["a"] in AGENTS and r["b"] in AGENTS:
            add(r["b"], r["a"], "conflict", "flags facts that conflict", r["n"], (r["s"] or [])[:3])

    verdicts = ev[("verdict", "guardrails")]
    add("red_team", "guardrails", "verify", "passes reviewed findings for checking", verdicts)
    judged = rows("""SELECT target_owner, outcome, message FROM debate WHERE deal_id=? AND kind='judge'""", [deal_id])
    add("guardrails", "judge", "judge_send", "sends High findings to the Judge", len(judged))
    add("guardrails", "deal_lead", "verdict", "returns verified findings for the memo", max(0, verdicts - len(judged)))
    up = [j for j in judged if (j["outcome"] or "").startswith("upheld")]
    add("judge", "deal_lead", "judge_upheld", "confirms High findings for the memo", len(up), [j["message"] for j in up])
    for j in judged:
        if not (j["outcome"] or "").startswith("upheld") and j["target_owner"] in AGENTS:
            add("judge", j["target_owner"], "judge_down", "downgrades or rejects findings", 1, [j["message"]])

    seller = ev[("seller_answer", "red_team")]
    add("seller", "red_team", "seller_answer", "answers reviewed", seller)

    # Node weight: everything the agent did (tool calls + events).
    activity = defaultdict(int)
    for r in rows("SELECT agent, count(*) AS n FROM audit_log WHERE deal_id=? GROUP BY 1", [deal_id]):
        activity[r["agent"]] += r["n"]
    for (t, a), n in ev.items():
        activity[a] += n
    activity["seller"] = seller

    used = {e["source"] for e in edges.values()} | {e["target"] for e in edges.values()}
    ids = AGENTS + (["seller"] if "seller" in used else [])
    nodes = [{"id": a, "name": NAMES.get(a, a), "tier": TIER[a], "activity": activity[a],
              "external": a == "seller", "role": ROLE[a], "x": POS[a][0], "y": POS[a][1]} for a in ids]
    for e in edges.values():
        e["group"] = GROUP.get(e["kind"], "hands over results")
    out = sorted(edges.values(), key=lambda e: -e["count"])
    return {"deal_id": deal_id, "nodes": nodes, "edges": out,
            "total": sum(e["count"] for e in out), "has_run": bool(out)}


def sync_to_graph(deal_id: str) -> int:
    """Mirror the interaction edges into the context graph (Neo4j or local)."""
    from app.agents.trace import agent_node
    from app.graphdb.store import get_graph

    data = agent_interactions(deal_id)
    g = get_graph()
    pairs: dict[tuple, dict] = {}
    for e in data["edges"]:  # one INTERACTS_WITH edge per ordered pair; kinds listed on it
        p = pairs.setdefault((e["source"], e["target"]), {"count": 0, "kinds": [], "labels": []})
        p["count"] += e["count"]
        p["kinds"].append(e["kind"])
        p["labels"].append(f'{e["label"]} ({e["count"]})')
    for (s, t), p in pairs.items():
        src = agent_node(deal_id, s) if s in AGENTS else g.node(deal_id, "Agent", s, name=NAMES[s])
        g.edge(src, "INTERACTS_WITH", agent_node(deal_id, t), count=p["count"], kinds=", ".join(p["kinds"]),
               summary="; ".join(p["labels"]))
    g.flush()
    return len(pairs)
