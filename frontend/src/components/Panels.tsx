import { useEffect, useState } from "react";
import { api } from "../api";
import { AGENTS, fmt } from "../meta";
import type { AgentEvent, AuditEntry, Discrepancy, DocRow, Override, Question } from "../types";

const SEV_ICON: Record<string, string> = { High: "▲", Medium: "◆", Low: "●" };

export function Issues({ deal, version, onOpenFinding }: { deal: string; version: number; onOpenFinding: (id: string) => void }) {
  const [discs, setDiscs] = useState<Discrepancy[]>([]);
  const [qs, setQs] = useState<Question[]>([]);
  useEffect(() => {
    api.facts(deal).then((r) => setDiscs(r.discrepancies)).catch(() => {});
    api.questions(deal).then(setQs).catch(() => {});
  }, [deal, version]);
  return (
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
            </div>
            <div>{d.summary}</div>
            {d.finding_id && <button className="link" onClick={() => onOpenFinding(d.finding_id!)}>Open the finding</button>}
          </div>
        ))}
      </div>
      <div className="card">
        <div className="card-head">
          <div>
            <h3>Q&amp;A tracker <span className="muted">{qs.length}</span></h3>
            <div className="sub">Follow-up questions for the seller's management: from discrepancies, missing documents and verified risks.</div>
          </div>
          <a className="btn primary" href={`/api/deals/${deal}/questions.xlsx`} download>Export to Excel</a>
        </div>
        <table className="rows qa">
          <thead><tr><th>#</th><th>Priority</th><th>Question</th><th>Category</th><th>Raised by</th></tr></thead>
          <tbody>
            {qs.map((q, i) => (
              <tr key={q.question_id}>
                <td>{i + 1}</td>
                <td><span className={`sev ${q.priority}`}><span aria-hidden>{SEV_ICON[q.priority]}</span>{q.priority}</span></td>
                <td>{q.question}</td>
                <td>{q.category}</td>
                <td>{AGENTS[q.owner]?.name || q.owner}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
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
