import { useEffect, useState } from "react";
import { api } from "../api";
import { AGENTS, KIND_LABEL, SPECIALISTS, fmt } from "../meta";
import type { Debate, Evidence, Finding } from "../types";
import { SevChip, StatusLabel } from "./Severity";

const SEV_ORDER: Record<string, number> = { High: 0, Medium: 1, Low: 2 };

export function FindingsBoard({ findings, debates, fresh, onOpen }: {
  findings: Finding[]; debates: Debate[]; fresh: Set<string>; onOpen: (f: Finding) => void;
}) {
  const [showWithheld, setShowWithheld] = useState(true);
  return (
    <div>
      <label className="check"><input type="checkbox" checked={showWithheld} onChange={(e) => setShowWithheld(e.target.checked)} /> Show findings the guardrails withheld</label>
      <div className="lanes">
        {SPECIALISTS.map((w) => {
          const mine = findings.filter((f) => f.owner === w.owner && (showWithheld || f.status !== "withheld"))
            .sort((a, b) => (a.kind === "risk" ? 0 : 1) - (b.kind === "risk" ? 0 : 1) || SEV_ORDER[a.severity] - SEV_ORDER[b.severity]);
          return (
            <div className="lane" key={w.owner}>
              <h4><span className="swatch" style={{ background: w.color }} />{AGENTS[w.owner].name} <span className="muted">{mine.length}</span></h4>
              {mine.map((f) => {
                const n = debates.filter((d) => d.finding_id === f.finding_id).length;
                return (
                  <div key={f.finding_id} className={`fcard ${f.status} ${fresh.has(f.finding_id) ? "fresh" : ""}`} onClick={() => onOpen(f)}>
                    <div className="ftitle">{f.title}</div>
                    <div className="fmeta">
                      <SevChip f={f} />
                      <StatusLabel status={f.status} />
                      {f.status !== "open" && f.kind !== "restricted" && <span className="conf" title="Confidence"><div style={{ width: `${f.confidence * 100}%` }} /></span>}
                      {n > 0 && <span className="chip">⚔ {n}</span>}
                    </div>
                  </div>
                );
              })}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function DocViewer({ e, role }: { e: Evidence; role: string }) {
  const [blocks, setBlocks] = useState<{ page: number; kind: string; text: string }[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!e.file || !e.page) return;
    api.blocks(e.file, role, e.page).then((r) => setBlocks(r.blocks)).catch((x) => setErr(String(x)));
  }, [e.file, e.page, role]);
  if (err) return <div className="muted">{err.includes("403") ? "🔒 Restricted for your role." : "Page not available."}</div>;
  if (!blocks) return null;
  const q = (e.quote || "").slice(0, 60);
  return (
    <div className="page-view">
      {blocks.slice(0, 40).map((b, i) => (
        <p key={i} className={`blk ${b.kind} ${q && b.text.includes(q) ? "hl" : ""}`}>{b.text}</p>
      ))}
    </div>
  );
}

export function EvidenceItem({ e, role }: { e: Evidence; role: string }) {
  const [open, setOpen] = useState(false);
  const where = e.file ? `${e.file}${e.page ? `, page ${e.page}` : ""}${e.sheet ? `, ${e.sheet}!${e.range}` : ""}` : "";
  return (
    <div className="ev">
      <div className="evh">
        <span className="tag">{e.type === "search" ? "doc" : e.type}</span>
        <b>{e.note}</b>
        {e.status && !["final", "executed"].includes(e.status) && <span className="chip">{e.status}{e.version ? ` v${e.version}` : ""}</span>}
      </div>
      {where && <div className="cite-line">📄 {where}{e.section ? ` · ${e.section}` : ""}</div>}
      {(e.type === "doc" || e.type === "search") && (
        <>
          {e.quote && <blockquote>{e.quote}</blockquote>}
          {e.page && <button className="link" onClick={() => setOpen(!open)}>{open ? "Hide page" : "Show the page with the passage highlighted"}</button>}
          {open && <DocViewer e={e} role={role} />}
        </>
      )}
      {e.type === "cells" && e.cells && (
        <table className="rows">
          <thead><tr><th>Cell</th><th>Label</th><th>Value</th><th>Formula</th></tr></thead>
          <tbody>{e.cells.map((c) => <tr key={c.address} className={c.formula ? "" : "typed"}><td>{c.address}</td><td>{c.label}</td><td className="num">{c.value}</td><td>{c.formula ? <code>{c.formula}</code> : <i>typed value</i>}</td></tr>)}</tbody>
        </table>
      )}
      {e.type === "sql" && (
        <>
          <div className="cite-line">🗄 {(e.sources || []).map((s) => `${s.file} → table ${s.table}`).join("; ")}</div>
          <pre>{e.sql}</pre>
          {e.rows && e.rows.length > 0 && (
            <table className="rows">
              <thead><tr>{e.columns?.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{e.rows.slice(0, 10).map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={typeof v === "number" ? "num" : ""}>{String(v ?? "")}</td>)}</tr>)}</tbody>
            </table>
          )}
        </>
      )}
      {e.type === "calc" && (
        <div className="calc">
          <div><b>{e.name}</b>: <code>{e.formula}</code> = <b>{fmt(e.result)}</b></div>
          {e.steps ? (
            <table className="rows"><tbody>{e.steps.map((s, i) => <tr key={i}><td>{s.label}</td><td className="num">{fmt(s.value)}</td></tr>)}</tbody></table>
          ) : <div className="muted">Inputs: {Object.entries(e.inputs || {}).map(([k, v]) => `${k} = ${Array.isArray(v) ? `[${v.join(", ")}]` : v}`).join("; ")}</div>}
        </div>
      )}
      {e.type === "meeting" && <><div className="cite-line">🎙 Meeting {e.meeting_no}: {e.meeting_title}{e.date ? `, ${e.date}` : ""}, {e.speaker}</div><blockquote>{e.quote}</blockquote></>}
      {e.type === "compare" && (
        <div className="compare">
          <div><span className="muted">Claimed</span><b>{fmt(e.claimed, e.unit)}</b><small>{e.claimed_by}</small></div>
          <div className="arrow">vs</div>
          <div><span className="muted">Data room</span><b>{fmt(e.actual, e.unit)}</b><small>{e.actual_from}</small></div>
        </div>
      )}
      {e.type === "graph" && e.rows && (
        <table className="rows"><thead><tr>{e.columns?.map((c) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{e.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{String(v ?? "")}</td>)}</tr>)}</tbody></table>
      )}
      {e.type === "rule" && (
        <div className="calc">
          <div className="cite-line">⚖ {e.rule_id}: {e.title} <span className="muted">({e.pack} rule pack, checked {e.checked_on})</span></div>
          {e.params && <div className="muted">{Object.entries(e.params).map(([k, v]) => `${k.replace(/_/g, " ")} = ${typeof v === "object" ? JSON.stringify(v) : v}`).join("; ")}</div>}
          {(e.links || []).length > 0 && <div className="rule-src">{(e.links as string[]).map((u) => <a key={u} href={u} target="_blank" rel="noreferrer">{new URL(u).hostname}</a>)}</div>}
        </div>
      )}
      {e.type === "seller_answer" && <><div className="cite-line">✉ Seller answer{e.date ? `, ${e.date}` : ""}{e.sender ? `, ${e.sender}` : ""}</div><blockquote>{e.answer || e.quote}</blockquote></>}
      {e.type === "gap" && <div className="muted">{e.detail || "Not found in VDR."} {e.query ? `Query: "${e.query}"` : ""}</div>}
    </div>
  );
}

export function FindingDrawer({ f, debates, role, onClose }: { f: Finding; debates: Debate[]; role: string; onClose: () => void }) {
  const mine = debates.filter((d) => d.finding_id === f.finding_id);
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <button className="close" onClick={onClose} aria-label="Close">✕</button>
        <div className="muted">{AGENTS[f.owner]?.name} · {f.check_id}</div>
        <h2>{f.title}</h2>
        <div className="fmeta"><SevChip f={f} /><StatusLabel status={f.status} />{f.kind !== "restricted" && <span className="muted">Confidence {Math.round(f.confidence * 100)}%</span>}</div>
        <p>{f.claim}</p>
        {f.so_what && <p className="sowhat"><b>So what:</b> {f.so_what}</p>}
        {f.status_reason && <p className="muted">Guardrails: {f.status_reason}</p>}
        {mine.length > 0 && <h4>Red Team</h4>}
        {mine.map((d) => (
          <div key={d.debate_id} className={`debate k-${d.kind}`}>
            <span className="kind">{KIND_LABEL[d.kind]}</span> {d.message}
            <div className="outcome">Outcome: <b>{d.outcome}</b></div>
          </div>
        ))}
        <h4>Evidence and citations ({f.evidence.length})</h4>
        {f.evidence.map((e, i) => <EvidenceItem key={i} e={e} role={role} />)}
      </div>
    </div>
  );
}
