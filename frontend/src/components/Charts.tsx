import { useState, type ReactNode } from "react";
import { fmt } from "../meta";
import type { Charts as C } from "../types";
import { useTooltip } from "./Tooltip";

function Card({ title, sub, children, table }: { title: string; sub?: string; children: ReactNode; table?: ReactNode }) {
  const [showTable, setShowTable] = useState(false);
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h3>{title}</h3>
          {sub && <div className="sub">{sub}</div>}
        </div>
        {table && <button className="table-toggle" onClick={() => setShowTable(!showTable)}>{showTable ? "Chart" : "Table"}</button>}
      </div>
      {showTable ? table : children}
    </div>
  );
}

function Table({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <table className="rows">
      <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={typeof v === "number" ? "num" : ""}>{v}</td>)}</tr>)}</tbody>
    </table>
  );
}

/** Dumbbells, one row per metric, each on its own scale (units differ). */
export function ClaimsVsReality({ data }: { data: NonNullable<C["claims_vs_reality"]> }) {
  const tip = useTooltip();
  if (!data.length) return <Card title="Seller's claims vs the data room"><div className="empty">Run the analysis to test management's claims.</div></Card>;
  const W = 820, row = 50, L = 230, R = 50;
  return (
    <Card title="Seller's claims vs the data room" sub="Each row on its own scale. Hollow: what management claimed. Filled: what the data room shows."
      table={<Table head={["Metric", "Claimed", "By", "Data room", "Source"]} rows={data.map((d) => [d.label, fmt(d.claimed, d.unit), d.claimed_by, fmt(d.actual, d.unit), d.actual_from])} />}>
      <div className="legend"><span><i className="dot hollow" /> Seller's claim</span><span><i className="dot" /> Data room</span></div>
      <svg className="viz" viewBox={`0 0 ${W} ${data.length * row + 10}`} width="100%">
        {data.map((d, i) => {
          const max = Math.max(d.claimed, d.actual, 1) * 1.15;
          const x = (v: number) => L + ((W - L - R) * v) / max;
          const y = i * row + 24;
          return (
            <g key={d.key} onMouseMove={(e) => tip.show(e, <><b>{d.label}</b><div>Claimed {fmt(d.claimed, d.unit)} by {d.claimed_by}</div><div>Data room: {fmt(d.actual, d.unit)} ({d.actual_from})</div></>)} onMouseLeave={tip.hide}>
              <rect className="hit" x={0} y={y - 20} width={W} height={row - 4} fill="transparent" />
              <text x={0} y={y + 4} fontSize="12">{d.label.length > 30 ? d.label.slice(0, 29) + "…" : d.label}</text>
              <line className="grid" x1={L} x2={W - R} y1={y} y2={y} />
              <line x1={x(d.claimed)} x2={x(d.actual)} y1={y} y2={y} stroke="var(--ink-3)" strokeWidth="2" />
              <circle cx={x(d.claimed)} cy={y} r="7" fill="var(--surface)" stroke="var(--series-2)" strokeWidth="2.5" />
              <circle cx={x(d.actual)} cy={y} r="7" fill="var(--series-1)" stroke="var(--surface)" strokeWidth="2" />
              <text className="val" x={x(d.claimed)} y={y - 11} textAnchor="middle">{fmt(d.claimed, d.unit)}</text>
              <text className="val" x={x(d.actual)} y={y + 21} textAnchor="middle">{fmt(d.actual, d.unit)}</text>
            </g>
          );
        })}
      </svg>
    </Card>
  );
}

/** Waterfall from reported EBITDA to management's and the diligence view. */
export function EbitdaBridge({ b }: { b: C["ebitda_bridge"] }) {
  const tip = useTooltip();
  const unsupported = b.steps.filter((s) => s.kind === "addback" && !s.supported).reduce((a, s) => a + s.value, 0);
  type Bar = { label: string; from: number; to: number; kind: "total" | "up" | "flag" | "down"; note: string };
  const bars: Bar[] = [];
  let run = 0;
  for (const s of b.steps) {
    if (s.kind === "start") { bars.push({ label: "Reported", from: 0, to: s.value, kind: "total", note: `Reported EBITDA (${s.cell})` }); run = s.value; continue; }
    bars.push({ label: s.label.split(" (")[0], from: run, to: run + s.value, kind: s.supported ? "up" : "flag", note: `${s.supported ? "Supported" : "No support cited"} (${s.cell})` });
    run += s.value;
  }
  bars.push({ label: "Mgmt formula", from: 0, to: b.formula_total, kind: "total", note: "Adjustments!B16 =B6+B15" });
  bars.push({ label: "Drop unsupported", from: b.formula_total, to: b.formula_total - unsupported, kind: "down", note: "Remove add-backs with no support" });
  bars.push({ label: "Expense AI capex", from: b.formula_total - unsupported, to: b.diligence_total, kind: "down", note: "Audited accounts, Note 9" });
  bars.push({ label: "Diligence view", from: 0, to: b.diligence_total, kind: "total", note: "Diligence-adjusted EBITDA" });
  const W = 640, H = 260, L = 44, B = 64, T = 24;
  const lo = 600, hi = Math.max(b.typed_summary, b.formula_total) * 1.04;
  const y = (v: number) => T + (H - T - B) * (1 - (Math.max(v, lo) - lo) / (hi - lo));
  const bw = (W - L) / bars.length;
  const color = { total: "var(--seq-500)", up: "var(--series-1)", flag: "var(--series-2)", down: "var(--ink-3)" };
  return (
    <Card title="EBITDA bridge: reported to adjusted (INR cr)"
      sub={`Management's summary tab types ${b.typed_summary}; its own formulas give ${b.formula_total}. Orange add-backs cite no support. Axis starts at ${lo}.`}
      table={<Table head={["Step", "From", "To", "Note"]} rows={bars.map((r) => [r.label, fmt(r.from), fmt(r.to), r.note])} />}>
      <div className="legend"><span><i className="sq" style={{ background: "var(--series-1)" }} /> Supported add-back</span><span><i className="sq" style={{ background: "var(--series-2)" }} /> No support</span><span><i className="sq" style={{ background: "var(--ink-3)" }} /> Diligence adjustment</span><span><i className="dash" /> Typed in summary tab</span></div>
      <svg className="viz" viewBox={`0 0 ${W} ${H}`} width="100%">
        {[650, 700, 750, 800, 850].map((v) => <g key={v}><line className="grid" x1={L} x2={W} y1={y(v)} y2={y(v)} /><text className="axis" x={L - 6} y={y(v) + 4} textAnchor="end">{v}</text></g>)}
        {bars.map((r, i) => {
          const top = y(Math.max(r.from, r.to)), bot = y(Math.min(r.from, r.to));
          return (
            <g key={i} onMouseMove={(e) => tip.show(e, <><b>{r.label}</b><div>{fmt(r.from)} → {fmt(r.to)} ({r.to - r.from >= 0 ? "+" : ""}{fmt(r.to - r.from)})</div><div>{r.note}</div></>)} onMouseLeave={tip.hide}>
              <rect className="hit" x={L + i * bw} y={T} width={bw} height={H - T - B} fill="transparent" />
              <rect x={L + i * bw + 6} y={top} width={bw - 12} height={Math.max(bot - top, 2)} rx="3" fill={color[r.kind]} />
              <text className="val" x={L + i * bw + bw / 2} y={top - 5} textAnchor="middle">{r.kind === "total" ? fmt(r.to) : `${r.to - r.from > 0 ? "+" : ""}${fmt(r.to - r.from)}`}</text>
              <text className="axis" x={L + i * bw + bw / 2} y={H - B + 14} textAnchor="end" transform={`rotate(-30 ${L + i * bw + bw / 2} ${H - B + 14})`}>{r.label.length > 18 ? r.label.slice(0, 17) + "…" : r.label}</text>
            </g>
          );
        })}
        <line x1={L} x2={W} y1={y(b.typed_summary)} y2={y(b.typed_summary)} stroke="var(--critical)" strokeDasharray="5 4" strokeWidth="1.5" />
        <text x={W - 4} y={y(b.typed_summary) - 5} textAnchor="end" fontSize="11" fill="var(--ink)">⚠ Typed in summary / CIM: {b.typed_summary}</text>
      </svg>
    </Card>
  );
}

export function RiskHeatmap({ h }: { h: NonNullable<C["heatmap"]> }) {
  const tip = useTooltip();
  const max = Math.max(1, ...h.cells.map((c) => c.count));
  const ramp = ["var(--surface-2)", "var(--seq-100)", "var(--seq-200)", "var(--seq-300)", "var(--seq-400)", "var(--seq-500)", "var(--seq-600)"];
  const fill = (n: number) => (n === 0 ? ramp[0] : ramp[Math.min(6, 1 + Math.round((5 * n) / max))]);
  return (
    <Card title="Risk heatmap" sub="Verified risks by workstream and severity. Darker means more findings."
      table={<Table head={["Workstream", ...h.severities]} rows={h.categories.map((c) => [c, ...h.severities.map((s) => h.cells.find((x) => x.category === c && x.severity === s)?.count ?? 0)])} />}>
      <table className="heat">
        <thead><tr><th />{h.severities.map((s) => <th key={s}>{s}</th>)}</tr></thead>
        <tbody>
          {h.categories.map((c) => (
            <tr key={c}>
              <th>{c}</th>
              {h.severities.map((s) => {
                const cell = h.cells.find((x) => x.category === c && x.severity === s)!;
                return (
                  <td key={s} style={{ background: fill(cell.count), color: cell.count / max > 0.6 ? "#fff" : "var(--ink)" }}
                    onMouseMove={(e) => cell.count && tip.show(e, <><b>{c}: {s}</b>{cell.titles.map((t) => <div key={t}>• {t}</div>)}</>)} onMouseLeave={tip.hide}>
                    {cell.count}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

export function Concentration({ data, claim = 38, peer = 32 }: { data: C["concentration"]; claim?: number; peer?: number }) {
  const tip = useTooltip();
  const W = 560, H = 240, L = 40, B = 30, T = 16, R = 16;
  const x = (r: number) => L + ((W - L - R) * (r - 1)) / (data.length - 1);
  const y = (v: number) => T + (H - T - B) * (1 - v / 100);
  const path = data.map((d, i) => `${i ? "L" : "M"} ${x(d.rank)} ${y(d.cumulative_pct)}`).join(" ");
  const top10 = data.find((d) => d.rank === 10);
  return (
    <Card title="Customer concentration: cumulative share of ARR" sub={`Top 10 hold ${top10?.cumulative_pct}% of ARR. The deck claims ${claim}%; listed peers sit near ${peer}%.`}
      table={<Table head={["Rank", "Customer", "ARR (cr)", "Cumulative %"]} rows={data.map((d) => [d.rank, d.customer, d.arr_cr, d.cumulative_pct])} />}>
      <svg className="viz" viewBox={`0 0 ${W} ${H}`} width="100%">
        {[0, 25, 50, 75, 100].map((v) => <g key={v}><line className="grid" x1={L} x2={W - R} y1={y(v)} y2={y(v)} /><text className="axis" x={L - 6} y={y(v) + 4} textAnchor="end">{v}%</text></g>)}
        {data.map((d) => <text key={d.rank} className="axis" x={x(d.rank)} y={H - 10} textAnchor="middle">{d.rank}</text>)}
        <line x1={L} x2={W - R} y1={y(claim)} y2={y(claim)} stroke="var(--series-2)" strokeDasharray="5 4" />
        <text x={L + 6} y={y(claim) - 5} fontSize="11" fill="var(--ink)">Deck: top 10 = {claim}%</text>
        <line x1={L} x2={W - R} y1={y(peer)} y2={y(peer)} stroke="var(--ink-3)" strokeDasharray="2 3" />
        <text x={L + 6} y={y(peer) + 14} fontSize="11" fill="var(--ink-2)">Peer median {peer}%</text>
        <path d={path} fill="none" stroke="var(--series-1)" strokeWidth="2" />
        {data.map((d) => (
          <g key={d.rank} onMouseMove={(e) => tip.show(e, <><b>#{d.rank} {d.customer}</b><div>ARR INR {d.arr_cr} cr</div><div>Cumulative {d.cumulative_pct}%</div></>)} onMouseLeave={tip.hide}>
            <circle className="hit" cx={x(d.rank)} cy={y(d.cumulative_pct)} r="12" fill="transparent" />
            <circle cx={x(d.rank)} cy={y(d.cumulative_pct)} r={d.rank === 10 ? 6 : 4} fill="var(--series-1)" stroke="var(--surface)" strokeWidth="2" />
          </g>
        ))}
        {top10 && <text className="val" x={x(10) + 8} y={y(top10.cumulative_pct) + 16}>{top10.cumulative_pct}% at #10</text>}
      </svg>
    </Card>
  );
}

export function CohortChange({ data }: { data: C["cohort"] }) {
  const tip = useTooltip();
  const W = 560, row = 26, mid = 360, span = 180;
  const max = Math.max(...data.map((d) => Math.abs(d.yoy_change_pct)), 10);
  const x = (v: number) => mid + (span * v) / max;
  return (
    <Card title="Year-on-year ARR change, largest movers" sub="Same customers, FY25 to FY26. The deck says no top-20 customer shrank more than 5%."
      table={<Table head={["Customer", "FY25 (cr)", "FY26 (cr)", "Change %"]} rows={data.map((d) => [d.customer, d.prior_cr, d.current_cr, d.yoy_change_pct])} />}>
      <div className="legend"><span><i className="sq" style={{ background: "var(--series-2)" }} /> Contracted</span><span><i className="sq" style={{ background: "var(--series-1)" }} /> Grew</span></div>
      <svg className="viz" viewBox={`0 0 ${W} ${data.length * row + 20}`} width="100%">
        <line x1={x(-5)} x2={x(-5)} y1={0} y2={data.length * row} stroke="var(--ink-3)" strokeDasharray="3 3" />
        <text className="axis" x={x(-5) - 4} y={data.length * row + 14} textAnchor="end">deck limit −5%</text>
        <line x1={mid} x2={mid} y1={0} y2={data.length * row} stroke="var(--line-2)" />
        {data.map((d, i) => {
          const y0 = i * row + 4, v = d.yoy_change_pct;
          return (
            <g key={d.customer} onMouseMove={(e) => tip.show(e, <><b>{d.customer}</b><div>INR {d.prior_cr} cr → {d.current_cr} cr ({v}%)</div></>)} onMouseLeave={tip.hide}>
              <rect className="hit" x={0} y={y0 - 2} width={W} height={row} fill="transparent" />
              <text x={0} y={y0 + 14} fontSize="12">{d.customer}</text>
              <rect x={Math.min(mid, x(v))} y={y0 + 2} width={Math.max(Math.abs(x(v) - mid), 2)} height={row - 10} rx="3" fill={v < 0 ? "var(--series-2)" : "var(--series-1)"} />
              <text className="val" x={v < 0 ? x(v) - 4 : x(v) + 4} y={y0 + 14} textAnchor={v < 0 ? "end" : "start"}>{v > 0 ? "+" : ""}{v}%</text>
            </g>
          );
        })}
      </svg>
    </Card>
  );
}

export function Renewals({ data }: { data: C["renewals"] }) {
  const tip = useTooltip();
  const max = Math.max(...data.map((d) => d.arr_cr), 1);
  return (
    <Card title="ARR by renewal date (INR cr)" sub="Past-due renewals can leave on short notice."
      table={<Table head={["Bucket", "ARR (cr)", "Customers"]} rows={data.map((d) => [d.bucket, d.arr_cr, d.customers])} />}>
      <div className="bars-ws">
        {data.map((d) => (
          <div key={d.bucket} className="row" onMouseMove={(e) => tip.show(e, <><b>{d.bucket}</b><div>INR {d.arr_cr} cr across {d.customers} customers</div></>)} onMouseLeave={tip.hide}>
            <span>{d.bucket}</span>
            <div className="track"><div className="fill" style={{ width: `${(100 * d.arr_cr) / max}%`, background: d.bucket === "Past due" ? "var(--series-2)" : "var(--series-1)" }} /></div>
            <b>{d.arr_cr}</b>
          </div>
        ))}
      </div>
    </Card>
  );
}

export function RevenueMix({ data }: { data: C["revenue"] }) {
  const tip = useTooltip();
  const rows = data.map((q) => {
    const sub = Number(q["Subscription"] || 0);
    const total = Object.entries(q).filter(([k]) => k !== "quarter").reduce((a, [, v]) => a + Number(v), 0);
    return { quarter: String(q.quarter), sub, other: Math.round((total - sub) * 10) / 10, total };
  });
  const W = 560, H = 220, L = 44, B = 26, T = 14;
  const max = Math.max(...rows.map((r) => r.total)) * 1.1;
  const y = (v: number) => T + (H - T - B) * (1 - v / max);
  const bw = (W - L) / rows.length;
  return (
    <Card title="Quarterly revenue (INR cr)" sub="Subscription vs other revenue, from the general ledger."
      table={<Table head={["Quarter", "Subscription", "Other", "Total"]} rows={rows.map((r) => [r.quarter, r.sub, r.other, Math.round(r.total * 10) / 10])} />}>
      <div className="legend"><span><i className="sq" style={{ background: "var(--series-1)" }} /> Subscription</span><span><i className="sq" style={{ background: "var(--series-3)" }} /> Other</span></div>
      <svg className="viz" viewBox={`0 0 ${W} ${H}`} width="100%">
        {[0, 250, 500, 750].map((v) => <g key={v}><line className="grid" x1={L} x2={W} y1={y(v)} y2={y(v)} /><text className="axis" x={L - 6} y={y(v) + 4} textAnchor="end">{v}</text></g>)}
        {rows.map((r, i) => (
          <g key={r.quarter} onMouseMove={(e) => tip.show(e, <><b>{r.quarter}</b><div>Subscription {r.sub} ({Math.round((1000 * r.sub) / r.total) / 10}%)</div><div>Other {r.other}</div></>)} onMouseLeave={tip.hide}>
            <rect className="hit" x={L + i * bw} y={T} width={bw} height={H - T - B} fill="transparent" />
            <rect x={L + i * bw + bw * 0.25} y={y(r.sub)} width={bw * 0.5} height={y(0) - y(r.sub)} fill="var(--series-1)" />
            <rect x={L + i * bw + bw * 0.25} y={y(r.total)} width={bw * 0.5} height={Math.max(y(r.sub) - y(r.total) - 2, 1)} rx="3" fill="var(--series-3)" />
            <text className="val" x={L + i * bw + bw / 2} y={y(r.total) - 5} textAnchor="middle">{Math.round(r.total)}</text>
            <text className="axis" x={L + i * bw + bw / 2} y={H - 8} textAnchor="middle">{r.quarter}</text>
          </g>
        ))}
      </svg>
    </Card>
  );
}
