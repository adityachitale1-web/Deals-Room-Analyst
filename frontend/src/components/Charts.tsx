import { useState, type ReactNode } from "react";
import { fmt } from "../meta";
import type { Charts as C } from "../types";
import { useTooltip } from "./Tooltip";

let CUR = "USD";
/** The deal currency, set once per deal by the dashboard. */
export const setCurrency = (c: string) => { CUR = c || "USD"; };
const cur = () => CUR;
const niceTicks = (lo: number, hi: number, n = 5) => {
  const step0 = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(step0 || 1)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((m) => m >= step0) || step0;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(Math.round(v * 100) / 100);
  return out;
};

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
export function EbitdaBridge({ b }: { b: NonNullable<C["ebitda_bridge"]> }) {
  const tip = useTooltip();
  const disallowed = b.steps.filter((s) => s.kind === "addback" && !s.supported).reduce((a, s) => a + s.value, 0);
  type Bar = { label: string; from: number; to: number; kind: "total" | "up" | "flag" | "down"; note: string };
  const bars: Bar[] = [];
  let run = 0;
  for (const s of b.steps) {
    if (s.kind === "start") { bars.push({ label: "Reported", from: 0, to: s.value, kind: "total", note: `Reported EBITDA (${s.cell})` }); run = s.value; continue; }
    bars.push({ label: s.label.split(" (")[0], from: run, to: run + s.value, kind: s.supported ? "up" : "flag", note: `${s.supported ? "Supported" : "Unsupported or recurring"} (${s.cell})` });
    run += s.value;
  }
  bars.push({ label: "Mgmt formula", from: 0, to: b.formula_total, kind: "total", note: "Total the workbook's own formulas give" });
  if (b.diligence_total !== null) {
    let cur = b.formula_total - disallowed;
    bars.push({ label: "Drop disallowed", from: b.formula_total, to: cur, kind: "down", note: "Add-backs with no support, that recur, or that are forward-looking" });
    for (const d of b.diligence) { bars.push({ label: d.label, from: cur, to: cur + d.value, kind: "down", note: "Diligence adjustment" }); cur += d.value; }
    bars.push({ label: "Diligence view", from: 0, to: b.diligence_total, kind: "total", note: "Diligence-adjusted EBITDA" });
  }
  const W = 680, H = 270, L = 44, B = 74, T = 24;
  const ref = b.typed_summary ?? b.formula_total;
  const vals = bars.flatMap((r) => [r.from, r.to]).filter((v) => v > 0);
  const lo0 = Math.min(...vals, ref) * 0.85, hi = Math.max(...vals, ref) * 1.06;
  const ticks = niceTicks(lo0, hi);
  const lo = ticks[0] ?? 0;
  const y = (v: number) => T + (H - T - B) * (1 - (Math.max(v, lo) - lo) / (hi - lo));
  const bw = (W - L) / bars.length;
  const color = { total: "var(--seq-500)", up: "var(--series-1)", flag: "var(--series-2)", down: "var(--ink-3)" };
  return (
    <Card title={`EBITDA bridge: reported to diligence-adjusted (${cur()} m)`}
      sub={`${b.typed_summary != null ? `The summary types ${b.typed_summary}; the workbook's own formulas give ${b.formula_total}. ` : ""}Orange add-backs have no support, recur, or are forward-looking. Axis starts at ${lo}.`}
      table={<Table head={["Step", "From", "To", "Note"]} rows={bars.map((r) => [r.label, fmt(r.from), fmt(r.to), r.note])} />}>
      <div className="legend"><span><i className="sq" style={{ background: "var(--series-1)" }} /> Supported add-back</span><span><i className="sq" style={{ background: "var(--series-2)" }} /> Unsupported or recurring</span><span><i className="sq" style={{ background: "var(--ink-3)" }} /> Diligence adjustment</span><span><i className="dash" /> Typed in summary / CIM</span></div>
      <svg className="viz" viewBox={`0 0 ${W} ${H}`} width="100%">
        {ticks.map((v) => <g key={v}><line className="grid" x1={L} x2={W} y1={y(v)} y2={y(v)} /><text className="axis" x={L - 6} y={y(v) + 4} textAnchor="end">{v}</text></g>)}
        {bars.map((r, i) => {
          const top = y(Math.max(r.from, r.to)), bot = y(Math.min(r.from, r.to));
          return (
            <g key={i} onMouseMove={(e) => tip.show(e, <><b>{r.label}</b><div>{fmt(r.from)} → {fmt(r.to)} ({r.to - r.from >= 0 ? "+" : ""}{fmt(r.to - r.from)})</div><div>{r.note}</div></>)} onMouseLeave={tip.hide}>
              <rect className="hit" x={L + i * bw} y={T} width={bw} height={H - T - B} fill="transparent" />
              <rect x={L + i * bw + 4} y={top} width={bw - 8} height={Math.max(bot - top, 2)} rx="3" fill={color[r.kind]} />
              <text className="val" x={L + i * bw + bw / 2} y={top - 5} textAnchor="middle">{r.kind === "total" ? fmt(r.to) : `${r.to - r.from > 0 ? "+" : ""}${fmt(r.to - r.from)}`}</text>
              <text className="axis" x={L + i * bw + bw / 2} y={H - B + 14} textAnchor="end" transform={`rotate(-35 ${L + i * bw + bw / 2} ${H - B + 14})`}>{r.label.length > 20 ? r.label.slice(0, 19) + "…" : r.label}</text>
            </g>
          );
        })}
        {b.typed_summary != null && <>
          <line x1={L} x2={W} y1={y(b.typed_summary)} y2={y(b.typed_summary)} stroke="var(--critical)" strokeDasharray="5 4" strokeWidth="1.5" />
          <text x={L + 4} y={y(b.typed_summary) - 5} fontSize="11" fill="var(--ink)">⚠ Typed in summary: {b.typed_summary}</text></>}
      </svg>
    </Card>
  );
}


/** What the findings do to the price: SPA offer vs the same multiple on diligence EBITDA, then debt-like items. */
export function PriceBridge({ p }: { p: NonNullable<C["price_bridge"]> }) {
  const tip = useTooltip();
  const rows = [
    { label: p.basis === "ARR" ? "Latest draft price (pre-money)" : "Latest draft price (enterprise value)", v: p.price, note: `${p.implied_multiple}x the seller's ${p.basis || "EBITDA"} of ${p.mgmt_ebitda}`, kind: "offer" },
    { label: `Same multiple on diligence ${p.basis || "EBITDA"}`, v: p.value_on_diligence_ebitda, note: `${p.implied_multiple}x diligence ${p.basis || "EBITDA"} of ${p.diligence_ebitda}`, kind: "value" },
  ];
  const W = 680, L = 250, R = 70, row = 34;
  const max = p.price * 1.05;
  const x = (v: number) => L + ((W - L - R) * v) / max;
  const dmax = Math.max(...p.debt_like.map((d) => d.value), 1);
  return (
    <Card title={`Price implications (${cur()} m)`}
      sub={`At the multiple the latest draft implies, what survives diligence is worth ${cur()} ${Math.round(p.gap)}m less. Debt-like items then come off the equity cheque.`}
      table={<Table head={["Item", `${cur()} m`, "Note"]} rows={[...rows.map((r) => [r.label, r.v, r.note]), ["Gap", p.gap, `Offer minus value on diligence ${p.basis || "EBITDA"}`],
        ...p.debt_like.map((d) => [d.label, d.value, d.covered])]} />}>
      <svg className="viz" viewBox={`0 0 ${W} ${rows.length * row + 18 + p.debt_like.length * 26 + 30}`} width="100%">
        {rows.map((r, i) => (
          <g key={r.label} onMouseMove={(e) => tip.show(e, <><b>{r.label}</b><div>{cur()} {fmt(r.v)}m</div><div>{r.note}</div></>)} onMouseLeave={tip.hide}>
            <rect className="hit" x={0} y={i * row} width={W} height={row} fill="transparent" />
            <text x={0} y={i * row + 21} fontSize="12">{r.label}</text>
            <rect x={L} y={i * row + 7} width={x(r.v) - L} height={row - 14} rx="4" fill={r.kind === "offer" ? "var(--series-2)" : "var(--series-1)"} />
            <text className="val" x={x(r.v) + 6} y={i * row + 21}>{Math.round(r.v)}</text>
          </g>
        ))}
        {p.debt_like.length > 0 && <text x={0} y={rows.length * row + 26} fontSize="12" fontWeight="600">Debt-like items and exposures (separate scale)</text>}
        {p.debt_like.map((d, i) => {
          const yy = rows.length * row + 36 + i * 26;
          const w = ((W - L - R) * d.value) / dmax;
          return (
            <g key={d.label} onMouseMove={(e) => tip.show(e, <><b>{d.label}</b><div>{cur()} {fmt(d.value)}m</div><div>{d.covered}</div></>)} onMouseLeave={tip.hide}>
              <rect className="hit" x={0} y={yy - 4} width={W} height={26} fill="transparent" />
              <text x={0} y={yy + 12} fontSize="11.5">{d.label.length > 38 ? d.label.slice(0, 37) + "…" : d.label}</text>
              <rect x={L} y={yy + 2} width={Math.max(w, 2)} height={14} rx="3" fill={d.covered.startsWith("not") ? "var(--critical)" : "var(--ink-3)"} />
              <text className="val" x={L + w + 6} y={yy + 13}>{fmt(d.value)}</text>
            </g>
          );
        })}
      </svg>
      {p.debt_like.length > 0 && <div className="legend"><span><i className="sq" style={{ background: "var(--ink-3)" }} /> Covered in the latest draft (debt or indemnity)</span><span><i className="sq" style={{ background: "var(--critical)" }} /> Not covered</span></div>}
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

export function Concentration({ data, claim, peer, year }: { data: C["concentration"]; claim?: number | null; peer?: number | null; year?: number | null }) {
  const tip = useTooltip();
  const W = 560, H = 240, L = 40, B = 30, T = 16, R = 16;
  const x = (r: number) => L + ((W - L - R) * (r - 1)) / (data.length - 1);
  const y = (v: number) => T + (H - T - B) * (1 - v / 100);
  const path = data.map((d, i) => `${i ? "L" : "M"} ${x(d.rank)} ${y(d.cumulative_pct)}`).join(" ");
  const top10 = data.find((d) => d.rank === 10);
  return (
    <Card title="Customer concentration: cumulative share of revenue" sub={`Top 10 hold ${top10?.cumulative_pct}% of ${year ? `FY${year} ` : ""}revenue.${claim != null ? ` The seller claims ${claim}%.` : ""}${peer != null ? ` Peers sit near ${peer}%.` : ""}`}
      table={<Table head={["Rank", "Customer", `Revenue (${cur()} m)`, "Cumulative %"]} rows={data.map((d) => [d.rank, d.customer, d.revenue, d.cumulative_pct])} />}>
      <svg className="viz" viewBox={`0 0 ${W} ${H}`} width="100%">
        {[0, 25, 50, 75, 100].map((v) => <g key={v}><line className="grid" x1={L} x2={W - R} y1={y(v)} y2={y(v)} /><text className="axis" x={L - 6} y={y(v) + 4} textAnchor="end">{v}%</text></g>)}
        {data.map((d) => <text key={d.rank} className="axis" x={x(d.rank)} y={H - 10} textAnchor="middle">{d.rank}</text>)}
        {claim != null && <><line x1={L} x2={W - R} y1={y(claim)} y2={y(claim)} stroke="var(--series-2)" strokeDasharray="5 4" />
        <text x={L + 6} y={y(claim) - 5} fontSize="11" fill="var(--ink)">Seller's claim: top 10 = {claim}%</text></>}
        {peer != null && <><line x1={L} x2={W - R} y1={y(peer)} y2={y(peer)} stroke="var(--ink-3)" strokeDasharray="2 3" />
        <text x={L + 6} y={y(peer) + 14} fontSize="11" fill="var(--ink-2)">Peer median {peer}%</text></>}
        <path d={path} fill="none" stroke="var(--series-1)" strokeWidth="2" />
        {data.map((d) => (
          <g key={d.rank} onMouseMove={(e) => tip.show(e, <><b>#{d.rank} {d.customer}</b><div>Revenue {cur()} {d.revenue}m</div><div>Cumulative {d.cumulative_pct}%</div></>)} onMouseLeave={tip.hide}>
            <circle className="hit" cx={x(d.rank)} cy={y(d.cumulative_pct)} r="12" fill="transparent" />
            <circle cx={x(d.rank)} cy={y(d.cumulative_pct)} r={d.rank === 10 ? 6 : 4} fill="var(--series-1)" stroke="var(--surface)" strokeWidth="2" />
          </g>
        ))}
        {top10 && <text className="val" x={x(10) + 8} y={y(top10.cumulative_pct) + 16}>{top10.cumulative_pct}% at #10</text>}
      </svg>
    </Card>
  );
}

export function CohortChange({ data, years, limit }: { data: C["cohort"]; years?: C["years"]; limit?: number | null }) {
  const py = years?.prior ? `FY${years.prior}` : "Prior year", cy = years?.current ? `FY${years.current}` : "Current year";
  const tip = useTooltip();
  const W = 560, row = 26, mid = 360, span = 180;
  const max = Math.max(...data.map((d) => Math.abs(d.yoy_change_pct)), 10);
  const x = (v: number) => mid + (span * v) / max;
  return (
    <Card title="Year-on-year revenue change, top-20 customers" sub={`Same customers, ${py} to ${cy}.${limit != null ? ` The seller says no top-20 customer fell by more than ${limit}%.` : ""}`}
      table={<Table head={["Customer", `${py} (${cur()} m)`, `${cy} (${cur()} m)`, "Change %"]} rows={data.map((d) => [d.customer, d.prior, d.current, d.yoy_change_pct])} />}>
      <div className="legend"><span><i className="sq" style={{ background: "var(--series-2)" }} /> Contracted</span><span><i className="sq" style={{ background: "var(--series-1)" }} /> Grew</span></div>
      <svg className="viz" viewBox={`0 0 ${W} ${data.length * row + 20}`} width="100%">
        {limit != null && <><line x1={x(-limit)} x2={x(-limit)} y1={0} y2={data.length * row} stroke="var(--ink-3)" strokeDasharray="3 3" />
        <text className="axis" x={x(-limit) - 4} y={data.length * row + 14} textAnchor="end">Seller's limit −{limit}%</text></>}
        <line x1={mid} x2={mid} y1={0} y2={data.length * row} stroke="var(--line-2)" />
        {data.map((d, i) => {
          const y0 = i * row + 4, v = d.yoy_change_pct;
          return (
            <g key={d.customer} onMouseMove={(e) => tip.show(e, <><b>{d.customer}</b><div>{cur()} {d.prior}m → {d.current}m ({v}%)</div></>)} onMouseLeave={tip.hide}>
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
  const max = Math.max(...data.map((d) => d.revenue), 1);
  return (
    <Card title={`Revenue by contract end date (${cur()} m)`} sub="Customers past their end date may be trading on expired paper."
      table={<Table head={["Bucket", `Revenue (${cur()} m)`, "Customers"]} rows={data.map((d) => [d.bucket, d.revenue, d.customers])} />}>
      <div className="bars-ws">
        {data.map((d) => (
          <div key={d.bucket} className="row" onMouseMove={(e) => tip.show(e, <><b>{d.bucket}</b><div>{cur()} {d.revenue}m across {d.customers} customers</div></>)} onMouseLeave={tip.hide}>
            <span>{d.bucket}</span>
            <div className="track"><div className="fill" style={{ width: `${(100 * d.revenue) / max}%`, background: d.bucket === "Past due" ? "var(--series-2)" : "var(--series-1)" }} /></div>
            <b>{d.revenue}</b>
          </div>
        ))}
      </div>
    </Card>
  );
}

const SERIES = ["var(--series-1)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)"];

/** Monthly revenue by channel from the ledger. Orange (if any) is revenue the jurisdiction rules flag. */
export function RevenueMix({ data }: { data: NonNullable<C["revenue"]> }) {
  const tip = useTooltip();
  let k = 0;
  const CHANNELS = data.series.map((s) => ({ key: s.key, color: s.highlight ? "var(--series-2)" : SERIES[k++ % SERIES.length] }));
  const rows = data.rows.map((m) => ({ month: String(m.month), vals: CHANNELS.map((c) => Number(m[c.key] || 0)) }));
  const W = 600, H = 230, L = 40, B = 26, T = 14;
  const max = Math.max(...rows.map((r) => r.vals.reduce((a, b) => a + b, 0))) * 1.1;
  const y = (v: number) => T + (H - T - B) * (1 - v / max);
  const bw = (W - L) / rows.length;
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return (
    <Card title={`Monthly revenue by channel (${cur()} m)`} sub={data.series.some((s) => s.highlight) ? "Orange: mainland customers invoiced by the free zone entity, which the local rules flag." : "Revenue by month and channel, from the general ledger."}
      table={<Table head={["Month", ...CHANNELS.map((c) => c.key), "Total"]} rows={rows.map((r) => [r.month, ...r.vals.map((v) => Math.round(v * 10) / 10), Math.round(r.vals.reduce((a, b) => a + b, 0) * 10) / 10])} />}>
      <div className="legend">{CHANNELS.map((c) => <span key={c.key}><i className="sq" style={{ background: c.color }} /> {c.key}</span>)}</div>
      <svg className="viz" viewBox={`0 0 ${W} ${H}`} width="100%">
        {niceTicks(0, max / 1.1, 4).map((v) => <g key={v}><line className="grid" x1={L} x2={W} y1={y(v)} y2={y(v)} /><text className="axis" x={L - 6} y={y(v) + 4} textAnchor="end">{v}</text></g>)}
        {rows.map((r, i) => {
          let acc = 0;
          const total = r.vals.reduce((a, b) => a + b, 0);
          return (
            <g key={r.month} onMouseMove={(e) => tip.show(e, <><b>{r.month}</b>{CHANNELS.map((c, j) => <div key={c.key}>{c.key}: {fmt(Math.round(r.vals[j] * 10) / 10)}</div>)}</>)} onMouseLeave={tip.hide}>
              <rect className="hit" x={L + i * bw} y={T} width={bw} height={H - T - B} fill="transparent" />
              {r.vals.map((v, j) => {
                const y0 = y(acc), y1 = y(acc + v);
                acc += v;
                return <rect key={j} x={L + i * bw + bw * 0.18} y={y1} width={bw * 0.64} height={Math.max(y0 - y1 - 2, 1)} rx={j === r.vals.length - 1 ? 3 : 0} fill={CHANNELS[j].color} />;
              })}
              <text className="val" x={L + i * bw + bw / 2} y={y(total) - 5} textAnchor="middle">{Math.round(total)}</text>
              <text className="axis" x={L + i * bw + bw / 2} y={H - 8} textAnchor="middle">{MON[Number(r.month.slice(5)) - 1]}</text>
            </g>
          );
        })}
      </svg>
    </Card>
  );
}
