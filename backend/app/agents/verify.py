"""Quote and number fidelity: deterministic checks that a quote really says what the finding claims.

  quote_check(e)      the quoted text must appear in the cited document (whitespace, quote marks
                      and ellipses normalised). If it is not verbatim, a close match is accepted
                      only when every number and every negation in the quote also appear in the
                      matched source window, so a swapped figure or a dropped "not" fails.
  claim_numbers(f)    every number in a model-written claim must appear in the finding's quotes
                      or in its computed evidence (SQL rows, calculations, cells).

Used by the specialists' open reading pass (to drop unsupported quotes as they are drafted),
by the Guardrails (on every finding) and by the Judge.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache

from app.config import deal_cache

from app.vdr.ingest import connect

NUM = re.compile(r"(?<![A-Za-z])[-+]?\d[\d,]*(?:\.\d+)?%?")
NEG = re.compile(r"\b(not|no|never|without|unless|except|none|neither|nor|cannot|can't|won't|shall not|may not)\b", re.I)


def norm(s: str) -> str:
    s = (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace(" ", " ")
    s = re.sub(r"\s*(\.\.\.|…)\s*", " ", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def numbers(s: str) -> set[str]:
    out = set()
    for m in NUM.findall(s or ""):
        v = m.replace(",", "").rstrip("%").lstrip("+")
        if not v or v in ("-",):
            continue
        try:
            f = float(v)
        except ValueError:
            continue
        out.add(f"{f:g}")
    return out


def negations(s: str) -> set[str]:
    return {m.lower() for m in NEG.findall(s or "")}


@deal_cache(maxsize=512)
def _file_text(file: str) -> list[tuple[int | None, str, str]]:
    with connect() as con:
        rows = con.execute("""SELECT b.page, b.block_id, b.text FROM blocks b JOIN documents d USING (doc_id)
                              WHERE d.file=? ORDER BY b.seq""", [file]).fetchall()
    return [(p, bid, t or "") for p, bid, t in rows]


def clear_cache() -> None:
    _file_text.cache_clear()


def _window(src: str, q: str) -> tuple[float, str]:
    """Best fuzzy match of q inside src: (ratio, matched window)."""
    if not src or not q:
        return 0.0, ""
    L = len(q)
    best, at = 0.0, ""
    step = max(1, L // 6)
    for i in range(0, max(1, len(src) - L + 1), step):
        w = src[i:i + L]
        r = SequenceMatcher(None, q, w, autojunk=False).ratio()
        if r > best:
            best, at = r, w
    return best, at


def quote_check(e: dict) -> dict:
    """{'ok': bool, 'how': 'verbatim'|'close'|'missing'|'n/a', 'detail': str}"""
    q = e.get("quote")
    if e.get("type") not in ("doc", "search") or not q or not e.get("file"):
        return {"ok": True, "how": "n/a", "detail": ""}
    nq = norm(q)
    blocks = _file_text(e["file"])
    if not blocks:
        return {"ok": False, "how": "missing", "detail": f"{e['file']} is not in the data room"}
    scope = [t for p, bid, t in blocks if bid == e.get("block_id") or (e.get("page") and p == e.get("page"))] or \
            [t for _, _, t in blocks]
    for text in (" ".join(scope), " ".join(t for _, _, t in blocks)):
        if nq in norm(text):
            return {"ok": True, "how": "verbatim", "detail": ""}
    src = norm(" ".join(scope))
    if len(nq) > 1500:
        nq = nq[:1500]
    ratio, win = _window(src, nq)
    if ratio < 0.85:
        ratio2, win2 = _window(norm(" ".join(t for _, _, t in blocks)), nq)
        if ratio2 > ratio:
            ratio, win = ratio2, win2
    if ratio < 0.85:
        return {"ok": False, "how": "missing", "detail": f"quote not found in {e['file']} (best match {ratio:.0%})"}
    miss_n = numbers(nq) - numbers(win)
    neg_q, neg_w = negations(nq), negations(win)
    if miss_n:
        return {"ok": False, "how": "close", "detail": f"figures {', '.join(sorted(miss_n))} are not in the source"}
    if neg_q != neg_w:
        return {"ok": False, "how": "close", "detail": "a negation differs from the source wording"}
    return {"ok": True, "how": "close", "detail": f"close match ({ratio:.0%}), figures and negations intact"}


def _evidence_numbers(ev: list[dict]) -> set[str]:
    out: set[str] = set()
    for e in ev:
        for k in ("quote", "formula", "note", "summary"):
            out |= numbers(str(e.get(k) or ""))
        if e.get("result") is not None:
            try:
                r = float(e["result"])
                out |= {f"{r:g}", f"{round(r, 1):g}", f"{round(r):g}", f"{round(r * 100, 1):g}"}
            except (TypeError, ValueError):
                pass
        for row in e.get("rows") or []:
            for v in row if isinstance(row, (list, tuple)) else [row]:
                out |= numbers(str(v))
                try:
                    f = float(v)
                    out |= {f"{round(f, 1):g}", f"{round(f):g}"}
                except (TypeError, ValueError):
                    pass
        for c in e.get("cells") or []:
            out |= numbers(str(c.get("value") if isinstance(c, dict) else c))
    return out


def claim_numbers(f: dict) -> list[str]:
    """Numbers in the claim that no evidence item backs. Years and small counts (<= 10) are ignored."""
    have = _evidence_numbers(f.get("evidence") or [])
    bad = []
    for n in numbers(f.get("claim") or ""):
        x = float(n)
        if (x.is_integer() and 1990 <= x <= 2100) or (x.is_integer() and abs(x) <= 10):
            continue
        if n not in have:
            bad.append(n)
    return bad


# ------------------------------------------------------------------ grounded answers
GROUNDING = ("Use ONLY the context supplied in this message, which the team's own retrieval (data room index, deal memory "
             "and knowledge graph) found. Do not use outside or general knowledge. Add no number, name or date that is "
             "not in the context. If the context does not answer the question, say it is not found in the data room.")


def _trivial(n: str) -> bool:
    try:
        f = float(n)
    except ValueError:
        return False
    return (f.is_integer() and abs(f) <= 10) or (f.is_integer() and 1990 <= f <= 2100)


def ungrounded_numbers(text: str, context: str) -> set[str]:
    """Numbers in a model-written answer that appear nowhere in the context it was given."""
    return {n for n in numbers(text) - numbers(context) if not _trivial(n)}


def ask_grounded(system: str, context: str) -> str | None:
    """Have the model write from retrieved context only. Returns None (caller keeps its templated text)
    when the model is off or the answer contains numbers the context does not hold."""
    import logging

    from app.llm import ask_text

    text = ask_text(system + " " + GROUNDING, context)
    if not text:
        return None
    bad = ungrounded_numbers(text, context)
    if bad:
        logging.getLogger(__name__).warning("Model answer used numbers not in the retrieved context %s; using the template", sorted(bad))
        return None
    return text.strip()
