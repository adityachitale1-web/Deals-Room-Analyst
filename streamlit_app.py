"""Deal Room Analyst on Streamlit.

The same Python engine as the React app (six agents, two graphs in Neo4j or local, guardrails),
called directly instead of through the API. Upload any data room, pick the deal type, country and
sector, and the team analyses it.

    streamlit run streamlit_app.py

On Streamlit Community Cloud, put the keys in the app's Secrets (see .streamlit/secrets.toml.example):
ANTHROPIC_API_KEY (optional, Claude; without a model key the agents run offline), NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD.
Spend protection: JUDGE_ACCESS_CODE (only visitors who enter it can use Claude; everyone else gets the free rules-only
agents) and DAILY_BUDGET_USD (default 3; once reached, every agent falls back to its rules until midnight UTC).
"""
from __future__ import annotations

import html
import os
import sys
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

# Secrets become environment variables before the engine reads its settings.
try:
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "ANTHROPIC_EFFORT", "OPENAI_API_KEY", "OPENAI_MODEL_NAME", "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE",
              "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT", "JUDGE_ACCESS_CODE", "DAILY_BUDGET_USD",
              "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_JURISDICTION", "R2_ENDPOINT",
              "DATA_ENCRYPTION_PASSPHRASE", "SIGNUP_CODE", "RETENTION_DAYS", "GUEST_RETENTION_HOURS", "TRACE_DOCUMENT_TEXT"):
        if k in st.secrets and not os.environ.get(k):
            os.environ[k] = str(st.secrets[k])
except Exception:  # noqa: BLE001  (no secrets file locally)
    pass
# LangSmith: with a key, every LangGraph run and LangChain agent call is traced to the user's LangSmith project.
if os.environ.get("LANGSMITH_API_KEY"):
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_PROJECT", "deal-room-analyst")
    # Traces keep each run's shape (steps, timing, cost) but not document text or answers, unless switched on for test data.
    if os.environ.get("TRACE_DOCUMENT_TEXT", "").lower() not in ("1", "true", "yes"):
        for k in ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS", "LANGCHAIN_HIDE_INPUTS", "LANGCHAIN_HIDE_OUTPUTS"):
            os.environ[k] = "true"
os.environ.setdefault("STEP_DELAY_S", "0")
os.chdir(ROOT / "backend")  # the engine reads backend/.env when present (local runs)

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402

from app import review_flags, viewer  # noqa: E402
from app import auth, storage, workspace  # noqa: E402
from app.config import get_settings, set_active_deal_dir  # noqa: E402
from app.agents.trace import AGENT_NAMES  # noqa: E402
from app.charts import chart_data  # noqa: E402
from app.graphdb.store import get_graph  # noqa: E402
from app import analysis as A  # noqa: E402
from app import exports, impact, stake, value  # noqa: E402
from app.llm import gate, llm_available, model_label, set_live, spend_today_usd  # noqa: E402
from app.memory.store import get_memory  # noqa: E402
from app.orchestration.runner import Busy, active_run, decide_approval, start_ask, start_run, start_seller_review  # noqa: E402
from app.rules import available_packs, deal, rules  # noqa: E402
from app.vdr.acl import ROLE_LABELS  # noqa: E402

st.set_page_config(page_title="Deal Room Analyst", page_icon=str(ROOT / "assets" / "icon.svg"), layout="wide")
st.markdown("""<style>
.block-container {padding-top: 2.6rem; padding-bottom: 3rem; max-width: 1440px;}
/* page header band */
.dra-head {background: linear-gradient(90deg, #0F2440 0%, #1F4E8C 100%); color: #fff; border-radius: 8px;
           padding: 18px 24px 16px 24px; margin-bottom: 6px;}
.dra-head .dra-context {color: #BFD3EE; font-size: 0.74rem; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;}
.dra-head h1 {color: #fff !important; font-size: 1.75rem !important; font-weight: 700 !important; margin: 4px 0 2px 0 !important;
              padding: 0 !important; letter-spacing: -0.01em;}
.dra-head .dra-blurb {color: #DCE6F3; font-size: 0.92rem; margin: 0; max-width: 980px;}
.dra-chip {display: inline-block; background: #F7C873; color: #3B2A06; border-radius: 3px; padding: 1px 7px; margin-left: 6px;
           font-size: 0.68rem; letter-spacing: 0.06em;}
/* section cards */
.dra-section {font-weight: 600; font-size: 0.98rem; color: #14365E; margin: 0 0 0.1rem 0; letter-spacing: 0.01em;}
.dra-note {color: #5B6778; font-size: 0.84rem; margin-bottom: 0.45rem;}
.stMain [data-testid="stLayoutWrapper"] > [data-testid="stVerticalBlock"] {background: #FFFFFF; box-shadow: 0 1px 2px rgba(16, 36, 64, 0.06);}
/* KPI tiles */
[data-testid="stMetric"] {background: #FFFFFF; border-top: 3px solid #1F4E8C !important;}
[data-testid="stMetricLabel"] p {color: #5B6778; font-size: 0.78rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em;}
[data-testid="stMetricValue"] {color: #0F2440;}
/* tabs */
.stTabs [data-baseweb="tab-list"] {gap: 4px; border-bottom: 1px solid #DCE2EA;}
.stTabs [data-baseweb="tab"] {font-weight: 600; color: #5B6778; padding: 8px 14px;}
.stTabs [aria-selected="true"] {color: #1F4E8C;}
/* expanders read as list rows */
[data-testid="stExpander"] details {background: #FFFFFF; border-color: #DCE2EA;}
[data-testid="stExpander"] summary:hover {background: #F7F9FC;}
/* sidebar */
[data-testid="stSidebarNav"] [data-testid="stNavSectionHeader"] {color: #8FA6C4 !important; font-size: 0.7rem; font-weight: 700;
     letter-spacing: 0.1em; text-transform: uppercase;}
[data-testid="stSidebarNav"] a[aria-current="page"] {background: rgba(127, 176, 238, 0.16); border-left: 3px solid #7FB0EE;}
[data-testid="stSidebar"] hr {border-color: #2A4670;}
[data-testid="stSidebar"] [data-testid="stExpander"] details {background: #1A3459 !important; border-color: #2A4670 !important;}
[data-testid="stSidebar"] [data-testid="stExpander"] summary, [data-testid="stSidebar"] [data-testid="stExpander"] summary * {color: #E4EAF2 !important;}
[data-testid="stSidebar"] [data-testid="stLayoutWrapper"] > [data-testid="stVerticalBlock"] {background: #1A3459;}
.dra-brand {color: #FFFFFF; font-weight: 700; font-size: 1.05rem; letter-spacing: 0.01em; margin: 0 0 2px 0;}
.dra-brand small {display: block; color: #8FA6C4; font-weight: 500; font-size: 0.72rem; letter-spacing: 0.08em; text-transform: uppercase;}
hr {margin: 0.6rem 0 1rem 0 !important;}
.stMain [data-testid="stMarkdownContainer"] h1 {font-size: 1.65rem; color: #0F2440;}
.stMain [data-testid="stMarkdownContainer"] h2 {font-size: 1.25rem; color: #14365E; border-bottom: 1px solid #E3E8EF; padding-bottom: 4px;}
.stMain [data-testid="stMarkdownContainer"] h3 {font-size: 1.05rem; color: #14365E;}
</style>""", unsafe_allow_html=True)

BLUE, ORANGE, GREEN, GOLD, GREY, RED = "#2F6DB5", "#E0712C", "#1F9E89", "#9B6FC3", "#8A94A3", "#C8423B"
NAVY = "#14365E"
  # totals and headline bars; GOLD is the 4th categorical slot (validated order: blue, orange, teal, violet)
SEV = {"High": "🔴", "Medium": "🟠", "Low": "⚪"}


@st.cache_resource(show_spinner=False)
def _boot_state() -> dict:
    """Shared by every session in this server process: whether the deal is indexed, and how long each step took."""
    import threading

    return {"done": False, "lock": threading.Lock(), "steps": []}


def _timed(fn, limit_s: float):
    """Run fn in a worker thread; return (finished, seconds). A step that overruns is left running in the background."""
    import threading

    t = time.time()
    th = threading.Thread(target=fn, daemon=True)
    th.start()
    th.join(limit_s)
    return not th.is_alive(), round(time.time() - t, 1)


def _boot() -> None:
    """Index the open deal once per server process, showing each step so a slow start is visible."""
    S = _boot_state()
    if S["done"]:
        return
    box = st.status("Starting up (first visit only)…", expanded=True)
    with S["lock"]:
        if not S["done"]:
            from app.agents.seller_qa import reset_uploads

            if storage.enabled():
                box.write("Restoring saved deals and accounts from encrypted storage…")
                try:
                    ok, sec = _timed(lambda: S.__setitem__("restored", storage.restore()), 120)
                    S["steps"].append(("Storage", sec, ok))
                    box.write(f"Restored {S.get('restored', 0)} files ({sec}s)")
                except Exception as e:  # noqa: BLE001
                    S["steps"].append(("Storage", 0, False))
                    box.write(f"Could not reach storage ({type(e).__name__}); continuing with this server's disk.")
            try:
                gone = workspace.purge_expired()
                if gone:
                    box.write(f"Retention policy: deleted {len(gone)} expired deal(s).")
            except Exception as e:  # noqa: BLE001
                print(f"[boot] purge failed: {e}", flush=True)
            box.write("Connecting to the graph database (Neo4j)…")
            ok, sec = _timed(lambda: get_graph().status(), 15)
            S["steps"].append(("Neo4j", sec, ok))
            print(f"[boot] neo4j {'ok' if ok else 'TIMED OUT'} in {sec}s", flush=True)
            box.write(f"Graph database: {'connected' if ok and get_graph()._neo else 'using the local graph'} ({sec}s)")
            box.write("Indexing the data room…")
            t = time.time()
            workspace.activate(deal()["deal_id"])
            reset_uploads()
            S["steps"].append(("Index", round(time.time() - t, 1), True))
            print(f"[boot] indexed in {round(time.time() - t, 1)}s", flush=True)
            _preload_review(box)
            S["done"] = True
    box.update(label="Ready", state="complete", expanded=False)


def _preload_review(box) -> None:
    """Judges land on a finished review: if the sample deal has none (a fresh server), the team reviews it on its
    built-in rules in the background, at no model cost. The memo then waits for a person's approval."""
    import contextvars

    d = deal()
    if get_memory().memo(d["deal_id"]) or active_run(d["deal_id"]):
        return

    def go():
        set_live(False)
        try:
            start_run(d["deal_id"])
        except Busy:
            pass

    contextvars.copy_context().run(go)
    box.write("Preparing the sample review in the background (built-in rules, no model cost)…")


def _search_label() -> str:
    from app.vdr.retrieval import vector_kind

    return {"local": "meaning + keywords (embeddings)", "openai": "meaning + keywords (OpenAI embeddings)"}.get(
        vector_kind(), "keywords + synonyms")


def _access_code() -> str:
    return (os.environ.get("JUDGE_ACCESS_CODE") or "").strip()


def _unlocked() -> bool:
    """Claude is on for this visitor: no access code is configured, they entered it, or they are signed in to a firm
    workspace that was created with the sign-up code (so only invited firms spend on Claude)."""
    signed_in = bool((st.session_state.get("user") or {}).get("firm_id")) and bool(get_settings().signup_code)
    return not _access_code() or st.session_state.get("judge_ok", False) or signed_in


def _user() -> dict:
    return st.session_state.get("user") or dict(auth.GUEST)


def _guest_id() -> str:
    import secrets

    return st.session_state.setdefault("guest_id", secrets.token_hex(8))


def _visible_deals() -> list[dict]:
    return [d for d in workspace.list_deals() if auth.can_see(_user(), d, _guest_id())]


def _open_session_deal() -> None:
    """Each browser session works on its own deal; it starts on the bundled sample."""
    want = st.session_state.get("deal_id")
    vis = {d["deal_id"]: d for d in _visible_deals()}
    if want not in vis:
        want = next((i for i, d in vis.items() if Path(d["path"]).resolve() == get_settings().data_dir.resolve()), None) \
            or next(iter(vis))
        st.session_state.deal_id = want
    set_active_deal_dir(vis[want]["path"])
    if not get_settings().vdr_db.exists():  # first open on this server (for example after a restart): index it once
        with st.spinner("Indexing the data room…"):
            workspace.activate(want)


def _session_guard() -> None:
    """Sign a firm user out after `session_idle_minutes` without activity (the browser tab staying open is not activity
    the server can see, so any rerun counts)."""
    u = st.session_state.get("user") or {}
    if not u.get("firm_id"):
        return
    now, last = time.time(), st.session_state.get("last_active", time.time())
    if now - last > get_settings().session_idle_minutes * 60:
        auth.log_event(u, "session_expired", f"idle over {get_settings().session_idle_minutes} min")
        for k in ("user", "deal_id", "judge_ok"):
            st.session_state.pop(k, None)
        st.session_state.expired_msg = (f"You were signed out after {get_settings().session_idle_minutes} minutes without "
                                        "activity. Sign in again to continue.")
    else:
        st.session_state.user = auth.user(u["email"])  # picks up role changes, removal and policy at once
        if not st.session_state.user.get("firm_id"):
            st.session_state.pop("user", None)
    st.session_state.last_active = now


print("[boot] script start", flush=True)
_session_guard()
_boot()
_open_session_deal()
set_live(_unlocked())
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
def _is_sample(deal_id: str | None = None) -> bool:
    return any(d["sample"] for d in workspace.list_deals() if d["deal_id"] == (deal_id or DEAL))


def _access_box() -> None:
    """Who may use Claude: visitors with the judge access code. Everyone else runs the same agents on built-in rules."""
    from app.config import get_settings

    s = get_settings()
    if not s.llm_provider:
        return
    ok, why = gate()
    budget = s.daily_budget_usd
    if not _unlocked():
        with st.container(border=True):
            st.markdown("**Claude is off for this visit.** The agents run on their built-in rules, which is free. "
                        "Judges: enter your access code to switch Claude on.")
            with st.form("judge_code", border=False):
                code = st.text_input("Access code", type="password", label_visibility="collapsed", placeholder="Access code")
                if st.form_submit_button("Switch Claude on", width="stretch"):
                    if code.strip() == _access_code():
                        st.session_state.judge_ok = True
                        st.rerun()
                    st.error("That code isn't right.")
    elif why == "budget":
        st.warning(f"Today's Claude budget (USD {budget:.2f}) is used up, so the agents run on their built-in rules "
                   "until midnight UTC.", icon=":material/savings:")
    elif budget:
        st.caption(f"Claude spend today: **USD {spend_today_usd():.2f}** of USD {budget:.2f}")


def _reviewer() -> str:
    u = _user()
    return f"{u['name']} ({u['firm']})" if u.get("firm_id") else ROLE_LABELS[role]


def _account_box() -> None:
    """Sign in to a firm workspace, or carry on as a guest (sample deals plus your own uploads, private to this browser)."""
    u = _user()
    if u.get("firm_id"):
        role_label = auth.ROLES[u["role"]]["label"]
        st.markdown(f"**{u['name']}** · {u['firm']}  \n:grey[{role_label}]")
        if st.button("Sign out", icon=":material/logout:", width="stretch"):
            for k in ("user", "deal_id", "judge_ok"):
                st.session_state.pop(k, None)
            st.rerun()
        return
    if msg := st.session_state.pop("expired_msg", None):
        st.warning(msg, icon=":material/timer_off:")
    with st.expander("Sign in to your firm's workspace", icon=":material/lock:"):
        t1, t3, t2 = st.tabs(["Sign in", "Join", "New firm"])
        with t3, st.form("join", border=False):
            st.caption("Joining your firm's workspace? Ask a partner for its workspace code.")
            jc = st.text_input("Workspace code", placeholder="XXXX-XXXX-XXXX")
            jn = st.text_input("Your name", key="join_name")
            je = st.text_input("Work email", key="join_email")
            jp = st.text_input("Password (10+ characters)", type="password", key="join_pw")
            if st.form_submit_button("Join workspace", type="primary", width="stretch"):
                try:
                    st.session_state.user = auth.join(jc, jn, je, jp)
                    st.session_state.last_active = time.time()
                    st.session_state.pop("deal_id", None)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        with t1, st.form("sign_in", border=False):
            em = st.text_input("Email")
            pw = st.text_input("Password", type="password")
            otp = st.text_input("Authenticator code", placeholder="Only if you use two-step sign-in", max_chars=7)
            if st.form_submit_button("Sign in", type="primary", width="stretch"):
                try:
                    st.session_state.user = auth.sign_in(em, pw, otp)
                    st.session_state.last_active = time.time()
                    st.session_state.pop("deal_id", None)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        with t2, st.form("sign_up", border=False):
            firm = st.text_input("Firm name")
            nm = st.text_input("Your name")
            em2 = st.text_input("Work email")
            pw2 = st.text_input("Password (10+ characters)", type="password")
            code = st.text_input("Sign-up code", type="password") if get_settings().signup_code else ""
            if st.form_submit_button("Create workspace", width="stretch"):
                try:
                    st.session_state.user = auth.sign_up(firm, nm, em2, pw2, code)
                    st.session_state.last_active = time.time()
                    st.session_state.pop("deal_id", None)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
    st.caption("Not signed in: you can open the sample deals, and anything you upload stays private to this browser "
               f"and is deleted after {get_settings().guest_retention_hours} hours.")


st.logo(str(ROOT / 'assets' / 'logo.svg'), size='large', icon_image=str(ROOT / 'assets' / 'icon.svg'))
with st.sidebar:
    _account_box()
    st.markdown("**Open deal**")
    deals = _visible_deals()
    ids = [d["deal_id"] for d in deals]
    pick = st.selectbox("Open deal", ids, index=ids.index(DEAL) if DEAL in ids else 0, label_visibility="collapsed",
                        format_func=lambda i: next(f"{d['name']} ({d['deal_type'].replace('_', ' ')}, {d['jurisdiction'].upper()})"
                                                   for d in deals if d["deal_id"] == i))
    if pick != DEAL and st.button("Open this deal", type="primary", width="stretch"):
        with st.spinner("Indexing the data room and mapping it…"):
            workspace.activate(pick)
        st.session_state.deal_id = pick
        auth.log_event(_user(), "deal_opened", pick)
        st.rerun()
    if auth.data_role(_user()):
        role = auth.data_role(_user())
        st.caption(f"Document access: **{ROLE_LABELS[role]}** (set by your role)")
    else:
        role = st.selectbox("Viewing as", list(ROLE_LABELS), format_func=lambda r: ROLE_LABELS[r],
                            help="The deal team cannot read clean-team documents (customer pricing, payroll, executive pay). "
                                 "Signed-in members get the access their role allows.")
    if _is_sample():
        st.caption(":orange[**Sample data.**] The company, documents, meeting transcripts and seller answers in this "
                   "deal are fictional, written for this demo.")
    _access_box()
    st.caption(f"Graphs: **{'Neo4j' if get_graph().status()['backend'] == 'neo4j' else 'local store'}** · "
               f"Model: **{(model_label() if llm_available() else None) or 'off (rules only)'}** · Search: **{_search_label()}**")


# ------------------------------------------------------------------ shared state for every page
memo = mem.memo(DEAL)
findings = [f for f in mem.findings(DEAL) if not memo or f["run_id"] == memo["run_id"]]
verified = [f for f in findings if f["status"] == "verified"]
charts = chart_data(DEAL)
px = charts.get("price_bridge")


def _deal_header(title: str, blurb: str = "") -> None:
    """Same header on every page: a navy band with the deal context, page title and purpose, then the Ask button."""
    ctx = html.escape(f"{D['name']} · {D['target']['name']} · " + " · ".join(x for x in D["pack_names"].values() if x) + f" · {CUR}")
    left, right = st.columns([5, 1.1], vertical_alignment="center")
    with left:
        st.markdown(f"<div class='dra-head'><div class='dra-context'>{ctx}"
                    + ("<span class='dra-chip'>SAMPLE DATA · FICTIONAL</span>" if _is_sample() else "")
                    + f"</div><h1>{html.escape(title)}</h1>"
                    + (f"<p class='dra-blurb'>{blurb}</p>" if blurb else "") + "</div>", unsafe_allow_html=True)
        cur = active_run(DEAL)
        if cur and not cur.done.is_set() and title != "Deal summary":
            st.caption(":blue[A full review is running. Results on this page update when it finishes (see Deal summary).]")
    with right:
        if title != "Ask the Analyst" and st.button("Ask the Analyst", icon=":material/chat:", key=f"ask_{title}", width="stretch",
                                                    type="primary"):
            ask_dialog()
    st.write("")


def _section(title: str, note: str = ""):
    """A titled card. Use as `with _section(...):`."""
    box = st.container(border=True)
    box.markdown(f"<div class='dra-section'>{title}</div>" + (f"<div class='dra-note'>{note}</div>" if note else ""),
                 unsafe_allow_html=True)
    return box


ASK_EXAMPLES = ["Which customers can walk away on a change of control?", "How much of the adjusted EBITDA is supported?",
                "What should we ask the seller first?", "What changed since the last review?", "What is NRR?"]


def _ask_history(n: int) -> list[dict]:
    return [t for t in mem.timeline(DEAL) if t["kind"] in ("question", "answer")][-n:]


def _log_export(label: str) -> None:
    auth.log_event(_user(), "export_downloaded", f"{DEAL}: {label}")


def _ask_and_show(q: str) -> None:
    auth.log_event(_user(), "question_asked", f"{DEAL}: {q[:120]}")
    run = start_ask(DEAL, q, role=role)
    with st.chat_message("user"):
        st.markdown(q)
    _watch(run, "The team is on it")
    ans = next((e for e in reversed(run.events) if e.get("type") == "answer"), None)
    with st.chat_message("assistant"):
        st.markdown(ans["answer"] if ans else "The team could not answer this one. Try rephrasing it.")


@st.dialog("Ask the Analyst", width="large")
def ask_dialog() -> None:
    """Quick-access pop-up from any page header; the full conversation lives on the Ask the Analyst page."""
    st.caption("Ask anything about the deal. The Deal Lead splits it into tasks for the specialists, "
               "the Red Team checks the answer, and every claim cites the data room.")
    history = _ask_history(6)
    if history:
        with st.container(height=320):
            for t in history:
                with st.chat_message("user" if t["kind"] == "question" else "assistant"):
                    st.markdown(t["text"])
    with st.form("ask_form", clear_on_submit=True, border=False):
        q = st.text_area("Your question", height=90, label_visibility="collapsed",
                         placeholder="e.g. What are the main EBITDA adjustments and change-of-control risks?")
        go = st.form_submit_button("Ask", type="primary", icon=":material/send:")
    st.caption("Examples: " + " · ".join(ASK_EXAMPLES[:3]))
    if go and q.strip():
        _ask_and_show(q.strip())


# The stages of a full review, in order, with the agent event that marks each one done.
STAGES = [("librarian", "Librarian files and maps the data room"), ("deal_lead_plan", "Deal Lead plans the work"),
          ("specialists", "Specialists analyse the documents"), ("red_team", "Red Team challenges the findings"),
          ("guardrails", "Guardrails check every citation"), ("judge", "Judge reviews high-severity findings"),
          ("memo", "Deal Lead writes the IC memo")]


def _stage(run) -> int:
    """How many stages of a full review are finished, from the run's events."""
    done_agents = [e.get("agent") for e in run.events if e.get("type") == "agent_status" and e.get("status") == "done"]
    n = 0
    if "librarian" in done_agents:
        n = 1
    if any(e.get("type") == "plan" for e in run.events):
        n = max(n, 2)
    if any(a in done_agents for a in ("financial", "legal", "commercial")):
        n = max(n, 3)
    if "red_team" in done_agents:
        n = max(n, 4)
    if "guardrails" in done_agents:
        n = max(n, 5)
    if "judge" in done_agents:
        n = max(n, 6)
    if any(e.get("type") == "memo" for e in run.events) or run.done.is_set():
        n = 7
    return n


def _clock(ts: float) -> str:
    from datetime import datetime, timedelta, timezone

    return datetime.fromtimestamp(ts, timezone(timedelta(hours=4))).strftime("%H:%M") + " GST"


def approval_box() -> None:
    """Human in the loop: the LangGraph run is paused until someone approves the IC memo or sends it back."""
    ap = mem.approval(DEAL)
    if not ap:
        return
    if ap["status"] != "pending":
        word = "approved" if ap["status"] == "approved" else "sent back"
        st.info(f"**IC memo {word}** by {ap['decided_by']}" + (f": {ap['note']}" if ap.get("note") else "") + ".",
                icon=":material/verified_user:" if ap["status"] == "approved" else ":material/undo:")
        return
    with st.container(border=True):
        st.markdown("**:orange[Waiting for your approval.]** The agents have finished and drafted the IC memo. The run is "
                    "paused (a LangGraph interrupt) until a person approves the memo or sends it back. Read it under **IC memo** first.")
        u = _user()
        if u.get("firm_id") and not auth.is_admin(u):
            st.caption("Only a partner in your firm can approve or send back the memo.")
            return
        q = review_flags.queue(findings, mem.feedback(DEAL))
        if q:
            st.caption(f":orange[{len(q)} findings still need human review] (see the list below). You can approve now, "
                       "but the memo relies on them.")
        who = f"{u['name']} ({auth.ROLES[u['role']]['label']})" if u.get("firm_id") else "Deal team"
        note = st.text_input("Note for the record (optional)", key="approval_note")
        a, b, _ = st.columns([1, 1, 2])
        if a.button("Approve memo", type="primary", icon=":material/check:", width="stretch"):
            decide_approval(DEAL, "approve", by=who, note=note)
            st.rerun()
        if b.button("Send back", icon=":material/undo:", width="stretch"):
            decide_approval(DEAL, "send_back", by=who, note=note)
            st.rerun()


def review_status() -> None:
    """Banner on the Deal summary page: running (with live progress), complete, or failed."""
    approval_box()
    run = active_run(DEAL)
    if run is None:
        if memo:
            st.success(f"**Full review complete.** Latest result: score {memo['score']}/100, {memo['recommendation'].lower()}.",
                       icon=":material/task_alt:")
        return
    if not run.done.is_set():
        _live_progress()
        return
    failed = next((e for e in run.events if e.get("type") == "run_failed"), None)
    mins = max(1, round(((run.finished_at or time.time()) - run.started_at) / 60))
    if failed:
        st.error(f"**The review stopped with an error** after {mins} min: {failed.get('error')}. Press Re-run to try again.",
                 icon=":material/error:")
    else:
        pending = (mem.approval(DEAL) or {}).get("status") == "pending"
        st.success(f"**{'Agents finished, memo awaiting approval' if pending else 'Full review complete'}** at {_clock(run.finished_at or time.time())} (took {mins} min). "
                   + (f"Score {memo['score']}/100, {memo['recommendation'].lower()}." if memo else ""), icon=":material/task_alt:")
        if not st.session_state.get(f"toasted_{run.run_id}"):
            st.session_state[f"toasted_{run.run_id}"] = True
            st.toast("Full review complete", icon=":material/task_alt:")


@st.fragment(run_every=3)
def _live_progress() -> None:
    run = active_run(DEAL)
    if run is None or run.done.is_set():
        st.rerun(scope="app")  # refresh the whole page with the results
        return
    n = _stage(run)
    mins = int((time.time() - run.started_at) // 60)
    with st.container(border=True):
        st.markdown(f"**:blue[Full review in progress]** · started {_clock(run.started_at)} · {mins} min so far. "
                    "You can browse other pages; this banner turns green when the review is finished.")
        st.progress(n / len(STAGES), text=f"Step {min(n + 1, len(STAGES))} of {len(STAGES)}: {STAGES[min(n, len(STAGES) - 1)][1]}")
        last = next((x for x in (_describe(e) for e in reversed(run.events)) if x), None)
        if last:
            st.caption(f"Latest: {last}")


def page_home() -> None:
    _deal_header("Deal summary", "Where the deal stands: the team's verdict, the biggest risks, and what to read next.")
    if _is_sample() and not st.session_state.get("hide_tryit"):
        _try_it()
    high = sum(1 for f in verified if f["severity"] == "High")
    k = st.columns(4)
    k[0].metric("Deal score", f"{memo['score']}/100" if memo else "–", help="From the verified findings", border=True)
    k[1].metric("Verified findings", len(verified), help=f"{high} of them high severity", border=True)
    k[2].metric("Seller claims contradicted", len(charts.get("claims_vs_reality") or []), border=True)
    k[3].metric("Value gap vs latest offer", f"{CUR} {round(px['gap'])}m" if px else "–", border=True)
    with _section("Run the review", "The six agents read the data room, check each other's work and draft the memo. About a minute without a model key, a few minutes with Claude."):
        a, b = st.columns([3, 1], vertical_alignment="center")
        a.markdown(f"**Recommendation:** {memo['recommendation']}" if memo else "Not run yet for this deal.")
        running = bool(active_run(DEAL)) and not active_run(DEAL).done.is_set()
        if b.button("Review running…" if running else "Re-run full review" if memo else "Run full review", type="primary",
                    width="stretch", icon=":material/play_arrow:", disabled=running):
            try:
                start_run(DEAL, role=role)
                st.rerun()
            except Busy as e:
                st.info(str(e), icon=":material/schedule:")
        if not llm_available():
            st.caption("Runs on the agents' built-in rules (free)." + (" Enter the judge access code in the sidebar to use Claude."
                                                                        if not _unlocked() else ""))
    review_status()
    if not memo:
        with _section("How to use this"):
            st.markdown("1. Pick a deal in the sidebar, or add one under **Data room > Upload a data room**.\n"
                        "2. Press **Run full review** above.\n"
                        "3. Read the results under **Due diligence analysis**, see how the agents worked under **How the agents worked**, "
                        "and use **Ask the Analyst** (in the sidebar, or the button at the top right of every page) for follow-up questions.")
        return
    _review_queue_box()
    _what_changed_box()
    left, right = st.columns([1.5, 1])
    with left, _section("Top risks by money at stake", "Firm amounts (price and debt-like items) first, then worst cases, "
                        "then risks that can't be priced. Verified by the Red Team, the Guardrails and the Judge."):
        risks = stake.ranked([f for f in verified if f["kind"] == "risk"], px)
        for f in risks[:6]:
            st.markdown(f"{SEV[f['severity']]} **{f['title']}**" + (f" · **{CUR} {f['stake']['amount_m']:,.1f}m** {f['stake']['kind']}"
                                                                     if f["stake"] else "")
                        + f"  \n<span style='color:#6b6b6b;font-size:0.88em'>{f['category']} · {AGENT_NAMES.get(f['owner'], f['owner'])}"
                        + (f" · {f['stake']['method']}" if f["stake"] else "") + "</span>", unsafe_allow_html=True)
        st.page_link(PAGES["findings"], label="All findings with their evidence", icon=":material/arrow_forward:")
    with right, _section("Read next"):
        for key, label in (("memo", "Investment committee memo"),
                           ("charts", "Executive dashboard: financials, customers, contracts, people, risk"),
                           ("qoe", "Quality of earnings"),
                           ("valuation", "Valuation and deal terms"),
                           ("seller", f"{len(mem.questions(DEAL))} questions for the seller"),
                           ("interactions", "How the agents worked together"),
                           ("dataroom", "Documents and contract clauses")):
            st.page_link(PAGES[key], label=label, icon=PAGES[key].icon)
    _value_strip()
    _add_documents_box()


def _review_queue_box() -> None:
    q = review_flags.queue(findings, mem.feedback(DEAL))
    if not q:
        st.success("**No findings need human review.** Every verified finding rests on recomputed figures or several "
                   "sources, or a reviewer has agreed with it.", icon=":material/verified:")
        return
    with _section(f"Needs human review · {len(q)}", "Findings a person should check before relying on them. Open each, "
                  "look at the source, and mark Agree to clear it."):
        for f, a in q[:5]:
            st.markdown(f"{SEV[f['severity']]} **{f['title']}** · {a['band']} confidence ({a['confidence']:.2f})  \n"
                        f"<span style='color:#6b6b6b;font-size:0.88em'>{'; '.join(a['reasons'])}</span>", unsafe_allow_html=True)
        st.page_link(PAGES["findings"], label="Open the findings (turn on 'Only findings that need human review')",
                     icon=":material/arrow_forward:")


def _what_changed_box() -> None:
    from app.memory import episodic

    cmp = episodic.compare_reviews(DEAL)
    if not cmp:
        return
    dc, reads = cmp["docs"], cmp["model_reads"] or {}
    if not (dc["new"] or dc["changed"] or dc["removed"] or cmp["new"] or cmp["gone"]):
        return
    with _section("What changed since the last review", f"Compared with the review on "
                  f"{str(cmp['previous']['started_at'])[:16].replace('T', ' ')} UTC."):
        k = st.columns(4)
        k[0].metric("Score change", f"{cmp['score_change']:+d}" if cmp["score_change"] is not None else "–", border=True)
        k[1].metric("New or changed documents", len(dc["new"]) + len(dc["changed"]), border=True)
        k[2].metric("New findings", len(cmp["new"]), border=True)
        k[3].metric("No longer raised", len(cmp["gone"]), border=True)
        if dc["new"] or dc["changed"]:
            st.markdown("**Documents:** " + "; ".join(f"{d['file']} ({'new' if d in dc['new'] else 'changed'})"
                                                      for d in (dc["new"] + dc["changed"])[:8]))
        if cmp["findings_on_new_docs"]:
            st.markdown("**Findings that rest on them:** " + "; ".join(cmp["findings_on_new_docs"][:8]))
        if cmp["new"]:
            st.markdown("**New findings:** " + "; ".join(f["title"] for f in cmp["new"][:8]))
        if cmp["gone"]:
            st.markdown("**No longer raised:** " + "; ".join(f["title"] for f in cmp["gone"][:8]))
        if reads.get("reused") or reads.get("read"):
            st.caption(f"The model re-read only what was new: {reads.get('read', 0)} passages read fresh, "
                       f"{reads.get('reused', 0)} reused from the last review at no cost.")


def _add_documents_box() -> None:
    with _section("Add documents to this deal", "A new batch from the seller. The files join the data room in a dated "
                  "folder, and the next review reads only what's new and reports what changed."):
        if _is_sample():
            st.caption("Sample deals are fixed. Send documents through **Seller Q&A**, or upload your own deal under "
                       "**Data room > Upload a data room**.")
            return
        ups = st.file_uploader("New documents (PDF, Word, Excel, CSV or a .zip)", accept_multiple_files=True,
                               type=["pdf", "docx", "xlsx", "xlsm", "csv", "zip", "txt", "md"], key="add_docs")
        running = bool(active_run(DEAL)) and not active_run(DEAL).done.is_set()
        if st.button("Add and review the new documents", type="primary", icon=":material/upload_file:",
                     disabled=not ups or running):
            with st.spinner("Adding the files and re-indexing the data room…"):
                r = workspace.add_documents(DEAL, [(u.name, u.getvalue()) for u in ups])
            st.toast(f"{len(r['added'])} documents added", icon=":material/check:")
            try:
                start_run(DEAL, role=role)
                st.rerun()
            except Busy as e:
                st.info(str(e) + " The documents are added; press Re-run full review shortly.", icon=":material/schedule:")


def _value_strip() -> None:
    v = value.estimate(DEAL, st.session_state.get("value_overrides"))
    if not v:
        return
    with _section("Value of this review", "Estimated time a person would need for the same first pass. Assumptions are editable "
                  "under Impact and accuracy."):
        k = st.columns(4)
        k[0].metric("By hand (estimate)", f"{v['manual_hours']} h", f"about {v['manual_days']} working days", delta_color="off", delta_arrow="off", border=True)
        k[1].metric("Agents took", f"{v['agent_minutes']} min" if v["agent_minutes"] is not None else "–",
                    f"+ {v['human_check_hours']} h for a person to check", delta_color="off", delta_arrow="off", border=True)
        k[2].metric("Time saved", f"{v['hours_saved']} h", f"{v['days_saved']} days", delta_color="off", delta_arrow="off", border=True)
        k[3].metric("Cost saved (estimate)", f"USD {v['cost_saved_usd']:,}",
                    f"at USD {v['assumptions']['hourly_cost_usd']:g}/h, after USD {v['model_cost_usd']:,.2f} of model cost",
                    delta_color="off", delta_arrow="off", border=True)
        st.page_link(PAGES["impact"], label="How this is worked out, test results and practitioner feedback",
                     icon=":material/arrow_forward:")


def page_upload() -> None:
    _deal_header("Upload a data room", "Add the seller's documents (PDF, Word, Excel, CSV, or one zip), choose the deal type "
                 "and country, and the Librarian files and maps them. Then open the deal in the sidebar and run the review.")
    packs = available_packs()
    with st.form("new_deal", clear_on_submit=False, border=True):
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
    if go and _user().get("firm_id") is None:
        st.caption("You're not signed in, so this deal will be private to this browser and deleted after "
                   f"{get_settings().guest_retention_hours} hours.")
    if go:
        if not name or not files:
            st.error("Give the deal a name and add at least one file.")
        else:
            import secrets

            deal_id = workspace.slug(name)
            if any(d["deal_id"] == deal_id for d in workspace.list_deals()) or auth.owner(deal_id):
                deal_id = f"{deal_id}_{secrets.token_hex(3)}"  # never overwrite another firm's (or session's) deal
            with st.spinner("The Librarian is filing and mapping the documents…"):
                r = workspace.create_deal({"deal_id": deal_id, "name": name, "target": target or name, "buyer": buyer,
                                           "deal_type": dtype, "jurisdiction": juris, "sector": sector, "currency": cur,
                                           "as_of": str(as_of)},
                                          [(f.name, f.getvalue()) for f in files], [(f.name, f.getvalue()) for f in meetings or []])
            auth.register_deal(r["deal_id"], _user(), _guest_id())
            st.session_state.deal_id = r["deal_id"]
            st.success(f"Created {r['name'] if 'name' in r else name} with {len(r['files'])} documents.")
            st.rerun()




# ------------------------------------------------------------------ overview charts
def _bar_axis():
    return alt.Axis(labelAngle=-35, labelLimit=130, labelOverlap=False, title=None)


def _card(col, title: str, chart, height: int = 280, note: str = "") -> None:
    box = col.container(border=True)
    box.markdown(f"**{title}**")
    if note:
        box.caption(note)
    box.altair_chart(chart.properties(height=height, background="transparent"), width="stretch")


def _empty(col, title: str, why: str) -> None:
    box = col.container(border=True)
    box.markdown(f"**{title}**")
    box.caption(f"Not available: {why}")


def _m(v, d: int = 1) -> str:
    return "–" if v is None else f"{CUR} {v:,.{d}f}m"


def _ebitda_bridge_chart(br: dict):
    rows, run = [], 0.0
    for s in br["steps"]:
        if s["kind"] == "start":
            rows.append({"step": "Reported", "from": 0, "to": s["value"], "kind": "Total"}); run = s["value"]; continue
        rows.append({"step": s["label"].split(" (")[0], "from": run, "to": run + s["value"],
                     "kind": "Supported add-back" if s["supported"] else "Unsupported or recurring"}); run += s["value"]
    rows.append({"step": "Management total", "from": 0, "to": br["formula_total"], "kind": "Total"})
    if br.get("diligence_total") is not None:
        rows.append({"step": "Diligence view", "from": 0, "to": br["diligence_total"], "kind": "Total"})
    df = pd.DataFrame(rows)
    return alt.Chart(df).mark_bar(cornerRadius=3).encode(
        x=alt.X("step:N", sort=list(df["step"]), axis=_bar_axis()), y=alt.Y("from:Q", title=f"{CUR} m"), y2="to:Q",
        color=alt.Color("kind:N", scale=alt.Scale(domain=["Total", "Supported add-back", "Unsupported or recurring"],
                                                   range=[NAVY, BLUE, ORANGE]), legend=alt.Legend(orient="top", title=None)),
        tooltip=["step", alt.Tooltip("from:Q", format=".2f"), alt.Tooltip("to:Q", format=".2f"), "kind"])


def _waterfall(rows: list[dict], title_y: str):
    data, run = [], 0.0
    for r in rows:
        if r["kind"] == "total":
            data.append({"step": r["step"], "from": 0, "to": r["value"], "kind": "Total"}); run = r["value"]
        else:
            data.append({"step": r["step"], "from": run, "to": run + r["value"], "kind": "Increase" if r["value"] >= 0 else "Decrease"})
            run += r["value"]
    df = pd.DataFrame(data)
    return alt.Chart(df).mark_bar(cornerRadius=3).encode(
        x=alt.X("step:N", sort=list(df["step"]), axis=_bar_axis()), y=alt.Y("from:Q", title=title_y), y2="to:Q",
        color=alt.Color("kind:N", scale=alt.Scale(domain=["Total", "Increase", "Decrease"], range=[NAVY, GREEN, ORANGE]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["step", alt.Tooltip("from:Q", format=",.2f"), alt.Tooltip("to:Q", format=",.2f")])


def _hbar(df: pd.DataFrame, y: str, x: str, x_title: str, color=BLUE, tooltip=None, sort="-x"):
    return alt.Chart(df).mark_bar(cornerRadius=3, color=color).encode(
        y=alt.Y(f"{y}:N", sort=sort, title=None, axis=alt.Axis(labelLimit=220)), x=alt.X(f"{x}:Q", title=x_title),
        tooltip=tooltip or [y, x])


def _vs_prior(df: pd.DataFrame, key: str):
    """This year next to last year, per group (same unit, one axis)."""
    long = df.melt(key, ["prior", "revenue"], var_name="year", value_name="value").replace({"prior": "Prior year", "revenue": "This year"})
    return alt.Chart(long).mark_bar(cornerRadius=2).encode(
        y=alt.Y(f"{key}:N", sort="-x", title=None, axis=alt.Axis(labelLimit=200)), yOffset="year:N",
        x=alt.X("value:Q", title=f"{CUR} m"),
        color=alt.Color("year:N", scale=alt.Scale(domain=["Prior year", "This year"], range=["#9cc3f0", BLUE]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=[key, "year", alt.Tooltip("value:Q", format=",.2f")])


def _kpis(items: list[tuple], per_row: int = 3) -> None:
    for i in range(0, len(items), per_row):
        cols = st.columns(per_row)
        for c, (label, value, hlp) in zip(cols, items[i:i + per_row]):
            c.metric(label, value, help=hlp, border=True)


# ------------------------------------------------------------------ Executive dashboard
def page_overview() -> None:
    _deal_header("Executive dashboard", "The deal on one page: financial performance, customers, growth, contracts, people and "
                 "risk. Every chart reads the same data the agents checked. Hover any mark for its values.")
    if not memo:
        st.info("Press **Run full review** on the Deal summary page. Data-room charts show now; risk charts appear after the review.")
    pnl = A.pnl_monthly()
    conc, ret, win = A.concentration_summary(), A.retention(), A.win_rate()
    rev = sum(r["revenue"] for r in pnl) if pnl else None
    ebitda = sum(r["ebitda"] for r in pnl) if pnl else None
    _kpis([("Revenue (ledger, 12 months)", _m(rev), "Sum of revenue lines in the general ledger."),
           ("EBITDA margin", f"{100 * ebitda / rev:.1f}%" if rev else "–", "Ledger EBITDA over ledger revenue, before adjustments."),
           ("Top-10 customer share", f"{conc['top10_pct']}%" if conc else "–", "Share of this year's revenue from the ten largest customers."),
           ("Net revenue retention", f"{ret['nrr_pct']}%" if ret else "–", "This year's revenue from last year's customers, over last year's."),
           ("Open pipeline", _m(win.get("open_pipeline")) if win else "–", "Opportunities not yet won or lost."),
           ("High-severity red flags", sum(1 for f in verified if f["severity"] == "High"), "Verified by the Red Team, the Guardrails and the Judge.")])
    tabs = st.tabs(["Financial performance", "Customers and revenue", "Growth and market", "Contracts and compliance",
                    "People and organisation", "Risk profile"])

    with tabs[0]:
        a, b = st.columns(2)
        if pnl:
            df = pd.DataFrame(pnl).melt("month", ["revenue", "gross_profit", "ebitda"], var_name="measure", value_name="value")
            df["measure"] = df["measure"].map({"revenue": "Revenue", "gross_profit": "Gross profit", "ebitda": "EBITDA"})
            _card(a, f"Monthly revenue, gross profit and EBITDA ({CUR} m)", alt.Chart(df).mark_line(point=True, strokeWidth=2).encode(
                x=alt.X("month:N", title=None), y=alt.Y("value:Q", title=f"{CUR} m"),
                color=alt.Color("measure:N", scale=alt.Scale(domain=["Revenue", "Gross profit", "EBITDA"], range=[BLUE, GREEN, ORANGE]),
                                legend=alt.Legend(orient="top", title=None)),
                tooltip=["month", "measure", alt.Tooltip("value:Q", format=",.2f")]))
            dm = pd.DataFrame(pnl).melt("month", ["gross_margin_pct", "ebitda_margin_pct"], var_name="margin", value_name="pct")
            dm["margin"] = dm["margin"].map({"gross_margin_pct": "Gross margin", "ebitda_margin_pct": "EBITDA margin"})
            _card(b, "Margin trend (%)", alt.Chart(dm).mark_line(point=True, strokeWidth=2).encode(
                x=alt.X("month:N", title=None), y=alt.Y("pct:Q", title="% of revenue"),
                color=alt.Color("margin:N", scale=alt.Scale(domain=["Gross margin", "EBITDA margin"], range=[GREEN, ORANGE]),
                                legend=alt.Legend(orient="top", title=None)),
                tooltip=["month", "margin", "pct"]))
        else:
            _empty(a, "Monthly P&L", "no general ledger with periods and categories in the room.")
        c, d = st.columns(2)
        br = charts.get("ebitda_bridge")
        if br:
            _card(c, f"EBITDA bridge: reported to adjusted ({CUR} m)", _ebitda_bridge_chart(br),
                  note=f"Summary typed as {br['typed_summary']}" if br.get("typed_summary") else "")
        cs = A.cost_structure()
        if cs:
            _card(d, "Cost structure (% of revenue)", _hbar(pd.DataFrame(cs), "line", "pct_of_revenue", "% of revenue", BLUE,
                                                             ["line", "type", alt.Tooltip("amount:Q", format=",.2f"), "pct_of_revenue"]))
        e, f = st.columns(2)
        ent = A.revenue_by_entity()
        if len(ent) > 1:
            _card(e, f"Revenue by legal entity ({CUR} m)", _hbar(pd.DataFrame(ent), "entity", "revenue", f"{CUR} m"))
        rv = charts.get("revenue")
        if rv:
            df = pd.DataFrame(rv["rows"]).melt("month", var_name="channel", value_name="amount").fillna(0)
            keys = [s["key"] for s in rv["series"]]
            colors = [ORANGE if s["highlight"] else [BLUE, GREEN, GOLD, GREY][i % 4] for i, s in enumerate(rv["series"])]
            _card(f, f"Monthly revenue by channel ({CUR} m)", alt.Chart(df).mark_bar().encode(
                x=alt.X("month:N", title=None), y=alt.Y("sum(amount):Q", title=f"{CUR} m"),
                color=alt.Color("channel:N", scale=alt.Scale(domain=keys, range=colors), legend=alt.Legend(orient="top", title=None)),
                tooltip=["month", "channel", alt.Tooltip("amount:Q", format=".2f")]))

    with tabs[1]:
        a, b = st.columns(2)
        if len(charts.get("concentration") or []) > 1:
            df = pd.DataFrame(charts["concentration"])
            _card(a, "Customer concentration: cumulative share of revenue", alt.Chart(df).mark_line(
                point=alt.OverlayMarkDef(size=60), color=BLUE, strokeWidth=2).encode(
                x=alt.X("rank:O", title="Customer rank", axis=alt.Axis(labelAngle=0)),
                y=alt.Y("cumulative_pct:Q", title="%", scale=alt.Scale(domain=[0, 100])),
                tooltip=["rank", "customer", "revenue", "cumulative_pct"]),
                note=f"Top customer {conc.get('top1_pct')}%, top 5 {conc.get('top5_pct')}%, top 10 {conc.get('top10_pct')}%. "
                     f"Herfindahl index {conc.get('hhi')} (above 1,500 is concentrated)." if conc else "")
        top = A.top_customers(10)
        if top:
            _card(b, f"Ten largest customers ({CUR} m)", _hbar(pd.DataFrame(top), "customer", "revenue", f"{CUR} m", BLUE,
                                                               ["customer", "revenue", "share_pct", "growth_pct"]))
        c, d = st.columns(2)
        walk = A.revenue_movement()
        if walk:
            _card(c, f"Revenue walk: last year to this year ({CUR} m)", _waterfall(walk, f"{CUR} m"),
                  note=f"Net revenue retention {ret.get('nrr_pct')}%, gross revenue retention {ret.get('grr_pct')}%." if ret else "")
        if charts.get("cohort"):
            df = pd.DataFrame(charts["cohort"])
            _card(d, "Largest customers that shrank: year-on-year change (%)", alt.Chart(df).mark_bar(cornerRadius=3).encode(
                y=alt.Y("customer:N", sort="x", title=None), x=alt.X("yoy_change_pct:Q", title="%"),
                color=alt.condition("datum.yoy_change_pct < 0", alt.value(ORANGE), alt.value(BLUE)),
                tooltip=["customer", "prior", "current", "yoy_change_pct"]))
        e, f = st.columns(2)
        for col, dim, label in ((e, "segment", "segment"), (f, "region", "region")):
            rows = A.revenue_by(dim)
            if len(rows) > 1:
                _card(col, f"Revenue by {label}: this year vs last ({CUR} m)", _vs_prior(pd.DataFrame(rows)[[dim, "prior", "revenue"]].fillna(0), dim))
        g, h = st.columns(2)
        if charts.get("renewals"):
            df = pd.DataFrame(charts["renewals"])
            _card(g, f"Contract renewals by time to expiry ({CUR} m revenue)", alt.Chart(df).mark_bar(cornerRadius=3).encode(
                x=alt.X("bucket:N", sort=list(df["bucket"]), title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("revenue:Q", title=f"{CUR} m"),
                color=alt.condition("datum.bucket == 'Past due' || datum.bucket == '0-6 months'", alt.value(ORANGE), alt.value(BLUE)),
                tooltip=["bucket", "revenue", "customers"]))
        am = A.revenue_by("account_manager")
        if len(am) > 1:
            _card(h, "Revenue managed per account manager (%)", _hbar(pd.DataFrame(am), "account_manager", "share_pct", "% of revenue",
                                                                       BLUE, ["account_manager", "revenue", "customers", "share_pct"]),
                  note="A high share with one person is a key-person risk.")

    with tabs[2]:
        a, b = st.columns(2)
        pipe = A.pipeline_by_stage()
        if pipe:
            df = pd.DataFrame(pipe)
            df["status"] = df["stage"].map(lambda x: "Lost" if "lost" in str(x).lower() else "Won" if "won" in str(x).lower() else "Open")
            _card(a, f"Sales pipeline by stage ({CUR} m)", alt.Chart(df).mark_bar(cornerRadius=3).encode(
                x=alt.X("stage:N", sort=list(df["stage"]), title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("value:Q", title=f"{CUR} m"),
                color=alt.Color("status:N", scale=alt.Scale(domain=["Open", "Won", "Lost"], range=[BLUE, GREEN, GREY]),
                                legend=alt.Legend(orient="top", title=None)),
                tooltip=["stage", "opportunities", "value", "weighted"]),
                note=f"Win rate on closed deals {win['win_rate_pct']}%." if win.get("win_rate_pct") is not None else "")
        bm = A.benchmarks()
        pct = [x for x in bm if x.get("unit") == "%"]
        if pct:
            _card(b, "Market and peer benchmarks (%)", _hbar(pd.DataFrame(pct), "metric", "value", "%", GREEN, ["metric", "value", "source"]),
                  note="From the benchmark file in the data room. Compare with the plan's growth on Key findings.")
        c, d = st.columns(2)
        mult = [{"basis": x["metric"], "multiple": x["value"]} for x in bm if x.get("unit") == "x"]
        if px:
            mult.append({"basis": "This deal: latest offer over seller's EBITDA", "multiple": px["implied_multiple"]})
        if len(mult) > 1:
            dfm = pd.DataFrame(mult)
            _card(c, "Valuation multiple vs peers and precedents (x EBITDA)", alt.Chart(dfm).mark_bar(cornerRadius=3).encode(
                y=alt.Y("basis:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)), x=alt.X("multiple:Q", title="x EBITDA"),
                color=alt.condition("test(/This deal/, datum.basis)", alt.value(ORANGE), alt.value(BLUE)), tooltip=["basis", "multiple"]))
        if px:
            dfp = pd.DataFrame([{"item": "Latest offer", "value": px["price"]},
                                {"item": "Value on diligence EBITDA", "value": px["value_on_diligence_ebitda"]}])
            _card(d, f"Price vs value on diligence numbers ({CUR} m)", alt.Chart(dfp).mark_bar(cornerRadius=3).encode(
                y=alt.Y("item:N", title=None, sort=None), x=alt.X("value:Q", title=f"{CUR} m"),
                color=alt.Color("item:N", scale=alt.Scale(range=[ORANGE, BLUE]), legend=None),
                tooltip=["item", alt.Tooltip("value:Q", format=",.1f")]),
                note=f"Gap {_m(px['gap'])} at {px['implied_multiple']}x.")
        if not (pipe or bm or px):
            st.info("No pipeline, benchmark or pricing data in this data room yet.")

    with tabs[3]:
        ct = A.contract_terms()
        a, b = st.columns(2)
        for col, key, hl in ((a, "coc_consent", "Yes"), (b, "signed_on_file", "No")):
            if ct.get(key):
                df = pd.DataFrame(ct[key]["rows"])
                _card(col, f"{ct[key]['label']}: revenue by answer ({CUR} m)", alt.Chart(df).mark_bar(cornerRadius=3).encode(
                    x=alt.X("value:N", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("revenue:Q", title=f"{CUR} m"),
                    color=alt.condition(f"datum.value == '{hl}'", alt.value(ORANGE), alt.value(BLUE)),
                    tooltip=["value", "contracts", "revenue"]))
        c, d = st.columns(2)
        if ct.get("expiry"):
            df = pd.DataFrame(ct["expiry"])
            _card(c, f"Contract expiries by year ({CUR} m revenue)", alt.Chart(df).mark_bar(cornerRadius=3, color=BLUE).encode(
                x=alt.X("year:N", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("revenue:Q", title=f"{CUR} m"),
                tooltip=["year", "contracts", "revenue"]))
        lic = A.licences()
        if lic:
            df = pd.DataFrame(lic)
            _card(d, "Licences: days until expiry", alt.Chart(df).mark_bar(cornerRadius=3).encode(
                y=alt.Y("entity:N", title=None, sort="x", axis=alt.Axis(labelLimit=220)), x=alt.X("days_left:Q", title="Days"),
                color=alt.condition("datum.days_left < 90", alt.value(ORANGE), alt.value(BLUE)),
                tooltip=["entity", "licence", "authority", "expiry", "days_left"]))
        if ct.get("pricing_basis"):
            e, _ = st.columns(2)
            _card(e, f"Revenue by pricing basis ({CUR} m)", _hbar(pd.DataFrame(ct["pricing_basis"]["rows"]), "value", "revenue", f"{CUR} m",
                                                                  BLUE, ["value", "contracts", "revenue"]))
        if not (ct or lic):
            st.info("No contracts register or licence register in this data room. Clause-level results are under "
                    "**Data room > Documents and clauses**.")

    with tabs[4]:
        hc, tn, mix = A.headcount(), A.tenure(), A.workforce_mix()
        a, b = st.columns(2)
        if hc:
            _card(a, "Headcount by department", _hbar(pd.DataFrame(hc), "department", "headcount", "People", BLUE,
                                                      ["department", "headcount", "share_pct", "avg_basic_salary"]),
                  note=f"{sum(r['headcount'] for r in hc):,} people in the roster.")
        if tn:
            df = pd.DataFrame(tn)
            _card(b, "Tenure profile", alt.Chart(df).mark_bar(cornerRadius=3, color=BLUE).encode(
                x=alt.X("band:N", sort=list(df["band"]), title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("headcount:Q", title="People"),
                tooltip=["band", "headcount"]))
        if len(mix) > 1:
            c, _ = st.columns(2)
            _card(c, "Workforce mix", _hbar(pd.DataFrame(mix), "group_", "headcount", "People", BLUE, ["group_", "headcount"]))
        if not (hc or tn):
            st.info("No employee roster in this data room.")

    with tabs[5]:
        if not memo:
            st.info("Run the full review to see the risk profile.")
        else:
            rp = A.risk_profile(DEAL, stake.estimate(verified, px))
            a, b = st.columns(2)
            hm = charts.get("heatmap")
            if hm and hm["categories"]:
                df = pd.DataFrame(hm["cells"])
                base = alt.Chart(df).encode(x=alt.X("severity:N", sort=hm["severities"], title=None), y=alt.Y("category:N", title=None))
                _card(a, "Risk heatmap: verified risks by workstream and severity",
                      base.mark_rect(cornerRadius=3).encode(color=alt.Color("count:Q", scale=alt.Scale(scheme="blues"), legend=None),
                                                           tooltip=["category", "severity", "count"]) + base.mark_text().encode(text="count:Q"))
            ws = [w for w in rp.get("by_workstream", []) if w["at_stake"]]
            if ws:
                _card(b, f"Money at stake by workstream ({CUR} m)", _hbar(pd.DataFrame(ws), "workstream", "at_stake", f"{CUR} m", ORANGE,
                                                                          ["workstream", alt.Tooltip("at_stake:Q", format=",.1f")]),
                      note="Firm amounts and worst cases together; see Valuation and deal terms for the split.")
            c, d = st.columns(2)
            dev = A.claims_deviation(charts.get("claims_vs_reality") or [])
            if dev:
                _card(c, "Seller's claims vs the data room: deviation (%)", alt.Chart(pd.DataFrame(dev)).mark_bar(cornerRadius=3).encode(
                    y=alt.Y("metric:N", sort="x", title=None, axis=alt.Axis(labelLimit=240)), x=alt.X("deviation_pct:Q", title="% difference from the claim"),
                    color=alt.condition("datum.deviation_pct < 0", alt.value(ORANGE), alt.value(BLUE)),
                    tooltip=["metric", "claimed", "actual", "deviation_pct"]))
            if rp.get("by_agent"):
                df = pd.DataFrame(rp["by_agent"])
                df["agent"] = df["agent"].map(lambda x: AGENT_NAMES.get(x, x))
                _card(d, "Verified findings by agent", _hbar(df, "agent", "findings", "Findings"))
            e, f = st.columns(2)
            if rp.get("questions"):
                df = pd.DataFrame(rp["questions"]).fillna(0).melt("workstream", var_name="status", value_name="n")
                df = df[df["n"] > 0]
                _card(e, "Seller questions by workstream and status", alt.Chart(df).mark_bar().encode(
                    y=alt.Y("workstream:N", title=None, sort="-x"), x=alt.X("sum(n):Q", title="Questions"),
                    color=alt.Color("status:N", legend=alt.Legend(orient="top", title=None),
                                    scale=alt.Scale(range=[BLUE, GREEN, GOLD, ORANGE, GREY, RED])),
                    tooltip=["workstream", "status", "n"]))
            if rp.get("confidence"):
                df = pd.DataFrame(rp["confidence"])
                _card(f, "Confidence of each verified finding", alt.Chart(df).mark_circle(size=110, opacity=0.8).encode(
                    x=alt.X("confidence:Q", scale=alt.Scale(domain=[0.3, 1]), title="Confidence"),
                    y=alt.Y("severity:N", sort=["High", "Medium", "Low"], title=None),
                    color=alt.Color("severity:N", scale=alt.Scale(domain=["High", "Medium", "Low"], range=[RED, ORANGE, GREY]), legend=None),
                    tooltip=["title", "severity", "confidence"]),
                    note="Below 0.55 is flagged for human review on Key findings.")
            cvr = charts.get("claims_vs_reality") or []
            if cvr:
                with _section("Seller's claims vs the data room", "Each figure the seller stated, next to what the documents show."):
                    st.dataframe(pd.DataFrame([{"Metric": c["label"], "Seller claimed": c["claimed"], "Claimed by": c["claimed_by"],
                                                "Data room": c["actual"], "Source": c["actual_from"], "Unit": c["unit"]} for c in cvr]),
                                 hide_index=True, width="stretch")


# ------------------------------------------------------------------ Quality of earnings
def page_qoe() -> None:
    _deal_header("Quality of earnings", "How much of the seller's EBITDA is real and recurring: the bridge from reported to "
                 "adjusted, each add-back tested, the monthly P&L, and the debt-like items that come off the price.")
    br, pnl, cs = charts.get("ebitda_bridge"), A.pnl_monthly(), A.cost_structure()
    if br:
        start = next((s["value"] for s in br["steps"] if s["kind"] == "start"), None)
        unsupported = sum(s["value"] for s in br["steps"] if s["kind"] == "addback" and not s["supported"])
        _kpis(per_row=4, items=[("Reported EBITDA", _m(start, 2), "The workbook's starting line."),
               ("Management adjusted EBITDA", _m(br["formula_total"], 2), "Reported plus every add-back, from the workbook's formulas."),
               ("Diligence adjusted EBITDA", _m(br.get("diligence_total"), 2), "After the Financial & QoE agent removed unsupported add-backs."),
               ("Unsupported add-backs", _m(unsupported, 2), "Recurring, forward-looking or undocumented add-backs.")])
        a, b = st.columns([1.3, 1])
        _card(a, f"EBITDA bridge ({CUR} m)", _ebitda_bridge_chart(br), 320)
        with b, _section("Add-back schedule", "Each adjustment, the agents' assessment and the workbook cell it comes from."):
            st.dataframe(pd.DataFrame([{"Adjustment": s["label"], f"{CUR} m": round(s["value"], 2),
                                        "Assessment": "Supported" if s["supported"] else "Unsupported or recurring", "Cell": s["cell"]}
                                       for s in br["steps"] if s["kind"] == "addback"]), hide_index=True, width="stretch")
            if br.get("diligence"):
                st.caption("Further diligence adjustments: " + "; ".join(f"{d['label']} {d['value']:+.2f}" for d in br["diligence"]))
    else:
        st.info("No EBITDA bridge was found in the seller's workbooks.")
    if pnl:
        tot = {k: round(sum(r[k] for r in pnl), 2) for k in ("revenue", "cost_of_sales", "gross_profit", "operating_costs", "ebitda")}
        with _section("Monthly P&L from the general ledger", f"{CUR} m. Below-EBITDA lines (depreciation, interest, tax) are excluded."):
            df = pd.DataFrame(pnl).rename(columns={"month": "Month", "revenue": "Revenue", "cost_of_sales": "Cost of sales",
                                                   "gross_profit": "Gross profit", "operating_costs": "Operating costs", "ebitda": "EBITDA",
                                                   "gross_margin_pct": "Gross margin %", "ebitda_margin_pct": "EBITDA margin %"})
            df = df[["Month", "Revenue", "Cost of sales", "Gross profit", "Operating costs", "EBITDA", "Gross margin %", "EBITDA margin %"]]
            total = {"Month": "Total", "Revenue": tot["revenue"], "Cost of sales": tot["cost_of_sales"], "Gross profit": tot["gross_profit"],
                     "Operating costs": tot["operating_costs"], "EBITDA": tot["ebitda"],
                     "Gross margin %": round(100 * tot["gross_profit"] / tot["revenue"], 1) if tot["revenue"] else None,
                     "EBITDA margin %": round(100 * tot["ebitda"] / tot["revenue"], 1) if tot["revenue"] else None}
            out = pd.concat([df, pd.DataFrame([total])])
            num = [c for c in out.columns if c != "Month"]
            st.dataframe(out.style.format({c: ("{:,.1f}" if "%" in c else "{:,.2f}") for c in num}, na_rep="–"),
                         hide_index=True, width="stretch")
            if br and br.get("steps"):
                start = next((s["value"] for s in br["steps"] if s["kind"] == "start"), None)
                if start:
                    st.caption(f"Ledger EBITDA {_m(tot['ebitda'], 2)} vs reported EBITDA in the workbook {_m(start, 2)}: "
                               f"difference {_m(tot['ebitda'] - start, 2)}.")
    c, d = st.columns(2)
    if cs:
        with c, _section("Cost structure", "Each cost line for the year and its share of revenue."):
            st.dataframe(pd.DataFrame(cs).rename(columns={"line": "Line", "amount": f"{CUR} m", "pct_of_revenue": "% of revenue", "type": "Type"}),
                         hide_index=True, width="stretch")
    if px and px.get("debt_like"):
        with d, _section("Net debt and debt-like items", "Deducted from the price: each item, and whether the SPA already covers it."):
            st.dataframe(pd.DataFrame([{"Item": i["label"], f"{CUR} m": i["value"], "In the latest SPA draft": "Yes" if str(i["covered"]).startswith("covered") else "No"}
                                       for i in px["debt_like"]]), hide_index=True, width="stretch")
            st.caption(f"Total debt-like items: {_m(px['debt_like_total'], 2)}.")
    qoe = [f for f in verified if f["category"] in ("Financial", "Financial & QoE", "Tax")]
    if qoe:
        with _section("Related findings", "Verified findings from the Financial & QoE and tax checks."):
            for f in qoe[:10]:
                st.markdown(f"{SEV[f['severity']]} **{f['title']}**  \n<span style='color:#6b6b6b;font-size:0.88em'>{f['claim'][:220]}</span>",
                            unsafe_allow_html=True)
            st.page_link(PAGES["findings"], label="Evidence for each finding", icon=":material/arrow_forward:")


# ------------------------------------------------------------------ Customer and revenue analysis
def page_customers() -> None:
    _deal_header("Customer and revenue analysis", "Who pays the company, how concentrated and how sticky that revenue is, "
                 "and when the contracts come up for renewal.")
    conc, ret, top = A.concentration_summary(), A.retention(), A.top_customers(15)
    if not top:
        st.info("No customer list in this data room.")
        return
    _kpis([("Customers", conc.get("customers", "–"), None), ("Largest customer", f"{conc.get('top1_pct')}%", "Share of this year's revenue."),
           ("Top 10 customers", f"{conc.get('top10_pct')}%", "Share of this year's revenue."),
           ("Herfindahl index", f"{conc.get('hhi'):,}" if conc.get("hhi") is not None else "–", "Sum of squared shares x 10,000. Above 1,500 is concentrated."),
           ("Net revenue retention", f"{ret['nrr_pct']}%" if ret else "–", "Last year's customers: this year's revenue over last year's."),
           ("Gross revenue retention", f"{ret['grr_pct']}%" if ret else "–", "As above, ignoring growth from existing customers.")])
    with _section("Largest customers", f"{CUR} m, ranked by this year's revenue."):
        st.dataframe(pd.DataFrame(top).rename(columns={"rank": "Rank", "customer": "Customer", "revenue": "This year", "prior": "Last year",
                                                       "share_pct": "Share %", "growth_pct": "Growth %"}), hide_index=True, width="stretch")
    dims = [(d, l) for d, l in (("segment", "Segment"), ("region", "Region"), ("location", "Location"), ("billing_entity", "Billing entity"),
                                ("account_manager", "Account manager")) if len(A.revenue_by(d)) > 1]
    if dims:
        with _section("Revenue by attribute", "This year against last, with each group's share and growth."):
            for t, (dim, label) in zip(st.tabs([l for _, l in dims]), dims):
                t.dataframe(pd.DataFrame(A.revenue_by(dim)).rename(columns={dim: label, "revenue": "This year", "prior": "Last year",
                                                                           "customers": "Customers", "share_pct": "Share %", "growth_pct": "Growth %"}),
                            hide_index=True, width="stretch")
    a, b = st.columns(2)
    walk = A.revenue_movement()
    if walk:
        with a, _section("Revenue walk", f"{CUR} m, from last year's revenue to this year's."):
            st.dataframe(pd.DataFrame(walk)[["step", "value"]].rename(columns={"step": "Step", "value": f"{CUR} m"}), hide_index=True, width="stretch")
    if charts.get("renewals"):
        with b, _section("Renewal schedule", "Revenue by time until the contract ends, as at the deal's data date."):
            st.dataframe(pd.DataFrame(charts["renewals"]).rename(columns={"bucket": "Time to expiry", "revenue": f"{CUR} m", "customers": "Customers"}),
                         hide_index=True, width="stretch")
    st.page_link(PAGES["charts"], label="Charts for all of this on the Executive dashboard", icon=":material/arrow_forward:")


# ------------------------------------------------------------------ Valuation and deal terms
def page_valuation() -> None:
    _deal_header("Valuation and deal terms", "What the offer implies, what the business is worth on diligence numbers, "
                 "and which findings move the price.")
    if not px:
        st.info("Run the full review, with a draft SPA or offer letter in the data room, to see the price analysis.")
        return
    _kpis([("Latest offer", _m(px["price"]), "From the newest SPA or offer document in the room."),
           (f"Seller's {px.get('basis', 'EBITDA')}", _m(px["mgmt_ebitda"], 2), None),
           ("Diligence EBITDA", _m(px["diligence_ebitda"], 2), "After unsupported add-backs are removed."),
           ("Implied multiple", f"{px['implied_multiple']}x", "Offer over the seller's EBITDA."),
           ("Value on diligence EBITDA", _m(px["value_on_diligence_ebitda"]), "Same multiple, diligence EBITDA."),
           ("Value gap", _m(px["gap"]), "Offer minus value on diligence numbers.")])
    a, b = st.columns(2)
    bm = [x for x in A.benchmarks() if x.get("unit") == "x"]
    rows = [{"Basis": x["metric"], "Multiple (x)": x["value"], "Source": x.get("source")} for x in bm]
    rows.append({"Basis": "This deal: offer over seller's EBITDA", "Multiple (x)": px["implied_multiple"], "Source": "SPA / offer"})
    if px.get("diligence_ebitda"):
        rows.append({"Basis": "This deal: offer over diligence EBITDA", "Multiple (x)": round(px["price"] / px["diligence_ebitda"], 1),
                     "Source": "Calculated"})
    with a, _section("Multiples vs peers and precedents"):
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    with b, _section("Debt-like items", "Deducted from the equity price."):
        if px.get("debt_like"):
            st.dataframe(pd.DataFrame([{"Item": i["label"], f"{CUR} m": i["value"], "In the latest SPA draft": "Yes" if str(i["covered"]).startswith("covered") else "No"}
                                       for i in px["debt_like"]]), hide_index=True, width="stretch")
        st.caption(f"Total {_m(px['debt_like_total'], 2)}.")
    with _section("Findings ranked by money at stake", "Firm amounts (price and debt-like) first, then worst cases, then risks that "
                  "can't be priced."):
        rk = stake.ranked(verified, px)
        st.dataframe(pd.DataFrame([{"Severity": f["severity"], "Finding": f["title"], "Workstream": f["category"],
                                    f"At stake ({CUR} m)": round(f["stake"]["amount_m"], 2) if f["stake"] else None,
                                    "Type": f["stake"]["kind"] if f["stake"] else "Not priced",
                                    "How it's worked out": f["stake"]["method"] if f["stake"] else ""} for f in rk]),
                     hide_index=True, width="stretch")
    with _section("How the numbers are calculated", "Each figure is computed by the deterministic calculator, not by the model."):
        from app.agents.memo import price_implications

        for c in ((price_implications(mem.findings(DEAL), DEAL) or {}).get("calcs") or []):
            st.code(f"{c.get('name')}: {c.get('formula')} = {c.get('result')}", language=None)


# ------------------------------------------------------------------ agent interactions
_LIVE_GRAPH = None


def _live_graph(data: dict | None, key: str, replay: bool = False) -> None:
    global _LIVE_GRAPH
    if _LIVE_GRAPH is None:
        import streamlit.components.v1 as components

        _LIVE_GRAPH = components.declare_component("live_graph", path=str(ROOT / "components" / "live_graph"))
    _LIVE_GRAPH(data=data, replay=replay, key=key, default=None)


def _live_interactions_section() -> None:
    from app import live_interactions as li

    with _section("Watch the agents work", "Every dot is a real message between agents, drawn as it happens: the Deal "
                  "Lead assigning work, specialists sending findings, the Red Team challenging them, the Guardrails and "
                  "the Judge ruling, and facts landing in shared memory. Lines thicken as more passes along them."):
        cur = active_run(DEAL)
        live_now = bool(cur and not cur.done.is_set())
        recent = li.runs(DEAL)
        a, b = st.columns([3, 1.2], vertical_alignment="bottom")
        if live_now:
            a.markdown(f"**Live:** the agents are working on this deal now ({cur.kind} run).")
        if b.button("Run the review and watch", type="primary", icon=":material/play_circle:", width="stretch",
                    disabled=live_now):
            try:
                start_run(DEAL, role=role)
                st.rerun()
            except Busy as e:
                st.info(str(e) + " The latest run is replayed below instead.", icon=":material/schedule:")
        if not recent and not live_now:
            st.info("No runs on this deal yet. Press **Run the review and watch**.")
            return
        opts = ([cur.run_id] if live_now else []) + [r["run_id"] for r in recent if not (live_now and r["run_id"] == cur.run_id)]
        label = {r["run_id"]: f"{r['kind'].capitalize()} · {str(r['started'])[:16].replace('T', ' ')} UTC" for r in recent}
        if not live_now:
            pick = a.selectbox("Run to replay", opts, format_func=lambda i: label.get(i, i))
        else:
            pick = cur.run_id

        @st.fragment(run_every=1.5 if live_now else None)
        def _view():
            data = li.live(DEAL, pick)
            _live_graph(data, key=f"lg_{DEAL}", replay=not live_now)
            if live_now and data["done"]:
                st.rerun()

        _view()
        st.caption("Replays play the recorded run, compressed in time. Pause, restart or change speed above the network. "
                   "Live runs update about every second and a half.")


def page_interactions() -> None:
    _deal_header('Agent interactions', 'Watch the agents hand work to each other in real time, or replay a finished run. '
                 'Below it, the summary of every handoff from shared deal memory.')
    import math

    from app.interactions import agent_interactions

    _live_interactions_section()
    ia = agent_interactions(DEAL)
    if not ia["has_run"]:
        pass
    else:
        st.markdown("#### Summary of every handoff")
        W, H, R = 960, 600, 34
        GCOL = {"assigns work": BLUE, "hands over results": GREEN, "challenges": RED}
        RCOL = {"lead": NAVY, "intake": GREEN, "specialist": BLUE, "check": ORANGE, "external": GREY}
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
        text_layer = alt.Chart(nodes).mark_text(dy=R + 12, fontSize=13, fontWeight="bold", color=NAVY).encode(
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
    with _section("LangGraph steps of the latest run", "The workflow as LangGraph ran it, step by step, from its own event stream."):
        st.image(str(ROOT / "docs" / "langgraph_workflow.png"), width=520)
        evs = [e for e in mem.events(DEAL) if e.get("type") in ("graph_step", "graph_paused")]
        if evs:
            last_run = evs[-1].get("run_id")
            rows = [e for e in evs if e.get("run_id") == last_run]
            st.dataframe(pd.DataFrame([{"#": n, "LangGraph node": (e.get("payload") or e).get("node"),
                                        "Event": "paused for approval" if e.get("type") == "graph_paused" else "step finished"}
                                       for n, e in enumerate(rows, 1)]), hide_index=True, width="stretch")

def page_findings() -> None:
    _deal_header("Key findings and red flags", "Every finding that passed the Red Team, the Guardrails and the Judge, with its evidence.")
    if not findings:
        st.info("No findings yet. Run the full review on the Deal summary page.")
        return
    cats = sorted({x["category"] for x in verified})
    agents = sorted({x["owner"] for x in verified})
    f1, f2, f3 = st.columns([1.2, 1.4, 1.4])
    sevs = f1.multiselect("Severity", ["High", "Medium", "Low"], default=["High", "Medium", "Low"])
    pick_c = f2.multiselect("Workstream", cats, placeholder="All workstreams")
    pick_a = f3.multiselect("Agent", agents, format_func=lambda a: AGENT_NAMES.get(a, a), placeholder="All agents")
    shown = [x for x in verified if x["severity"] in sevs and (not pick_c or x["category"] in pick_c)
             and (not pick_a or x["owner"] in pick_a)]
    stakes = stake.estimate(verified, px)
    verdicts = review_flags.latest_verdicts(mem.feedback(DEAL))
    flags = {x["finding_id"]: review_flags.assess(x, verdicts) for x in verified}
    n_review = sum(1 for x in verified if flags[x["finding_id"]]["review"])
    t, t2, d = st.columns([1.5, 1.5, 1.2], vertical_alignment="center")
    by_money = t.toggle("Rank by money at stake", help="Firm amounts first, then worst cases, then the rest by severity.")
    only_review = t2.toggle(f"Only findings that need human review ({n_review})",
                            help="Model-found findings, single-source findings, low confidence, Judge downgrades, or a reviewer "
                                 "who disagreed. An Agree verdict clears the flag.")
    if only_review:
        shown = [x for x in shown if flags[x["finding_id"]]["review"]]
    d.download_button("Red-flag report (Excel)", exports.tracker_xlsx(DEAL), file_name=f"{DEAL}_red_flags.xlsx",
                      icon=":material/table_view:", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch", on_click=_log_export, args=("Red-flag report (Excel)",))
    k = st.columns(4)
    for col, sev in zip(k, ("High", "Medium", "Low")):
        col.metric(f"{SEV[sev]} {sev}", sum(1 for x in shown if x["severity"] == sev), border=True)
    k[3].metric("Withheld drafts", sum(1 for x in findings if x["status"] != "verified"), border=True,
                help="Drafts the Red Team, the Guardrails or the Judge kept out of the results.")
    groups = [("By money at stake", stake.ranked(shown, px))] if by_money else \
        [(f"{SEV[sev]} {sev} severity", [x for x in shown if x["severity"] == sev]) for sev in ("High", "Medium", "Low")]
    for label, group in groups:
        if not group:
            continue
        st.markdown(f"<div class='dra-section' style='margin-top:0.8rem'>{label} · {len(group)}</div>", unsafe_allow_html=True)
        for fd in group:
            sk = stakes.get(fd["finding_id"])
            lc = (fd.get("metric") or {}).get("engine") == "LangChain agent"
            fl = flags[fd["finding_id"]]
            with st.expander((":material/flag: " if fl["review"] else "") + (f"{SEV[fd['severity']]} " if by_money else "")
                             + f"**{fd['title']}** · {AGENT_NAMES.get(fd['owner'], fd['owner'])} · {fl['band']} confidence"
                             + (f" · {CUR} {sk['amount_m']:,.1f}m {sk['kind']}" if sk else "") + (" · LangChain agent" if lc else "")):
                fl = flags[fd["finding_id"]]
                if fl["review"]:
                    st.warning("**Needs human review.** " + "; ".join(fl["reasons"]) + ". Check the source, then mark "
                               "Agree below to clear it.", icon=":material/flag:")
                st.caption(f"Confidence: **{fl['band']}** ({fl['confidence']:.2f}). "
                           + (f"Cleared by {fl['cleared_by']}. " if fl["cleared_by"] else "")
                           + (fd.get("status_reason") or ""))
                if sk:
                    st.caption(f"Money at stake: {CUR} {sk['amount_m']:,.2f}m ({sk['kind']}): {sk['method']}.")
                if lc:
                    st.caption("Found by a LangChain tool-calling agent, which chose these tools itself: "
                               + ", ".join(fd["metric"].get("tool_calls") or []))
                st.write(fd["claim"])
                if fd.get("so_what"):
                    st.info(f"**So what:** {fd['so_what']}")
                _verdict_box(fd)
                st.caption(f"Check {fd['check_id']} · evidence (press **Open source** to see the exact page or cells)")
                for i, ev in enumerate(fd.get("evidence") or []):
                    where = " · ".join(str(x) for x in (ev.get("file"), f"p.{ev['page']}" if ev.get("page") else None,
                                                        f"{ev.get('sheet')}!{ev.get('range')}" if ev.get("sheet") else None) if x)
                    if ev.get("type") == "calc":
                        st.code(f"{ev.get('name')}: {ev.get('formula')} = {ev.get('result')}", language=None)
                    elif ev.get("type") == "sql":
                        st.code(ev.get("sql", ""), language="sql")
                        srcs = [x for x in ev.get("sources") or [] if x.get("file")]
                        if srcs:
                            cols = st.columns(min(len(srcs), 4))
                            for j, src in enumerate(srcs[:4]):
                                if cols[j].button(f"Open {src['file']}", key=f"os_{fd['finding_id']}_{i}_{j}",
                                                  icon=":material/open_in_new:", width="stretch"):
                                    source_dialog({"type": "file", **src})
                    elif ev.get("quote") or ev.get("sheet"):
                        a, b = st.columns([5, 1.1], vertical_alignment="center")
                        a.markdown((f"> {ev['quote']}  \n" if ev.get("quote") else "") + f"_{where}_")
                        if ev.get("file") and b.button("Open source", key=f"os_{fd['finding_id']}_{i}",
                                                       icon=":material/open_in_new:", width="stretch"):
                            source_dialog(ev)
                    elif ev.get("note"):
                        st.caption(f"{ev.get('note')} {where}")



@st.dialog("Source", width="large")
def source_dialog(ev: dict) -> None:
    """Click-through citation: the exact page with the cited lines highlighted, the paragraph in context,
    or the worksheet window with the cited cells marked. Access rules apply."""
    name = ev.get("file") or "document"
    st.markdown(f"**{name}**" + (f" · page {ev['page']}" if ev.get("page") else "")
                + (f" · {ev['sheet']}!{ev['range']}" if ev.get("sheet") else ""))
    if not viewer.can_open(ev, role):
        auth.log_event(_user(), "source_denied", f"{DEAL}: {name}")
        st.error("This source is restricted to the clean team. Your access level can't open it.", icon=":material/lock:")
        return
    auth.log_event(_user(), "source_viewed", f"{DEAL}: {name}")
    path = viewer.resolve(ev)
    if path is None:
        st.warning("The source file is no longer in the data room.")
        return
    ext = path.suffix.lower()
    if ext == ".pdf":
        args = (path, ev.get("page") or 1, ev.get("bbox"), ev.get("quote"))
        st.caption("Highlighted: the cited lines.")
        st.image(viewer.pdf_page(*args, crop=True), width="stretch")
        with st.expander("Whole page"):
            st.image(viewer.pdf_page(*args), width="stretch")
    elif ext in (".xlsx", ".xlsm") and ev.get("sheet"):
        w = viewer.sheet_window(ev)
        if w:
            df, cited, formulas = w
            st.caption("Cited cells are highlighted. Row numbers and column letters match the workbook.")
            st.dataframe(df.style.apply(lambda col: ["background-color:#ffe08a;font-weight:600" if (r, col.name) in cited else ""
                                                     for r in col.index], axis=0), width="stretch")
            for a, f in formulas.items():
                st.caption(f"Formula in {a}: `{f}`")
    if ext != ".pdf" and not ev.get("sheet"):
        rows = viewer.passage(ev)
        if rows:
            for r in rows:
                txt = html.escape(r["text"] or "").replace("\n", "<br>")
                st.markdown(f"<div style='background:#fff3c4;border-left:4px solid #e08a00;padding:6px 10px'>{txt}</div>"
                            if r["cited"] else f"<div style='color:#666;padding:6px 10px'>{txt}</div>", unsafe_allow_html=True)
        elif ev.get("quote"):
            st.markdown(f"> {ev['quote']}")
    st.download_button("Download the original file", path.read_bytes(), file_name=path.name, icon=":material/download:", on_click=_log_export, args=("Download the original file",))


VERDICTS = {"agree": "Agree", "disagree": "Disagree", "unsure": "Not sure"}


def _verdict_box(fd: dict) -> None:
    """Practitioner feedback: a reviewer marks whether the finding is right. Kept across reviews."""
    mine = next((f for f in reversed(mem.feedback(DEAL)) if f["finding_id"] == fd["finding_id"]
                 and f["reviewer"] == _reviewer()), None)
    with st.container(border=True):
        st.markdown("<div class='dra-note'>Is this finding right? Your verdict is used to measure the team's accuracy "
                    "(Overview › Impact and accuracy).</div>", unsafe_allow_html=True)
        a, b, c = st.columns([1.6, 2.4, 0.8], vertical_alignment="bottom")
        v = a.segmented_control("Verdict", list(VERDICTS), format_func=VERDICTS.get, key=f"v_{fd['finding_id']}",
                                default=mine["verdict"] if mine else None, label_visibility="collapsed")
        note = b.text_input("Why (optional)", value=(mine or {}).get("comment") or "", key=f"vn_{fd['finding_id']}",
                            label_visibility="collapsed", placeholder="Why? (optional)")
        if c.button("Save", key=f"vs_{fd['finding_id']}", disabled=not v, width="stretch"):
            mem.add_feedback(DEAL, fd, v, note, _reviewer())
            from app.agents.trace import sync_memory_safe
            sync_memory_safe(DEAL)
            st.toast("Verdict saved", icon=":material/check:")
        if mine:
            st.caption(f"Saved: {VERDICTS[mine['verdict']]}" + (f" · {mine['comment']}" if mine.get("comment") else ""))


# ------------------------------------------------------------------ seller Q&A
def page_seller() -> None:
    _deal_header('Seller Q&A', "Questions the agents raised for the seller, and the Red Team's review of the answers.")
    if _is_sample():
        st.caption(":orange[Simulated:] in this sample deal the seller's answers were written for the demo, not sent by a real seller.")
    qs = mem.questions(DEAL)
    k = st.columns(3)
    k[0].metric("Questions for the seller", len(qs), border=True)
    k[1].metric("Still open", sum(1 for x in qs if x["status"] in ("open", "reopened")), border=True)
    k[2].metric("Closed by the Red Team", sum(1 for x in qs if x["status"] == "closed"), border=True)
    if qs:
        h, d = st.columns([3, 1.2], vertical_alignment="bottom")
        h.markdown("<div class='dra-section'>Q&A tracker</div><div class='dra-note'>Raised by the agents from gaps and "
                   "discrepancies. The Excel tracker also has the red flags and the contradicted claims.</div>", unsafe_allow_html=True)
        d.download_button("Request list (Excel)", exports.tracker_xlsx(DEAL), file_name=f"{DEAL}_diligence_tracker.xlsx",
                          icon=":material/table_view:", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch", on_click=_log_export, args=("Request list (Excel)",))
        st.dataframe(pd.DataFrame([{"Priority": x["priority"], "Category": x["category"], "Question": x["question"],
                                    "Status": x["status"], "Seller answer": x["answer"] or ""} for x in qs]),
                     hide_index=True, width="stretch", height=320)
        with st.form("answer", border=True):
            st.markdown("<div class='dra-section'>Answer as the seller</div><div class='dra-note'>The Red Team checks the "
                        "answer against the data room and closes, reopens or asks for evidence.</div>", unsafe_allow_html=True)
            pickq = st.selectbox("Question", [x["question_id"] for x in qs if x["status"] in ("open", "reopened")] or [""],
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
    _deal_header("Regulatory and tax compliance", f"{D['pack_names'].get('jurisdiction') or 'Country'} rules the agents applied "
                 "(tax, employment, licensing), and what they found against each.")
    r = rules()
    st.markdown(f"<div class='dra-section'>{r['name']} rule pack" + (f" · checked {r['checked_on']}" if r.get("checked_on") else "")
                + "</div><div class='dra-note'>The agents read local rules from this pack instead of the model's memory, "
                "and cite them in each finding.</div>", unsafe_allow_html=True)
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
        st.altair_chart(chart.properties(height=620, background="transparent").interactive(), width="stretch")
    else:
        st.info("Run the full review to build the graphs.")

# ------------------------------------------------------------------ data room map
def page_dataroom() -> None:
    _deal_header('Documents and clauses', 'How the Librarian read the room, and the contract clauses extracted into the knowledge graph.')
    m = workspace.deal_map()
    from app.agents.clauses import register as clause_register

    reg = clause_register()
    k = st.columns(3)
    k[0].metric("Documents", len(m.get("documents", {})), border=True)
    k[1].metric("Not recognised", len(m.get("unclassified", [])), border=True)
    k[2].metric("Verified contract clauses", sum(1 for c in reg["clauses"] if c["verified"]), border=True)
    tab_docs, tab_cols, tab_cl = st.tabs(["Documents", "Spreadsheet mapping", "Contract clauses"])
    tab_docs.dataframe(pd.DataFrame([{"Document": f, "Read as": (m.get("type_labels") or {}).get(t, t) if t else "unclassified",
                                "Workstream": (m.get("type_categories") or {}).get(t, "")} for f, t in (m.get("documents") or {}).items()]),
                 hide_index=True, width="stretch")
    tab_cols.caption("Each seller spreadsheet column, mapped to the standard field the checks use.")
    for ds, v in (m.get("datasets") or {}).items():
        tab_cols.markdown(f"**{(m.get('dataset_labels') or {}).get(ds, ds)}** · from {v.get('file')}")
        tab_cols.dataframe(pd.DataFrame([{"Standard field": k, "Seller's column": c["column"], "Year": c.get("year"), "To millions ×": c.get("scale")}
                                   for k, c in v["columns"].items()]), hide_index=True, width="stretch")
    if m.get("missing_datasets"):
        tab_cols.caption("Not in this room: " + ", ".join((m.get("dataset_labels") or {}).get(x, x) for x in m["missing_datasets"]))
    with tab_cl:
        clause_table(reg)


def clause_table(reg: dict) -> None:
    st.caption("Extracted by the Legal & Contract Risk agent into the knowledge graph.")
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
    _deal_header('Investment committee memo', 'Drafted by the Deal Lead from verified findings only. Every claim cites the data room.')
    approval_box()
    if memo:
        a, b, c, _ = st.columns([1.2, 1.4, 1, 1.4])
        a.download_button("Memo (Word)", exports.memo_docx(DEAL), file_name=f"{DEAL}_IC_memo.docx", icon=":material/description:",
                          mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", type="primary", width="stretch", on_click=_log_export, args=("Memo (Word)",))
        b.download_button("Diligence tracker (Excel)", exports.tracker_xlsx(DEAL), file_name=f"{DEAL}_diligence_tracker.xlsx",
                          icon=":material/table_view:", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch", on_click=_log_export, args=("Diligence tracker (Excel)",))
        c.download_button("Markdown", memo["markdown"], file_name=f"{DEAL}_IC_memo.md", icon=":material/download:", width="stretch", on_click=_log_export, args=("Markdown",))
        with st.container(border=True):
            st.markdown(memo["markdown"])
    else:
        st.info("Run the full review to draft the memo.")
def page_audit() -> None:
    _deal_header('Audit trail', 'Every tool call by every agent, in a tamper-evident hash chain.')
    a = mem.verify_audit(DEAL)
    k = st.columns(2)
    k[0].metric("Hash chain", "Intact" if a.get("intact") else "BROKEN", border=True)
    k[1].metric("Entries", a.get("entries", 0), border=True)
    log = mem.audit_log(DEAL, 300)
    if log:
        st.dataframe(pd.DataFrame([{"#": e.get("seq"), "Agent": AGENT_NAMES.get(e.get("agent"), e.get("agent")), "Action": e.get("action"),
                                    "Documents read": ", ".join(d.get("file") or "" for d in e.get("docs_read") or [])[:120],
                                    "Hash": (e.get("hash") or "")[:12]} for e in log]), hide_index=True, width="stretch")


def page_memory() -> None:
    _deal_header("Agent memory", "The four kinds of memory the team uses: what it is doing now, what it has done, "
                 "what it knows, and how it works.")
    from app.memory import episodic, procedural, semantic, working

    eps = mem.episodes(DEAL)
    pads = working.pads(DEAL)
    sem = semantic.summary(DEAL)
    procs = procedural.load_all()
    k = st.columns(4)
    k[0].metric("Working memory", f"{len(pads)} active task" + ("" if len(pads) == 1 else "s"), border=True,
                help="Short-term scratchpad of the task running now, plus the last few Ask exchanges.")
    k[1].metric("Episodic memory", f"{len(eps)} episodes", border=True,
                help="Dated record of every review, question, seller round and upload, with its outcome.")
    k[2].metric("Semantic memory", f"{(sem.get('index') or {}).get('passages', 0):,} passages", border=True,
                help="Document index, fact store, knowledge graph, rule packs and glossary.")
    k[3].metric("Procedural memory", f"{len(procs)} procedures", border=True,
                help="Skill-style operating procedures, one per agent, loaded at run time.")
    t1, t2, t3, t4 = st.tabs(["Working", "Episodic", "Semantic", "Procedural"])
    with t1:
        with _section("Running now", "Each task's scratchpad: its goal, the plan and the latest note from each agent. "
                      "It is cleared when the task ends, and the outcome moves to episodic memory."):
            if not pads:
                st.caption("Nothing is running. Start a review or ask a question to see the scratchpad fill in.")
            for p in pads:
                st.markdown(f"**{p['kind'].title()}**: {p['goal']}  \n{p['steps']} steps so far")
                if p["notes"]:
                    st.dataframe(pd.DataFrame([{"Agent": AGENT_NAMES.get(a, a), "Latest note": n} for a, n in p["notes"].items()]),
                                 hide_index=True, width="stretch")
        with _section("Conversation window", f"The last {working.WINDOW} Ask exchanges. A short follow-up such as "
                      "\"and for FY24?\" or \"why is that?\" carries the topic of the last question."):
            conv = working.conversation(DEAL)
            if not conv:
                st.caption("No questions yet.")
            for c in conv:
                st.markdown(f"**Q:** {c['question']}")
                st.caption((c["answer"] or "")[:300] + ("..." if len(c["answer"] or "") > 300 else ""))
    with t2:
        with _section("What the team has done on this deal", "Episodes are never cleared by a new run."):
            if not eps:
                st.caption("No episodes yet.")
            else:
                st.dataframe(pd.DataFrame([{"Started (UTC)": str(e["started_at"])[:16].replace("T", " "), "Type": e["kind"].replace("_", " "),
                                            "Goal": e["goal"], "Status": e["status"], "Outcome": e["summary"]}
                                           for e in reversed(eps)]), hide_index=True, width="stretch")
        cmp = episodic.compare_reviews(DEAL)
        with _section("Since the previous review"):
            if not cmp:
                st.caption("Run the review twice (for example after a seller round) to see what changed.")
            else:
                c = st.columns(3)
                c[0].metric("Score change", f"{cmp['score_change']:+d}" if cmp["score_change"] is not None else "n/a")
                c[1].metric("New findings", len(cmp["new"]))
                c[2].metric("No longer raised", len(cmp["gone"]))
                for f in cmp["new"][:8]:
                    st.markdown(f"- New: {f['title']} ({f['severity']})")
                for f in cmp["gone"][:8]:
                    st.markdown(f"- Gone: {f['title']} ({f['severity']})")
    with t3:
        idx, kg = sem.get("index") or {}, sem.get("knowledge_graph") or {}
        c = st.columns(4)
        c[0].metric("Documents indexed", idx.get("latest_documents", 0), border=True)
        c[1].metric("Facts with sources", sem.get("facts", 0), border=True)
        c[2].metric("Knowledge graph", f"{kg.get('nodes', 0)} nodes", border=True)
        c[3].metric("Glossary terms", sem.get("glossary_terms", 0), border=True)
        st.caption(f"**Search understands meaning:** "
                   + ("a local embedding model (model2vec) matches passages by meaning, " if sem.get("vectors") == "local" else
                      "LSA vectors (the embedding model was not available) plus ")
                   + "a synonym list and the glossary widen every question, and with a Claude key Claude rewrites the "
                     "question in data-room language before the agents search. Try asking \"Which customers can walk away "
                     "if the business is sold?\" and it finds the change-of-control clauses.")
        st.caption("Agents retrieve from the index (keyword plus vector search), the fact store and the knowledge graph. "
                   "The rule packs hold the deal-type, country and sector rules. Ask \"What is NRR?\" to get the "
                   "glossary definition next to this deal's own figure.")
        with _section("Glossary"):
            st.dataframe(pd.DataFrame([{"Term": t, "Definition": e["definition"]} for t, e in semantic.glossary().items()]),
                         hide_index=True, width="stretch")
    with t4:
        st.caption("Each agent follows a written procedure in backend/procedures/. With a model key, it is added to the "
                   "agent's instructions, so editing the file changes how the agent works. Every episode records the "
                   "procedures and versions it used.")
        for a, p in procs.items():
            with st.expander(f"{AGENT_NAMES.get(a, a.replace('_', ' ').title())}: {p['name']}  (version {p['version']})"):
                st.markdown(f"**When:** {p.get('when', '')}  \n**Tools:** {', '.join(p.get('tools') or [])}")
                st.markdown(p["steps"])


def page_ask() -> None:
    _deal_header("Ask the Analyst", "Ask the analyst team anything about this deal. The Deal Lead splits your question into tasks "
                 "for the specialists, the Red Team checks the answer, and every claim cites the data room. "
                 "Follow-ups such as \"and why is that?\" keep the topic of your last question.")
    main, side = st.columns([3, 1.1], gap="large")
    with side:
        with _section("Try asking"):
            for k, ex in enumerate(ASK_EXAMPLES):
                if st.button(ex, key=f"ex_{k}", width="stretch"):
                    st.session_state["ask_pending"] = ex
        with _section("Good to know"):
            st.caption(f"Viewing as **{ROLE_LABELS[role]}**. Restricted documents are withheld for the deal team. "
                       "Questions the data room can't answer are declined rather than guessed. "
                       "Each answer is saved to the deal's memory and the audit trail.")
    with main:
        convo = st.container()
        typed = st.chat_input("Ask about this deal…")  # stays under the conversation
        q = (typed or st.session_state.pop("ask_pending", None) or "").strip()
        with convo:
            history = _ask_history(40)
            if not history and not q:
                st.info("No questions yet for this deal. Type one below or pick an example.", icon=":material/chat:")
            for t in history:
                with st.chat_message("user" if t["kind"] == "question" else "assistant"):
                    st.markdown(t["text"])
            if q:
                _ask_and_show(q)


def _simulated_users() -> None:
    """Results of eval/simulated_users, stated as result, count, comparison and limit."""
    st.info("**Simulated.** The users are five AI personas and the companies are fictional, because real deal teams cannot "
            "share a live data room. This does not replace interviews.")
    k = st.columns(3)
    k[0].metric("Found with the agents", "38 of 60", border=True)
    k[1].metric("Found without them", "43 of 60", border=True)
    k[2].metric("Agents alone, third data room", "0 of 12", border=True)
    with _section("What we counted, and against what"):
        st.markdown(
            "- **The number:** planted problems a user reported correctly, marked blind against a sealed answer key.\n"
            "- **Compared with:** the same persona on the same data room with the same 12 steps, without the agents.\n"
            "- **Result:** the agents did not help. Four of the five users found fewer problems with them and one found the same. "
            "All five rated the tool 1 out of 5 for usefulness.\n"
            "- **Retest:** we fixed the causes and tried a third data room nobody had opened. The agents alone found 0 of 12, "
            "with 4 near misses, so we stopped, as the rules written beforehand said.\n"
            "- **Limit:** three fictional data rooms, AI users, and the built-in rules only. Claude was off, so its reading of "
            "these rooms is untested.")
    with _section("By user, first round"):
        st.dataframe(pd.DataFrame(
            [("Sara, associate, Dubai fund", 8, 10), ("Khalid, partner, family office", 9, 9), ("Priya, due diligence manager", 8, 9),
             ("Tom, M&A lawyer", 6, 7), ("Helen, operating partner, retail", 7, 8)],
            columns=["Simulated user", "With the agents (of 12)", "Without (of 12)"]), hide_index=True, width="stretch")
    st.caption("Rules written before the first run, answer keys, every submission and the marks: `eval/simulated_users` in the repository.")


def page_impact() -> None:
    _deal_header("Impact and accuracy", "What the review is worth, how it does on generated deals and in a simulated user test, "
                 "and what practitioners say about it.")
    t1, t4, t2, t5, t3 = st.tabs(["Time and cost saved", "Cost and speed of the run", "Accuracy on generated deals",
                                  "Simulated user test", "Practitioner feedback"])
    with t5:
        _simulated_users()
    with t4:
        from app import usage

        runs = [e for e in mem.episodes(DEAL) if e["kind"] in ("review", "ask") and e.get("finished_at")]
        if not runs:
            st.info("Run the full review on the Deal summary page first.")
        else:
            st.caption(f"Model: **{model_label() or 'off (fixed checks only, no model cost)'}**. Simple steps (search-query "
                       "rewording, question routing, document classification) go to a cheaper model; reading, judging and "
                       "writing stay on the main model. Prices: Anthropic's public list, checked 18 Dec 2026.")
            rows = []
            for e in reversed(runs[-15:]):
                u = usage.summary(DEAL, e["run_id"])["total"]
                from datetime import datetime as _dt
                t = [x if isinstance(x, _dt) else _dt.fromisoformat(str(x)) for x in (e["started_at"], e["finished_at"])]
                rows.append({"When (UTC)": str(e["started_at"])[:16].replace("T", " "), "Task": e["kind"],
                             "Goal": (e["goal"] or "")[:70], "Seconds": round((t[1] - t[0]).total_seconds(), 1),
                             "Model calls": u["calls"], "Tokens in": u["input_tokens"], "Tokens out": u["output_tokens"],
                             "Cost (USD)": round(u["cost_usd"], 3)})
            last = next((r for r in rows if r["Task"] == "review"), None)
            if last:
                k = st.columns(3)
                k[0].metric("Latest full review took", f"{last['Seconds']:.0f} s", border=True)
                k[1].metric("Model calls", last["Model calls"], border=True)
                k[2].metric("Model cost", f"USD {last['Cost (USD)']:,.2f}", border=True)
            with _section("Recent runs"):
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            by = usage.summary(DEAL)["by_model"]
            if by:
                with _section("By model (all runs on this deal)"):
                    st.dataframe(pd.DataFrame([{"Model": b["model"], "Used for": {"light": "simple steps", "agent": "LangChain agent"}.get(b["tier"], "reading, judging, writing"),
                                                "Calls": b["calls"], "Tokens in": b["input_tokens"], "Tokens out": b["output_tokens"],
                                                "Cost (USD)": round(b["cost_usd"], 3)} for b in by]), hide_index=True, width="stretch")
    with t1:
        A = value.assumptions()
        ov = st.session_state.setdefault("value_overrides", {})
        left, right = st.columns([1.1, 1.4], gap="large")
        with left, _section("Assumptions", "Defaults are estimates for a first-pass review by an associate, not measured "
                            "benchmarks. Change them to match your firm, or replace them with figures from interviews."):
            fields = [("minutes_per_document", "Minutes to read and log one document"),
                      ("minutes_per_analysis", "Minutes to build one analysis by hand"),
                      ("minutes_per_claim_check", "Minutes to test one seller claim"),
                      ("minutes_to_review_finding", "Minutes for a person to check one agent finding"),
                      ("minutes_to_review_question", "Minutes to check one drafted seller question"),
                      ("hourly_cost_usd", "Loaded associate cost per hour (USD)"),
                      ("hours_per_day", "Working hours per day")]
            for k, label in fields:
                ov[k] = st.number_input(label, min_value=0.0, value=float(ov.get(k, A[k])), step=1.0, key=f"as_{k}")
            if st.button("Reset to defaults"):
                st.session_state["value_overrides"] = {}
                st.rerun()
        v = value.estimate(DEAL, ov)
        with right:
            if not v:
                st.info("Run the full review on the Deal summary page first.")
            else:
                with _section("This deal"):
                    st.dataframe(pd.DataFrame([
                        {"Work": "Read and log documents", "Count": v["documents"], "Minutes each": ov["minutes_per_document"]},
                        {"Work": "Analyses (checks and open questions)", "Count": v["analyses"], "Minutes each": ov["minutes_per_analysis"]},
                        {"Work": "Seller claims found contradicted", "Count": v["claims_contradicted"], "Minutes each": ov["minutes_per_claim_check"]},
                    ]), hide_index=True, width="stretch")
                    k = st.columns(2)
                    k[0].metric("By hand", f"{v['manual_hours']} h", f"{v['manual_days']} days", delta_color="off", delta_arrow="off", border=True)
                    k[1].metric("With the agents", f"{v['human_check_hours']} h",
                                f"checking {v['findings']} findings, {v['questions']} questions",
                                delta_color="off", delta_arrow="off", border=True)
                    k = st.columns(2)
                    k[0].metric("Time saved", f"{v['hours_saved']} h", f"{v['days_saved']} working days", delta_color="off", delta_arrow="off", border=True)
                    k[1].metric("Cost saved", f"USD {v['cost_saved_usd']:,}", delta_color="off", delta_arrow="off", border=True)
                st.caption(A["context"]["text"] + f" [Source]({A['context']['source']}), checked {A['context']['checked']}.")
    with t2:
        u = impact.unseen_eval()
        if not u:
            st.info("No results yet. Run `python eval/run_unseen.py` from the backend folder.")
        else:
            S = u["summary"]
            st.markdown(f"**{S['deals']} fictional deals from our own generator**, each with new company names, folder layouts, "
                        f"file names, column headers, size, country and deal type, and a random mix of 21 issue types planted "
                        f"(the rest left clean). Run {S['run_at']}, {S['model']}.")
            k = st.columns(4)
            k[0].metric("Issues caught", f"{round(100 * S['recall'])}%", f"{S['caught']} of {S['planted']} planted", delta_color="off", delta_arrow="off", border=True)
            k[1].metric("Missed", S["missed"], delta_color="off", delta_arrow="off", border=True)
            k[2].metric("False alarms", S["false_alarms"], f"{round(100 * S['false_alarm_rate'], 1)}% of clean cases", delta_color="off", delta_arrow="off", border=True)
            k[3].metric("Precision", f"{round(100 * S['precision'])}%", "alarms that were real", delta_color="off", delta_arrow="off", border=True)
            rows = [{"Issue": b["label"], "Planted in": b["planted"], "Caught": b["caught"],
                     "Caught %": round(100 * b["caught"] / b["planted"]) if b["planted"] else None,
                     "False alarms": b["false_alarms"]} for b in u["by_issue"].values()]
            with _section("By issue type", "Sorted with the weakest first. These are the gaps to fix next."):
                st.dataframe(pd.DataFrame(sorted(rows, key=lambda r: (r["Caught %"] if r["Caught %"] is not None else 101))),
                             hide_index=True, width="stretch")
            st.caption("Caught = raised as a Medium or High finding, or logged as a contradicted seller claim. "
                       "Scored automatically by eval/run_unseen.py against each deal's answer key.")
    with t3:
        fbs = impact.feedback_summary()
        k = st.columns(3)
        k[0].metric("Findings rated by reviewers", fbs["total"], border=True)
        k[1].metric("Reviewers agreed", f"{fbs['agree_rate']}%" if fbs["agree_rate"] is not None else "–",
                    f"{fbs['agree']} agree, {fbs['disagree']} disagree, {fbs['unsure']} not sure", delta_color="off", delta_arrow="off", border=True)
        ivs = impact.interviews()
        k[2].metric("Practitioner interviews", len(ivs), border=True)
        if fbs["by_check"]:
            with _section("Reviewer verdicts by check", "Rate findings on the Key findings page. Checks with disagreements come first."):
                st.dataframe(pd.DataFrame(fbs["by_check"]).rename(columns={"check": "Check", "title": "Latest finding", "agree": "Agree",
                                                                           "disagree": "Disagree", "unsure": "Not sure"}),
                             hide_index=True, width="stretch")
                st.download_button("Download all verdicts (CSV)", pd.DataFrame(fbs["rows"]).to_csv(index=False),
                                   "finding_feedback.csv", "text/csv", on_click=_log_export, args=("Download all verdicts (CSV)",))
        with _section("What practitioners said"):
            if not ivs:
                st.caption("No interviews logged yet. Add one below after each call.")
            for r in ivs:
                with st.container(border=True):
                    if r.get("quote"):
                        st.markdown(f"> {r['quote']}")
                    st.markdown(f"**{r['shown_as']}**" + (f" · {r['held_on']}" if r.get("held_on") else ""))
                    if r.get("pain_points"):
                        st.caption(f"Pain points: {r['pain_points']}")
                    if r.get("what_changed"):
                        st.markdown(f":green[**What we changed:**] {r['what_changed']}")
            if ivs:
                st.download_button("Download interviews (YAML for data/feedback/interviews.yaml)", impact.interviews_yaml(ivs),
                                   "interviews.yaml", "text/yaml", on_click=_log_export, args=("Download interviews (YAML for data/feedback/interviews.yaml)",))
        with st.expander("Log an interview"), st.form("iv_form", clear_on_submit=True):
            a, b = st.columns(2)
            person = a.text_input("Name")
            role_ = b.text_input("Role", placeholder="e.g. Vice President, private equity")
            firm = a.text_input("Firm type", placeholder="e.g. Mid-market PE fund, Big 4 transaction services")
            held = b.date_input("Date", value=None)
            quote = st.text_area("Quote", height=70)
            pains = st.text_input("Pain points they described")
            changed = st.text_input("What we changed because of it")
            consent = st.checkbox("They agreed to be quoted by name")
            if st.form_submit_button("Save interview", type="primary") and (quote or pains):
                mem.add_interview({"person": person, "role": role_, "firm_type": firm, "held_on": str(held or ""), "quote": quote,
                                   "pain_points": pains, "what_changed": changed, "consent_to_quote": consent})
                st.rerun()
        st.caption("Interviews and verdicts are saved to encrypted storage and survive restarts." if storage.enabled() else
                   "Interviews and verdicts are kept on this server only and can be lost when the app restarts. "
                   "Download them and commit interviews to data/feedback/interviews.yaml to keep them.")


@st.dialog("Delete this deal")
def _delete_dialog() -> None:
    st.markdown(f"This permanently removes **{D['name']}**: the uploaded files, its search index, every finding, the memo, "
                "the Q&A tracker, the audit trail, both graphs (in Neo4j too) and the saved run state. It can't be undone.")
    typed = st.text_input(f"Type the deal name ({D['name']}) to confirm")
    if st.button("Delete permanently", type="primary", disabled=typed.strip() != D["name"], icon=":material/delete_forever:"):
        rec = workspace.delete_deal(DEAL, _user().get("email") or "guest")
        st.session_state.pop("deal_id", None)
        st.session_state["deleted_msg"] = f"Deleted {D['name']} ({sum(rec['rows'].values())} records)."
        st.rerun()


def page_privacy() -> None:
    _deal_header("Data and privacy", "Who can see this deal, where its data is kept, what leaves the server, how long it is "
                 "kept, and how to delete it.")
    s = get_settings()
    u = _user()
    if msg := st.session_state.pop("deleted_msg", None):
        st.success(msg, icon=":material/check:")
    lsm = bool(os.environ.get("LANGSMITH_API_KEY") or os.environ.get("LANGCHAIN_API_KEY"))
    hidden = os.environ.get("TRACE_DOCUMENT_TEXT", "").lower() not in ("1", "true", "yes")
    st_ = storage.describe()
    a, b = st.columns(2)
    with a, _section("Who can see this deal"):
        info = next((d for d in workspace.list_deals() if d["deal_id"] == DEAL), {})
        rec = auth.owner(DEAL)
        if info.get("sample"):
            st.markdown("- A **sample deal** that ships with the app: everyone can open it.")
        elif rec and rec.get("firm_id"):
            firm = next((m["firm"] for m in auth.members(rec["firm_id"])), "your firm")
            team = auth.deal_team(DEAL)
            st.markdown(f"- Only this deal's team at **{firm}** ({len(team)} member{'s' if len(team) != 1 else ''}) and the "
                        "firm's partners can list, open or ask about it. Other colleagues, other firms and guests can't see it.")
        else:
            st.markdown("- Uploaded without signing in: private to the browser session that uploaded it, and deleted after "
                        f"{s.guest_retention_hours} hours.")
        st.markdown(f"- Document access for you: **{ROLE_LABELS[role]}**. The deal team can't open restricted documents "
                    "(customer pricing, payroll, executive pay); every agent tool enforces it.\n"
                    "- Roles: **Partner** (full access, manages members, approves memos, deletes deals), **Associate** "
                    "(deal-team access), **Clean team** (clean-team access).")
    with b, _section("Where it is kept"):
        if st_["enabled"]:
            st.markdown(f"- **Permanent storage:** {st_['provider']}, bucket `{st_['bucket']}`, jurisdiction "
                        f"**{st_['jurisdiction']}**. Every file is encrypted on this server (AES, key derived from a passphrase "
                        "held only in the app's Secrets) before upload, so the storage provider holds ciphertext only.\n"
                        "- Kept: accounts, uploaded documents, seller uploads, findings, memos, verdicts, interviews, the audit "
                        "trail, model spend and paused reviews. Search indexes are rebuilt from the documents.\n"
                        f"- Last saved: {st_['last_push'] or 'nothing yet this session'}.")
            if st.button("Test the storage connection", icon=":material/cloud_done:"):
                ok, why = storage.check()
                (st.success if ok else st.error)(why)
        else:
            st.markdown("- :orange[**No permanent storage configured.**] Data lives on this server's disk and is lost when the "
                        "hosted app restarts. Add the R2 values to Secrets to keep it (see docs/DATA_HANDLING.md).")
        st.markdown("- **App server:** Streamlit Community Cloud. Its trust page says data is encrypted in transit (TLS 1.2+) "
                    "and at rest (AES-256), and does not name a region or let you pick one. "
                    "[Source](https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/trust-and-security), "
                    "checked 19 Dec 2026. A firm that needs its own region runs the same app on its own cloud account.")
    with _section("What leaves the server"):
        st.dataframe(pd.DataFrame([
            {"Service": "Anthropic Claude API", "Status": "on" if s.llm_provider == "anthropic" and _unlocked() else "off",
             "Receives": "Passages, table rows and questions the agents are working on"},
            {"Service": "Neo4j Aura", "Status": "on" if get_graph().status()["backend"] == "neo4j" else "off",
             "Receives": "Knowledge and context graphs (companies, people, contracts, clauses, findings)"},
            {"Service": "LangSmith", "Status": ("on, without document text" if hidden else "on, WITH document text") if lsm else "off",
             "Receives": "Run traces: steps, timing, cost" + ("" if hidden else ", plus document text and answers (test data only)")},
            {"Service": "Cloudflare R2", "Status": "on" if st_["enabled"] else "off", "Receives": "Encrypted files only"},
            {"Service": "Hugging Face", "Status": "download only", "Receives": "Nothing (the embedding model is downloaded once)"},
        ]), hide_index=True, width="stretch")
        st.caption("Anthropic's API data page says retained data \"is never used for model training without your express "
                   "permission\". [Source](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention), checked 18 Dec 2026.")
    c, d = st.columns(2)
    with c, _section("How long it is kept"):
        st.markdown(f"- **Firm deals:** {'deleted automatically after ' + str(s.retention_days) + ' days' if s.retention_days else 'kept until a partner deletes them'} "
                    "(set with RETENTION_DAYS).\n"
                    f"- **Guest uploads:** deleted after **{s.guest_retention_hours} hours** (GUEST_RETENTION_HOURS).\n"
                    "- Expired deals are deleted when the server starts, with the same full delete as the button below.\n"
                    "- Every deletion leaves a one-line record (deal id, time, row counts, no content).")
    with d, _section("Delete this deal", "Removes the files (in storage too), the index, every finding, the memo, the Q&A "
                     "tracker, the audit trail, both graphs and the saved run state."):
        ok = auth.can_delete(u, info, _guest_id()) if info else False
        why = ("Sample deals can't be deleted." if info.get("sample") else
               "Only a partner in the owning firm can delete this deal." if not ok else None)
        if st.button("Delete this deal…", icon=":material/delete:", disabled=not ok, help=why):
            _delete_dialog()
        if why:
            st.caption(why)
    st.caption("The sign-off version for a firm is docs/DATA_HANDLING.md in the repository.")


def _two_step_box(u: dict, forced: bool = False) -> None:
    """Turn on two-step sign-in: the member adds the key to an authenticator app and confirms one code."""
    if u.get("two_step") and not forced:
        st.markdown("Two-step sign-in is **on** for your account.")
        with st.form("2fa_off", border=False):
            pw = st.text_input("Your password, to turn it off", type="password")
            if st.form_submit_button("Turn off two-step sign-in"):
                try:
                    auth.disable_two_step(u["email"], pw)
                    st.session_state.user = auth.user(u["email"])
                    st.rerun()
                except (ValueError, PermissionError) as e:
                    st.error(str(e))
        return
    sec = st.session_state.setdefault("totp_secret", auth.new_totp_secret())
    st.markdown("1. Open an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password and similar) "
                "and add an account by **setup key**.\n2. Enter this key, time-based:")
    st.code(" ".join(sec[i:i + 4] for i in range(0, len(sec), 4)), language=None)
    st.caption(f"Or paste this link into an app that accepts one: `{auth.totp_uri(u['email'], sec)}`")
    with st.form("2fa_on", border=False):
        code = st.text_input("3. Enter the 6-digit code it shows", max_chars=7)
        if st.form_submit_button("Turn on two-step sign-in", type="primary"):
            try:
                auth.enable_two_step(u["email"], sec, code)
                st.session_state.pop("totp_secret", None)
                st.session_state.user = auth.user(u["email"])
                st.success("Two-step sign-in is on. You'll need a code each time you sign in.")
                st.rerun()
            except ValueError as e:
                st.error(str(e))


def _enrolment_gate() -> None:
    """A firm that requires two-step sign-in: members without it set it up before they see any deal data."""
    u = _user()
    if u.get("firm_id") and u.get("must_enrol"):
        _deal_header("Set up two-step sign-in", f"{u['firm']} requires two-step sign-in before you can open deals.")
        with _section("Two-step sign-in"):
            _two_step_box(u, forced=True)
        st.stop()


def page_security() -> None:
    from app import security_controls as sc

    _deal_header("Security and governance", "The app's security controls mapped to ISO/IEC 27001:2022 and SOC 2, with "
                 "live checks, and who can see what.")
    u = _user()
    sm = sc.summary()
    tiles = [("Controls in the app", f"{sm['Implemented']} of {sm['total']}"), ("Partly in place", str(sm["Partial"])),
             ("Firm processes", str(sm["Organisational"]))]
    if u.get("firm_id"):
        mem = auth.members(u["firm_id"])
        tiles.append(("Two-step sign-in in your firm", f"{sum(m['two_step'] for m in mem)} of {len(mem)} members"))
    else:
        tiles.append(("Your access", "Guest: samples + your own uploads"))
    _kpis([(a, b, None) for a, b in tiles], per_row=4)
    with _section("Who can see a deal", "Four walls, checked on every page, every agent tool and every answer."):
        st.markdown(
            "1. **Firm wall:** a deal belongs to one firm workspace. Other firms and guests can't list, open, ask about or "
            "delete it.\n"
            "2. **Deal-team wall (need-to-know):** inside the firm, associates and clean-team members see only the deals a "
            "partner put them on. Partners oversee every deal.\n"
            "3. **Document wall:** clean-team material (customer pricing, payroll, executive pay) is blocked for the deal "
            "team in search, citations, findings and answers.\n"
            "4. **Session wall:** a guest's uploads are private to their browser session and deleted after "
            f"{get_settings().guest_retention_hours} hours.")
        if u.get("firm_id"):
            vis = [d for d in _visible_deals() if not d.get("sample")]
            st.caption(f"You ({auth.ROLES[u['role']]['label']}) can see {len(vis)} firm deal"
                       f"{'s' if len(vis) != 1 else ''}" + (f": {', '.join(d['name'] for d in vis)}." if vis else "."))
    with _section("Control framework", "Self-assessment against ISO/IEC 27001:2022 Annex A and the SOC 2 Trust "
                  "Services Criteria. This is not a certification: both also cover people and processes outside the app."):
        df = pd.DataFrame([{"Area": c["area"], "ISO 27001:2022": c["iso"], "SOC 2": c["soc2"], "How the app meets it": c["how"],
                            "Status": c["status"], "Live check": c["live"]} for c in sc.controls()])
        status_col = {"Implemented": "#E3F1EC", "Partial": "#FBF0DD", "Organisational": "#EEF2F7"}
        st.dataframe(df.style.apply(lambda col: [f"background-color: {status_col.get(v, '')}" for v in col], subset=["Status"]),
                     hide_index=True, width="stretch", height=560,
                     column_config={"How the app meets it": st.column_config.TextColumn(width="large")})
        st.download_button("Control map (CSV)", df.to_csv(index=False), file_name="security_controls.csv",
                           icon=":material/download:", on_click=_log_export, args=("security control map",))
    with _section("Known gaps, in order of what a firm will ask first"):
        st.markdown("- **Company single sign-on** (Microsoft Entra ID, Okta) instead of app passwords.\n"
                    "- **Alerts** to a security contact on lockouts and unusual exports.\n"
                    "- **Watermarked or blocked downloads** of restricted documents.\n"
                    "- **Independent assessment:** a penetration test, then a SOC 2 Type I report.\n"
                    "- **Firm processes:** incident response plan, data processing agreement, staff training.")
        st.caption("Full write-up: docs/SECURITY_FRAMEWORK.md in the repository.")


def page_team() -> None:
    _deal_header("Team and access", "Your firm's members, their roles, and who did what.")
    u = _user()
    if not u.get("firm_id"):
        st.info("Sign in to your firm's workspace (sidebar) to manage members. Guests don't have a team.", icon=":material/lock:")
        return
    if u.get("must_change"):
        with _section("Set your own password", "You signed in with a temporary password. Choose your own now."):
            with st.form("pw_change", border=False):
                old = st.text_input("Temporary password", type="password")
                new = st.text_input("New password (10+ characters)", type="password")
                if st.form_submit_button("Save password", type="primary"):
                    try:
                        auth.change_password(u["email"], old, new)
                        st.session_state.user = auth.user(u["email"])
                        st.success("Password saved.")
                    except ValueError as e:
                        st.error(str(e))
    with _section(f"Members of {u['firm']}"):
        mem_rows = auth.members(u["firm_id"])
        st.dataframe(pd.DataFrame([{"Name": m["name"], "Email": m["email"], "Role": auth.ROLES[m["role"]]["label"],
                                    "Two-step sign-in": "on" if m["two_step"] else "off",
                                    "Status": "locked" if m["locked"] else ("temporary password" if m["must_change"] else "active")}
                                   for m in mem_rows]),
                     hide_index=True, width="stretch")
    with _section("Your sign-in security", "A code from an authenticator app on top of your password, so a stolen "
                  "password alone can't open the firm's deals."):
        _two_step_box(u)
    if auth.is_admin(u):
        jc = auth.join_code(u)
        with _section("Workspace join code", "Colleagues join this workspace by entering this code under Sign in > Join. "
                      "It only opens your firm's workspace. Share it privately, and replace it if it leaks; the old code "
                      "stops working at once."):
            a, b, c = st.columns([1.4, 1.2, 1], vertical_alignment="bottom")
            a.code(jc["code"] if jc["enabled"] else "Joining is switched off", language=None)
            jr = b.selectbox("New joiners start as", ["associate", "clean_team"], format_func=lambda r: auth.ROLES[r]["label"],
                             index=["associate", "clean_team"].index(jc["role"]) if jc["role"] in ("associate", "clean_team") else 0)
            if jr != jc["role"]:
                auth.set_join(u, role=jr)
                st.rerun()
            if c.button("Replace the code", icon=":material/autorenew:", width="stretch"):
                auth.set_join(u, new_code=True)
                st.rerun()
            on = st.toggle("Allow joining with the code", value=jc["enabled"])
            if on != jc["enabled"]:
                auth.set_join(u, enabled=on)
                st.rerun()
        with _section("Deal teams", "Need-to-know: associates and clean-team members see only the deals they are on. "
                      "Partners see every deal in the firm. Whoever uploads a deal is on its team."):
            firm_deals = [d for d in workspace.list_deals() if (auth.owner(d["deal_id"]) or {}).get("firm_id") == u["firm_id"]]
            if not firm_deals:
                st.caption("No firm deals yet. Upload one under Data room > Upload a data room.")
            else:
                dsel = st.selectbox("Deal", [d["deal_id"] for d in firm_deals],
                                    format_func=lambda i: next(d["name"] for d in firm_deals if d["deal_id"] == i))
                non_partners = [m for m in auth.members(u["firm_id"]) if not auth.is_admin(m)]
                cur = [e for e in auth.deal_team(dsel) if e in {m["email"] for m in non_partners}]
                pick = st.multiselect("Team members (besides partners)", [m["email"] for m in non_partners], default=cur,
                                      format_func=lambda e: next(f"{m['name']} ({auth.ROLES[m['role']]['label']})"
                                                                 for m in non_partners if m["email"] == e), key=f"team_{dsel}")
                if st.button("Save deal team", icon=":material/save:"):
                    keep = [e for e in auth.deal_team(dsel) if e not in {m["email"] for m in non_partners}]
                    auth.set_deal_team(u, dsel, keep + pick)
                    st.success("Saved. Removed members lose access at once.")
        with _section("Firm security policy"):
            pol = auth.firm_policy(u["firm_id"])
            req = st.toggle("Require two-step sign-in for every member", value=pol["require_two_step"],
                            help="Members without it must set it up before they can open any deal.")
            if req != pol["require_two_step"]:
                auth.set_firm_policy(u, require_two_step=req)
                st.rerun()
            locked = [m for m in auth.members(u["firm_id"]) if m["locked"]]
            st.caption(f"Accounts lock for {get_settings().lockout_minutes} minutes after "
                       f"{get_settings().lockout_failures} wrong passwords. Sessions end after "
                       f"{get_settings().session_idle_minutes} minutes without activity.")
            if locked:
                who_l = st.selectbox("Locked accounts", [m["email"] for m in locked])
                if st.button("Unlock", icon=":material/lock_open:"):
                    auth.unlock(u, who_l)
                    st.rerun()
        a, b = st.columns(2)
        with a, _section("Add a member", "They get a temporary password to change at first sign-in."):
            with st.form("add_member", border=False):
                nm = st.text_input("Name")
                em = st.text_input("Email")
                rl = st.selectbox("Role", list(auth.ROLES), format_func=lambda r: auth.ROLES[r]["label"], index=1)
                if st.form_submit_button("Add member", type="primary"):
                    try:
                        temp = auth.add_member(u, nm, em, rl)
                        st.success(f"Added. Temporary password (shown once, send it privately): `{temp}`")
                    except (ValueError, PermissionError) as e:
                        st.error(str(e))
        with b, _section("Change a role or remove a member"):
            others = [m for m in auth.members(u["firm_id"]) if m["email"] != u["email"]]
            if not others:
                st.caption("No other members yet.")
            else:
                who = st.selectbox("Member", [m["email"] for m in others])
                rl2 = st.selectbox("New role", list(auth.ROLES), format_func=lambda r: auth.ROLES[r]["label"], key="rl2")
                x, y = st.columns(2)
                if x.button("Change role", width="stretch"):
                    try:
                        auth.set_role(u, who, rl2)
                        st.rerun()
                    except (ValueError, PermissionError, KeyError) as e:
                        st.error(str(e))
                if y.button("Remove", width="stretch"):
                    auth.remove_member(u, who)
                    st.rerun()
    with _section("Access log", "Sign-ins, membership and deal-team changes, deals opened, sources viewed, questions "
                  "asked and exports downloaded, newest first."):
        log = auth.access_log(u["firm_id"])
        if log:
            st.dataframe(pd.DataFrame(log), hide_index=True, width="stretch")
        else:
            st.caption("Nothing yet.")


# ------------------------------------------------------------------ navigation
def _version() -> str:
    import subprocess

    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              timeout=5).stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


TRY_IT = [
    ("Look at the finished review", "This page shows the sample deal already reviewed by the agent team: score, top risks "
     "and recommendation. Open **IC memo** to read the memo, then **Approve** it or **Send it back**. That is the human sign-off."),
    ("Ask a question", "Open **Ask the Analyst** and try *Which customers can terminate on a change of control?* or "
     "*Walk me through the adjusted EBITDA bridge.* Every answer cites the page or cell it came from."),
    ("See how the agents worked", "Open **Agent interactions** and **Audit trail** to see who did what, where the Red Team "
     "challenged a finding, and what the Judge decided."),
]


def _try_it() -> None:
    with st.container(border=True):
        h, x = st.columns([6, 1], vertical_alignment="center")
        h.markdown("**Try it in 3 steps** · about 5 minutes")
        if x.button("Hide", key="hide_tryit_btn", width="stretch"):
            st.session_state.hide_tryit = True
            st.rerun()
        cols = st.columns(3)
        for c, (i, (t, body)) in zip(cols, enumerate(TRY_IT, 1)):
            c.markdown(f"**{i}. {t}**  \n{body}")
        st.page_link(PAGES["about"], label="What's real, what's simulated, and the limitations", icon=":material/info:")


def page_about() -> None:
    _deal_header("About this demo", "How to try it, what is real and what is simulated, what is built and what is planned, "
                 "and the known limits.")
    with _section("Try it in 3 steps"):
        for i, (t, body) in enumerate(TRY_IT, 1):
            st.markdown(f"**{i}. {t}.** {body}")
        st.markdown("**Optional:** upload your own documents under **Data room > Upload a data room**.")
    a, b = st.columns(2)
    with a, _section("What is real and what is simulated"):
        st.markdown(
            "- **Real:** the agents, the LangGraph workflow, the checks and calculations, the Neo4j graphs, the citations, "
            "the audit trail, and Claude when it is switched on.\n"
            "- **Simulated:** the sample deals. The companies, documents, meeting transcripts and seller answers are "
            "fictional, written for this demo. Any resemblance to a real company is accidental.\n"
            "- **Assumptions:** the time and cost savings use stated assumptions (for example 20 minutes per document "
            "and USD 150 an hour), which you can change on **Impact and accuracy**.\n"
            "- **Accounts:** firms sign in to their own workspace with real roles (partner, associate, clean team). "
            "Judges can skip sign-in: the guest route shows the sample deals, and \"Viewing as\" switches between the "
            "deal-team and clean-team views.")
    with b, _section("Built vs planned"):
        st.markdown(
            "**Built and working now**\n"
            "- A team of agents run by LangGraph: Librarian, Deal Lead, three specialists, Red Team, Guardrails and Judge\n"
            "- A human approval step before the IC memo is final\n"
            "- Sign-in with firm workspaces and roles; each firm's deals are walled off from other firms\n"
            "- Permanent storage, encrypted before it leaves the server, with retention and deletion rules\n"
            "- Upload of any data room (PDF, Word, Excel, CSV) with deal-type, sector and country rule packs\n"
            "- Knowledge and context graphs in Neo4j, and four kinds of agent memory\n"
            "- Meaning-based search, cited answers, and \"not found in the data room\" when evidence is missing\n"
            "- Word and Excel exports, money at stake per finding, and cost per review\n\n"
            "**Planned**\n"
            "- Single sign-on with a firm's own identity provider (Microsoft, Google, Okta)\n"
            "- Connectors to virtual data room platforms, instead of uploading a zip\n"
            "- Reading of scanned PDFs (OCR)\n"
            "- Hosting on a firm's own cloud in its region, with zero data retention for model calls\n"
            "- More country and sector packs, and a corporate M&A integration mode")
    with _section("Known limitations"):
        st.markdown(
            "- **Accuracy:** the free, rules-only agents are strong on layouts they know and weak on rooms written by someone "
            "else. They caught 217 of 233 planted issues (93%) on deals from our own generator, but 0 of 12 on an independent "
            "data room, and simulated users did slightly worse with them than without (38 against 43 of 60). The same test "
            "with Claude on has not been run yet. Details under **Impact and accuracy > Simulated user test**.\n"
            "- **Claude is limited to protect the budget:** visitors without the access code get the rules-only agents, "
            "and Claude switches off for everyone once the day's budget is used.\n"
            "- **Storage:** with the storage bucket configured, uploads, ratings and interviews survive restarts; without "
            "it they live on the server's disk only. See **Data and privacy**.\n"
            "- **Graph database:** the free Neo4j tier pauses when idle. The app then uses a local copy of the graphs, "
            "so nothing breaks.\n"
            "- **Not advice:** tax rates and local rules in the packs were checked in December 2026 and are for the demo, "
            "not legal or tax advice. Every finding cites its source so a person can check it.\n"
            "- **Tracing:** when LangSmith tracing is on, traces include document text. Turn it off for real deals.")


PAGES = {
    "about": st.Page(page_about, title="About this demo", icon=":material/info:", url_path="about"),
    "ask": st.Page(page_ask, title="Ask the Analyst", icon=":material/forum:", url_path="ask"),
    "home": st.Page(page_home, title="Deal summary", icon=":material/dashboard:", default=True),
    "impact": st.Page(page_impact, title="Impact and accuracy", icon=":material/trending_up:", url_path="impact"),
    "memo": st.Page(page_memo, title="IC memo", icon=":material/description:", url_path="memo"),
    "findings": st.Page(page_findings, title="Key findings and red flags", icon=":material/fact_check:", url_path="findings"),
    "charts": st.Page(page_overview, title="Executive dashboard", icon=":material/monitoring:", url_path="dashboard"),
    "qoe": st.Page(page_qoe, title="Quality of earnings", icon=":material/account_balance:", url_path="quality-of-earnings"),
    "customers": st.Page(page_customers, title="Customer and revenue analysis", icon=":material/groups:", url_path="customers"),
    "valuation": st.Page(page_valuation, title="Valuation and deal terms", icon=":material/request_quote:", url_path="valuation"),
    "rules": st.Page(page_rules, title="Regulatory and tax compliance", icon=":material/gavel:", url_path="compliance"),
    "dataroom": st.Page(page_dataroom, title="Documents and clauses", icon=":material/folder_open:", url_path="data-room"),
    "seller": st.Page(page_seller, title="Seller Q&A", icon=":material/question_answer:", url_path="seller-qa"),
    "privacy": st.Page(page_privacy, title="Data and privacy", icon=":material/shield_lock:", url_path="privacy"),
    "team": st.Page(page_team, title="Team and access", icon=":material/group:", url_path="team"),
    "security": st.Page(page_security, title="Security and governance", icon=":material/verified_user:", url_path="security"),
    "upload": st.Page(page_upload, title="Upload a data room", icon=":material/upload_file:", url_path="upload"),
    "interactions": st.Page(page_interactions, title="Agent interactions", icon=":material/hub:", url_path="interactions"),
    "graphs": st.Page(page_graphs, title="Knowledge and context graphs", icon=":material/share:", url_path="graphs"),
    "audit": st.Page(page_audit, title="Audit trail", icon=":material/history:", url_path="audit"),
    "memory": st.Page(page_memory, title="Agent memory", icon=":material/psychology:", url_path="memory"),
}
nav = st.navigation({
    "Overview": [PAGES["home"], PAGES["memo"], PAGES["impact"], PAGES["about"]],
    "Ask": [PAGES["ask"]],
    "Due diligence analysis": [PAGES["charts"], PAGES["findings"], PAGES["qoe"], PAGES["customers"], PAGES["valuation"], PAGES["rules"]],
    "Data room": [PAGES["dataroom"], PAGES["seller"], PAGES["upload"], PAGES["privacy"], PAGES["security"], PAGES["team"]],
    "How the agents worked": [PAGES["interactions"], PAGES["memory"], PAGES["graphs"], PAGES["audit"]],
}, expanded=True)
with st.sidebar:
    st.divider()
    st.caption(f"Version {_version()}")
_enrolment_gate()
nav.run()
