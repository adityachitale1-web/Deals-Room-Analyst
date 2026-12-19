"""Thin LLM wrapper.

Claude (Anthropic) is the default provider: set ANTHROPIC_API_KEY. OpenAI still
works as an option when only OPENAI_API_KEY is set.

`ask_json()` returns a parsed JSON object, or None when the LLM is disabled or
fails. Every agent treats None as "use the deterministic fallback", so a run
never breaks on a network hiccup during a live demo.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
from functools import lru_cache
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)

# Server-side refusal fallback for Claude: if a request is declined, the API re-runs it on a fallback model.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


@lru_cache(maxsize=1)
def _client() -> Any | None:
    s = get_settings()
    if s.llm_provider == "anthropic":
        import anthropic

        return anthropic.Anthropic(api_key=s.anthropic_api_key, timeout=s.llm_timeout_s, max_retries=2)
    if s.llm_provider == "openai":
        if s.langfuse_public_key and s.langfuse_secret_key:
            try:
                from langfuse.openai import OpenAI as LangfuseOpenAI  # type: ignore

                return LangfuseOpenAI(api_key=s.openai_api_key, timeout=s.llm_timeout_s)
            except Exception as e:  # noqa: BLE001
                log.warning("Langfuse wrapper unavailable (%s); using plain OpenAI client", e)
        from openai import OpenAI

        return OpenAI(api_key=s.openai_api_key, timeout=s.llm_timeout_s)
    return None


_FAKE: "Any | None" = None  # tests plug in a scripted model here

# Spend protection. `_LIVE` is per request context: the Streamlit app switches it off for visitors without the judge
# access code, and runner threads copy the caller's context, so a locked visitor's run never calls the model.
_LIVE: contextvars.ContextVar[bool] = contextvars.ContextVar("llm_live", default=True)


def set_live(flag: bool) -> None:
    _LIVE.set(bool(flag))


def spend_today_usd() -> float:
    """Model cost recorded since midnight UTC, across every deal."""
    from datetime import datetime, timezone

    from app.memory.store import get_memory

    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    try:
        r = get_memory()._rows("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM llm_usage WHERE created_at >= ?", [midnight])
        return float(r[0]["s"] or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def gate() -> tuple[bool, str]:
    """(allowed, reason): reason is 'locked' (no access in this session) or 'budget' (daily budget used up)."""
    if not _LIVE.get():
        return False, "locked"
    budget = get_settings().daily_budget_usd
    if budget and budget > 0 and spend_today_usd() >= budget:
        return False, "budget"
    return True, ""


def set_fake_llm(fn: "Any | None") -> None:
    """Route ask_json through `fn(system, user) -> dict | None` (tests). None restores the real client."""
    global _FAKE
    _FAKE = fn


def llm_available() -> bool:
    if not gate()[0]:
        return False
    return _FAKE is not None or _client() is not None


def model_label() -> str | None:
    """Human-readable 'provider / model' for status lines, or None when offline."""
    if _FAKE is not None:
        return "scripted test model"
    s = get_settings()
    if not s.llm_provider:
        return None
    return f"{'Claude' if s.llm_provider == 'anthropic' else 'OpenAI'} ({s.llm_model})"


def _claude(system: str, user: str, tier: str = "main") -> str | None:
    import time

    from app import usage

    s = get_settings()
    light = tier == "light" and s.anthropic_light_model and s.anthropic_light_model != s.anthropic_model
    model = s.anthropic_light_model if light else s.anthropic_model
    kw: dict = {"model": model, "max_tokens": 4000 if light else 16000, "system": system,
                "messages": [{"role": "user", "content": user}], "output_config": {"effort": "low" if light else s.anthropic_effort}}
    t0 = time.time()
    if light:  # Haiku has no server-side refusal fallback; a refusal just falls back to the deterministic path
        resp = _client().messages.create(**kw)
    else:
        resp = _client().beta.messages.create(**kw, betas=[_FALLBACK_BETA], fallbacks="default")
    usage.record(getattr(resp, "model", None) or model, tier, getattr(resp, "usage", None), time.time() - t0)
    if resp.stop_reason == "refusal":
        log.warning("Claude declined the request; using the deterministic path")
        return None
    return "".join(b.text for b in resp.content if b.type == "text")


def _parse_json(text: str | None) -> dict | None:
    if not text:
        return None
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if fence:
        t = fence.group(1)
    else:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            t = t[a:b + 1]
    out = json.loads(t)
    return out if isinstance(out, dict) else None


def ask_json(system: str, user: str, tier: str = "main") -> dict | None:
    """tier="light" sends simple steps (rewording, routing, classifying) to the cheaper model."""
    if not gate()[0]:
        return None
    if _FAKE is not None:
        return _FAKE(system, user)
    client = _client()
    if client is None:
        return None
    try:
        if get_settings().llm_provider == "anthropic":
            return _parse_json(_claude(system + "\nRespond with a single JSON object and nothing else.", user, tier))
        resp = client.chat.completions.create(
            model=get_settings().openai_model_name,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system + "\nRespond with a single JSON object."},
                {"role": "user", "content": user},
            ],
        )
        return json.loads(resp.choices[0].message.content or "{}")
    except Exception as e:  # noqa: BLE001
        log.warning("LLM call failed, falling back to deterministic path: %s", e)
        return None


def ask_text(system: str, user: str, tier: str = "main") -> str | None:
    if not gate()[0]:
        return None
    if _FAKE is not None:
        out = _FAKE(system, user)
        return out.get("text") if isinstance(out, dict) else None
    client = _client()
    if client is None:
        return None
    try:
        if get_settings().llm_provider == "anthropic":
            return _claude(system, user, tier)
        resp = client.chat.completions.create(
            model=get_settings().openai_model_name,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        return resp.choices[0].message.content
    except Exception as e:  # noqa: BLE001
        log.warning("LLM call failed: %s", e)
        return None


def embed(texts: list[str]) -> list[list[float]] | None:
    """OpenAI embeddings when the OpenAI provider is active; otherwise None so retrieval uses local vectors.

    Anthropic has no embeddings endpoint, so with Claude the hybrid search runs on keyword + local LSA vectors."""
    if _FAKE is not None or get_settings().llm_provider != "openai":
        return None
    client = _client()
    try:
        out = []
        for i in range(0, len(texts), 256):
            resp = client.embeddings.create(model="text-embedding-3-small", input=[t[:8000] for t in texts[i:i + 256]])
            out += [d.embedding for d in resp.data]
        return out
    except Exception as e:  # noqa: BLE001
        log.warning("Embedding call failed, using local vectors: %s", e)
        return None
