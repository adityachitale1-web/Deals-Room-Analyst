"""Reuse the model's earlier reading of documents that have not changed.

The open reading pass and contract clause extraction are the only steps that send whole documents to the model.
Their results are kept per deal, keyed by the exact text that was read, so a re-review after new documents arrive
sends only the new or changed text to the model. Every rule-based check still runs on the whole data room, which
takes seconds and costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from app.config import get_settings

_lock = threading.Lock()
_stats: dict[str, dict[str, int]] = {}


def _path() -> Path:
    return Path(get_settings().deal_work_dir) / "model_cache.json"


def key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


def _load() -> dict:
    p = _path()
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def get(kind: str, k: str):
    with _lock:
        hit = _load().get(kind, {}).get(k)
        s = _stats.setdefault(str(_path()), {"reused": 0, "read": 0})
        s["reused" if hit is not None else "read"] += 1
    return hit


def put(kind: str, k: str, value) -> None:
    with _lock:
        data = _load()
        data.setdefault(kind, {})[k] = value
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str))
        tmp.replace(p)
    from app import storage

    storage.push(p)


def stats(reset: bool = False) -> dict[str, int]:
    """How many document pieces this deal's run took from the cache, and how many the model read fresh."""
    with _lock:
        s = dict(_stats.get(str(_path()), {"reused": 0, "read": 0}))
        if reset:
            _stats.pop(str(_path()), None)
    return s
