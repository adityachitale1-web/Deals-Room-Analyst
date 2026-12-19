"""LangChain tool-calling agent for open questions.

When the Deal Lead gets a question no playbook check covers, the owning specialist
becomes a LangChain agent (`create_agent` on Claude via `ChatAnthropic`). It decides
for itself which tools to call and in what order:

  query_data_room     read-only SQL over the data room (validated, permission-checked)
  search_documents    hybrid keyword + vector search over every document
  read_spreadsheet    exact cells from a workbook, with the formula behind each one

Every tool goes through the same ToolBelt as the fixed checks, so each call is in
the audit trail and the context graph, and every result the agent saw becomes
evidence on the finding. The guardrails and the Judge then check it like any other
finding. Without a model key (or on any error) the caller falls back to the
deterministic path.
"""
from __future__ import annotations

import json
from typing import Any

from app.config import get_settings
from app.memory.procedural import sop

_fake_model: Any = None   # tests inject a LangChain fake chat model here


def set_fake_chat_model(model: Any) -> None:
    global _fake_model
    _fake_model = model


def available() -> bool:
    from app.llm import gate

    if not gate()[0]:
        return False
    return _fake_model is not None or get_settings().llm_provider == "anthropic"


def chat_model():
    if _fake_model is not None:
        return _fake_model
    from langchain_anthropic import ChatAnthropic

    s = get_settings()
    return ChatAnthropic(model=s.anthropic_model, api_key=s.anthropic_api_key, max_tokens=4096,
                         effort=s.anthropic_effort, timeout=s.llm_timeout_s, max_retries=2,
                         betas=["server-side-fallback-2026-07-01"], model_kwargs={"fallbacks": "default"})


def _tools(evidence: list[dict], calls: list[str]):
    from langchain_core.tools import tool

    from app.agents.toolbelt import belt, ev_cells, ev_sql
    from app.tools.sql import SQLError

    @tool
    def query_data_room(sql: str) -> str:
        """Run ONE read-only DuckDB SELECT over the data room. Prefer the std_* views (standard fields mapped from the
        seller's files). Returns columns and up to 30 rows."""
        calls.append("query_data_room")
        try:
            e = ev_sql(sql, "LangChain agent query", limit=30)
        except (SQLError, PermissionError) as err:
            return f"ERROR: {err}"
        evidence.append(e)
        return json.dumps({"columns": e["columns"], "rows": e["rows"][:30]}, default=str)

    @tool
    def search_documents(query: str) -> str:
        """Search every document in the data room (contracts, board packs, policies, reports). Returns the best
        passages with file and page."""
        calls.append("search_documents")
        res = belt().search(query, k=4)
        hits = res["results"] if res["found"] else []
        evidence.extend({**h, "note": "LangChain agent search"} for h in hits[:2])
        return json.dumps([{"file": h["file"], "page": h.get("page"), "text": h["quote"][:600]} for h in hits]) or "[]"

    @tool
    def read_spreadsheet(file: str, sheet: str, cell_range: str) -> str:
        """Read exact cells (for example B2:F20) from a workbook in the data room, with any formulas."""
        calls.append("read_spreadsheet")
        try:
            e = ev_cells(file, sheet, cell_range, "LangChain agent cell read")
        except Exception as err:  # noqa: BLE001
            return f"ERROR: {err}"
        evidence.append(e)
        return json.dumps(e["cells"], default=str)[:6000]

    return [query_data_room, search_documents, read_spreadsheet]


def _context() -> str:
    from app.agents.reader import _context_line

    return _context_line()


def _text(msg) -> str:
    c = getattr(msg, "content", "")
    if isinstance(c, list):
        return "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    return str(c)


def investigate(owner: str, owner_name: str, focus: str, question: str, schema: str, currency: str) -> dict | None:
    """Let a LangChain agent work the question. Returns a finding draft, or None to fall back."""
    if not available():
        return None
    from langchain.agents import create_agent

    evidence: list[dict] = []
    calls: list[str] = []
    system = sop(owner) + (
        f"You are the {owner_name} on a private equity due-diligence team, focused on {focus}. Use the tools to "
        f"answer the task from the data room only. Money is in {currency} millions; std_ledger.amount is negative for "
        "costs. Call tools as many times as you need (at most 6). Use only numbers that appear in tool results and do "
        "no arithmetic yourself. When done, reply with ONLY a JSON object: "
        '{"title": "...", "claim": "one or two sentences", "so_what": "why a buyer should care", '
        '"severity": "High|Medium|Low", "kind": "risk|strength|observation", "answered": true|false}. '
        "Set answered false if the data room does not answer it.\n"
        + _context() +
        f"Data room schema:\n{schema}")
    agent = create_agent(chat_model(), _tools(evidence, calls), system_prompt=system, name=f"{owner}_langchain_agent")
    out = agent.invoke({"messages": [{"role": "user", "content": f"Task: {question}"}]},
                       {"recursion_limit": 16, "run_name": f"LangChain agent: {owner_name}",
                        "tags": ["langchain-agent", owner]})
    from app import usage
    from app.llm import _parse_json

    for m in out["messages"]:  # meter the agent's model calls like every other call
        um = getattr(m, "usage_metadata", None)
        if um:
            meta = getattr(m, "response_metadata", None) or {}
            usage.record(meta.get("model_name") or meta.get("model") or "claude-opus-5-5", "agent",
                         {"input_tokens": um.get("input_tokens", 0), "output_tokens": um.get("output_tokens", 0)}, 0.0)

    try:
        data = _parse_json(_text(out["messages"][-1])) or {}
    except ValueError:
        data = {}
    if not data.get("title") or not evidence or data.get("answered") is False:
        return None
    return {"title": str(data["title"])[:200], "claim": str(data.get("claim", "")), "so_what": str(data.get("so_what", "")),
            "severity": data.get("severity") if data.get("severity") in ("High", "Medium", "Low") else "Medium",
            "kind": data.get("kind") if data.get("kind") in ("risk", "strength", "observation") else "observation",
            "metric": {"engine": "LangChain agent", "tool_calls": calls}, "evidence": evidence[:6]}

