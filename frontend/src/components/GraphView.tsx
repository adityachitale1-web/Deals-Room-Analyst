import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { GraphData, GraphNode } from "../types";
import { useTooltip } from "./Tooltip";

const STYLE: Record<string, { color: string; shape: "circle" | "square" | "diamond" | "triangle"; r: number }> = {
  Company: { color: "var(--ink)", shape: "square", r: 11 },
  Document: { color: "var(--ink-3)", shape: "square", r: 5 },
  Customer: { color: "var(--series-1)", shape: "circle", r: 8 },
  Contract: { color: "var(--series-2)", shape: "square", r: 7 },
  Clause: { color: "var(--series-2)", shape: "diamond", r: 7 },
  Fact: { color: "var(--series-3)", shape: "circle", r: 6 },
  Issue: { color: "var(--critical)", shape: "triangle", r: 9 },
  Gap: { color: "var(--critical)", shape: "diamond", r: 8 },
  Person: { color: "var(--series-4)", shape: "circle", r: 7 },
  Counterparty: { color: "var(--series-4)", shape: "square", r: 6 },
  AgentRun: { color: "var(--ink)", shape: "square", r: 11 },
  Question: { color: "var(--ink)", shape: "diamond", r: 9 },
  Agent: { color: "var(--series-1)", shape: "circle", r: 11 },
  Task: { color: "var(--series-3)", shape: "square", r: 6 },
  ToolCall: { color: "var(--ink-3)", shape: "circle", r: 3.5 },
  Finding: { color: "var(--series-2)", shape: "circle", r: 7 },
  Challenge: { color: "var(--series-4)", shape: "triangle", r: 7 },
  MemoLine: { color: "var(--seq-600)", shape: "square", r: 5 },
};

function Shape({ label, x, y, scale = 1 }: { label: string; x: number; y: number; scale?: number }) {
  const s = STYLE[label] || { color: "var(--ink-3)", shape: "circle", r: 5 };
  const r = s.r * scale;
  const common = { fill: s.color, stroke: "var(--surface)", strokeWidth: 1.5 };
  if (s.shape === "square") return <rect x={x - r} y={y - r} width={2 * r} height={2 * r} rx={2} {...common} />;
  if (s.shape === "diamond") return <path d={`M ${x} ${y - r * 1.3} L ${x + r * 1.3} ${y} L ${x} ${y + r * 1.3} L ${x - r * 1.3} ${y} Z`} {...common} />;
  if (s.shape === "triangle") return <path d={`M ${x} ${y - r * 1.2} L ${x + r * 1.2} ${y + r} L ${x - r * 1.2} ${y + r} Z`} {...common} />;
  return <circle cx={x} cy={y} r={r} {...common} />;
}

/** Fruchterman-Reingold layout: repulsion k²/d between all nodes, attraction d²/k along edges, cooling. */
function layout(g: GraphData, W: number, H: number) {
  const n = g.nodes.length;
  const idx = new Map(g.nodes.map((v, i) => [v.id, i]));
  const pos = g.nodes.map((_, i) => {
    const a = i * 2.399963, r = Math.sqrt(i + 1) / Math.sqrt(n + 1) * Math.min(W, H) * 0.45;
    return { x: W / 2 + r * Math.cos(a), y: H / 2 + r * Math.sin(a), dx: 0, dy: 0 };
  });
  const edges = g.edges.map((e) => [idx.get(e.source)!, idx.get(e.target)!]).filter(([a, b]) => a !== undefined && b !== undefined && a !== b);
  const k = Math.sqrt((W * H) / Math.max(n, 1)) * 0.75;
  const iters = 300;
  for (let it = 0; it < iters; it++) {
    const temp = (W / 10) * (1 - it / iters) + 0.5;
    for (const p of pos) { p.dx = 0; p.dy = 0; }
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = pos[i].x - pos[j].x, dy = pos[i].y - pos[j].y;
        const d = Math.max(Math.sqrt(dx * dx + dy * dy), 0.5);
        const f = (k * k) / d / d;
        pos[i].dx += dx * f; pos[i].dy += dy * f; pos[j].dx -= dx * f; pos[j].dy -= dy * f;
      }
    }
    for (const [a, b] of edges) {
      const dx = pos[a].x - pos[b].x, dy = pos[a].y - pos[b].y;
      const d = Math.max(Math.sqrt(dx * dx + dy * dy), 0.5);
      const f = d / k;
      pos[a].dx -= dx * f; pos[a].dy -= dy * f; pos[b].dx += dx * f; pos[b].dy += dy * f;
    }
    for (const p of pos) {
      const gx = W / 2 - p.x, gy = H / 2 - p.y, gd = Math.sqrt(gx * gx + gy * gy) + 1;
      p.dx += (gx / gd) * (gd * gd) / k * 0.08; p.dy += (gy / gd) * (gd * gd) / k * 0.08;
      const d = Math.max(Math.sqrt(p.dx * p.dx + p.dy * p.dy), 0.01);
      p.x += (p.dx / d) * Math.min(d, temp); p.y += (p.dy / d) * Math.min(d, temp);
    }
  }
  // fit to the viewport
  const q = (a: number[], f: number) => [...a].sort((u, v) => u - v)[Math.floor(f * (a.length - 1))];
  const xs = pos.map((p) => p.x), ys = pos.map((p) => p.y);
  const [x0, x1, y0, y1] = [q(xs, 0.02), q(xs, 0.98), q(ys, 0.02), q(ys, 0.98)];
  for (const p of pos) { p.x = Math.min(x1, Math.max(x0, p.x)); p.y = Math.min(y1, Math.max(y0, p.y)); }
  const sx = (W - 60) / Math.max(x1 - x0, 1), sy = (H - 40) / Math.max(y1 - y0, 1);
  return pos.map((p) => ({ x: 30 + (p.x - x0) * sx, y: 20 + (p.y - y0) * sy }));
}

export function GraphView({ deal, version }: { deal: string; version: number }) {
  const [kind, setKind] = useState<"knowledge" | "context">("knowledge");
  const [g, setG] = useState<GraphData | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set(["ToolCall", "Document"]));
  const [sel, setSel] = useState<GraphNode | null>(null);
  const tip = useTooltip();
  useEffect(() => { api.graph(deal, kind).then(setG).catch(() => setG(null)); setSel(null); }, [deal, kind, version]);
  const W = 900, H = 560;
  const view = useMemo(() => {
    if (!g) return null;
    const nodes = g.nodes.filter((n) => !hidden.has(n.label));
    const ids = new Set(nodes.map((n) => n.id));
    const edges = g.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
    const sub = { nodes, edges, backend: g.backend };
    const pos = layout(sub, W, H);
    return { ...sub, pos, at: new Map(nodes.map((n, i) => [n.id, pos[i]])) };
  }, [g, hidden]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    g?.nodes.forEach((n) => (c[n.label] = (c[n.label] || 0) + 1));
    return c;
  }, [g]);
  const neighbours = sel && g ? g.edges.filter((e) => e.source === sel.id || e.target === sel.id) : [];
  const nameOf = (id: string) => g?.nodes.find((n) => n.id === id)?.name || id.split(":").slice(-1)[0];
  const toggle = (l: string) => { const s = new Set(hidden); s.has(l) ? s.delete(l) : s.add(l); setHidden(s); };
  return (
    <div className="graph-wrap">
      <div className="card">
        <div className="card-head">
          <div>
            <h3>{kind === "knowledge" ? "Knowledge graph: what is true about the target" : "Context graph: how the team reached its conclusions"}</h3>
            <div className="sub">
              {kind === "knowledge"
                ? "Company, documents and versions, top customers, contracts, clauses, facts and the discrepancies between them. Agents query it (for example: which top-10 customers hold change-of-control rights?)."
                : "Runs, tasks, agents, tool calls, findings, Red Team challenges and memo lines, with the document versions each step read."}
              {" "}Stored in <b>{g?.backend === "neo4j" ? "Neo4j" : "the local graph store (Neo4j not connected)"}</b>.
            </div>
          </div>
          <div className="seg">
            <button className={kind === "knowledge" ? "on" : ""} onClick={() => setKind("knowledge")}>Knowledge</button>
            <button className={kind === "context" ? "on" : ""} onClick={() => setKind("context")}>Context</button>
          </div>
        </div>
        <div className="legend graph-legend">
          {Object.entries(counts).map(([l, c]) => (
            <button key={l} className={hidden.has(l) ? "off" : ""} onClick={() => toggle(l)} title="Show or hide">
              <svg width="18" height="18"><Shape label={l} x={9} y={9} scale={0.8} /></svg>{l} <span className="muted">{c}</span>
            </button>
          ))}
        </div>
        {!view || !view.nodes.length ? <div className="empty">Run the analysis to build the graph.</div> : (
          <svg className="graph" viewBox={`0 0 ${W} ${H}`} width="100%">
            {view.edges.map((e, i) => {
              const a = view.at.get(e.source)!, b = view.at.get(e.target)!;
              const hot = sel && (e.source === sel.id || e.target === sel.id);
              return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} className={`gedge ${hot ? "hot" : ""} ${e.rel === "CONTRADICTS" ? "contra" : ""}`} />;
            })}
            {view.nodes.map((n, i) => (
              <g key={n.id} className={`gnode ${sel?.id === n.id ? "sel" : ""}`} onClick={() => setSel(n)}
                onMouseMove={(ev) => tip.show(ev, <><b>{n.label}</b><div>{n.name}</div></>)} onMouseLeave={tip.hide}>
                <circle cx={view.pos[i].x} cy={view.pos[i].y} r="12" fill="transparent" />
                <Shape label={n.label} x={view.pos[i].x} y={view.pos[i].y} />
                {(["Company", "Agent", "AgentRun", "Question"].includes(n.label) || (n.label === "Customer" && (n.props.arr_rank ?? 99) <= 10) || sel?.id === n.id) && (
                  <text x={view.pos[i].x + 10} y={view.pos[i].y + 4} className="glabel">{(n.name || "").slice(0, 24)}</text>
                )}
              </g>
            ))}
          </svg>
        )}
      </div>
      <div className="card side">
        {!sel ? <div className="empty">Click a node to see its properties and relationships.</div> : (
          <>
            <div className="muted">{sel.label}</div>
            <h3>{sel.name}</h3>
            <table className="rows props">
              <tbody>
                {Object.entries(sel.props).filter(([k]) => !["deal_id", "graph", "key", "name", "citation"].includes(k) && sel.props[k] !== "" && sel.props[k] !== null)
                  .map(([k, v]) => <tr key={k}><th>{k.replace(/_/g, " ")}</th><td>{typeof v === "object" ? JSON.stringify(v) : String(v)}</td></tr>)}
              </tbody>
            </table>
            <h4>Relationships ({neighbours.length})</h4>
            <ul className="rels">
              {neighbours.slice(0, 40).map((e, i) => (
                <li key={i}>{e.source === sel.id ? <>→ <b>{e.rel}</b> {nameOf(e.target)}</> : <>← <b>{e.rel}</b> {nameOf(e.source)}</>}</li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
