"""Keyword (BM25) search over the data room documents, with page citations."""
from __future__ import annotations

import re
from functools import lru_cache

from rank_bm25 import BM25Okapi

from app.data.dataroom import connect

_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-\.%]*")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


@lru_cache(maxsize=1)
def _index():
    with connect() as con:
        chunks = [
            {"chunk_id": i, "doc": d, "page": p, "text": t}
            for i, d, p, t in con.execute("SELECT chunk_id, doc, page, text FROM doc_chunks ORDER BY chunk_id").fetchall()
        ]
    return chunks, BM25Okapi([tokenize(c["text"]) for c in chunks])


def search_docs(query: str, k: int = 4, doc: str | None = None) -> list[dict]:
    chunks, bm25 = _index()
    scores = bm25.get_scores(tokenize(query))
    ranked = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)
    out = []
    for i in ranked:
        if scores[i] <= 0:
            break
        if doc and chunks[i]["doc"] != doc:
            continue
        out.append({**chunks[i], "score": round(float(scores[i]), 3)})
        if len(out) >= k:
            break
    return out


def full_text(doc: str) -> str:
    chunks, _ = _index()
    return " ".join(c["text"] for c in chunks if c["doc"] == doc)


def find_sentence(doc: str, pattern: str) -> tuple[str, int] | None:
    """Return (sentence, page) for the first sentence in `doc` matching regex `pattern`."""
    chunks, _ = _index()
    rx = re.compile(pattern, re.I)
    for c in chunks:
        if c["doc"] != doc:
            continue
        for sent in re.split(r"(?<=[.!?])\s+", c["text"]):
            if rx.search(sent):
                return sent.strip(), c["page"]
    return None


def reset_index() -> None:
    _index.cache_clear()
