import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, streamRun } from "./api";
import { AgentFlow, type AgentState } from "./components/AgentFlow";
import { ClaimsVsReality, CohortChange, Concentration, EbitdaBridge, PriceBridge, Renewals, RevenueMix, RiskHeatmap, setCurrency } from "./components/Charts";
import { DealMapPanel, NewDeal } from "./components/NewDeal";
import { FindingDrawer, FindingsBoard } from "./components/Findings";
import { GraphView } from "./components/GraphView";
import { AuditTrail, DataRoom, Markdown, RulesPanel, SellerQA } from "./components/Panels";
import { ScoreGauge } from "./components/ScoreGauge";
import { TooltipProvider } from "./components/Tooltip";
import { AgentInteractions } from "./components/AgentInteractions";
import { ClauseTable } from "./components/Clauses";
import { AGENTS, KIND_LABEL, ROLES } from "./meta";
import type { ActiveDeal, AgentEvent, Charts, ChatTurn, Finding, Snapshot } from "./types";

const TABS = ["Deals & upload", "Overview", "Live team", "Agent interactions", "Findings", "Seller Q&A", "Local rules", "Knowledge graph", "Data room", "Memo", "Audit trail"] as const;
type Tab = (typeof TABS)[number];
const SUGGEST: Record<string, string[]> = {
  uae: ["Does the free zone entity still qualify for 0% corporate tax?", "Is the end-of-service gratuity fully provided?"],
  uk: ["Is the R&D tax credit claim at risk?", "Is corporation tax correctly forecast?"],
  saas: ["What is net revenue retention, and does it match the deck?"],
  any: ["What are the main EBITDA adjustments and change-of-control risks?", "Which customers can walk away on a change of control?"],
};

function describe(e: AgentEvent): string | null {
  switch (e.type) {
    case "agent_status": return e.status === "done" ? `✓ ${e.detail}` : e.detail;
    case "plan": return `Plan round ${e.round}: ${e.rationale}`;
    case "finding_drafted": return `Drafted: ${e.finding.title}`;
    case "discrepancy": return `Discrepancy logged: ${e.discrepancy.summary}`;
    case "challenge": return `${KIND_LABEL[e.debate.kind] || e.debate.kind}: ${e.debate.message}`;
    case "verdict": return `${e.action === "keep" ? "Passed" : "Withheld"}: ${e.finding.title}`;
    case "permission_denied": return `🔒 Permission boundary: ${e.detail}`;
    case "triage": return `Filed ${e.documents} documents; missing: ${(e.missing as string[]).join(", ") || "none"}`;
    case "decision": return e.message;
    case "seller_answer": return `Seller answered: ${e.question?.question}`;
    case "seller_answer_unmatched": return `Seller answer did not match an open question: ${e.about}`;
    case "document_filed": return `📄 Filed ${e.file} in ${e.folder}`;
    case "finding_updated": return `Re-checked: ${e.before} → ${e.finding.title}`;
    case "answer_reviewed": return `${{ closed: "✓ Closed", reopened: "✕ Reopened", partial: "◐ Partly answered", needs_evidence: "! Needs evidence" }[e.outcome as string] || e.outcome}: ${e.reason}`;
    case "run_failed": return `Run failed: ${e.error}`;
    case "judge_verdict": return `⚖ ${{ upheld: "Upheld", downgrade: "Downgraded", reject: "Rejected" }[e.verdict as string] || e.verdict}: ${e.finding.title}. ${e.reason}`;
    case "reading": return `Reading ${e.documents} documents in ${e.pieces} pieces for issues the checklist does not cover`;
    case "extracting_clauses": return `Extracting clauses from ${e.contracts} contracts (${e.method})`;
    case "work_done": return e.result;
    default: return null;
  }
}

export default function App() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [charts, setCharts] = useState<Charts | null>(null);
  const [health, setHealth] = useState<Awaited<ReturnType<typeof api.health>> | null>(null);
  const [role, setRole] = useState("clean_team");
  const [tab, setTab] = useState<Tab>("Overview");
  const [deal, setDeal] = useState<ActiveDeal | null>(null);
  const DEAL = deal?.deal_id || "";
  const [agents, setAgents] = useState<Record<string, AgentState>>({});
  const [feed, setFeed] = useState<AgentEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [open, setOpen] = useState<Finding | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [version, setVersion] = useState(0);
  const [chat, setChat] = useState<ChatTurn[]>([]);
  const [q, setQ] = useState("");
  const timer = useRef<number | null>(null);

  const refresh = useCallback(() => {
    if (!DEAL) return;
    api.snapshot(DEAL, role).then(setSnap).catch(() => {});
    api.charts(DEAL).then((c) => { setCurrency(c.currency); setCharts(c); }).catch(() => {});
    setVersion((v) => v + 1);
  }, [role, DEAL]);
  const loadDeal = useCallback(() => {
    setSnap(null); setCharts(null); setFeed([]); setAgents({}); setChat([]);
    return api.deal().then(setDeal);
  }, []);
  useEffect(() => { loadDeal(); }, [loadDeal]);
  const suggestions = [...(SUGGEST[deal?.jurisdiction || ""] || []), ...(SUGGEST[deal?.sector || ""] || []), ...SUGGEST.any].slice(0, 4);
  const claim = (k: string) => charts?.claims_vs_reality?.find((c) => c.key === k)?.claimed ?? null;
  const soon = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(refresh, 350);
  }, [refresh]);

  useEffect(() => { api.health().then(setHealth).catch(() => {}); }, []);
  useEffect(() => { refresh(); }, [refresh]);

  const applyEvent = useCallback((e: AgentEvent) => {
    if (e.type === "agent_status") setAgents((a) => ({ ...a, [e.agent]: { status: e.status, detail: e.detail } }));
    if (e.type === "finding_drafted") setFresh((s) => new Set(s).add(e.finding.finding_id));
    if (describe(e)) setFeed((f) => [e, ...f].slice(0, 200));
    if (["finding_drafted", "verdict", "challenge", "memo", "discrepancy", "triage", "answer", "answer_reviewed", "finding_updated", "document_filed"].includes(e.type)) soon();
  }, [soon]);

  // Rebuild the flow diagram from a finished run's stored events.
  useEffect(() => {
    if (!snap || running || feed.length) return;
    const st: Record<string, AgentState> = {};
    for (const e of snap.events) if (e.type === "agent_status") st[e.agent] = { status: e.status, detail: e.detail };
    setAgents(st);
    setFeed(snap.events.filter((e) => describe(e)).reverse().slice(0, 200));
  }, [snap, running, feed.length]);

  const run = async () => {
    setRunning(true); setAgents({}); setFeed([]); setFresh(new Set()); setTab("Live team");
    const { run_id } = await api.run(DEAL, role);
    streamRun(run_id, applyEvent, () => { setRunning(false); refresh(); });
  };

  const seller = async (answers?: { question_id: string; answer: string }[]) => {
    setRunning(true); setFeed([]); setTab("Live team");
    const { run_id } = answers ? await api.sellerAnswers(DEAL, answers, role) : await api.sellerSample(DEAL, role);
    streamRun(run_id, applyEvent, () => { setRunning(false); refresh(); setTab("Seller Q&A"); });
  };

  const ask = async (question: string) => {
    if (!question.trim()) return;
    const id = String(Date.now());
    setChat((c) => [...c, { id, question, pending: true, steps: [] }]);
    setQ("");
    const { run_id } = await api.ask(DEAL, question, role);
    streamRun(run_id, (e) => {
      applyEvent(e);
      const step = e.type === "agent_status" && e.status === "done" ? `${AGENTS[e.agent]?.name}: ${e.detail}` : null;
      setChat((c) => c.map((t) => t.id !== id ? t : {
        ...t, steps: step ? [...t.steps, step] : t.steps,
        ...(e.type === "answer" ? { answer: e.answer, route: e.route, pending: false } : {}),
      }));
    }, () => { setChat((c) => c.map((t) => (t.id === id ? { ...t, pending: false } : t))); refresh(); });
  };

  const findings = snap?.findings.filter((f) => f.run_id === snap.memo?.run_id || !snap.memo) || [];
  const verified = findings.filter((f) => f.status === "verified");
  const highs = verified.filter((f) => f.kind === "risk" && f.severity === "High").length;
  const rounds = useMemo(() => {
    const evs = snap?.events || [];
    return { rework: evs.filter((e) => e.type === "finding_reworked").length ? 1 : 0, plan: Math.max(1, ...evs.filter((e) => e.type === "plan").map((e) => e.round || 1)) };
  }, [snap]);
  const openById = (id: string) => { const f = snap?.findings.find((x) => x.finding_id === id); if (f) setOpen(f); };

  return (
    <TooltipProvider>
      <div className="app">
        <header className="topbar">
          <div className="brand"><div className="brand-mark">DR</div>Deal Room Analyst</div>
          <div className="deal-pill"><b>{deal?.name}</b> · {deal?.target.name} · {[deal?.pack_names.deal_type, deal?.pack_names.jurisdiction, deal?.pack_names.sector].filter(Boolean).join(" · ")}</div>
          <div className="spacer" />
          <span className="mode" title={health?.graph.neo4j_error || ""}>Graph: {health?.graph.backend === "neo4j" ? "Neo4j" : "local"}</span>
          <span className="mode">{health?.llm ? `LLM: ${health.model}` : "Offline mode (no LLM key)"}</span>
          <label className="role">Viewing as
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              {ROLES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
            </select>
          </label>
          <button className="btn primary" onClick={run} disabled={running}>{running ? "Team at work…" : snap?.memo ? "Re-run full review" : "Run full review"}</button>
        </header>

        <div className="container">
          <div className="kpis">
            <div className="kpi"><div className="v">{snap?.memo ? `${snap.memo.score}/100` : "–"}</div><div className="l">Deal score</div><div className="d">{snap?.memo?.recommendation || "Not run yet"}</div></div>
            <div className="kpi"><div className="v">{verified.length}</div><div className="l">Findings past the guardrails</div><div className="d">{highs} high severity</div></div>
            <div className="kpi"><div className="v">{charts?.claims_vs_reality?.length ?? 0}</div><div className="l">Seller claims contradicted</div><div className="d">numbers that do not match the data room</div></div>
            <div className="kpi"><div className="v">{(snap?.triage?.missing as string[] | undefined)?.length ?? "–"}</div><div className="l">Request-list gaps</div><div className="d">not found in VDR</div></div>
            <div className="kpi"><div className="v">{charts?.price_bridge ? `${charts.currency} ${Math.round(charts.price_bridge.gap)}m` : "–"}</div><div className="l">Value gap vs latest offer</div><div className="d">{charts?.price_bridge ? `at ${charts.price_bridge.implied_multiple}x on diligence ${charts.price_bridge.basis || "EBITDA"}` : "Run the review"}</div></div>
          </div>

          <nav className="tabs">
            {TABS.map((t) => <button key={t} className={`tab ${tab === t ? "active" : ""}`} onClick={() => setTab(t)}>{t === "Local rules" ? `${deal?.pack_names.jurisdiction || "Local"} rules` : t}</button>)}
          </nav>

          {tab === "Deals & upload" && (
            <>
              <NewDeal busy={running} onOpened={() => loadDeal().then(() => setTab("Overview"))} />
              <DealMapPanel version={version} />
            </>
          )}

          {tab === "Overview" && (
            <>
              <div className="hero">
                <ScoreGauge memo={snap?.memo ?? null} running={running} />
                {charts?.claims_vs_reality && <ClaimsVsReality data={charts.claims_vs_reality} />}
              </div>
              {charts && (
                <>
                  <div className="grid-2">
                    {charts.ebitda_bridge ? <EbitdaBridge b={charts.ebitda_bridge} /> : <div className="card"><h3>EBITDA bridge</h3><div className="empty">No add-back schedule was found in this data room.</div></div>}
                    {charts.price_bridge ? <PriceBridge p={charts.price_bridge} /> : charts.heatmap && <RiskHeatmap h={charts.heatmap} />}
                  </div>
                  {charts.price_bridge && charts.heatmap && <div className="grid-2"><RiskHeatmap h={charts.heatmap} />{charts.revenue && <RevenueMix data={charts.revenue} />}</div>}
                  <div className="grid-2">
                    {charts.concentration.length > 1 && <Concentration data={charts.concentration} claim={claim("top10_customer_share_pct")} year={charts.years.current} />}
                    {charts.cohort.length > 0 && <CohortChange data={charts.cohort} years={charts.years} limit={claim("max_top20_contraction_pct")} />}
                  </div>
                  <div className="grid-2">
                    {!(charts.price_bridge && charts.heatmap) && charts.revenue && <RevenueMix data={charts.revenue} />}
                    {charts.renewals.length > 0 && <Renewals data={charts.renewals} />}
                  </div>
                </>
              )}
            </>
          )}

          {tab === "Live team" && (
            <div className="grid-live">
              <AgentFlow agents={agents} reworkRounds={rounds.rework} planRounds={rounds.plan} />
              <div className="card feed">
                <h3>What the team is doing</h3>
                {feed.length === 0 && <div className="empty">Press “Run full review” or ask a question below.</div>}
                {feed.map((e, i) => (
                  <div key={i} className={`feed-item ${e.type}`}>
                    <span className="who">{AGENTS[e.agent]?.short || "··"}</span>
                    <span className="what">{describe(e)}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {tab === "Agent interactions" && <AgentInteractions deal={DEAL} version={version} />}
          {tab === "Findings" && snap && <FindingsBoard findings={findings} debates={snap.debates} fresh={fresh} onOpen={setOpen} />}
          {tab === "Seller Q&A" && <SellerQA deal={DEAL} version={version} busy={running} onLoadRound={() => seller()} onSend={(a) => seller(a)} onOpenFinding={openById} />}
          {tab === "Local rules" && <RulesPanel findings={verified} onOpen={setOpen} />}
          {tab === "Knowledge graph" && <GraphView deal={DEAL} version={version} />}
          {tab === "Data room" && <><DataRoom role={role} triage={snap?.triage ?? null} /><ClauseTable deal={DEAL} version={version} /></>}
          {tab === "Memo" && (
            <div className="card">
              <div className="card-head"><h3>Investment committee memo</h3>{snap?.memo && <a className="btn" href={`/api/deals/${DEAL}/memo.md`} download>Download .md</a>}</div>
              {snap?.memo ? <Markdown text={snap.memo.markdown} /> : <div className="empty">Run the full review to draft the memo.</div>}
            </div>
          )}
          {tab === "Audit trail" && <AuditTrail deal={DEAL} version={version} />}
        </div>

        <div className="askbar">
          {chat.length > 0 && (
            <div className="chat">
              {chat.slice(-3).map((t) => (
                <div key={t.id} className="turn">
                  <div className="q">{t.question}</div>
                  {t.steps.length > 0 && <div className="steps">{t.steps.map((s, i) => <div key={i}>✓ {s}</div>)}</div>}
                  {t.pending && !t.answer && <div className="muted">The Deal Lead is working on it…</div>}
                  {t.answer && <div className="a"><Markdown text={t.answer} /></div>}
                </div>
              ))}
            </div>
          )}
          <div className="askrow">
            <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask(q)}
              placeholder={`Ask the Deal Lead, e.g. “${suggestions[0] || ""}”`} />
            <button className="btn primary" onClick={() => ask(q)}>Ask</button>
          </div>
          <div className="suggest">{suggestions.map((s) => <button key={s} onClick={() => ask(s)}>{s}</button>)}</div>
        </div>

        {open && snap && <FindingDrawer f={open} debates={snap.debates} role={role} onClose={() => setOpen(null)} />}
      </div>
    </TooltipProvider>
  );
}
