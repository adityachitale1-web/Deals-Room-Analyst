"""The Ask bar. Every question goes to the Deal Lead, who decides:

  answer     the team already knows: answer from the findings board, the
             deal timeline (past meetings) and the documents, with citations.
  new_work   it needs analysis: create a work item, hand it to the right
             specialist, run it past the Red Team and the Verifier, refresh
             the memo, then answer.

Both the question and the answer are saved to the deal timeline, so a later
question can refer back to them.
"""
from __future__ import annotations

import json
import re

from rank_bm25 import BM25Okapi

from app.agents import memo_writer, red_team, specialists, verifier
from app.agents.context import emit
from app.agents.playbook import BY_ID, CHECKS, OWNERS
from app.llm import ask_json, ask_text, llm_available
from app.memory.history import search_deal_history
from app.memory.store import get_memory, new_id
from app.tools.docs import search_docs, tokenize

NEW_WORK = re.compile(r"\b(dig into|dig deeper|investigate|look into|deep[- ]dive|analy[sz]e|run (a|an)|check whether|"
                      r"check if|assess|break down|drill into|find out)\b", re.I)
RECALL = re.compile(r"\b(say|said|mention|meeting|told|claim|statement|ceo|cfo|management)\b", re.I)


def _route(question: str) -> dict:
    if llm_available():
        out = ask_json(
            "You are the Deal Lead of a PE due-diligence team. Decide if a question can be answered from what the team "
            "already knows (findings, meetings, documents) or needs new analysis by a specialist. Specialists: "
            + json.dumps(specialists.FOCUS),
            json.dumps({"question": question})
            + '\nReturn {"route": "answer"|"new_work", "owner": "financial|commercial|risk|people", "task": "..."}',
        )
        if out and out.get("route") in ("answer", "new_work"):
            owner = out.get("owner") if out.get("owner") in OWNERS else specialists.owner_for(question)
            return {"route": out["route"], "owner": owner, "task": out.get("task") or question}
    route = "new_work" if NEW_WORK.search(question) and not re.search(r"\b(what did|who said)\b", question, re.I) else "answer"
    return {"route": route, "owner": specialists.owner_for(question), "task": question}


def _search_findings(deal_id: str, query: str, k: int = 3) -> list[dict]:
    fs = [f for f in get_memory().findings(deal_id) if f["status"] != "dropped"]
    if not fs:
        return []
    def text(f: dict) -> str:
        check = BY_ID.get(f["check_id"])
        return f"{check.title if check else ''} {f['title']} {f['claim']} {f['so_what']} {f['category']}"

    bm = BM25Okapi([tokenize(text(f)) for f in fs])
    scores = bm.get_scores(tokenize(query))
    ranked = sorted(range(len(fs)), key=lambda i: scores[i], reverse=True)
    return [fs[i] for i in ranked[:k] if scores[i] > 0]


def _fmt_date(d: str | None) -> str:
    return f", {d}" if d else ""


def _answer_from_memory(deal_id: str, question: str) -> dict:
    meetings = [m for m in search_deal_history(deal_id, question, k=5) if m["speaker"] != "Deal team"][:3]
    if meetings:  # keep only quotes that are nearly as relevant as the best one
        meetings = [m for m in meetings if m["score"] >= 0.6 * meetings[0]["score"]]
    findings = _search_findings(deal_id, question)
    docs = search_docs(question, k=2)
    citations = (
        [{"type": "meeting", "meeting_no": m["meeting_no"], "meeting_title": m["meeting_title"], "speaker": m["speaker"],
          "quote": m["text"], "date": (m.get("meta") or {}).get("date")} for m in meetings]
        + [{"type": "finding", "finding_id": f["finding_id"], "title": f["title"], "severity": f["severity"]} for f in findings]
        + [{"type": "doc", "doc": d["doc"], "page": d["page"], "quote": d["text"][:300]} for d in docs]
    )
    if llm_available():
        text = ask_text(
            "You are the Deal Lead answering a question from the deal team. Answer in plain English in at most 5 "
            "sentences, using ONLY the context. Cite sources inline like [Meeting 1], [Finding: title] or [Doc: name p.N]. "
            "If management's statements conflict with findings, say so.",
            json.dumps({"question": question, "meetings": citations[:len(meetings)],
                        "findings": [{"title": f["title"], "claim": f["claim"], "status": f["status"]} for f in findings],
                        "documents": [{"doc": d["doc"], "page": d["page"], "text": d["text"][:600]} for d in docs]}),
        )
        if text:
            return {"answer": text.strip(), "citations": citations}

    parts: list[str] = []
    if meetings and (RECALL.search(question) or not findings):
        for m in meetings[:2]:
            parts.append(f"In meeting {m['meeting_no']} ({m['meeting_title']}{_fmt_date((m.get('meta') or {}).get('date'))}), "
                         f"{m['speaker']} said: \"{m['text']}\"")
        debates = get_memory().debates(deal_id)
        for m in meetings[:2]:
            for d in debates:
                if d["kind"] == "contradiction" and any(e.get("quote") == m["text"] for e in d["evidence"]):
                    parts.append(f"The Red Team challenged this: {d['message']}")
                    break
    if findings and len(parts) < 3:
        f = findings[0]
        parts.append(f"The team's finding \"{f['title']}\" ({f['severity']}, {f['status']}): {f['claim']}")
    if not parts and docs:
        parts.append(f"From {docs[0]['doc']} (page {docs[0]['page']}): \"{docs[0]['text'][:300]}...\"")
    if not parts:
        parts.append("Nothing in the findings, meetings or documents answers that yet. Ask the team to dig into it.")
    return {"answer": " ".join(parts), "citations": citations}


def _matching_check(task: str, owner: str):
    words = set(tokenize(task)) - {"the", "and", "of", "into", "dig", "a", "to", "on", "in", "cost", "costs", "risk",
                                   "investigate", "look", "analyse", "analyze", "check", "assess", "deeper", "whether"}
    best, best_score = None, 0
    for c in CHECKS:
        overlap = len(words & set(tokenize(c.title + " " + c.id.replace("-", " "))))
        score = overlap + (0.5 if c.owner == owner else 0)
        if overlap and score > best_score:
            best, best_score = c, score
    return best if best_score >= 1.5 else None


def answer_question(deal_id: str, question: str) -> dict:
    mem = get_memory()
    mem.add_timeline(deal_id, "question", question, speaker="Deal team")
    emit("ask_received", "deal_lead", question=question)
    emit("agent_status", "deal_lead", status="working", detail="Deciding how to handle the question")
    r = _route(question)
    emit("ask_routed", "deal_lead", route=r["route"], owner=r["owner"], task=r["task"])
    emit("agent_status", "deal_lead", status="done",
         detail="Answering from deal memory" if r["route"] == "answer" else f"Assigned to the {OWNERS[r['owner']]}")
    new_findings: list[dict] = []
    if r["route"] == "new_work":
        runs = {f["run_id"] for f in mem.findings(deal_id)}
        memo = mem.memo(deal_id)
        run_id = (memo or {}).get("run_id") or (next(iter(runs)) if runs else new_id("run"))
        done_checks = {f["check_id"] for f in mem.findings(deal_id) if f["run_id"] == run_id}
        check = _matching_check(r["task"], r["owner"])
        if check and check.id in done_checks:
            if not llm_available():
                # Already covered and no LLM for a fresh angle: answer from the existing finding.
                f = next(f for f in mem.findings(deal_id) if f["check_id"] == check.id and f["run_id"] == run_id)
                answer = {"answer": f"The {OWNERS[check.owner]} already covered this. \"{f['title']}\" "
                                    f"({f['severity']}, {f['status']}, {int(f['confidence'] * 100)}% confidence): {f['claim']} {f['so_what']}",
                          "citations": [{"type": "finding", "finding_id": f["finding_id"], "title": f["title"], "severity": f["severity"]}]}
                mem.add_timeline(deal_id, "answer", answer["answer"], speaker="Deal Lead",
                                 meta={"citations": answer["citations"], "route": "answer"})
                result = {**answer, "route": "answer", "owner": check.owner, "new_findings": []}
                emit("answer", "deal_lead", **result)
                return result
            check = None  # already covered: the specialist does a fresh ad-hoc analysis instead
        owner = check.owner if check else r["owner"]
        plan_round = max([w["plan_round"] for w in mem.work_items(deal_id)] or [0]) + 1
        w = mem.add_work_item(deal_id, run_id, owner, check.title if check else r["task"], check.id if check else None,
                              "ask", plan_round)
        emit("plan", "deal_lead", round=plan_round, rationale=f"New work from the Ask bar: {question}", items=mem.work_items(deal_id))
        ids = specialists.run_specialist(deal_id, run_id, owner, [w["item_id"]])
        out = red_team.review(deal_id, run_id, plan_round, True)
        for o, fids in out["rework"].items():
            specialists.rework(deal_id, run_id, o, fids)
        if out["rework"]:
            red_team.review(deal_id, run_id, plan_round, False)
        verifier.verify(deal_id, run_id)
        new_findings = [mem.get_finding(i) for i in ids]
        if memo:
            memo_writer.write_memo(deal_id, run_id, None)
        if new_findings:
            f = new_findings[0]
            verdict = "verified" if f["status"] == "verified" else f"dropped ({f['status_reason']})"
            answer = {"answer": f"The {OWNERS[owner]} looked into it. {f['title']}: {f['claim']} {f['so_what']} "
                                f"The Verifier {verdict} it at {int(f['confidence'] * 100)}% confidence. It is now on the findings board.",
                      "citations": [{"type": "finding", "finding_id": f["finding_id"], "title": f["title"], "severity": f["severity"]}]}
        else:
            answer = {"answer": f"The {OWNERS[owner]} looked into it and found nothing material.", "citations": []}
    else:
        answer = _answer_from_memory(deal_id, question)
    mem.add_timeline(deal_id, "answer", answer["answer"], speaker="Deal Lead",
                     meta={"citations": answer["citations"], "route": r["route"]})
    result = {**answer, "route": r["route"], "owner": r["owner"], "new_findings": new_findings}
    emit("answer", "deal_lead", **result)
    return result
