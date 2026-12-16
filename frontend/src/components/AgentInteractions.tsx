import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useTooltip } from "./Tooltip";

type INode = { id: string; name: string; role: string; activity: number; x: number; y: number; external: boolean };
type IEdge = { source: string; target: string; kind: string; label: string; group: string; count: number; examples: string[] };
export type Interactions = { nodes: INode[]; edges: IEdge[]; total: number; has_run: boolean };

const GCOL: Record<string, string> = { "assigns work": "#257de0", "hands over results": "#00b894", challenges: "#dc3c3d" };
const RCOL: Record<string, string> = { lead: "#191919", intake: "#00b894", specialist: "#257de0", check: "#f47230", external: "#8a8a8a" };
const W = 960, H = 600, R = 32;

/** Who handed what to whom: one curved line per direction, thickness = items carried. */
export function AgentInteractions({ deal, version }: { deal: string; version: number }) {
  const [d, setD] = useState<Interactions | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const tip = useTooltip();
  useEffect(() => { api.interactions(deal).then(setD).catch(() => setD(null)); }, [deal, version]);

  const view = useMemo(() => {
    if (!d) return null;
    const pos = new Map(d.nodes.map((n) => [n.id, [n.x * W, n.y * H] as [number, number]]));
    const lanes = new Map<string, { s: string; t: string; count: number; parts: IEdge[] }>();
    d.edges.forEach((e) => {
      const k = `${e.source}>${e.target}`;
      const l = lanes.get(k) || { s: e.source, t: e.target, count: 0, parts: [] };
      l.count += e.count; l.parts.push(e); lanes.set(k, l);
    });
    const max = Math.max(1, ...[...lanes.values()].map((l) => l.count));
    const lines = [...lanes.values()].map((l) => {
      const [x1, y1] = pos.get(l.s)!, [x2, y2] = pos.get(l.t)!;
      const L = Math.hypot(x2 - x1, y2 - y1) || 1;
      const nx = -(y2 - y1) / L, ny = (x2 - x1) / L;
      const off = lanes.has(`${l.t}>${l.s}`) ? 7 : 0;
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
      let bend = 0;
      for (const [o, [ox, oy]] of pos) {
        if (o === l.s || o === l.t) continue;
        const tp = ((ox - x1) * (x2 - x1) + (oy - y1) * (y2 - y1)) / (L * L);
        if (tp > 0 && tp < 1 && Math.abs((ox - x1) * nx + (oy - y1) * ny) < R + 40) {
          bend = ((mx - W / 2) * nx + (my - H / 2) * ny >= 0 ? 1 : -1) * 0.35 * L; break;
        }
      }
      const cx = mx + nx * bend + nx * off, cy = my + ny * bend + ny * off;
      const a = [x1 + nx * off, y1 + ny * off], b = [x2 + nx * off, y2 + ny * off];
      // trim to the circles: step along the curve
      const at = (t: number) => [(1 - t) ** 2 * a[0] + 2 * (1 - t) * t * cx + t * t * b[0], (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * cy + t * t * b[1]];
      let t0 = 0, t1 = 1;
      while (t0 < 0.5 && Math.hypot(at(t0)[0] - x1, at(t0)[1] - y1) < R + 3) t0 += 0.01;
      while (t1 > 0.5 && Math.hypot(at(t1)[0] - x2, at(t1)[1] - y2) < R + 9) t1 -= 0.01;
      const p0 = at(t0), p1 = at(t1), pm = at((t0 + t1) / 2), pe = at(t1 - 0.02);
      // control point of the trimmed segment so it still passes through the mid point
      const qx = 2 * pm[0] - (p0[0] + p1[0]) / 2, qy = 2 * pm[1] - (p0[1] + p1[1]) / 2;
      const ang = Math.atan2(p1[1] - pe[1], p1[0] - pe[0]);
      const top = l.parts.slice().sort((x, y) => y.count - x.count)[0];
      return { ...l, path: `M${p0[0]},${p0[1]} Q${qx},${qy} ${p1[0]},${p1[1]}`, head: { x: p1[0], y: p1[1], ang },
               w: 1.5 + 5.5 * Math.sqrt(l.count / max), color: GCOL[top.group] || "#8a8a8a" };
    });
    return { pos, lines, names: new Map(d.nodes.map((n) => [n.id, n.name])) };
  }, [d]);

  if (!d || !view) return <div className="card"><div className="muted">Loading agent interactions…</div></div>;
  if (!d.has_run) return <div className="card"><div className="muted">Run the full review to see the agents interact.</div></div>;
  const lit = (l: { s: string; t: string }) => !focus || l.s === focus || l.t === focus;
  const short = (n: string) => n.split(" (")[0].replace(" Agent", "");
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h3>How the agents worked together</h3>
          <div className="muted small">Each line is a real handoff from this run, taken from shared deal memory. Thicker lines carried more items. Hover a line for what passed along it; click an agent to isolate its links.</div>
        </div>
        <div className="legend-row">
          {Object.entries(GCOL).map(([k, c]) => <span key={k} className="legend-item"><i style={{ background: c }} />{k}</span>)}
        </div>
      </div>
      <svg viewBox={`0 0 ${W} ${H + 30}`} style={{ width: "100%", maxHeight: 660 }} onClick={() => setFocus(null)}>
        <defs>
          {Object.entries(GCOL).map(([k, c]) => (
            <marker key={k} id={`ah-${k.replace(/ /g, "")}`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" fill={c} />
            </marker>
          ))}
        </defs>
        {view.lines.map((l) => {
          const g = Object.keys(GCOL).find((k) => GCOL[k] === l.color) || "";
          return (
            <path key={`${l.s}>${l.t}`} d={l.path} fill="none" stroke={l.color} strokeWidth={l.w} strokeLinecap="round"
              opacity={lit(l) ? 0.88 : 0.08} markerEnd={`url(#ah-${g.replace(/ /g, "")})`} style={{ cursor: "default" }}
              onMouseMove={(e) => tip.show(e, (
                <div>
                  <b>{view.names.get(l.s)} → {view.names.get(l.t)}</b>
                  {l.parts.map((p) => <div key={p.kind}>{p.label}: <b>{p.count}</b>{p.examples[0] ? <div className="muted small">e.g. {p.examples[0]}</div> : null}</div>)}
                </div>))}
              onMouseLeave={tip.hide} />
          );
        })}
        {d.nodes.map((n) => {
          const [x, y] = view.pos.get(n.id)!;
          return (
            <g key={n.id} style={{ cursor: "pointer" }} opacity={!focus || focus === n.id || view.lines.some((l) => lit(l) && (l.s === n.id || l.t === n.id)) ? 1 : 0.25}
              onClick={(e) => { e.stopPropagation(); setFocus(focus === n.id ? null : n.id); }}
              onMouseMove={(e) => tip.show(e, <div><b>{n.name}</b><div>{n.activity} actions logged</div></div>)} onMouseLeave={tip.hide}>
              <circle cx={x} cy={y} r={R} fill={RCOL[n.role] || "#8a8a8a"} stroke="white" strokeWidth={3} strokeDasharray={n.external ? "4 3" : undefined} />
              <text x={x} y={y + 4} textAnchor="middle" fontSize={12} fontWeight={700} fill="white">{n.activity}</text>
              <text x={x} y={y + R + 17} textAnchor="middle" fontSize={13} fontWeight={700} fill="#191919" stroke="white" strokeWidth={5} paintOrder="stroke">{short(n.name)}</text>
            </g>
          );
        })}
      </svg>
      <div className="muted small">{d.total} handoffs between {d.nodes.length} agents. The number inside each agent is how many actions it logged. Agents: dark = Deal Lead, green = Librarian, blue = specialists, orange = Red Team, Guardrails and Judge. The same links are written to the context graph as INTERACTS_WITH edges.</div>
    </div>
  );
}
