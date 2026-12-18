"""Semantic memory: what the team knows, independent of any one run.

  * the document index (hybrid keyword and vector search over the data room)
  * the fact store (canonical figures with their source)
  * the knowledge graph (companies, customers, contracts, clauses) in Neo4j
  * the rule packs (deal type, country, sector) and the glossary of deal terms
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

PACKS = Path(__file__).resolve().parents[2] / "packs"


@lru_cache(maxsize=1)
def glossary() -> dict[str, dict]:
    return yaml.safe_load((PACKS / "glossary.yaml").read_text(encoding="utf-8")) or {}


DEFINE = re.compile(r"^\s*(what(?:'s| is| are| does)|define|definition of|meaning of|explain)\b", re.I)


FILLER = {"what", "whats", "is", "are", "a", "an", "the", "does", "do", "mean", "means", "meant", "define", "definition",
          "of", "meaning", "explain", "s", "by", "in", "term", "terms", "pe", "private", "equity", "deal", "deals",
          "please", "can", "you", "me", "an", "exactly", "simple", "plain", "english", "words", "dd", "diligence", "due"}


def lookup(question: str) -> tuple[str, dict] | None:
    """The glossary term a pure definition question asks about ("What is NRR?", "What does change of control mean?").
    Questions about this deal's own figures ("What is the NRR at December 2025?") are not definitions."""
    if not DEFINE.search(question):
        return None
    q = question.lower()
    best = None
    for term, e in glossary().items():
        for a in e.get("aliases", []) + [term.lower()]:
            if re.search(rf"(?<![a-z]){re.escape(a.lower())}(?![a-z])", q) and (not best or len(a) > len(best[2])):
                best = (term, e, a)
    if not best:
        return None
    rest = re.sub(rf"(?<![a-z]){re.escape(best[2].lower())}(?![a-z])", " ", q)
    if [w for w in re.findall(r"[a-z0-9]+", rest) if w not in FILLER]:
        return None
    return best[0], best[1]


def summary(deal_id: str) -> dict:
    from app.graphdb.store import get_graph
    from app.memory.store import get_memory
    from app.vdr import retrieval

    out = {"facts": len(get_memory().facts(deal_id)), "glossary_terms": len(glossary()), "vectors": retrieval.vector_kind()}
    try:
        out["index"] = retrieval.stats()
    except Exception:  # noqa: BLE001
        out["index"] = {}
    try:
        g = get_graph()
        out["knowledge_graph"] = {k: len(v) for k, v in g.subgraph(deal_id, "knowledge", 5000).items()
                                  if k in ("nodes", "edges")}
    except Exception:  # noqa: BLE001
        out["knowledge_graph"] = {}
    return out
