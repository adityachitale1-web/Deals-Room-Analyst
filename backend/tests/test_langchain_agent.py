"""LangChain tool-calling agent for open questions, driven by a scripted fake chat model (no API key needed)."""
import json

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage


class ToolFake(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):  # the scripted replies already contain the tool calls
        return self


def test_open_question_goes_to_a_langchain_agent(team_run):
    from app.agents import lc_agent
    from app.orchestration.runner import start_ask

    run, mem = team_run
    final = {"title": "The sales pipeline file lists open opportunities", "claim": "The pipeline file lists open opportunities by stage.",
             "so_what": "Test the pipeline conversion before relying on growth.", "severity": "Low", "kind": "observation",
             "answered": True}
    lc_agent.set_fake_chat_model(ToolFake(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "query_data_room", "id": "c1",
                                           "args": {"sql": "SELECT count(*) AS n FROM sales_pipeline"}}]),
        AIMessage(content="", tool_calls=[{"name": "search_documents", "id": "c2", "args": {"query": "sales pipeline"}}]),
        AIMessage(content=json.dumps(final)),
    ])))
    try:
        r = start_ask("t", "How many zebra-coloured trucks does the fleet register list?", background=False)
    finally:
        lc_agent.set_fake_chat_model(None)
    assert any(e["type"] == "langchain_agent" and "2 tool calls" in e.get("detail", "") for e in r.events), \
        [e for e in r.events if e["type"] in ("langchain_agent", "plan")]
    f = next(x for x in mem.findings("t") if (x.get("metric") or {}).get("engine") == "LangChain agent")
    assert f["metric"]["tool_calls"] == ["query_data_room", "search_documents"]
    assert any(ev.get("type") == "sql" for ev in f["evidence"])
    assert f["status"] == "verified"          # it went through the same guardrails as every other finding
    assert any(a["action"] == "sql" and "sales_pipeline" in json.dumps(a["inputs"]) for a in mem.audit_log("t"))
