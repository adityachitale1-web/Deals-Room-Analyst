"""The Ask bar.

Two routes, chosen by the Deal Lead:

  recall   "What did the CFO say about churn in the first meeting?" is answered
           straight from deal memory: the meeting timeline, the findings
           board and the documents, with citations and any Red Team
           challenge of that statement.
  team     anything that needs analysis goes through the same LangGraph team
           as a full review, in question mode: the Deal Lead splits it into
           sub-tasks, reuses verified findings, routes the rest to the
           specialists, and the Red Team and guardrails check the result.
"""
from __future__ import annotations

import json
import re

from app.agents.context import emit
from app.agents.verify import ask_grounded
from app.llm import ask_json, llm_available
from app.memory.history import search_deal_history
from app.memory.store import get_memory
from app.vdr import retrieval

RECALL = re.compile(r"\b(what did|who said|did (the )?(ceo|cfo|management|they) (say|mention|claim)|in (the )?"
                    r"(first|second|third|\d+(st|nd|rd|th)?) meeting|meeting \d|said|told us|mentioned)\b", re.I)


def route(question: str) -> str:
    if RECALL.search(question):
        return "recall"
    if llm_available():
        out = ask_json("You route questions for a PE deal team. 'recall' = asks what someone said in a past meeting or "
                       "what the team already concluded; 'team' = needs analysis of the data room.",
                       json.dumps({"question": question}) + '\nReturn {"route": "recall"|"team"}')
        if out and out.get("route") in ("recall", "team"):
            return out["route"]
    return "team"


def answer_from_memory(deal_id: str, question: str, role: str | None = None) -> dict:
    mem = get_memory()
    mem.add_timeline(deal_id, "question", question, speaker="Deal team")
    emit("ask_received", "deal_lead", question=question)
    emit("ask_routed", "deal_lead", route="recall", detail="Answering from deal memory")
    meetings = [m for m in search_deal_history(deal_id, question, k=5) if m["speaker"] != "Deal team"][:3]
    if meetings:
        meetings = [m for m in meetings if m["score"] >= 0.6 * meetings[0]["score"]]
    who = re.search(r"\b(ceo|cfo|chairman|md|company secretary|cto)\b", question, re.I)
    note = ""
    if who and meetings:
        role_rx = re.compile(re.escape(who.group(1)), re.I)
        same = [m for m in meetings if role_rx.search(m["speaker"]) and m["score"] >= 0.8 * meetings[0]["score"]]
        if same:
            meetings = same
        else:
            note = f"The {who.group(1).upper()} did not address this in the meetings on record; the closest statement is from someone else. "
            meetings = meetings[:1]
    docs = retrieval.search(question, k=2, **({"role": role} if role else {}))
    debates = mem.debates(deal_id)
    citations = [{"type": "meeting", "meeting_no": m["meeting_no"], "meeting_title": m["meeting_title"],
                  "speaker": m["speaker"], "quote": m["text"], "date": (m.get("meta") or {}).get("date")} for m in meetings]
    citations += [{"type": "doc", **{k: h.get(k) for k in ("file", "path", "page", "quote", "status")}}
                  for h in docs.get("results", [])]
    parts: list[str] = []
    for m in meetings[:2]:
        date = (m.get("meta") or {}).get("date")
        parts.append(f"In meeting {m['meeting_no']} ({m['meeting_title']}{', ' + date if date else ''}), "
                     f"{m['speaker']} said: \"{m['text']}\"")
        for d in debates:
            if d["kind"] == "contradiction" and any(e.get("quote") == m["text"] for e in d["evidence"]):
                parts.append(f"The Red Team challenged this: {d['message']}")
                break
    if llm_available() and (meetings or docs.get("found")):
        text = ask_grounded("You are the Deal Lead. Answer in at most 5 plain-English sentences, citing "
                            "[Meeting N] or [file p.N] inline. If the Red Team challenged a statement, say so.",
                        json.dumps({"question": question, "context": citations, "challenges": parts}))
        if text:
            parts = [text.strip()]
    if not parts and docs.get("found"):
        h = docs["results"][0]
        parts.append(f"From {h['file']}" + (f" (page {h['page']})" if h.get("page") else "") + f": \"{h['quote'][:300]}\"")
    if not parts:
        parts.append("Not found in VDR or in past meetings. Ask the team to dig into it, or add it to the Q&A tracker.")
    answer = note + " ".join(parts)
    mem.add_timeline(deal_id, "answer", answer, speaker="Deal Lead", meta={"citations": citations, "route": "recall"})
    out = {"answer": answer, "citations": citations, "route": "recall", "new_findings": [], "reused": []}
    emit("answer", "deal_lead", **out)
    return out
