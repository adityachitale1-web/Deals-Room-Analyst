import { AGENTS } from "../meta";

export type AgentState = { status: "idle" | "working" | "done"; detail?: string; count?: number };

const W = 150, H = 50;
const POS: Record<string, [number, number]> = {
  deal_lead: [385, 20],
  intake: [120, 20],
  financial: [40, 140],
  commercial: [235, 140],
  risk: [430, 140],
  people: [625, 140],
  red_team: [235, 260],
  verifier: [430, 260],
  memo_writer: [650, 20],
};

function Node({ id, st }: { id: string; st: AgentState }) {
  const [x, y] = POS[id];
  const a = AGENTS[id];
  const detail = (st.detail || a.role).slice(0, 34);
  return (
    <g className={`node ${st.status}`} transform={`translate(${x},${y})`}>
      <title>{`${a.name}: ${st.detail || a.role}`}</title>
      <rect width={W} height={H} rx="10" />
      <circle className="pulse" cx={W - 12} cy={12} r={st.status === "working" ? 5 : 0} />
      {st.status === "done" && (
        <text x={W - 16} y={17} fontSize="12" fill="var(--good-ink)" fontWeight="800">✓</text>
      )}
      <text className="name" x={12} y={21}>{a.name}</text>
      <text className="detail" x={12} y={38}>{detail}{(st.detail || "").length > 34 ? "…" : ""}</text>
    </g>
  );
}

const c = (id: string, side: "t" | "b" | "l" | "r") => {
  const [x, y] = POS[id];
  return side === "t" ? [x + W / 2, y] : side === "b" ? [x + W / 2, y + H] : side === "l" ? [x, y + H / 2] : [x + W, y + H / 2];
};

export function AgentFlow({ agents, reworkRounds, planRounds }: {
  agents: Record<string, AgentState>; reworkRounds: number; planRounds: number;
}) {
  const line = (a: number[], b: number[], cls = "edge") => (
    <path className={cls} d={`M ${a[0]} ${a[1]} C ${a[0]} ${(a[1] + b[1]) / 2}, ${b[0]} ${(a[1] + b[1]) / 2}, ${b[0]} ${b[1]}`} markerEnd="url(#arrow)" />
  );
  const specs = ["financial", "commercial", "risk", "people"];
  return (
    <div className="card flow">
      <h3>The analyst team, live</h3>
      <div className="sub">
        Nine agents sharing one deal memory. Orange dashes: Red Team rework loop ({reworkRounds} round{reworkRounds === 1 ? "" : "s"}).
        Blue dashes: Deal Lead gap loop ({planRounds} plan round{planRounds === 1 ? "" : "s"}).
      </div>
      <svg viewBox="0 0 800 330">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--line-2)" />
          </marker>
        </defs>
        {line(c("intake", "r"), c("deal_lead", "l"))}
        {specs.map((s) => <g key={s}>{line(c("deal_lead", "b"), c(s, "t"))}</g>)}
        {specs.map((s) => <g key={s + "rt"}>{line(c(s, "b"), c("red_team", "t"))}</g>)}
        {line(c("red_team", "r"), c("verifier", "l"))}
        {/* loop 1: red team -> specialists (rework) */}
        <path className="edge loop" d={`M ${POS.red_team[0]} ${POS.red_team[1] + 25} C 120 300, 40 260, ${POS.financial[0] + 30} ${POS.financial[1] + H}`} markerEnd="url(#arrow)" />
        <text className="edge-label" x="40" y="300">rework weak evidence</text>
        {/* loop 2: verifier -> deal lead (gaps) */}
        <path className="edge loop gap" d={`M ${POS.verifier[0] + W} ${POS.verifier[1] + 25} C 790 280, 790 60, ${POS.deal_lead[0] + W} ${POS.deal_lead[1] + 25}`} markerEnd="url(#arrow)" />
        <text className="edge-label" x="640" y="300">gaps → new work</text>
        {line(c("deal_lead", "r"), c("memo_writer", "l"))}
        {Object.keys(POS).map((id) => <Node key={id} id={id} st={agents[id] || { status: "idle" }} />)}
      </svg>
    </div>
  );
}
