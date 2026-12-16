"""Thin LLM wrapper.

`ask_json()` returns a parsed JSON object, or None when the LLM is disabled or
fails. Every agent treats None as "use the deterministic fallback", so a run
never breaks on a network hiccup during a live demo.
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _client() -> Any | None:
    s = get_settings()
    if not s.llm_enabled:
        return None
    if s.langfuse_public_key and s.langfuse_secret_key:
        try:
            from langfuse.openai import OpenAI as LangfuseOpenAI  # type: ignore

            return LangfuseOpenAI(api_key=s.openai_api_key, timeout=s.llm_timeout_s)
        except Exception as e:  # noqa: BLE001
            log.warning("Langfuse wrapper unavailable (%s); using plain OpenAI client", e)
    from openai import OpenAI

    return OpenAI(api_key=s.openai_api_key, timeout=s.llm_timeout_s)


def llm_available() -> bool:
    return _client() is not None


def ask_json(system: str, user: str) -> dict | None:
    client = _client()
    if client is None:
        return None
    try:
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


def ask_text(system: str, user: str) -> str | None:
    client = _client()
    if client is None:
        return None
    try:
        resp = client.chat.completions.create(
            model=get_settings().openai_model_name,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        return resp.choices[0].message.content
    except Exception as e:  # noqa: BLE001
        log.warning("LLM call failed: %s", e)
        return None
