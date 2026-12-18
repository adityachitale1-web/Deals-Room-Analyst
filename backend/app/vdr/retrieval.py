"""Hybrid retrieval over the data room.

  keyword   BM25 over every block: exact defined terms, clause numbers, IDs
  vector    dense vectors for meaning: OpenAI embeddings when a key is set,
            otherwise a local LSA model (TF-IDF + SVD), so it works offline
  fusion    reciprocal rank fusion of the two rankings
  filters   permissions (role), folder, document kind, and versions:
            by default only the latest version of each document family and
            never a duplicate copy ("latest executed unless asked")

Below a relevance floor the answer is an explicit "not found in VDR" with the
folders that were searched, never a guess.
"""
from __future__ import annotations

import json
import logging
import re
from functools import lru_cache

import numpy as np
from rank_bm25 import BM25Okapi

from app.vdr.acl import DEFAULT_ROLE, allowed
from app.vdr.ingest import connect

log = logging.getLogger(__name__)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-\.%]*")
RRF_K = 60


QUERY_STOP = {"is", "there", "any", "what", "the", "a", "an", "of", "in", "on", "to", "and", "or", "for", "how", "much",
              "does", "do", "we", "they", "it", "its", "are", "was", "be", "which", "who", "about", "have", "has",
              "our", "their", "this", "that", "with", "by", "at", "from", "as", "can", "will", "should", "main"}


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


@lru_cache(maxsize=1)
def _index():
    with connect() as con:
        cols = ["block_id", "doc_id", "seq", "kind", "page", "bbox", "section", "text", "table_rows",
                "file", "path", "folder", "category", "family", "version", "status", "doc_date", "counterparty",
                "access", "is_latest", "duplicate_of", "superseded_by", "doc_type"]
        rows = con.execute(f"""SELECT b.block_id, b.doc_id, b.seq, b.kind, b.page, b.bbox, b.section, b.text, b.table_rows,
            d.file, d.path, d.folder, d.category, d.family, d.version, d.status, d.doc_date, d.counterparty,
            d.access, d.is_latest, d.duplicate_of, d.superseded_by, d.doc_type
            FROM blocks b JOIN documents d USING (doc_id) ORDER BY b.block_id""").fetchall()
    blocks = []
    for r in rows:
        b = dict(zip(cols, r))
        b["bbox"] = json.loads(b["bbox"]) if b["bbox"] else None
        b["table_rows"] = json.loads(b["table_rows"]) if b["table_rows"] else None
        b["doc_date"] = b["doc_date"].isoformat() if b["doc_date"] else None
        blocks.append(b)
    texts = [f"{b['file']} {b['section'] or ''} {b['text']}" for b in blocks]
    bm25 = BM25Okapi([tokenize(t) for t in texts])
    vec = _Vectors(texts)
    return blocks, bm25, vec


class _Vectors:
    """Dense vectors: OpenAI embeddings if available, else LSA (works offline)."""

    def __init__(self, texts: list[str]):
        from app.llm import embed

        self.kind = "lsa"
        emb = embed(texts)
        if emb is not None:
            self.kind, self.m = "openai", self._norm(np.array(emb, dtype=np.float32))
            return
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer

        self.tfidf = TfidfVectorizer(sublinear_tf=True, ngram_range=(1, 2), min_df=1, stop_words="english")
        x = self.tfidf.fit_transform(texts)
        self.svd = TruncatedSVD(n_components=min(128, x.shape[1] - 1, x.shape[0] - 1), random_state=0)
        self.m = self._norm(self.svd.fit_transform(x))

    @staticmethod
    def _norm(m: np.ndarray) -> np.ndarray:
        n = np.linalg.norm(m, axis=1, keepdims=True)
        n[n == 0] = 1
        return m / n

    def query(self, q: str) -> np.ndarray:
        if self.kind == "openai":
            from app.llm import embed

            e = embed([q])
            v = np.array(e[0], dtype=np.float32) if e else np.zeros(self.m.shape[1], dtype=np.float32)
        else:
            v = self.svd.transform(self.tfidf.transform([q]))[0]
        n = np.linalg.norm(v)
        return self.m @ (v / n if n else v)


def citation(b: dict, snippet: str | None = None) -> dict:
    return {"type": "doc", "doc_id": b["doc_id"], "file": b["file"], "path": b["path"], "page": b["page"],
            "bbox": b["bbox"], "section": b["section"], "block_id": b["block_id"], "kind": b["kind"],
            "version": b["version"], "status": b["status"], "doc_date": b["doc_date"], "access": b["access"],
            "quote": (snippet or b["text"])[:500]}


def search(query: str, *, role: str = DEFAULT_ROLE, k: int = 5, folders: list[str] | None = None,
           kinds: list[str] | None = None, include_versions: bool = False, file: str | None = None,
           min_score: float = 0.12, doc_types: list[str] | None = None) -> dict:
    blocks, bm25, vec = _index()
    terms = [t for t in tokenize(query) if t not in QUERY_STOP] or tokenize(query)
    kw = bm25.get_scores(terms)
    dense = vec.query(query)

    def ok(i: int) -> bool:
        b = blocks[i]
        if not allowed(role, b["access"]):
            return False
        if b["duplicate_of"]:
            return False
        if not include_versions and b["superseded_by"]:
            return False
        if folders and b["folder"] not in folders and b["category"] not in folders:
            return False
        if doc_types and b["doc_type"] not in doc_types:
            return False
        if b["kind"] not in (kinds or ["paragraph", "table", "footnote"]):
            return False
        if file and b["file"] != file:
            return False
        return True

    idx = [i for i in range(len(blocks)) if ok(i)]
    kw_rank = sorted(idx, key=lambda i: kw[i], reverse=True)
    dn_rank = sorted(idx, key=lambda i: dense[i], reverse=True)
    fused: dict[int, float] = {}
    for r, i in enumerate(kw_rank[:50]):
        if kw[i] > 0:
            fused[i] = fused.get(i, 0) + 1 / (RRF_K + r)
    for r, i in enumerate(dn_rank[:50]):
        fused[i] = fused.get(i, 0) + 1 / (RRF_K + r)
    ranked = sorted(fused, key=fused.get, reverse=True)
    # A hit needs real keyword support, or (with proper embeddings) a strong semantic match.
    hits = [i for i in ranked if kw[i] >= 3.0 or (dense[i] >= min_score and
                                                  (kw[i] > 0.5 or (vec.kind == "openai" and dense[i] >= 0.4)))][:k]
    restricted = sum(1 for i in range(len(blocks)) if not allowed(role, blocks[i]["access"]) and kw[i] >= 3.0)
    if not hits:
        searched = sorted({blocks[i]["folder"] for i in idx})
        return {"found": False, "message": "Not found in VDR", "searched_folders": searched,
                "restricted_matches": restricted, "results": []}
    results = []
    for i in hits:
        b = blocks[i]
        warn = None
        if b["family"] and b["status"] in ("draft", "redline") and not b["superseded_by"]:
            warn = f"No executed version of {b['family']} in the data room; this is the latest {b['status']}."
        results.append({**citation(b), "score": round(fused[i], 4), "keyword": round(float(kw[i]), 2),
                        "semantic": round(float(dense[i]), 3), "version_note": warn})
    return {"found": True, "results": results, "restricted_matches": restricted, "vector_model": vec.kind}


def document_blocks(doc_id: str) -> list[dict]:
    blocks, _, _ = _index()
    return [b for b in blocks if b["doc_id"] == doc_id]


def find_sentence(file: str, pattern: str, role: str = DEFAULT_ROLE) -> dict | None:
    """First block of `file` (latest version) whose text matches regex `pattern`, as a citation."""
    blocks, _, _ = _index()
    rx = re.compile(pattern, re.I)
    mine = [b for b in blocks if b["file"] == file]
    if mine and not any(allowed(role, b["access"]) for b in mine):
        raise PermissionError(f"{file} is restricted for role '{role}'")
    for b in mine:
        if not allowed(role, b["access"]):
            continue
        parts = b["text"].split("\n") if b["kind"] == "table" else re.split(r"(?<=[.!?])\s+", b["text"])
        for sent in parts:
            if rx.search(sent):
                return citation(b, sent.strip())
    return None


def stats() -> dict:
    """Size of the document index (semantic memory)."""
    with connect() as con:
        docs, latest = con.execute("SELECT count(*), count(*) FILTER (WHERE is_latest) FROM documents").fetchone()
        blocks = con.execute("SELECT count(*) FROM blocks").fetchone()[0]
    return {"documents": docs, "latest_documents": latest, "passages": blocks}


def reset() -> None:
    from app.agents.toolbelt import _paths

    _index.cache_clear()
    _paths.cache_clear()
