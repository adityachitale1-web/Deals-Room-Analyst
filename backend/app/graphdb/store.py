"""The deal's two graphs, in Neo4j with a local fallback.

  knowledge graph   what is true about the target: Company, Customer, Supplier,
                    Contract, Clause, Person, Document, DocumentVersion, Fact,
                    Period, and how they relate (party_to, contains, supersedes,
                    sourced_from, contradicts, ...)
  context graph     what the agents did and why: Question, Task, AgentRun,
                    ToolCall, Finding, Challenge, MemoLine, linked to the
                    documents they read and the facts they produced; plus the
                    team's memory: Episode, Procedure, Approval (human IC
                    sign-off) and Verdict (reviewer feedback)

Every write goes to a local NetworkX copy (persisted in the deal memory DB) and,
when NEO4J_URI is set and reachable, to Neo4j as well. Reads use Neo4j when it
is up and the local copy otherwise, so a paused Aura instance never breaks a
demo. `python -m app.graphdb.sync` pushes the local copy into Neo4j.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import networkx as nx

from app.config import get_settings

log = logging.getLogger(__name__)

KNOWLEDGE = {"Company", "Subsidiary", "Customer", "Supplier", "Lender", "Landlord", "Contract", "Clause", "Person",
             "Document", "Fact", "Period", "Issue", "Entity", "Counterparty", "Gap", "SellerAnswer", "Rule"}
CONTEXT = {"Question", "Task", "AgentRun", "ToolCall", "Finding", "Challenge", "MemoLine", "Agent",
           "Episode", "Procedure", "Approval", "Reviewer", "Verdict"}


QUERY_TIMEOUT_S = 30


def node_id(label: str, key: str) -> str:
    return f"{label}:{key}"


class _Neo4j:
    """Neo4j over Bolt, or over the HTTPS Query API when Bolt's port is unreachable
    (corporate proxies and some sandboxes only let HTTPS out). Same Cypher either way."""

    def __init__(self, uri: str, user: str, password: str, database: str = ""):
        self.driver = None
        self.http = None
        self.transport = "bolt"
        try:
            from neo4j import GraphDatabase

            self.driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=8, max_transaction_retry_time=5,
                                               connection_acquisition_timeout=15)
            self.driver.verify_connectivity()
        except Exception as bolt_err:  # noqa: BLE001
            if self.driver:
                self.driver.close()
                self.driver = None
            self._connect_http(uri, user, password, database, bolt_err)
        self._run("CREATE CONSTRAINT node_uid IF NOT EXISTS FOR (n:Node) REQUIRE n.uid IS UNIQUE")

    def _connect_http(self, uri: str, user: str, password: str, database: str, bolt_err: Exception) -> None:
        import os
        from urllib.parse import urlparse

        import httpx

        host = urlparse(uri).hostname
        verify = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE") or True
        self.http = httpx.Client(auth=(user, password), timeout=30, verify=verify)
        # Aura names the database after the instance id; self-managed servers use "neo4j".
        for db in [d for d in (database, (host or "").split(".")[0], user, "neo4j") if d]:
            url = f"https://{host}/db/{db}/query/v2"
            r = self.http.post(url, json={"statement": "RETURN 1"})
            if r.status_code in (200, 202):
                self.url, self.transport = url, "https"
                log.info("Bolt unavailable (%s); using the Neo4j HTTPS Query API at %s", type(bolt_err).__name__, url)
                return
        raise RuntimeError(f"Neo4j unreachable over Bolt ({bolt_err}) and HTTPS (last status {r.status_code})")

    def _run(self, cypher: str, **params) -> list[dict]:
        if self.driver:
            from neo4j import Query

            with self.driver.session() as s:  # every query has a time limit, so a slow instance can't hang the app
                return [r.data() for r in s.run(Query(cypher, timeout=QUERY_TIMEOUT_S), **params)]
        r = self.http.post(self.url, json={"statement": cypher, "parameters": params})
        body = r.json()
        if r.status_code not in (200, 202) or body.get("errors"):
            raise RuntimeError(f"Neo4j query failed: {body.get('errors') or r.status_code}")
        data = body.get("data") or {}
        return [dict(zip(data.get("fields", []), row)) for row in data.get("values", [])]

    def merge_nodes(self, rows: list[dict]) -> None:
        by_label: dict[str, list[dict]] = {}
        for r in rows:
            by_label.setdefault(r["label"], []).append(r)
        for label, items in by_label.items():
            for i in range(0, len(items), 500):
                self._run(f"UNWIND $rows AS r MERGE (n:Node {{uid: r.uid}}) SET n:`{label}`, n += r.props",
                          rows=[{"uid": x["uid"], "props": x["props"]} for x in items[i:i + 500]])

    def merge_edges(self, rows: list[dict]) -> None:
        by_rel: dict[str, list[dict]] = {}
        for r in rows:
            by_rel.setdefault(r["rel"], []).append(r)
        for rel, items in by_rel.items():
            for i in range(0, len(items), 500):
                self._run(f"UNWIND $rows AS r MATCH (a:Node {{uid: r.src}}), (b:Node {{uid: r.dst}}) "
                          f"MERGE (a)-[e:`{rel}`]->(b) SET e += r.props", rows=items[i:i + 500])

    def query(self, cypher: str, **params) -> list[dict]:
        return self._run(cypher, **params)

    def clear_deal(self, deal_id: str) -> None:
        self._run("MATCH (n:Node {deal_id: $d}) DETACH DELETE n", d=deal_id)

    def close(self):
        if self.driver:
            self.driver.close()
        if self.http:
            self.http.close()


def _clean(props: dict) -> dict:
    """Neo4j properties must be primitives or lists of primitives."""
    out = {}
    for k, v in props.items():
        if v is None:
            continue
        if isinstance(v, (str, int, float, bool)):
            out[k] = v
        elif isinstance(v, list) and all(isinstance(x, (str, int, float, bool)) for x in v):
            out[k] = v
        else:
            out[k] = json.dumps(v, default=str)
    return out


class DealGraph:
    def __init__(self):
        self.g = nx.MultiDiGraph()
        self._lock = threading.RLock()
        self._neo: _Neo4j | None = None
        self._neo_error: str | None = None
        self._last_try = 0.0
        self._pending_nodes: list[dict] = []
        self._pending_edges: list[dict] = []
        self._loaded = False

    # ------------------------------------------------------------ backend status
    def _connect(self) -> _Neo4j | None:
        s = get_settings()
        if not (s.neo4j_uri and s.neo4j_password):
            self._neo_error = "NEO4J_URI not set"
            return None
        # Concurrent callers wait briefly for one connection attempt; if it is slow they carry on with the local graph
        # instead of blocking the page.
        if not _CONNECT_LOCK.acquire(timeout=25):
            self._neo_error = self._neo_error or "Neo4j connection still being attempted"
            return self._neo
        try:
            if self._neo is None and time.time() - self._last_try > 30:
                self._last_try = time.time()
                try:
                    self._neo = _Neo4j(s.neo4j_uri, s.neo4j_username, s.neo4j_password, s.neo4j_database)
                    self._neo_error = None
                    log.info("Connected to Neo4j at %s", s.neo4j_uri)
                except Exception as e:  # noqa: BLE001
                    self._neo_error = f"{type(e).__name__}: {e}"[:300]
                    log.warning("Neo4j unavailable, using local graph: %s", self._neo_error)
        finally:
            _CONNECT_LOCK.release()
        return self._neo

    def status(self) -> dict:
        neo = self._connect()
        return {"backend": "neo4j" if neo else "local", "transport": neo.transport if neo else None, "neo4j_error": None if neo else self._neo_error,
                "nodes": self.g.number_of_nodes(), "edges": self.g.number_of_edges()}

    # ------------------------------------------------------------ persistence (local copy in DuckDB)
    def _ensure_loaded(self):
        if self._loaded:
            return
        from app.memory.store import get_memory

        mem = get_memory()
        for n in mem.graph_nodes():
            self.g.add_node(n["uid"], label=n["label"], **n["props"])
        for e in mem.graph_edges():
            self.g.add_edge(e["src"], e["dst"], key=e["rel"], rel=e["rel"], **e["props"])
        self._loaded = True

    # ------------------------------------------------------------ writes
    def node(self, deal_id: str, label: str, key: str, **props) -> str:
        from app.memory.store import get_memory

        uid = node_id(label, f"{deal_id}:{key}")
        props = {**_clean(props), "deal_id": deal_id, "key": key,
                 "graph": "context" if label in CONTEXT else "knowledge"}
        with self._lock:
            self._ensure_loaded()
            existing = self.g.nodes[uid] if uid in self.g else {}
            merged = {**{k: v for k, v in existing.items() if k != "label"}, **props}
            self.g.add_node(uid, label=label, **merged)
            get_memory().upsert_graph_node(uid, label, merged)
            self._pending_nodes.append({"uid": uid, "label": label, "props": merged})
        return uid

    def edge(self, src: str, rel: str, dst: str, **props) -> None:
        from app.memory.store import get_memory

        props = _clean(props)
        with self._lock:
            self._ensure_loaded()
            self.g.add_edge(src, dst, key=rel, rel=rel, **props)
            get_memory().upsert_graph_edge(src, rel, dst, props)
            self._pending_edges.append({"src": src, "rel": rel, "dst": dst, "props": props})

    def flush(self) -> dict:
        """Push pending writes to Neo4j. Called at the end of each agent step."""
        with self._lock:
            nodes, edges = self._pending_nodes, self._pending_edges
            self._pending_nodes, self._pending_edges = [], []
        neo = self._connect()
        if not neo or not (nodes or edges):
            return {"pushed": 0, "backend": "neo4j" if neo else "local"}
        try:
            neo.merge_nodes(nodes)
            neo.merge_edges(edges)
            return {"pushed": len(nodes) + len(edges), "backend": "neo4j"}
        except Exception as e:  # noqa: BLE001
            log.warning("Neo4j write failed; keeping local copy: %s", e)
            self._neo, self._neo_error = None, f"{type(e).__name__}: {e}"[:300]
            return {"pushed": 0, "backend": "local"}

    def clear_deal(self, deal_id: str, graph: str | None = None) -> None:
        from app.memory.store import get_memory

        with self._lock:
            self._ensure_loaded()
            drop = [n for n, d in self.g.nodes(data=True) if d.get("deal_id") == deal_id and (graph is None or d.get("graph") == graph)]
            self.g.remove_nodes_from(drop)
            get_memory().delete_graph(deal_id, graph)
        neo = self._connect()
        if neo:
            try:
                if graph:
                    neo.query("MATCH (n:Node {deal_id: $d, graph: $g}) DETACH DELETE n", d=deal_id, g=graph)
                else:
                    neo.clear_deal(deal_id)
            except Exception as e:  # noqa: BLE001
                log.warning("Neo4j clear failed: %s", e)

    def sync_all(self) -> dict:
        """Rebuild Neo4j from the local copy (e.g. after an Aura free instance was deleted)."""
        with self._lock:
            self._ensure_loaded()
            nodes = [{"uid": n, "label": d["label"], "props": {k: v for k, v in d.items() if k != "label"}}
                     for n, d in self.g.nodes(data=True)]
            edges = [{"src": u, "rel": d["rel"], "dst": v, "props": {k: x for k, x in d.items() if k != "rel"}}
                     for u, v, d in self.g.edges(data=True)]
            self._pending_nodes, self._pending_edges = nodes, edges
        return self.flush()

    # ------------------------------------------------------------ named queries
    # Each has a Cypher version (Neo4j) and a NetworkX version (local). Agents only call these.

    def neighbours(self, uid: str, rel: str | None = None, direction: str = "both") -> list[dict]:
        with self._lock:
            self._ensure_loaded()
            if uid not in self.g:
                return []
            out = []
            if direction in ("out", "both"):
                for _, v, d in self.g.out_edges(uid, data=True):
                    if rel is None or d["rel"] == rel:
                        out.append({"uid": v, "rel": d["rel"], "dir": "out", **self.g.nodes[v]})
            if direction in ("in", "both"):
                for u, _, d in self.g.in_edges(uid, data=True):
                    if rel is None or d["rel"] == rel:
                        out.append({"uid": u, "rel": d["rel"], "dir": "in", **self.g.nodes[u]})
            return out

    def nodes(self, deal_id: str, label: str | None = None, graph: str | None = None) -> list[dict]:
        with self._lock:
            self._ensure_loaded()
            return [{"uid": n, **d} for n, d in self.g.nodes(data=True)
                    if d.get("deal_id") == deal_id and (label is None or d["label"] == label)
                    and (graph is None or d.get("graph") == graph)]

    def customers_with_clause(self, deal_id: str, clause_type: str) -> list[dict]:
        """Customer -party_to-> Contract -contains-> Clause{type}. Returns customer, contract, clause."""
        neo = self._connect()
        if neo:
            try:
                return neo.query(
                    "MATCH (c:Customer {deal_id:$d})-[:PARTY_TO]->(k:Contract)-[:CONTAINS]->(cl:Clause {clause_type:$t}) "
                    "RETURN c.name AS customer, c.rev_rank AS rev_rank, c.rev_pct AS rev_pct, k.key AS contract, "
                    "cl.text AS clause, cl.citation AS citation ORDER BY c.rev_rank", d=deal_id, t=clause_type)
            except Exception as e:  # noqa: BLE001
                log.warning("Neo4j query failed, using local graph: %s", e)
        out = []
        with self._lock:
            self._ensure_loaded()
            for cl, d in self.g.nodes(data=True):
                if d.get("deal_id") != deal_id or d["label"] != "Clause" or d.get("clause_type") != clause_type:
                    continue
                for k, _, e in self.g.in_edges(cl, data=True):
                    if e["rel"] != "CONTAINS":
                        continue
                    for c, _, e2 in self.g.in_edges(k, data=True):
                        if e2["rel"] == "PARTY_TO" and self.g.nodes[c]["label"] == "Customer":
                            cn = self.g.nodes[c]
                            out.append({"customer": cn.get("name"), "rev_rank": cn.get("rev_rank"), "rev_pct": cn.get("rev_pct"),
                                        "contract": self.g.nodes[k].get("key"), "clause": d.get("text"),
                                        "citation": d.get("citation")})
        return sorted(out, key=lambda r: r.get("rev_rank") or 999)

    def subgraph(self, deal_id: str, graph: str = "knowledge", limit: int = 400) -> dict:
        """Nodes and edges for the UI graph view."""
        with self._lock:
            self._ensure_loaded()
            ns = [(n, d) for n, d in self.g.nodes(data=True) if d.get("deal_id") == deal_id and d.get("graph") == graph][:limit]
            keep = {n for n, _ in ns}
            if graph == "context":  # show the document versions the team's tool calls read
                docs = {v for u, v, d in self.g.edges(data=True) if u in keep and d["rel"] in ("READ", "CITES")}
                ns += [(n, self.g.nodes[n]) for n in docs if n not in keep]
                keep |= docs
            es = [(u, v, d) for u, v, d in self.g.edges(data=True) if u in keep and v in keep]
        return {
            "nodes": [{"id": n, "label": d["label"], "name": d.get("name") or d.get("title") or d.get("key"),
                       "props": {k: v for k, v in d.items() if k not in ("label",) and not str(k).startswith("_")}} for n, d in ns],
            "edges": [{"source": u, "target": v, "rel": d["rel"]} for u, v, d in es],
            "backend": self.status()["backend"],
        }


_CONNECT_LOCK = threading.Lock()
_graph: DealGraph | None = None
_glock = threading.Lock()


def get_graph() -> DealGraph:
    global _graph
    with _glock:
        if _graph is None:
            _graph = DealGraph()
        return _graph


def reset_graph() -> None:
    global _graph
    with _glock:
        _graph = None
