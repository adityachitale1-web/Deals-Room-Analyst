import type { Memo } from "../types";

/** Semicircle gauge. Bands use status colors; the label carries the meaning. */
export function ScoreGauge({ memo, running }: { memo: Memo | null; running: boolean }) {
  const score = memo?.score ?? 0;
  const r = 80, cx = 100, cy = 95;
  const pt = (v: number) => {
    const a = Math.PI * (1 - v / 100);
    return [cx + r * Math.cos(a), cy - r * Math.sin(a)];
  };
  const arc = (a: number, b: number) => {
    const [x1, y1] = pt(a), [x2, y2] = pt(b);
    return `M ${x1} ${y1} A ${r} ${r} 0 0 1 ${x2} ${y2}`;
  };
  const [nx, ny] = pt(score);
  return (
    <div className="card">
      <h3>Deal score</h3>
      <div className="sub">100 minus confidence-weighted penalties for verified risks</div>
      <svg className="gauge" viewBox="0 0 200 120" width="100%">
        <path d={arc(0, 39.5)} stroke="var(--critical)" strokeWidth="14" fill="none" />
        <path d={arc(40.5, 69.5)} stroke="var(--warning)" strokeWidth="14" fill="none" />
        <path d={arc(70.5, 100)} stroke="var(--good)" strokeWidth="14" fill="none" />
        {memo && <circle cx={nx} cy={ny} r="9" fill="var(--surface)" stroke="var(--ink)" strokeWidth="3" />}
        <text x={cx} y={cy - 10} textAnchor="middle" fontSize="34" fontWeight="800" fill="var(--ink)">
          {memo ? score : running ? "…" : "–"}
        </text>
        <text x={cx} y={cy + 12} textAnchor="middle" fontSize="10" fill="var(--ink-2)">out of 100</text>
        <text x={18} y={112} fontSize="9" fill="var(--ink-2)">0</text>
        <text x={176} y={112} fontSize="9" fill="var(--ink-2)">100</text>
      </svg>
      <div className="rec">{memo ? memo.recommendation : running ? "Team at work…" : "Run the analysis"}</div>
      <div className="rec-sub">Proceed ≥ 70 · With conditions 40–69 · Below 40: do not proceed</div>
    </div>
  );
}
