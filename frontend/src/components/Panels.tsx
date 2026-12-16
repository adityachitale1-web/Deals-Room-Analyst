import { useEffect, useState } from "react";
import { api } from "../api";
import { AGENTS, fmt } from "../meta";
import type { AgentEvent, AuditEntry, Discrepancy, DocRow, Finding, Override, Question, RulePack, TimelineEntry } from "../types";

const SEV_ICON: Record<string, string> = { High: "▲", Medium: "◆", Low: "●" };

const QA_STATUS: Record<string, { label: string; cls: string; icon: string }> = {
  open: { label: "Open", cls: "st-open", icon: "○" },
  answered: { label: "Answered, in review", cls: "st-open", icon: "…" },
  closed: { label: "Closed", cls: "st-good", icon: "✓" },
  partial: { label: "Partly answered", cls: "st-warn", icon: "◐" },
  needs_evidence: { label: "Needs evidence", cls: "st-warn", icon: "!" },
  reopened: { label: "Reopened", cls: "st-bad", icon: "✕" },
};
const DISC_STATUS: Record<string, { label: string; cls: string; icon: string }> = {
  open: { label: "Open", cls: "st-open", icon: "○" },
  resolved: { label: "Resolved by seller", cls: "st-good", icon: "✓" },
  reopened: { label: "Reopened", cls: "st-bad", icon: "✕" },
};

function Status({ s, map }: { s: string; map: Record<string, { label: string; cls: string; icon: string }> }) {
  const m = map[s] || { label: s, cls: "st-open", icon: "○" };
  return <span className={`qa-st ${m.cls}`}><span aria-hidden>{m.icon}</span> {m.label}</span>;
}

/** Discrepancy log, the seller Q&A loop, and the meeting transcripts the claims came from. */
export function SellerQA({ deal, version, busy, onLoadRound, onSend, onOpenFinding }: {
  deal: string; version: number; busy: boolean;
  onLoadRound: () => void; onSend: (answers: { question_id: string; answer: string }[]) => void; onOpenFinding: (id: string) => void;
}) {
  const [discs, setDiscs] = useState<Discrepancy[]>([]);
  const [qs, setQs] = useState<Question[]>([]);
  const [tl, setTl] = useState<TimelineEntry[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [openQ, setOpenQ] = useState<string | null>(null);
  useEffect(() => {
    api.facts(deal).then((r) => setDiscs(r.discrepancies)).catch(() => {});
    api.questions(deal).then(setQs).catch(() => {});
    api.timeline(deal).then(setTl).catch(() => {});
  }, [deal, version]);
  const reviews = new Map<string, TimelineEntry>();
  for (const t of tl) if (t.kind === "seller_review") reviews.set(t.meta.question_id, t);
  const counts = qs.reduce<Record<string, number>>((a, q) => ({ ...a, [q.status]: (a[q.status] || 0) + 1 }), {});
  const meetings = new Map<number, TimelineEntry[]>();
  for (const t of tl) if (t.kind === "meeting" && t.meeting_no) meetings.set(t.meeting_no, [...(meetings.get(t.meeting_no) || []), t]);
  const pending = Object.entries(draft).filter(([, v]) => v.trim()).map(([question_id, answer]) => ({ question_id, answer }));
  return (
    <>
      <div className="card">
        <div className="card-head">
          <div>
            <h3>Seller Q&amp;A loop</h3>
            <div className="sub">Questions go to the seller; answers and documents come back in. The Librarian files the documents, the specialists re-run the checks they touch, and the Red Team decides whether each answer closes the issue or reopens it.</div>
          </div>
          <div className="row-btns">
            <a className="btn" href={`/api/deals/${deal}/questions.xlsx`} download>Export to Excel</a>
            <button className="btn primary" disabled={busy || qs.length === 0} onClick={onLoadRound}>Load the seller's round-1 answers</button>
          </div>
        </div>
        <div className="qa-kpis">
          {["open", "closed", "partial", "needs_evidence", "reopened"].map((k) => (
            <div key={k} className="qa-kpi"><b>{counts[k] || 0}</b><Status s={k} map={QA_STATUS} /></div>
          ))}
        </div>
        {qs.length === 0 && <div className="empty">Run the full review to raise questions for the seller.</div>}
        <table className="rows qa">
          <thead><tr><th>#</th><th>Priority</th><th>Question</th><th>Raised by</th><th>Status</th></tr></thead>
          <tbody>
            {qs.map((q, i) => {
              const rv = reviews.get(q.question_id);
              const expanded = openQ === q.question_id;
              return (
                <tr key={q.question_id} className={expanded ? "expanded" : ""}>
                  <td>{i + 1}</td>
                  <td><span className={`sev ${q.priority}`}><span aria-hidden>{SEV_ICON[q.priority]}</span>{q.priority}</span></td>
                  <td>
                    <div>{q.question}</div>
                    {q.answer && <div className="qa-answer"><b>Seller:</b> {q.answer}</div>}
                    {rv && <div className={`qa-review ${QA_STATUS[rv.meta.outcome]?.cls || ""}`}><b>Red Team:</b> {rv.text}</div>}
                    {expanded && (
                      <div className="qa-input">
                        <textarea rows={2} placeholder="Type the seller's answer…" value={draft[q.question_id] || ""}
                          onChange={(e) => setDraft((d) => ({ ...d, [q.question_id]: e.target.value }))} />
                      </div>
                    )}
                    {!["closed"].includes(q.status) && (
                      <button className="link" onClick={() => setOpenQ(expanded ? null : q.question_id)}>{expanded ? "Hide answer box" : "Answer as the seller"}</button>
                    )}
                  </td>
                  <td>{AGENTS[q.owner]?.name || q.owner}</td>
                  <td><Status s={q.status} map={QA_STATUS} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {pending.length > 0 && (
          <div className="qa-send">
            <span>{pending.length} answer{pending.length > 1 ? "s" : ""} ready</span>
            <button className="btn primary" disabled={busy} onClick={() => { onSend(pending); setDraft({}); setOpenQ(null); }}>Send to the Red Team</button>
          </div>
        )}
      </div>

      <div className="grid-2 issues">
        <div className="card">
          <h3>Cross-document discrepancy log <span className="muted">{discs.length}</span></h3>
          <div className="sub">Logged automatically by the fact store whenever a claim and the data room disagree beyond tolerance.</div>
          {discs.length === 0 && <div className="empty">No discrepancies yet.</div>}
          {discs.map((d) => (
            <div key={d.disc_id} className="disc">
              <div className="disc-h">
                <span className={`sev ${d.severity}`}><span aria-hidden>{SEV_ICON[d.severity]}</span>{d.severity}</span>
                <b>{d.label}</b>
                {d.value_a !== null && <span className="muted">{fmt(d.value_a, d.unit)} → {fmt(d.value_b, d.unit)}</span>}
                <Status s={d.status} map={DISC_STATUS} />
              </div>
              <div>{d.summary}</div>
              {d.finding_id && <button className="link" onClick={() => onOpenFinding(d.finding_id!)}>Open the finding</button>}
            </div>
          ))}
        </div>
        <div className="card">
          <h3>Meeting transcripts <span className="muted">{meetings.size}</span></h3>
          <div className="sub">Management meetings, used as evidence. The Red Team tests what was said here against the data room.</div>
          {meetings.size === 0 && <div className="empty">No transcripts loaded.</div>}
          {[...meetings.entries()].map(([no, turns]) => (
            <details key={no} className="meeting" open={no === 1}>
              <summary><b>Meeting {no}:</b> {turns[0].meeting_title} <span className="muted">{turns[0].meta.date}</span></summary>
              {turns.map((t) => (
                <div key={t.entry_id} className="turn-line"><span className="spk">{t.speaker}</span> {t.text}</div>
              ))}
            </details>
          ))}
        </div>
      </div>
    </>
  );
}

/** The jurisdiction rule pack the agents load, with the findings that cite each rule. */
export function RulesPanel({ findings, onOpen }: { findings: Finding[]; onOpen: (f: Finding) => void }) {
  const [pack, setPack] = useState<RulePack | null>(null);
  useEffect(() => { api.rules().then(setPack).catch(() => {}); }, []);
  if (!pack) return <div className="card"><div className="empty">Loading the rule pack…</div></div>;
  const r = pack.rules;
  const sections = Object.entries(r).filter(([, v]) => v && typeof v === "object" && !Array.isArray(v) && (v as any).id);
  const citing = (id: string) => findings.filter((f) => f.evidence.some((e: any) => e.type === "rule" && e.rule_id === id));
  const label = (k: string) => { const t = k.replace(/_pct$/, " (%)").replace(/_(aed|gbp|usd|eur)$/, (_m, c) => ` (${c.toUpperCase()})`).replace(/_/g, " "); return t[0].toUpperCase() + t.slice(1); };
  const show = (v: any): string => Array.isArray(v) ? v.map(show).join(", ") : v && typeof v === "object" ? Object.entries(v).map(([k, x]) => `${k}: ${show(x)}`).join("; ") : String(v);
  return (
    <>
      <div className="card">
        <h3>{r.name} <span className="muted">rule pack, checked {r.checked_on}</span></h3>
        <div className="sub">The agents read local rules from this file instead of from the model's memory. Each finding that applies a rule cites it, with its source. Another country is a new pack, not new code.</div>
      </div>
      <div className="rules-grid">
        {sections.map(([key, v]: [string, any]) => {
          const cites = citing(v.id);
          const params = Object.entries(v).filter(([k]) => !["id", "title", "sources", "summary", "notes", "note"].includes(k));
          return (
            <div key={key} className="card rule">
              <div className="rule-h"><span className="rule-id">{v.id}</span><b>{v.title}</b></div>
              {v.summary && <div className="sub">{v.summary}</div>}
              <table className="rows params"><tbody>
                {params.map(([k, x]) => <tr key={k}><td>{label(k)}</td><td>{show(x)}</td></tr>)}
              </tbody></table>
              {(v.notes || v.note) && <div className="muted small">{show(v.notes || v.note)}</div>}
              {(v.sources || []).length > 0 && (
                <div className="rule-src">Sources: {(v.sources as any[]).map((s, i) => {
                  const url = typeof s === "string" ? s : s.url;
                  const label = typeof s === "string" ? new URL(s).hostname : s.title || new URL(s.url).hostname;
                  return <a key={i} href={url} target="_blank" rel="noreferrer">{label}</a>;
                })}</div>
              )}
              <div className="rule-cites">
                {cites.length === 0 ? <span className="muted">No finding cites this rule yet.</span> :
                  cites.map((f) => <button key={f.finding_id} className="link" onClick={() => onOpen(f)}>{f.title}</button>)}
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

export function DataRoom({ role, triage }: { role: string; triage: AgentEvent | null }) {
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [ovs, setOvs] = useState<Override[]>([]);
  useEffect(() => { api.dataroom(role).then((r) => { setDocs(r.documents); setOvs(r.overrides); }).catch(() => {}); }, [role]);
  const folders = [...new Set(docs.map((d) => d.category))];
  const byId = Object.fromEntries(docs.map((d) => [d.doc_id, d]));
  return (
    <div className="grid-2">
      <div className="card">
        <h3>Data room <span className="muted">{docs.length} files</span></h3>
        <div className="sub">Filed by the Librarian. Grey rows are superseded or duplicate; 🔒 rows are restricted for your role.</div>
        {folders.map((f) => (
          <div key={f} className="folder">
            <h4>📁 {f}</h4>
            {docs.filter((d) => d.category === f).map((d) => (
              <div key={d.doc_id} className={`docrow ${!d.is_latest || d.duplicate_of ? "stale" : ""}`}>
                <span>{d.visible ? "" : "🔒 "}{d.path.split("/").slice(1).join(" / ") || d.file}</span>
                <span className="muted">
                  {d.status && d.status !== "final" ? d.status_raw || d.status : ""}
                  {d.duplicate_of ? ` · duplicate of ${byId[d.duplicate_of]?.file}` : ""}
                  {d.superseded_by ? ` · superseded by ${byId[d.superseded_by]?.file}` : ""}
                  {d.access !== "standard" ? ` · ${d.access.replace("_", " ")}` : ""}
                </span>
              </div>
            ))}
          </div>
        ))}
      </div>
      <div>
        <div className="card">
          <h3>Request list check</h3>
          {!triage ? <div className="empty">Run the analysis: the Librarian checks the room against a standard request list.</div> : (
            <>
              <div className="sub">{triage.coverage_pct}% of the standard due-diligence request list is in the room.</div>
              <ul className="checklist">
                {(triage.checklist as { item: string; present: boolean; note: string }[]).map((c) => (
                  <li key={c.item} className={c.present ? "ok" : "miss"}><span aria-hidden>{c.present ? "✓" : "✕"}</span> <b>{c.item}</b> <span className="muted">{c.present ? "" : c.note}</span></li>
                ))}
              </ul>
            </>
          )}
        </div>
        <div className="card">
          <h3>Hardcoded overrides <span className="muted">{ovs.length}</span></h3>
          <div className="sub">The formula-aware reader flags typed numbers sitting where a formula belongs.</div>
          <table className="rows">
            <thead><tr><th>File</th><th>Cell</th><th>Typed</th><th>Formula would give</th></tr></thead>
            <tbody>{ovs.map((o) => <tr key={o.file + o.cell}><td>{o.file}</td><td>{o.sheet}!{o.cell}</td><td className="num">{fmt(o.typed_value)}</td><td>{o.expected_formula ? <><code>{o.expected_formula}</code> = {fmt(o.expected_value)}</> : <span className="muted">{o.reason}</span>}</td></tr>)}</tbody>
          </table>
        </div>
        {triage && (triage.versions as any[]).length > 0 && (
          <div className="card">
            <h3>Versions</h3>
            {(triage.versions as { family: string; relied_on: string; executed: boolean; files: { file: string; version: number; status: string; date: string; latest: boolean }[] }[]).map((v) => (
              <div key={v.family}>
                <div className="sub">{v.family}: the team relies on <b>{v.relied_on}</b>{v.executed ? "" : " (no executed version in the room)"}</div>
                <ul className="checklist">{v.files.map((f) => <li key={f.file} className={f.latest ? "ok" : ""}>v{f.version} {f.file} <span className="muted">{f.status} · {f.date}</span></li>)}</ul>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function AuditTrail({ deal, version }: { deal: string; version: number }) {
  const [data, setData] = useState<{ entries: AuditEntry[]; verification: { intact: boolean; entries: number; head?: string } } | null>(null);
  useEffect(() => { api.audit(deal).then(setData).catch(() => {}); }, [deal, version]);
  if (!data) return null;
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h3>Immutable audit trail <span className="muted">{data.verification.entries} entries</span></h3>
          <div className="sub">Every tool call: which agent ran it, its inputs, what it returned and which document versions it read. Each entry hashes the one before it.</div>
        </div>
        <span className={`status ${data.verification.intact ? "verified" : "withheld"}`}>{data.verification.intact ? "✓ Hash chain intact" : "✕ Chain broken"}</span>
      </div>
      <table className="rows audit">
        <thead><tr><th>#</th><th>Agent</th><th>Tool</th><th>Input</th><th>Output</th><th>Documents read</th><th>Hash</th></tr></thead>
        <tbody>
          {data.entries.slice(-300).reverse().map((e) => (
            <tr key={e.seq}>
              <td>{e.seq}</td>
              <td>{AGENTS[e.agent]?.name || e.agent}</td>
              <td><code>{e.action}</code></td>
              <td className="clip">{e.inputs.sql || e.inputs.query || e.inputs.pattern || e.inputs.name || JSON.stringify(e.inputs)}</td>
              <td className="clip">{JSON.stringify(e.outputs)}</td>
              <td className="clip">{e.docs_read.map((d) => d.file + (d.status && d.status !== "final" ? ` (${d.status})` : "")).join(", ")}</td>
              <td><code>{e.hash.slice(0, 10)}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Minimal markdown: headings, bullets, numbered lists, bold, italics, strikethrough. */
export function Markdown({ text }: { text: string }) {
  const inline = (s: string) =>
    s.replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/~~(.+?)~~/g, "<s>$1</s>").replace(/\*(.+?)\*/g, "<i>$1</i>")
      .replace(/(\[\d+\])/g, '<sup class="ref">$1</sup>');
  const html = text.split("\n").map((l) => {
    if (l.startsWith("### ")) return `<h3>${inline(l.slice(4))}</h3>`;
    if (l.startsWith("## ")) return `<h2>${inline(l.slice(3))}</h2>`;
    if (l.startsWith("# ")) return `<h1>${inline(l.slice(2))}</h1>`;
    if (l.startsWith("- ")) return `<li>${inline(l.slice(2))}</li>`;
    if (/^\d+\. /.test(l)) return `<li class="num">${inline(l.replace(/^\d+\. /, ""))}</li>`;
    if (/^\[\d+\] /.test(l)) return `<div class="srcline">${inline(l)}</div>`;
    return l.trim() ? `<p>${inline(l)}</p>` : "";
  }).join("");
  return <div className="memo" dangerouslySetInnerHTML={{ __html: html }} />;
}
