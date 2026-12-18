"""`search_deal_history`: any agent can search what was said in past meetings
and Ask-bar exchanges for this deal. The Red Team uses it to catch the seller
contradicting their own earlier statements."""
from __future__ import annotations

import re

from rank_bm25 import BM25Okapi

from app.memory.store import get_memory
from app.vdr.retrieval import expand_query, tokenize

_STOP = {"the", "a", "an", "of", "in", "on", "to", "and", "or", "is", "was", "what", "did", "about", "say",
         "said", "for", "at", "by", "with", "it", "be", "are", "we", "our", "they", "their", "that", "this",
         "first", "second", "third", "meeting", "management", "how", "who", "when", "does", "do"}

_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4}


def meeting_filter(query: str) -> int | None:
    q = query.lower()
    m = re.search(r"meeting\s*(?:#|no\.?|number)?\s*(\d+)", q)
    if m:
        return int(m.group(1))
    for word, n in _ORDINALS.items():
        if re.search(rf"\b{word}\s+meeting\b", q):
            return n
    return None


def search_deal_history(deal_id: str, query: str, k: int = 5, kinds: tuple[str, ...] = ("meeting",)) -> list[dict]:
    entries = [e for e in get_memory().timeline(deal_id) if e["kind"] in kinds]
    mno = meeting_filter(query)
    if mno is not None:
        entries = [e for e in entries if e.get("meeting_no") == mno] or entries
    if not entries:
        return []
    # Index each answer together with the question it responded to (the previous turn in the
    # same meeting), so "what did the CFO say about X" finds the reply even if X is only in the question.
    corpus = []
    for i, e in enumerate(entries):
        prev = entries[i - 1] if i and entries[i - 1].get("meeting_no") == e.get("meeting_no") else None
        context = prev["text"] if prev and prev.get("speaker") != e.get("speaker") else ""
        corpus.append(tokenize(f"{e.get('speaker') or ''} {e['text']} {context}"))
    q = [t for t in tokenize(query) if t not in _STOP] or tokenize(query)
    syn = [t for t in tokenize(expand_query(query)) if t not in _STOP and t not in q]   # paraphrases: synonyms at half weight
    bm = BM25Okapi(corpus)
    scores = bm.get_scores(q) + (0.5 * bm.get_scores(syn) if syn else 0)
    ranked = sorted(range(len(entries)), key=lambda i: scores[i], reverse=True)
    return [{**entries[i], "score": round(float(scores[i]), 3)} for i in ranked[:k] if scores[i] > 0]
