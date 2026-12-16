"""Deal Room Analyst on Streamlit.

The same Python engine as the React app (six agents, two graphs in Neo4j or local, guardrails),
called directly instead of through the API. Upload any data room, pick the deal type, country and
sector, and the team analyses it.

    streamlit run streamlit_app.py

On Streamlit Community Cloud, put the keys in the app's Secrets (see .streamlit/secrets.toml.example):
OPENAI_API_KEY (optional; without it the agents run offline), NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

# Secrets become environment variables before the engine reads its settings.
try:
    for k in ("OPENAI_API_KEY", "OPENAI_MODEL_NAME", "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE"):
        if k in st.secrets and not os.environ.get(k):
            os.environ[k] = str(st.secrets[k])
except Exception:  # noqa: BLE001  (no secrets file locally)
    pass
os.environ.setdefault("STEP_DELAY_S", "0")
os.chdir(ROOT / "backend")  # the engine reads backend/.env when present (local runs)

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402

from app import workspace  # noqa: E402
from app.agents.trace import AGENT_NAMES  # noqa: E402
from app.charts import chart_data  # noqa: E402
from app.graphdb.store import get_graph  # noqa: E402
from app.llm import llm_available  # noqa: E402
from app.memory.store import get_memory  # noqa: E402
from app.orchestration.runner import start_ask, start_run, start_seller_review  # noqa: E402
from app.rules import available_packs, deal, rules  # noqa: E402
from app.vdr.acl import ROLE_LABELS  # noqa: E402

st.set_page_config(page_title="Deal Room Analyst", page_icon="📊", layout="wide")

BLUE, ORANGE, GREEN, GOLD, GREY, RED = "#257de0", "#f47230", "#00b894", "#f2a600", "#8a8a8a", "#dc3c3d"
SEV = {"High": "🔴", "Medium": "🟠", "Low": "⚪"}


@st.cache_resource(show_spinner="Starting up: indexing the data room (first visit only)…")
def _boot() -> str:
    """Index the open deal once per server process."""
    from app.agents.seller_qa import reset_uploads

    workspace.activate(deal()["deal_id"])
    reset_uploads()
    return deal()["deal_id"]


_boot()
D = deal()
DEAL = D["deal_id"]
CUR = D["currency"]
mem = get_memory()


def _watch(run, label: str) -> None:
    """Show a run's agent events live until it finishes."""
    with st.status(label, expanded=True) as box:
        seen = 0
        while True:
            for e in run.events[seen:]:
                line = _describe(e)
                if line:
                    box.write(f"**{AGENT_NAMES.get(e.get('agent'), e.get('agent', ''))}**: {line}")
            seen = len(run.events)
            if run.done.is_set():
                break
            time.sleep(0.4)
        box.update(label=f"{label}: done", state="complete", expanded=False)


def _describe(e: dict) -> str | None:
    t = e.get("type")
    if t == "agent_status" and e.get("status") == "done":
        return e.get("detail")
    if t == "plan":
        return f"Plan round {e.get('round')}: {e.get('rationale')}"
    if t == "verdict":
        return f"{'Passed' if e.get('action') == 'keep' else 'Withheld'}: {e['finding']['title']}"
    if t == "discrepancy":
        return f"Discrepancy logged: {e['discrepancy']['summary']}"
    if t == "challenge":
        return f"Challenge: {e['debate']['message']}"
    if t == "permission_denied":
        return f"🔒 {e.get('detail')}"
    if t == "answer_reviewed":
        return f"{e.get('outcome')}: {e.get('reason')}"
    if t == "run_failed":
        return f"Run failed: {e.get('error')}"
    return None


# ------------------------------------------------------------------ sidebar: deals and upload
with st.sidebar:
    st.markdown("**Open deal**")
    deals = workspace.list_deals()
    ids = [d["deal_id"] for d in deals]
    pick = st.selectbox("Open deal", ids, index=ids.index(DEAL) if DEAL in ids else 0, label_visibility="collapsed",
                        format_func=lambda i: next(f"{d['name']} ({d['deal_type'].replace('_', ' ')}, {d['jurisdiction'].upper()})"
                                                   for d in deals if d["deal_id"] == i))
    if pick != DEAL and st.button("Open this deal", type="primary", width="stretch"):
        with st.spinner("Indexing the data room and mapping it…"):
            workspace.activate(pick)
        st.rerun()
    role = st.selectbox("Viewing as", list(ROLE_LABELS), format_func=lambda r: ROLE_LABELS[r],
                        help="The deal team cannot read clean-team documents (customer pricing, payroll, executive pay).")
    st.caption(f"Graphs: **{'Neo4j' if get_graph().status()['backend'] == 'neo4j' else 'local store'}** · "
               f"Model: **{'on' if llm_available() else 'off (rules only)'}**")


# ------------------------------------------------------------------ shared state for every page
memo = mem.memo(DEAL)
findings = [f for f in mem.findings(DEAL) if not memo or f["run_id"] == memo["run_id"]]
verified = [f for f in findings if f["status"] == "verified"]
charts = chart_data(DEAL)
px = charts.get("price_bridge")


def _deal_header(title: str, blurb: str = "") -> None:
    st.caption(f"{D['name']} · {D['target']['name']} · " + " · ".join(x for x in D["pack_names"].values() if x))
    st.markdown(f"## {title}")
    if blurb:
        st.caption(blurb)


def page_home() -> None:
    st.markdown(f"## {D['name']} · {D['target']['name']}")
    st.caption(" · ".join(x for x in D["pack_names"].values() if x) + f" · {CUR} · as of {D.get('as_of')}")
    with st.container(border=True):
        top = st.columns([1, 1, 1, 1, 1.3], vertical_alignment="center")
        top[0].metric("Deal score", f"{memo['score']}/100" if memo else "–", help="From the verified findings")
        top[0].caption(memo["recommendation"] if memo else "Not run yet")
        top[1].metric("Verified findings", len(verified))
        top[1].caption(f"{sum(1 for f in verified if f['severity'] == 'High')} high severity")
        top[2].metric("Seller claims contradicted", len(charts.get("claims_vs_reality") or []))
        top[3].metric("Value gap vs latest offer", f"{CUR} {round(px['gap'])}m" if px else "–")
        with top[4]:
            if st.button("Run full review" if not memo else "Re-run full review", type="primary", width="stretch"):
                _watch(start_run(DEAL, role=role), "The team is working")
                st.rerun()
            st.caption("About a minute. You can watch each agent work.")
    if not memo:
        st.info("**How to use this:** 1. pick or upload a deal in the sidebar. 2. Press **Run full review**. "
                "3. Read the results under **Results**, see how the agents worked under **Agents**, and ask follow-up "
                "questions under **Ask & follow up**.")
        return
    left, right = st.columns([1.4, 1])
    with left:
        st.markdown("#### Top risks")
        risks = sorted([f for f in verified if f["kind"] == "risk"], key=lambda f: ("High", "Medium", "Low").index(f["severity"]))
        for f in risks[:6]:
            st.markdown(f"{SEV[f['severity']]} **{f['title']}**  \n<span style='color:#6b6b6b;font-size:0.9em'>{f['category']}"
                        f" · {AGENT_NAMES.get(f['owner'], f['owner'])}</span>", unsafe_allow_html=True)
        st.page_link(PAGES["findings"], label="All findings with their evidence →")
    with right:
        st.markdown("#### Where to go next")
        for key, label in (("charts", "Charts: EBITDA bridge, price, concentration, cohorts"),
                           ("memo", "Investment committee memo"), ("interactions", "How the agents worked together"),
                           ("seller", f"{len(mem.questions(DEAL))} questions for the seller"),
                           ("ask", "Ask the Deal Lead a question")):
            st.page_link(PAGES[key], label=label)


def page_upload() -> None:
    st.markdown("#### Upload a new data room")
    st.caption("Add the seller's documents (PDF, Word, Excel, CSV, or one zip), choose the deal type and country, "
               "and the Librarian files and maps them. Then open the deal and press **Run full review**.")
    packs = available_packs()
    with st.form("new_deal", clear_on_submit=False):
        name = st.text_input("Deal name", placeholder="Project Falcon")
        target = st.text_input("Target company", placeholder="Falcon Software Ltd")
        buyer = st.text_input("Investor", placeholder="Your fund")
        dtype = st.selectbox("Deal type", [p["id"] for p in packs["deal_types"]],
                             format_func=lambda i: next(p["name"] for p in packs["deal_types"] if p["id"] == i))
        juris = st.selectbox("Country rules", [p["id"] for p in packs["jurisdictions"]],
                             format_func=lambda i: next(p["name"] for p in packs["jurisdictions"] if p["id"] == i))
        c1, c2 = st.columns(2)
        sector = c1.selectbox("Sector", [""] + [p["id"] for p in packs["sectors"]],
                              format_func=lambda i: "General" if not i else next(p["name"] for p in packs["sectors"] if p["id"] == i))
        cur = c2.selectbox("Currency", ["USD", "GBP", "EUR", "AED", "SAR", "INR", "SGD"])
        as_of = st.date_input("Data as of")
        files = st.file_uploader("Data room: documents, spreadsheets or one zip", accept_multiple_files=True,
                                 type=["pdf", "docx", "xlsx", "csv", "zip"])
        meetings = st.file_uploader("Meeting transcripts (optional)", accept_multiple_files=True, type=["md", "txt"])
        go = st.form_submit_button("Create deal and map the room", type="primary")
    if go:
        if not name or not files:
            st.error("Give the deal a name and add at least one file.")
        else:
            with st.spinner("The Librarian is filing and mapping the documents…"):
                r = workspace.create_deal({"name": name, "target": target or name, "buyer": buyer, "deal_type": dtype,
                                           "jurisdiction": juris, "sector": sector, "currency": cur, "as_of": str(as_of)},
                                          [(f.name, f.getvalue()) for f in files], [(f.name, f.getvalue()) for f in meetings or []])
            st.success(f"Created {r['deal_id']} with {len(r['files'])} documents.")
            st.rerun()




# ------------------------------------------------------------------ overview charts
def _bar_axis():
    return alt.Axis(labelAngle=-35, labelLimit=140, title=None)


def page_overview() -> None:
    _deal_header('Charts', 'What the numbers say, side by side with what the seller claimed.')
    if not memo:
        st.info("Press **Run full review** on the Deal summary page to have the team analyse this data room.")
    cvr = charts.get("claims_vs_reality") or []
    if cvr:
        st.markdown("**Seller's claims vs the data room**")
        st.dataframe(pd.DataFrame([{"Metric": c["label"], "Seller claimed": c["claimed"], "Claimed by": c["claimed_by"],
                                    "Data room": c["actual"], "Source": c["actual_from"], "Unit": c["unit"]} for c in cvr]),
                     hide_index=True, width="stretch")
    a, b = st.columns(2)
    br = charts.get("ebitda_bridge")
    if br:
        rows, run = [], 0.0
        for s in br["steps"]:
            if s["kind"] == "start":
                rows.append({"step": "Reported", "from": 0, "to": s["value"], "kind": "Total"}); run = s["value"]; continue
            rows.append({"step": s["label"].split(" (")[0], "from": run, "to": run + s["value"],
                         "kind": "Supported add-back" if s["supported"] else "Unsupported or recurring"}); run += s["value"]
        rows.append({"step": "Management total", "from": 0, "to": br["formula_total"], "kind": "Total"})
        if br.get("diligence_total") is not None:
            rows.append({"step": "Diligence view", "from": 0, "to": br["diligence_total"], "kind": "Total"})
        df = pd.DataFrame(rows).reset_index()
        ch = alt.Chart(df).mark_bar(cornerRadius=3).encode(
            x=alt.X("step:N", sort=list(df["step"]), axis=_bar_axis()), y=alt.Y("from:Q", title=f"{CUR} m"), y2="to:Q",
            color=alt.Color("kind:N", scale=alt.Scale(domain=["Total", "Supported add-back", "Unsupported or recurring"],
                                                       range=["#0e3d7e", BLUE, ORANGE]), legend=alt.Legend(orient="top", title=None)),
            tooltip=["step", alt.Tooltip("from:Q", format=".2f"), alt.Tooltip("to:Q", format=".2f"), "kind"])
        a.markdown(f"**EBITDA bridge ({CUR} m)**" + (f" · summary typed as {br['typed_summary']}" if br.get("typed_summary") else ""))
        a.altair_chart(ch, width="stretch")
    if px:
        df = pd.DataFrame([{"item": "Latest offer", "value": px["price"]},
                           {"item": "On diligence numbers", "value": px["value_on_diligence_ebitda"]}])
        b.markdown(f"**Price implications ({CUR} m)** · {px['implied_multiple']}x the seller's {px.get('basis', 'EBITDA')}")
        b.altair_chart(alt.Chart(df).mark_bar(cornerRadius=3).encode(
            y=alt.Y("item:N", title=None, sort=None), x=alt.X("value:Q", title=f"{CUR} m"),
            color=alt.Color("item:N", scale=alt.Scale(range=[ORANGE, BLUE]), legend=None),
            tooltip=["item", alt.Tooltip("value:Q", format=".1f")]), width="stretch")
    c, d = st.columns(2)
    if len(charts.get("concentration") or []) > 1:
        df = pd.DataFrame(charts["concentration"])
        c.markdown("**Customer concentration: cumulative share of revenue**")
        c.altair_chart(alt.Chart(df).mark_line(point=alt.OverlayMarkDef(size=60), color=BLUE, strokeWidth=2).encode(
            x=alt.X("rank:O", title="Customer rank", axis=alt.Axis(labelAngle=0)), y=alt.Y("cumulative_pct:Q", title="%", scale=alt.Scale(domain=[0, 100])),
            tooltip=["rank", "customer", "revenue", "cumulative_pct"]), width="stretch")
    if charts.get("cohort"):
        df = pd.DataFrame(charts["cohort"])
        d.markdown("**Year-on-year change, largest customers that shrank (%)**")
        d.altair_chart(alt.Chart(df).mark_bar(cornerRadius=3).encode(
            y=alt.Y("customer:N", sort="x", title=None), x=alt.X("yoy_change_pct:Q", title="%"),
            color=alt.condition("datum.yoy_change_pct < 0", alt.value(ORANGE), alt.value(BLUE)),
            tooltip=["customer", "prior", "current", "yoy_change_pct"]), width="stretch")
    e, f = st.columns(2)
    rev = charts.get("revenue")
    if rev:
        df = pd.DataFrame(rev["rows"]).melt("month", var_name="channel", value_name="amount").fillna(0)
        keys = [s["key"] for s in rev["series"]]
        colors = [ORANGE if s["highlight"] else [BLUE, GREEN, GOLD, GREY][i % 4] for i, s in enumerate(rev["series"])]
        e.markdown(f"**Monthly revenue by channel ({CUR} m)**")
        e.altair_chart(alt.Chart(df).mark_bar().encode(
            x=alt.X("month:N", title=None), y=alt.Y("sum(amount):Q", title=f"{CUR} m"),
            color=alt.Color("channel:N", scale=alt.Scale(domain=keys, range=colors), legend=alt.Legend(orient="top", title=None)),
            tooltip=["month", "channel", alt.Tooltip("amount:Q", format=".2f")]), width="stretch")
    hm = charts.get("heatmap")
    if hm and hm["categories"]:
        df = pd.DataFrame(hm["cells"])
        f.markdown("**Risk heatmap: verified risks by workstream and severity**")
        base = alt.Chart(df).encode(x=alt.X("severity:N", sort=hm["severities"], title=None), y=alt.Y("category:N", title=None))
        f.altair_chart(base.mark_rect(cornerRadius=3).encode(color=alt.Color("count:Q", scale=alt.Scale(scheme="blues"), legend=None),
                                                             tooltip=["category", "severity", "count"])
                       + base.mark_text().encode(text="count:Q"), width="stretch")

# ------------------------------------------------------------------ agent interactions
def page_interactions() -> None:
    _deal_header('Agent interactions', 'How the agents handed work to each other on this deal.')
    import math

    from app.interactions import agent_interactions

    ia = agent_interactions(DEAL)
    st.markdown("**How the agents worked together on this deal.** Each line is a real handoff from this run, "
                "taken from shared deal memory; thicker lines carried more items. Hover a line or an agent for details.")
    if not ia["has_run"]:
        st.info("Press **Run full review** on the Deal summary page to see the agents interact.")
    else:
        W, H, R = 960, 600, 34
        GCOL = {"assigns work": BLUE, "hands over results": GREEN, "challenges": RED}
        RCOL = {"lead": "#191919", "intake": GREEN, "specialist": BLUE, "check": ORANGE, "external": GREY}
        pos = {n["id"]: (n["x"] * W, n["y"] * H) for n in ia["nodes"]}
        NAMES_IA = {n["id"]: n["name"] for n in ia["nodes"]}
        pairs = {(e["source"], e["target"]) for e in ia["edges"]}
        # one line per direction; two-way pairs sit side by side so both directions stay visible
        lanes: dict[tuple, dict] = {}
        for e in ia["edges"]:
            ln = lanes.setdefault((e["source"], e["target"]), {"count": 0, "parts": [], "best": (0, "")})
            ln["count"] += e["count"]
            ln["parts"].append(f"{e['label']} ({e['count']})")
            if e["count"] > ln["best"][0]:
                ln["best"] = (e["count"], e["group"])
            ln.setdefault("examples", []).extend(e["examples"][:1])
        rows, arrows = [], []
        for k, ((s_, t_), ln) in enumerate(lanes.items()):
            (x1, y1), (x2, y2) = pos[s_], pos[t_]
            L = math.hypot(x2 - x1, y2 - y1) or 1
            nx_, ny_ = -(y2 - y1) / L, (x2 - x1) / L
            off = 7 if (t_, s_) in pairs else 0
            # bend a line outward when it would otherwise cut through another agent
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            bend = 0.0
            for o, (ox, oy) in pos.items():
                if o in (s_, t_):
                    continue
                tpar = ((ox - x1) * (x2 - x1) + (oy - y1) * (y2 - y1)) / L ** 2
                if 0 < tpar < 1 and abs((ox - x1) * nx_ + (oy - y1) * ny_) < R + 40:
                    away = 1 if ((mx - W / 2) * nx_ + (my - H / 2) * ny_) >= 0 else -1
                    bend = away * 0.35 * L
                    break
            cx, cy = mx + nx_ * bend, my + ny_ * bend
            pts = []
            for i in range(41):
                t = i / 40
                bx = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t ** 2 * x2 + nx_ * off
                by = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t ** 2 * y2 + ny_ * off
                pts.append((bx, by))
            # trim the curve so it starts and ends at the circles' edges
            pts = [p for p in pts if math.hypot(p[0] - x1, p[1] - y1) > R + 2 and math.hypot(p[0] - x2, p[1] - y2) > R + 8]
            tip = {"from": NAMES_IA.get(s_, s_), "to": NAMES_IA.get(t_, t_), "what": "; ".join(ln["parts"]),
                   "items": ln["count"], "example": (ln["examples"] or [""])[0], "group": ln["best"][1]}
            w = 1.5 + 5.5 * math.sqrt(ln["count"] / max(v["count"] for v in lanes.values()))
            rows += [{**tip, "edge": k, "i": i, "x": px, "y": py, "w": w} for i, (px, py) in enumerate(pts)]
            (ax_, ay_), (bx_, by_) = pts[-2], pts[-1]
            arrows.append({**tip, "x": bx_, "y": by_, "angle": math.degrees(math.atan2(by_ - ay_, bx_ - ax_)) + 90})
        nodes = pd.DataFrame([{"x": pos[n["id"]][0], "y": pos[n["id"]][1], "agent": n["name"], "role": n["role"],
                               "actions": n["activity"], "label": n["name"].split(" (")[0].replace(" Agent", "")}
                              for n in ia["nodes"]])
        lines = pd.DataFrame(rows)
        heads = pd.DataFrame(arrows)
        sx = alt.Scale(domain=[0, W], nice=False, zero=False)
        sy = alt.Scale(domain=[H, 0], nice=False, zero=False)
        ax = alt.Axis(labels=False, ticks=False, grid=False, title=None, domain=False)
        gscale = alt.Scale(domain=list(GCOL), range=list(GCOL.values()))
        tips = [alt.Tooltip("from:N"), alt.Tooltip("to:N"), alt.Tooltip("what:N"), alt.Tooltip("items:Q"),
                alt.Tooltip("example:N")]
        edge_layer = alt.Chart(lines).mark_line(opacity=0.85, strokeCap="round", interpolate="linear").encode(
            x=alt.X("x:Q", scale=sx, axis=ax), y=alt.Y("y:Q", scale=sy, axis=ax), detail="edge:N", order="i:Q",
            strokeWidth=alt.StrokeWidth("w:Q", legend=None, scale=None),
            color=alt.Color("group:N", scale=gscale, legend=alt.Legend(title=None, orient="top")), tooltip=tips)
        head_layer = alt.Chart(heads).mark_point(shape="triangle-up", filled=True, size=90, opacity=1).encode(
            x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy), angle=alt.Angle("angle:Q", scale=None),
            color=alt.Color("group:N", scale=gscale, legend=None), tooltip=tips)
        node_layer = alt.Chart(nodes).mark_circle(size=(2 * R) ** 2 * 0.62, opacity=1, stroke="white",
                                                   strokeWidth=3).encode(
            x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy),
            fill=alt.Fill("role:N", scale=alt.Scale(domain=list(RCOL), range=list(RCOL.values())), legend=None),
            tooltip=[alt.Tooltip("agent:N"), alt.Tooltip("actions:Q", title="actions logged")])
        halo = alt.Chart(nodes).mark_text(dy=R + 12, fontSize=13, fontWeight="bold", stroke="white", strokeWidth=5,
                                          strokeJoin="round").encode(
            x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy), text="label:N")
        text_layer = alt.Chart(nodes).mark_text(dy=R + 12, fontSize=13, fontWeight="bold", color="#191919").encode(
            x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy), text="label:N")
        count_layer = alt.Chart(nodes).mark_text(fontSize=12, color="white", fontWeight="bold").encode(
            x=alt.X("x:Q", scale=sx), y=alt.Y("y:Q", scale=sy), text="actions:Q")
        chart = (edge_layer + head_layer + node_layer + halo + text_layer + count_layer).properties(
            width=W, height=H + 30).configure_view(strokeWidth=0)
        st.altair_chart(chart, width="content")
        st.caption("Agents: dark = Deal Lead, green = Librarian, blue = specialists, orange = Red Team, Guardrails and Judge.")
        st.caption(f"{ia['total']} handoffs between {len(ia['nodes'])} agents. The number inside each agent is how many "
                   "actions it logged (tool calls and events). The same links are written to the context graph as "
                   "INTERACTS_WITH edges" + (" in Neo4j." if get_graph().subgraph(DEAL, "context", 1).get("backend") == "neo4j" else "."))
        st.dataframe(pd.DataFrame([{"From": NAMES_IA[e["source"]], "To": NAMES_IA[e["target"]], "What": e["label"],
                                    "Items": e["count"], "Example": (e["examples"] or [""])[0]} for e in ia["edges"]]),
                     hide_index=True, width="stretch")

# ------------------------------------------------------------------ findings
def page_findings() -> None:
    _deal_header('Findings', 'Every finding that passed the Red Team, the Guardrails and the Judge, with its evidence.')
    if not findings:
        st.info("No findings yet.")
    for sev in ("High", "Medium", "Low"):
        for fd in [x for x in verified if x["severity"] == sev]:
            with st.expander(f"{SEV[sev]} **{fd['title']}** · {fd['category']} · {fd['check_id']}"):
                st.write(fd["claim"])
                if fd.get("so_what"):
                    st.caption(f"So what: {fd['so_what']}")
                for ev in fd.get("evidence") or []:
                    where = " · ".join(str(x) for x in (ev.get("file"), f"p.{ev['page']}" if ev.get("page") else None,
                                                        f"{ev.get('sheet')}!{ev.get('range')}" if ev.get("sheet") else None) if x)
                    if ev.get("type") == "calc":
                        st.code(f"{ev.get('name')}: {ev.get('formula')} = {ev.get('result')}", language=None)
                    elif ev.get("type") == "sql":
                        st.code(ev.get("sql", ""), language="sql")
                    elif ev.get("quote"):
                        st.markdown(f"> {ev['quote']}  \n_{where}_")
                    elif ev.get("note"):
                        st.caption(f"{ev.get('note')} {where}")
    withheld = [x for x in findings if x["status"] != "verified"]
    if withheld:
        st.caption(f"{len(withheld)} drafts were withheld by the Red Team or the guardrails.")

# ------------------------------------------------------------------ ask
def page_ask() -> None:
    _deal_header('Ask the Deal Lead', 'Ask anything about the deal; the Deal Lead splits it into tasks for the specialists.')
    for t in [t for t in mem.timeline(DEAL) if t["kind"] in ("question", "answer")][-8:]:
        with st.chat_message("user" if t["kind"] == "question" else "assistant"):
            st.markdown(t["text"])
    q = st.chat_input("Ask the Deal Lead, e.g. “What are the main EBITDA adjustments and change-of-control risks?”")
    if q:
        run = start_ask(DEAL, q, role=role)
        _watch(run, "The team is on it")
        ans = next((e for e in reversed(run.events) if e.get("type") == "answer"), None)
        if ans and not any(t["kind"] == "answer" and t["text"] == ans["answer"] for t in mem.timeline(DEAL)):
            st.chat_message("assistant").markdown(ans["answer"])
        st.rerun()

# ------------------------------------------------------------------ seller Q&A
def page_seller() -> None:
    _deal_header('Seller Q&A', "Questions the agents raised for the seller, and the Red Team's review of the answers.")
    qs = mem.questions(DEAL)
    st.markdown(f"**{len(qs)} questions for the seller**, raised by the agents from gaps and discrepancies.")
    if qs:
        st.dataframe(pd.DataFrame([{"Priority": x["priority"], "Category": x["category"], "Question": x["question"],
                                    "Status": x["status"], "Seller answer": x["answer"] or ""} for x in qs]),
                     hide_index=True, width="stretch", height=320)
        with st.form("answer"):
            pickq = st.selectbox("Answer a question as the seller", [x["question_id"] for x in qs if x["status"] in ("open", "reopened")] or [""],
                                 format_func=lambda i: next((x["question"][:120] for x in qs if x["question_id"] == i), "No open questions"))
            text = st.text_area("Seller's answer")
            if st.form_submit_button("Send to the Red Team") and pickq and text.strip():
                _watch(start_seller_review(DEAL, [{"question_id": pickq, "answer": text.strip()}], sender="Seller (typed)", role=role),
                       "The Red Team is checking the answer")
                st.rerun()
        if (Path(workspace.get_settings().seller_responses_dir) / "round_1.yaml").exists() and st.button("Load the sample seller answers"):
            from app.agents.seller_qa import load_round

            r = load_round()
            _watch(start_seller_review(DEAL, r["answers"], sender=r.get("from", "Seller"), date=r.get("date"), role=role),
                   "The Red Team is checking the seller's answers")
            st.rerun()

# ------------------------------------------------------------------ rules
def page_rules() -> None:
    _deal_header(f"{D['pack_names'].get('jurisdiction') or 'Country'} rules", 'Local rules the agents applied, and what they found against each.')
    r = rules()
    st.markdown(f"**{r['name']}** rule pack" + (f", checked {r['checked_on']}" if r.get("checked_on") else ""))
    st.caption("The agents read local rules from this pack instead of the model's memory, and cite them in each finding.")
    for k, v in r.items():
        if isinstance(v, dict) and v.get("id"):
            with st.expander(f"{v['id']}: {v.get('title', k)}"):
                st.json({x: y for x, y in v.items() if x not in ("id", "title")})

# ------------------------------------------------------------------ graphs
def page_graphs() -> None:
    _deal_header('Knowledge and context graphs', 'What is true about the target, and how the team reached its conclusions.')
    import networkx as nx

    kind = st.radio("Graph", ["knowledge", "context"], horizontal=True,
                    format_func=lambda k: "Knowledge graph (what is true about the target)" if k == "knowledge" else "Context graph (how the team reached its conclusions)")
    g = get_graph().subgraph(DEAL, kind, 400)
    st.caption(f"{len(g['nodes'])} nodes, {len(g['edges'])} links · stored in {'Neo4j' if g['backend'] == 'neo4j' else 'the local graph'}")
    if g["nodes"]:
        G = nx.Graph()
        G.add_nodes_from(n["id"] for n in g["nodes"])
        G.add_edges_from((e["source"], e["target"]) for e in g["edges"])
        pos = nx.spring_layout(G, seed=3, k=0.6 / max(1, len(G) ** 0.5))
        nodes = pd.DataFrame([{"id": n["id"], "x": pos[n["id"]][0], "y": pos[n["id"]][1], "type": n["label"], "name": str(n["name"])[:60]}
                              for n in g["nodes"]])
        edges = pd.DataFrame([{"x": pos[e["source"]][0], "y": pos[e["source"]][1], "x2": pos[e["target"]][0], "y2": pos[e["target"]][1],
                               "rel": e["rel"]} for e in g["edges"]])
        ax = alt.Axis(labels=False, ticks=False, grid=False, title=None, domain=False)
        chart = (alt.Chart(edges).mark_rule(color="#d0d4da", strokeWidth=1).encode(x=alt.X("x:Q", axis=ax), y=alt.Y("y:Q", axis=ax), x2="x2", y2="y2")
                 + alt.Chart(nodes).mark_circle(size=110, stroke="white", strokeWidth=1.5).encode(
                     x="x:Q", y="y:Q", tooltip=["type", "name"],
                     color=alt.Color("type:N", legend=alt.Legend(orient="right", title=None),
                                     scale=alt.Scale(range=[BLUE, ORANGE, GREEN, GOLD, "#8a63d2", RED, "#191919", "#6aabf1", "#c2410c",
                                                            "#14b8a6", GREY]))))
        st.altair_chart(chart.properties(height=620).interactive(), width="stretch")
    else:
        st.info("Run the full review to build the graphs.")

# ------------------------------------------------------------------ data room map
def page_dataroom() -> None:
    _deal_header('Data room and clauses', 'How the Librarian read the room, and the contract clauses extracted into the knowledge graph.')
    m = workspace.deal_map()
    st.markdown(f"**How the Librarian read the room**: {len(m.get('documents', {}))} documents, "
                f"{len(m.get('unclassified', []))} not recognised.")
    st.dataframe(pd.DataFrame([{"Document": f, "Read as": (m.get("type_labels") or {}).get(t, t) if t else "unclassified",
                                "Workstream": (m.get("type_categories") or {}).get(t, "")} for f, t in (m.get("documents") or {}).items()]),
                 hide_index=True, width="stretch")
    st.markdown("**Spreadsheet columns mapped to standard fields**")
    for ds, v in (m.get("datasets") or {}).items():
        st.caption(f"{(m.get('dataset_labels') or {}).get(ds, ds)} · from {v.get('file')}")
        st.dataframe(pd.DataFrame([{"Standard field": k, "Seller's column": c["column"], "Year": c.get("year"), "To millions ×": c.get("scale")}
                                   for k, c in v["columns"].items()]), hide_index=True, width="stretch")
    if m.get("missing_datasets"):
        st.caption("Not in this room: " + ", ".join((m.get("dataset_labels") or {}).get(x, x) for x in m["missing_datasets"]))
    from app.agents.clauses import register as clause_register

    reg = clause_register()
    st.markdown("**Contract clauses extracted into the knowledge graph** (Legal & Contract Risk agent)")
    if reg["clauses"]:
        st.caption(f"{sum(1 for c in reg['clauses'] if c['verified'])} verified clauses from {reg['contracts']} contracts, "
                   f"extracted by {'the model, with patterns filling gaps' if reg['method'] == 'model' else 'sentence patterns (add a model key for full extraction)'}. "
                   "Unverified quotes are kept out of the graph.")
        st.dataframe(pd.DataFrame([{"Contract": c["file"], "Counterparty": c.get("counterparty"), "Clause": c["clause"],
                                    "Effect": c.get("effect") or "", "Detail": c.get("detail") or "", "Page": c.get("page"),
                                    "Quote": c["quote"], "Verified": "yes" if c["verified"] else "no: " + str(c["check"])}
                                   for c in reg["clauses"]]), hide_index=True, width="stretch")
    else:
        st.caption("Run the full review to extract clauses.")

# ------------------------------------------------------------------ memo and audit
def page_memo() -> None:
    _deal_header('Investment committee memo', '')
    if memo:
        st.download_button("Download memo (.md)", memo["markdown"], file_name=f"{DEAL}_IC_memo.md")
        st.markdown(memo["markdown"])
    else:
        st.info("Run the full review to draft the memo.")
def page_audit() -> None:
    _deal_header('Audit trail', 'Every tool call by every agent, in a tamper-evident hash chain.')
    a = mem.verify_audit(DEAL)
    st.markdown(f"Hash chain **{'intact' if a.get('intact') else 'BROKEN'}** · {a.get('entries', 0)} entries")
    log = mem.audit_log(DEAL, 300)
    if log:
        st.dataframe(pd.DataFrame([{"#": e.get("seq"), "Agent": AGENT_NAMES.get(e.get("agent"), e.get("agent")), "Action": e.get("action"),
                                    "Documents read": ", ".join(d.get("file") or "" for d in e.get("docs_read") or [])[:120],
                                    "Hash": (e.get("hash") or "")[:12]} for e in log]), hide_index=True, width="stretch")


# ------------------------------------------------------------------ navigation
def _version() -> str:
    import subprocess

    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              timeout=5).stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


PAGES = {
    "home": st.Page(page_home, title="Deal summary", icon=":material/dashboard:", default=True),
    "upload": st.Page(page_upload, title="Upload a data room", icon=":material/upload_file:", url_path="upload"),
    "dataroom": st.Page(page_dataroom, title="Data room and clauses", icon=":material/folder_open:", url_path="data-room"),
    "charts": st.Page(page_overview, title="Charts", icon=":material/bar_chart:", url_path="charts"),
    "findings": st.Page(page_findings, title="Findings", icon=":material/fact_check:", url_path="findings"),
    "rules": st.Page(page_rules, title=f"{D['pack_names'].get('jurisdiction') or 'Country'} rules", icon=":material/gavel:", url_path="rules"),
    "memo": st.Page(page_memo, title="IC memo", icon=":material/description:", url_path="memo"),
    "interactions": st.Page(page_interactions, title="Agent interactions", icon=":material/hub:", url_path="interactions"),
    "graphs": st.Page(page_graphs, title="Knowledge and context graphs", icon=":material/share:", url_path="graphs"),
    "audit": st.Page(page_audit, title="Audit trail", icon=":material/history:", url_path="audit"),
    "ask": st.Page(page_ask, title="Ask the Deal Lead", icon=":material/chat:", url_path="ask"),
    "seller": st.Page(page_seller, title="Seller Q&A", icon=":material/question_answer:", url_path="seller-qa"),
}
nav = st.navigation({
    "Deal": [PAGES["home"], PAGES["upload"], PAGES["dataroom"]],
    "Results": [PAGES["charts"], PAGES["findings"], PAGES["rules"], PAGES["memo"]],
    "Agents": [PAGES["interactions"], PAGES["graphs"], PAGES["audit"]],
    "Ask & follow up": [PAGES["ask"], PAGES["seller"]],
})
with st.sidebar:
    st.divider()
    st.caption(f"Version {_version()}")
nav.run()
