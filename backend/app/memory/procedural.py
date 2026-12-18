"""Procedural memory: how each agent does its job.

Standard operating procedures live as skill-style markdown files in
`backend/procedures/` (front matter: name, agent, when, tools; body: the steps).
They are loaded at run time, added to each agent's model instructions, and every
run records which procedures and versions it followed.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml

DIR = Path(__file__).resolve().parents[2] / "procedures"


@lru_cache(maxsize=1)
def load_all() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for p in sorted(DIR.glob("*.md")):
        text = p.read_text(encoding="utf-8")
        if not text.startswith("---"):
            continue
        _, front, body = text.split("---", 2)
        meta = yaml.safe_load(front) or {}
        agent = meta.get("agent") or p.stem
        out[agent] = {**meta, "agent": agent, "file": p.name, "steps": body.strip(),
                      "version": hashlib.sha256(text.encode()).hexdigest()[:8]}
    return out


def procedure(agent: str) -> dict | None:
    return load_all().get(agent)


def with_sop(agent: str, system: str) -> str:
    """Append the agent's standard operating procedure to its model instructions."""
    p = procedure(agent)
    if not p:
        return system
    return f"{system}\n\nYour standard operating procedure ({p['name']}):\n{p['steps']}"


def used(agents: list[str]) -> list[dict]:
    return [{"agent": a, "name": p["name"], "file": p["file"], "version": p["version"]}
            for a in agents if (p := procedure(a))]


def sop(agent: str) -> str:
    """The procedure as a preamble for a model prompt ('' if the agent has none)."""
    p = procedure(agent)
    return f"Standard operating procedure ({p['name']}):\n{p['steps']}\n\nTask:\n" if p else ""
