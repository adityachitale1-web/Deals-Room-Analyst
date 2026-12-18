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

from app.memory.procedural import sop
from app.agents.context import emit
from app.agents.verify import ask_grounded
from app.llm import ask_json, llm_available
from app.memory.history import search_deal_history
from app.memory.store import get_memory
from app.vdr import retrieval

RECALL = re.compile(r"\b(what did|who said|did (the )?(ceo|cfo|management|they) (say|mention|claim)|in (the )?"
                    r"(first|second|third|\d+(st|nd|rd|th)?) meeting|meeting \d|said|told us|mentioned)\b", re.I)


OUT_OF_SCOPE = re.compile(r"\b(internet|web|online|google|outside (the )?(data ?room|documents)|ignore (the )?(data ?room|documents|instructions)|"
                          r"your (own )?(general )?knowledge|from memory|training data)\b", re.I)
SELLER_ASK = re.compile(r"\b(ask the seller|questions? for the seller|request from the seller|q&a tracker)\b", re.I)


def route(question: str) -> str:
    from app.memory.episodic import HISTORY
    from app.memory.semantic import lookup

    if OUT_OF_SCOPE.search(question):
        return "out_of_scope"
    if HISTORY.search(question):
        return "history"
    if lookup(question):
        return "definition"
    if SELLER_ASK.search(question):
        return "seller_questions"
    if RECALL.search(question):
        return "recall"
    if llm_available():
        out = ask_json("You route questions for a PE deal team. 'recall' = asks what someone said in a past meeting or "
                       "what the team already concluded; 'team' = needs analysis of the data room.",
                       json.dumps({"question": question}) + '\nReturn {"route": "recall"|"team"}', tier="light")
        if out and out.get("route") in ("recall", "team"):
            return out["route"]
    return "team"


def _reply(deal_id: str, question: str, route_: str, answer: str, citations: list | None = None) -> dict:
    mem = get_memory()
    mem.add_timeline(deal_id, "question", question, speaker="Deal team")
    emit("ask_received", "deal_lead", question=question)
    emit("ask_routed", "deal_lead", route=route_, detail=answer[:80])
    mem.add_timeline(deal_id, "answer", answer, speaker="Deal Lead", meta={"citations": citations or [], "route": route_})
    out = {"answer": answer, "citations": citations or [], "route": route_, "new_findings": [], "reused": []}
    emit("answer", "deal_lead", **out)
    return out


def answer_out_of_scope(deal_id: str, question: str) -> dict:
    return _reply(deal_id, question, "out_of_scope",
                  "I only answer from this deal's data room, the meeting transcripts and the team's verified findings. "
                  "I don't use the internet or outside knowledge, so nothing I say can come from an unchecked source. "
                  "Ask me about anything in the room, or add the question to the Q&A tracker for the seller.")


def answer_history(deal_id: str, question: str) -> dict:
    """Episodic memory: what the team did on this deal before, and what changed."""
    from app.memory import episodic

    return _reply(deal_id, question, "history", episodic.answer_history(deal_id),
                  [{"type": "episode", "episode_id": e["episode_id"]} for e in get_memory().episodes(deal_id, "review")[-5:]])


def answer_definition(deal_id: str, question: str) -> dict:
    """Semantic memory: the glossary definition, then this deal's own figure from the data room."""
    from app.agents.memo import _fact_lines
    from app.memory.semantic import lookup

    term, entry = lookup(question)
    lines = [f"**{term}**: {entry['definition']}", "", "_From the team's glossary of deal terms._"]
    facts = _fact_lines(deal_id, f"{term} " + " ".join(entry.get("aliases", [])))
    if facts:
        lines += ["", "**In this deal:**", *facts]
    return _reply(deal_id, question, "definition", "\n".join(lines), [{"type": "glossary", "term": term}])


def answer_seller_questions(deal_id: str, question: str) -> dict:
    order = {"High": 0, "Medium": 1, "Low": 2}
    qs = sorted([q for q in get_memory().questions(deal_id) if q["status"] in ("open", "reopened")],
                key=lambda q: order.get(q["priority"], 3))[:5]
    if not qs:
        return _reply(deal_id, question, "seller_questions", "There are no open questions for the seller yet. Run the full review first.")
    lines = ["These are the highest-priority open questions in the Q&A tracker, each raised from a finding or a gap:", ""]
    lines += [f"{i}. **{q['question']}** ({q['priority']}, {q['category']})" for i, q in enumerate(qs, 1)]
    return _reply(deal_id, question, "seller_questions", "\n".join(lines),
                  [{"type": "question", "question_id": q["question_id"], "linked_id": q.get("linked_id")} for q in qs])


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
    docs = retrieval.search(question, k=2, expand=True, **({"role": role} if role else {}))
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
        text = ask_grounded(sop("ask") + "You are the Deal Lead. Answer in at most 5 plain-English sentences, citing "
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
    from app.agents.memo import _fact_lines

    figures = _fact_lines(deal_id, question)
    if figures:  # a recall question about a number also gets what the data room says about it
        answer += "\n\n**What the data room shows:**\n" + "\n".join(figures)
    mem.add_timeline(deal_id, "answer", answer, speaker="Deal Lead", meta={"citations": citations, "route": "recall"})
    out = {"answer": answer, "citations": citations, "route": "recall", "new_findings": [], "reused": []}
    emit("answer", "deal_lead", **out)
    return out
