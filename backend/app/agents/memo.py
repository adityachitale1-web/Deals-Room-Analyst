"""The Deal Lead's memo: merges every verified finding into one document.

Full review: an investment committee (IC) memo with a transparent deal score.
Question: a short answer memo built from the findings the sub-tasks produced
plus the ones reused from shared memory.

Every bullet carries numbered pinpoint citations (file, page or sheet and
cell range, or the SQL query and its source tables), and each memo line is
written to the context graph as a MemoLine that CITES its Finding, so any
sentence can be traced back to the agent, tool calls and document versions
behind it.
"""
from __future__ import annotations

import json
import re

from app.memory.procedural import sop
from app.agents.context import emit, pace
from app.agents.playbook import CATEGORY, OWNERS, find_in, question_for
from app.graphdb.store import get_graph
from app.agents.verify import ask_grounded
from app.llm import llm_available
from app.memory.store import get_memory
from app.rules import deal, money, rules
from app.tools.calc import calc

AGENT = "deal_lead"
PENALTY = {"High": 5.0, "Medium": 2.0, "Low": 0.75}
GAP_PENALTY = 3.0        # per core area that could not be assessed ("not found in the data room")
GAPS_FOR_NO_VIEW = 4     # this many unassessed areas: no recommendation on price
NO_VIEW_CAP = 60
CLAIM_PENALTY = 3.0      # per seller claim contradicted by the data room
HIGHS_FOR_CONDITIONS = 2  # verified High risks that rule out an unconditional Proceed
CATEGORIES = list(CATEGORY.values())
SEV = {"High": 0, "Medium": 1, "Low": 2}
def score_deal(findings: list[dict], contradicted: int = 0) -> tuple[int, dict, str]:
    """`contradicted`: seller claims the data contradicts. Each one costs CLAIM_PENALTY, because a seller who
    overstates one number puts every other unverified number in doubt."""
    verified = [f for f in findings if f["status"] == "verified"]
    pen = {c: 0.0 for c in CATEGORIES}
    total = 100.0
    for f in verified:
        if f["kind"] == "strength":
            total += 2
        elif f["kind"] == "risk":
            p = PENALTY.get(f["severity"], 2) * f["confidence"]
            total -= p
            pen[f["category"]] = pen.get(f["category"], 0) + p
    # Missing evidence is not good news: each core area the team could not assess lowers the score, and with
    # several such gaps the team withholds a view on the price instead of recommending to proceed.
    gaps = [f for f in verified if f["kind"] == "gap" and f["title"].startswith("Not found in VDR")]
    total -= GAP_PENALTY * len(gaps) + CLAIM_PENALTY * contradicted
    score = int(max(0, min(100, round(total))))
    if len(gaps) >= GAPS_FOR_NO_VIEW:
        score = min(score, NO_VIEW_CAP)
    breakdown = {c: int(max(0, round(100 - 3 * p))) for c, p in pen.items()}
    if len(gaps) >= GAPS_FOR_NO_VIEW:
        rec = "Not enough evidence yet: get the missing documents before taking a view on price"
    else:
        rec = "Proceed" if score >= 70 else "Proceed with conditions" if score >= 40 else "Do not proceed at the current price"
        # Several verified High risks never add up to a plain "Proceed", whatever the arithmetic says.
        if rec == "Proceed" and sum(1 for f in verified if f["kind"] == "risk" and f["severity"] == "High") >= HIGHS_FOR_CONDITIONS:
            rec = "Proceed with conditions"
    return score, breakdown, rec


def cite(e: dict) -> str | None:
    t = e.get("type")
    if t == "sql":
        tables = ", ".join(sorted({f"{s.get('file')} ({s.get('table')})" for s in e.get("sources") or []}))
        return f"SQL over {tables}" if tables else None
    if t == "cells":
        return f"{e['file']}, sheet {e['sheet']}, cells {e['range']}"
    if t == "calc":
        return f"Calculation: {e.get('formula')} = {e.get('result')}"
    if t == "meeting":
        return f"Meeting {e.get('meeting_no')} ({e.get('meeting_title')}), {e.get('speaker')}"
    if t == "graph":
        return f"Knowledge graph: {e.get('note')}"
    if t == "rule":
        return f"{e.get('pack')} rule pack, {e.get('rule_id')}: {e.get('title')} (checked {e.get('checked_on')})"
    if t == "seller_answer":
        return f"Seller's answer of {e.get('date')} ({e.get('from')})"
    if e.get("file"):
        where = f", p.{e['page']}" if e.get("page") else (f", {e['section']}" if e.get("section") else "")
        return f"{e['file']}{where}" + (f" ({e['status']})" if e.get("status") and e.get("status") not in ("final", "executed") else "")
    return None


class _Refs:
    def __init__(self):
        self.items: list[str] = []

    def add(self, f: dict) -> str:
        nums = []
        for e in f["evidence"]:
            c = cite(e)
            if not c:
                continue
            if c not in self.items:
                self.items.append(c)
            n = self.items.index(c) + 1
            if n not in nums:
                nums.append(n)
        return "".join(f"[{n}]" for n in nums[:6])


def _bullet(f: dict, refs: _Refs) -> str:
    return (f"- **{f['title']}** ({f['severity']}, confidence {int(f['confidence'] * 100)}%). {f['claim']} "
            f"*{f['so_what']}* {refs.add(f)}")


def _memo_lines_to_graph(deal_id: str, run_id: str, findings: list[dict]) -> None:
    g = get_graph()
    for i, f in enumerate(findings):
        ml = g.node(deal_id, "MemoLine", f"{run_id}:{i}", name=f["title"][:100], run_id=run_id, position=i)
        g.edge(ml, "CITES", g.node(deal_id, "Finding", f["finding_id"]))
        g.edge(g.node(deal_id, "AgentRun", run_id), "WROTE", ml)
    g.flush()


def _questions(deal_id: str, run_id: str, findings: list[dict]) -> None:
    mem = get_memory()
    asked = {(q["source"], q["linked_id"]) for q in mem.questions(deal_id)}
    for f in findings:
        q = question_for(f["check_id"], f.get("metric") or {})
        if q and f["status"] == "verified" and f["kind"] == "risk" and f["severity"] in ("High", "Medium") \
                and ("finding", f["finding_id"]) not in asked:
            mem.add_question(deal_id, run_id, {"question": q, "category": f["category"], "priority": f["severity"],
                                               "owner": f["owner"], "source": "finding", "linked_id": f["finding_id"]})


DEBT_LIKE = [  # (check, metric, label, words that show the latest SPA draft deals with it)
    ("F-GRATUITY", "shortfall_m", "End-of-service gratuity shortfall", r"gratuity|end[- ]of[- ]service"),
    ("F-CT", "tax_exposure_m", "Unprovided corporate tax", r"corporate tax|tax indemnit"),
    ("F-DEBT", "shareholder_loan_m", "Related-party loans (due on change of control)", r"shareholder loan|related[- ]party loan"),
    ("L-EMIRATISATION", "contribution_m", "Emiratisation contributions due this year if unfilled", r"emiratisation"),
]


def price_implications(findings: list[dict], deal_id: str | None = None) -> dict | None:
    """What the findings mean for the price, with every number from a deterministic calculation.

    The price basis comes from the deal-type pack: a multiple of adjusted EBITDA (buyout) or of
    ARR (growth equity), comparing what the seller claims with what survives diligence."""
    by = {f["check_id"]: f for f in findings if f["status"] == "verified"}
    spa = (by.get("L-SPA") or {}).get("metric") or {}
    if not spa.get("purchase_price_m"):
        return None
    basis = "ARR" if "ARR" in str(deal()["deal_type_pack"].get("price_basis", "")) else "EBITDA"
    if basis == "ARR":
        data = ((by.get("F-REV-TREND") or {}).get("metric") or {}).get("revenue_m")
        claims = [f["value"] for f in get_memory().facts(deal_id, "arr_m") if f["kind"] == "claim"] if deal_id else []
        if not data or not claims:
            return None
        price, mgmt, dil = spa["purchase_price_m"], max(claims), data
    else:
        q = (by.get("F-QOE-ADDBACKS") or {}).get("metric") or {}
        if not q.get("diligence_adjusted_m"):
            return None
        price, mgmt, dil = spa["purchase_price_m"], q["mgmt_adjusted_m"], q["diligence_adjusted_m"]
    mult = calc("multiple", value=price, base=mgmt)
    ev_dil = calc("product", a=mult["result"], b=dil)
    gap = calc("total", values=[price, -ev_dil["result"]])
    items = []
    for cid, key, label, words in DEBT_LIKE:
        v = ((by.get(cid) or {}).get("metric") or {}).get(key)
        if v:
            hit = find_in("spa", words, "Latest transaction draft")
            covered = "covered in the latest draft" if hit else "not covered in the latest draft"
            items.append({"label": label, "value": v, "covered": covered, "check_id": cid})
    total_items = calc("total", values=[i["value"] for i in items] or [0])
    return {"price": price, "mgmt_ebitda": mgmt, "diligence_ebitda": dil, "implied_multiple": mult["result"],
            "value_on_diligence_ebitda": ev_dil["result"], "gap": gap["result"], "debt_like": items,
            "debt_like_total": total_items["result"], "basis": basis, "calcs": [mult, ev_dil, gap, total_items]}


def _structure(px: dict, by: dict) -> str:
    parts = []
    cov = [i["label"].split(" (")[0].lower() for i in px["debt_like"] if not i["covered"].startswith("not")]
    unc = [i["label"].split(" (")[0].lower() for i in px["debt_like"] if i["covered"].startswith("not")]
    if cov:
        parts.append(f"Keep the protections the latest draft already has ({', '.join(cov)})")
    if unc:
        parts.append(f"add price cuts or specific indemnities for {', '.join(unc)}")
    if "F-RELATED-PARTY" in by:
        parts.append("make market-rate related-party terms a condition of closing")
    if "L-COC" in by or "C-COC-EXPOSURE" in by:
        parts.append("get change-of-control consents from key customers and lenders before signing")
    return ("; ".join(parts) + ".")[:1].upper() + ("; ".join(parts) + ".")[1:] if parts else "No structural protections identified."


def _qa_status(questions: list[dict]) -> dict:
    out = {"open": 0, "answered": 0, "closed": 0, "reopened": 0, "needs_evidence": 0, "partial": 0}
    for q in questions:
        out[q["status"] if q["status"] in out else "open"] += 1
    return out


def _last_triage(deal_id: str) -> dict | None:
    t = [e for e in get_memory().events(deal_id) if e["type"] == "triage"]
    return (t[-1].get("payload") or t[-1]) if t else None


def _since_last_review(deal_id: str, verified: list[dict], score) -> list[str]:
    """Episodic memory in the memo: what changed against the last completed review of this deal."""
    prev = [e for e in mem_episodes(deal_id) if e["status"] == "complete" and (e.get("details") or {}).get("findings") is not None]
    if not prev:
        return []
    p = prev[-1]
    d = p["details"]
    before = {f["title"] for f in d.get("findings", [])}
    now = {f["title"] for f in verified}
    new, gone = sorted(now - before), sorted(before - now)
    when = str(p["started_at"])[:16].replace("T", " ")
    out = [f"## Since the last review ({when} UTC)"]
    if d.get("score") is not None and score is not None:
        out.append(f"- Score {d['score']} then, {score} now ({score - d['score']:+d}).")
    out.append(f"- {len(new)} new findings" + (": " + "; ".join(new[:6]) if new else "."))
    out.append(f"- {len(gone)} findings no longer raised" + (": " + "; ".join(gone[:6]) if gone else "."))
    from app.memory.episodic import _documents, doc_changes

    dc = doc_changes(d.get("documents"), _documents())
    if dc["new"] or dc["changed"] or dc["removed"]:
        names = [x["file"] for x in dc["new"] + dc["changed"]]
        out.append(f"- Documents: {len(dc['new'])} new, {len(dc['changed'])} changed, {len(dc['removed'])} removed"
                   + (f" ({'; '.join(names[:6])})" if names else "") + ".")
        touched = set(names)
        on_new = [f["title"] for f in verified if touched & {e.get("file") for e in f.get("evidence") or []}]
        if on_new:
            out.append(f"- Findings that rest on the new or changed documents: {'; '.join(on_new[:6])}.")
    return out + [""]


def mem_episodes(deal_id: str) -> list[dict]:
    return get_memory().episodes(deal_id, "review")


def write_memo(deal_id: str, run_id: str, triage: dict | None = None) -> dict:
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Merging findings into the IC memo")
    deal_row = mem.get_deal(deal_id) or {}
    triage = triage or _last_triage(deal_id) or {}
    findings = [f for f in mem.findings(deal_id) if f["run_id"] == run_id]
    _questions(deal_id, run_id, findings)
    contradicted = len({d.get("key") or d.get("label") for d in mem.discrepancies(deal_id) if d.get("status") not in ("closed", "resolved")})
    score, breakdown, rec = score_deal(findings, contradicted)
    verified = [f for f in findings if f["status"] == "verified"]
    risks = sorted([f for f in verified if f["kind"] == "risk"], key=lambda f: (SEV[f["severity"]], -f["confidence"]))
    local_ids = set(rules().get("checks") or [])
    local = [f for f in risks if f["check_id"] in local_ids]
    highs = [f for f in risks if f["severity"] == "High" and f not in local]
    others = [f for f in risks if f["severity"] != "High" and f not in local]
    strengths = [f for f in verified if f["kind"] == "strength"]
    observations = [f for f in verified if f["kind"] in ("observation", "gap")]
    withheld = [f for f in findings if f["status"] == "withheld"]
    discs = mem.discrepancies(deal_id)
    questions = mem.questions(deal_id)
    qa = _qa_status(questions)
    refs = _Refs()
    px = price_implications(findings, deal_id)
    reviews = {(e.get("meta") or {}).get("question_id"): e["text"] for e in mem.timeline(deal_id) if e["kind"] == "seller_review"}
    by = {f["check_id"]: f for f in verified}
    cur = deal()["currency"]

    summary = (f"The team reviewed {deal_row.get('target', 'the target')} and verified {len(verified)} findings "
               f"({len([f for f in risks if f['severity'] == 'High'])} high severity). The seller's claims differ from the data room "
               f"in {len(discs)} places. The deal scores {score}/100, so the recommendation is **{rec}**.")
    if px and px["basis"] == "ARR":
        summary += (f" ARR in the data room is {money(px['diligence_ebitda'])}, not the {money(px['mgmt_ebitda'])} the seller presents; "
                    f"at the multiple implied by the latest draft that is worth about {money(px['value_on_diligence_ebitda'], 0)} "
                    f"against {money(px['price'], 0)} on the table.")
    elif px:
        summary += (f" Earnings that survive diligence are {money(px['diligence_ebitda'])}, not the {money(px['mgmt_ebitda'], 2)} "
                    f"in management's bridge, which at the multiple implied by the latest draft is worth about "
                    f"{money(px['value_on_diligence_ebitda'], 0)} against {money(px['price'], 0)} on the table.")
    if llm_available():
        llm = ask_grounded(
            sop("memo") + "You are an associate at a private equity fund writing the executive summary of an investment committee memo "
            f"on a {deal()['pack_names']['deal_type'].lower()} ({deal()['pack_names']['jurisdiction']}). One paragraph of 4 to 5 plain-English sentences for readers new to private equity. Use only the "
            "facts given.",
            json.dumps({"target": deal_row.get("target"), "score": score, "recommendation": rec, "price": px and {
                k: v for k, v in px.items() if k != "calcs"}, "high_risks": [f["title"] + ": " + f["claim"] for f in risks if f["severity"] == "High"],
                "discrepancies": [d["summary"] for d in discs], "strengths": [f["claim"] for f in strengths]}))
        if llm:
            summary = llm.strip()

    lines = [
        f"# {deal()['deal_type_pack'].get('memo_title', 'Investment committee memo')}: {deal_row.get('target', '')}", "",
        f"**Recommendation: {rec}**  |  **Deal score: {score}/100**  |  Investor: {deal()['buyer']}  |  "
        f"Deal type: {deal()['pack_names']['deal_type']}  |  Jurisdiction: {rules()['name']}", "",
        f"*Mandate:* {deal_row.get('mandate', '')}", "",
        "## 1. Executive summary", summary, "",
    ]
    if px and px["basis"] == "ARR":
        lines += ["## 2. Price implications",
                  f"- **Real ARR.** The seller presents {money(px['mgmt_ebitda'])}; the customer schedule shows "
                  f"**{money(px['diligence_ebitda'])}**. {refs.add(by['F-REV-TREND'])}",
                  f"- **Valuation.** The latest draft prices the company at {money(px['price'], 0)}, {px['implied_multiple']:g}x the "
                  f"presented ARR. The same multiple on the data room's ARR gives **{money(px['value_on_diligence_ebitda'], 0)}**, "
                  f"{money(px['gap'], 0)} less. {refs.add(by['L-SPA'])}",
                  "- **Structure.** " + _structure(px, by), ""]
    elif px:
        t = [f for f in mem.facts(deal_id, "adjusted_ebitda_m") if "QoE summary" in (f["asserted_by"] or "")]
        typed = f" (typed as {money(t[0]['value'])} in the QoE summary)" if t else ""
        lines += ["## 2. Price implications",
                  f"- **Real earnings.** Reported EBITDA {money(by['F-QOE-ADDBACKS']['metric']['reported_ebitda_m'])}; management's "
                  f"bridge {money(px['mgmt_ebitda'], 2)}{typed}; diligence-adjusted "
                  f"**{money(px['diligence_ebitda'])}**. {refs.add(by['F-QOE-ADDBACKS'])}",
                  f"- **Enterprise value.** The latest draft offers {money(px['price'], 0)}, {px['implied_multiple']:g}x management's EBITDA. "
                  f"The same multiple on diligence EBITDA gives **{money(px['value_on_diligence_ebitda'], 0)}**, "
                  f"{money(px['gap'], 0)} less. {refs.add(by['L-SPA'])}",
                  "- **Debt-like items to deduct from equity** (" + money(px["debt_like_total"], 2) + " in total):",
                  *[f"  - {i['label']}: {money(i['value'], 2)} ({i['covered']}) {refs.add(by[i['check_id']])}" for i in px["debt_like"]],
                  "- **Structure.** " + _structure(px, by), ""]
    lines += ["## 3. Red flags", *([_bullet(f, refs) for f in highs] or ["- None verified."]), ""]
    if local_ids:
        lines += [f"## 4. {rules()['name']}-specific exposure (rule pack checked {rules().get('checked_on')})",
                  *([_bullet(f, refs) for f in local] or ["- None found."]), ""]
    lines += [
        "## 5. Other risks", *([_bullet(f, refs) for f in others] or ["- None."]), "",
        "## 6. Strengths", *([f"- **{f['title']}**. {f['claim']} {refs.add(f)}" for f in strengths] or ["- None recorded."]), "",
    ]
    if observations:
        lines += ["## Observations and gaps", *[f"- {f['title']}. {f['claim']} {refs.add(f)}" for f in observations], ""]
    status_word = {"open": "open", "resolved": "closed by the seller's answer", "reopened": "**reopened** after the seller's answer"}
    lines += [
        "## 7. Where the seller's story differs from the data",
        *([f"- {d['summary']} *({status_word.get(d['status'], d['status'])})*" for d in discs] or ["- No discrepancies found."]), "",
        "## 8. Seller Q&A",
        f"{len(questions)} questions in the tracker: {qa['open']} open, {qa['closed']} closed, {qa['reopened']} reopened, "
        f"{qa['partial']} partly answered, {qa['needs_evidence']} waiting for evidence.",
        *[f"- **{q['status'].replace('_', ' ').capitalize()}**: {q['question']}" + (f" *Seller: {q['answer']}*" if q.get("answer") else "")
          + (f" **Red Team:** {reviews[q['question_id']]}" if q["question_id"] in reviews else "")
          for q in questions if q["status"] in ("reopened", "needs_evidence", "closed", "partial")], "",
        "## 9. Questions for the seller (top 15 open)",
        *[f"{i}. {q['question']}" for i, q in enumerate(sorted([q for q in questions if q["status"] in ("open", "reopened", "needs_evidence", "partial")],
                                                              key=lambda q: SEV.get(q["priority"], 3))[:15], 1)], "",
        "## 10. Data room gaps", *([f"- Not found in VDR: {m}" for m in triage.get("missing", [])] or ["- None."]), "",
        "## Withheld by the guardrails", *([f"- ~~{f['title']}~~: {f['status_reason']}" for f in withheld] or ["- None."]), "",
        *_since_last_review(deal_id, verified, score),
        "## Sources", *[f"[{i}] {c}" for i, c in enumerate(refs.items, 1)], "",
        "## How this memo was produced",
        f"Six agents worked the deal. The Data Room Librarian filed {triage.get('documents') or 0} documents and checked the "
        f"request list; the Deal Lead planned {len([w for w in mem.work_items(deal_id) if w['run_id'] == run_id])} sub-tasks; "
        f"the {', '.join(OWNERS.values())} worked them in parallel through audited tools, applying the {rules()['name']} rule "
        f"pack for local rules; the Red Team tested the seller's claims from the CIM, the accounts and "
        f"{len({e['meeting_no'] for e in mem.timeline(deal_id) if e['kind'] == 'meeting'})} meeting transcripts and raised "
        f"{len([d for d in mem.debates(deal_id) if d['run_id'] == run_id])} challenges; and the guardrails re-ran every query "
        f"and checked every citation before anything reached this memo. All amounts in {cur} millions.",
    ]
    md = "\n".join(lines)
    pace()
    _memo_lines_to_graph(deal_id, run_id, highs + local + others + strengths)
    mem.save_memo(deal_id, run_id, md, score, rec, breakdown, [q["question"] for q in questions])
    out = {"markdown": md, "score": score, "recommendation": rec, "breakdown": breakdown, "questions": len(questions),
           "qa": qa, "price": {k: v for k, v in (px or {}).items() if k != "calcs"} or None}
    emit("memo", AGENT, **out)
    emit("agent_status", AGENT, status="done", detail=f"Memo ready: {rec}, score {score}/100")
    emit("decision", AGENT, score=score, recommendation=rec,
         message=f"Recommendation: {rec}. Deal score {score}/100 from {len(verified)} verified findings.")
    return out


STOP = set("""a an the of to in on for and or is are was were be been it its this that these those what which who whom how much many
does do did there any we our you your can could should would will with by from at as about than then if into right now me tell show give
company target deal seller sellers""".split())
ALIAS = {"arr": "annual recurring revenue", "nrr": "net revenue retention", "ebitda": "ebitda", "runway": "cash runway months",
         "cash": "cash runway", "largest": "largest customer",
         "concentration": "top 10 customer share", "churn": "revenue decline", "shrank": "revenue decline", "tax": "tax"}


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9&-]+", (text or "").lower()):
        if w in STOP or len(w) < 3:
            continue
        out.add(w.rstrip("s") if len(w) > 4 else w)
        out |= set(ALIAS.get(w, "").split())
    return out


def _relevant(question: str, f: dict) -> bool:
    q = _words(question)
    return bool(q & _words(" ".join([f["title"], f["claim"], f.get("category") or ""])))


STRONG = {"arr", "nrr", "ebitda", "runway", "valuation", "debt", "retention", "recurring", "decline", "concentration"}


def _fact_lines(deal_id: str, question: str) -> list[str]:
    """Figures from the fact store that the question asks about: the seller's claim next to what the data shows.
    Only the best-matching figures are shown, and only when the match is specific (two shared words, or a key term)."""
    q = _words(question)
    by_key: dict[str, list[dict]] = {}
    for f in get_memory().facts(deal_id):
        by_key.setdefault(f["key"], []).append(f)
    scored = {k: q & _words(fs[0]["label"]) for k, fs in by_key.items()}
    scored = {k: v for k, v in scored.items() if len(v) >= 2 or v & STRONG}
    best = max((len(v) for v in scored.values()), default=0)
    lines = []
    for key, fs in by_key.items():
        if key not in scored or len(scored[key]) < best:
            continue
        data = [f for f in fs if f["kind"] == "data"]
        claim = [f for f in fs if f["kind"] == "claim"]
        def show(f):
            src = (f.get("source") or {})
            where = src.get("file") or (f"meeting {src['meeting_no']}" if src.get("meeting_no") else "")
            return f"{f['value']:g} {f['unit']} ({f['asserted_by']}{', ' + where if where else ''})"
        if data and claim:
            agree = all(abs(c["value"] - data[0]["value"]) <= max(0.02 * abs(data[0]["value"]), 0.05) for c in claim)
            lines.append(f"- **{fs[0]['label']}:** data room {show(data[0])}; the seller says {'; '.join(show(c) for c in claim)}. "
                         + ("These agree." if agree else "**These do not agree.**"))
        elif data:
            lines.append(f"- **{fs[0]['label']}:** {show(data[0])}.")
        else:
            lines.append(f"- **{fs[0]['label']}:** the seller says {'; '.join(show(c) for c in claim)}; nothing in the data room confirms it yet.")
    return lines


COC_Q = re.compile(r"terminat|walk away|change of control|change-of-control|deal closes|if (the company|it) is (sold|acquired)|leave if", re.I)


def _graph_lines(deal_id: str, question: str) -> list[str]:
    """Questions about who can walk on a sale are answered from the knowledge graph:
    Customer -PARTY_TO-> Contract -CONTAINS-> Clause{change_of_control}."""
    if not COC_Q.search(question):
        return []
    rows = get_graph().customers_with_clause(deal_id, "change_of_control")
    seen, lines = set(), []
    for r in rows:
        if r["customer"] in seen:
            continue
        seen.add(r["customer"])
        share = f", {r['rev_pct']}% of revenue" if r.get("rev_pct") is not None else ""
        cit = r.get("citation")
        try:
            c = json.loads(cit) if isinstance(cit, str) else (cit or {})
            where = f"{c['file']}" + (f", p.{c['page']}" if c.get("page") else "")
        except (ValueError, TypeError, KeyError):
            where = str(cit or r.get("contract") or "")
        lines.append(f"- **{r['customer']}**{share} ({where})")
    if lines:
        lines.insert(0, f"{len(lines)} customer contracts in the knowledge graph carry a change-of-control clause:")
    return lines


def write_answer(deal_id: str, run_id: str, question: str, reused: list[str]) -> dict:
    """Question mode: one short memo answering the question, from new and reused findings."""
    mem = get_memory()
    emit("agent_status", AGENT, status="working", detail="Merging the specialists' answers")
    new = [f for f in mem.findings(deal_id) if f["run_id"] == run_id]
    old = [mem.get_finding(i) for i in reused]
    shown = sorted([f for f in new + old if f and f["status"] == "verified"],
                   key=lambda f: (f["kind"] == "gap", SEV[f["severity"]], -f["confidence"]))
    # Keep only findings that speak to the question; a reused finding about something else is noise.
    on_topic = [f for f in shown if _relevant(question, f)]
    shown = on_topic or [f for f in shown if f in new and not f["title"].startswith("Document lead")] or on_topic
    facts = _fact_lines(deal_id, question)
    graph_lines = _graph_lines(deal_id, question)
    withheld = [f for f in new if f["status"] == "withheld"]
    ids = {f["finding_id"] for f in shown}
    discs = [d for d in mem.discrepancies(deal_id) if d["finding_id"] in ids]
    refs = _Refs()
    lead = (f"The team looked at this through {len({f['owner'] for f in shown})} specialists"
            + (f", reusing {len(reused)} verified findings from shared memory" if reused else "") + ".")
    if llm_available() and shown:
        llm = ask_grounded(
            sop("memo") + "You are the Deal Lead answering a question from the deal team. Answer in 3 to 5 plain-English sentences "
            "from the verified findings given.",
            json.dumps({"question": question, "findings": [{"title": f["title"], "claim": f["claim"]} for f in shown],
                        "discrepancies": [d["summary"] for d in discs]}))
        if llm:
            lead = llm.strip()
    lines = [f"## {question}", "", lead, ""]
    if facts:
        lines += ["### Key figures", *facts, ""]
    if graph_lines:
        lines += ["### From the knowledge graph", *graph_lines, ""]
    for owner, label in OWNERS.items():
        mine = [f for f in shown if f["owner"] == owner]
        if mine:
            lines += [f"### {label}", *[_bullet(f, refs) for f in mine], ""]
    if discs:
        lines += ["### Where management's story differs", *[f"- {d['summary']}" for d in discs], ""]
    if withheld:
        lines += ["### Withheld by the guardrails", *[f"- {f['title']}: {f['status_reason']}" for f in withheld], ""]
    if not shown and not facts and not graph_lines:
        lines += ["Not found in VDR: nothing in the data room answers this. The question is in the Q&A tracker for the seller.", ""]
    lines += ["### Sources", *[f"[{i}] {c}" for i, c in enumerate(refs.items, 1)]]
    md = "\n".join(lines)
    _memo_lines_to_graph(deal_id, run_id, shown)
    citations = [{"type": "finding", "finding_id": f["finding_id"], "title": f["title"], "severity": f["severity"]} for f in shown]
    mem.add_timeline(deal_id, "answer", md, speaker="Deal Lead", meta={"citations": citations, "run_id": run_id})
    out = {"answer": md, "citations": citations, "new_findings": [f for f in new if f["status"] == "verified"],
           "reused": reused, "route": "team"}
    emit("answer", AGENT, **out)
    emit("agent_status", AGENT, status="done", detail=f"Answer ready from {len(shown)} findings")
    return out
