import { AGENTS } from "../meta";

export type AgentState = { status: "idle" | "working" | "done"; detail?: string };

const W = 170, H = 52;
const POS: Record<string, [number, number]> = {
  librarian: [40, 20],
  deal_lead: [315, 20],
  financial: [40, 140],
  legal: [315, 140],
  commercial: [590, 140],
  red_team: [100, 262],
  guardrails: [345, 262],
  judge: [590, 262],
};

function Node({ id, st }: { id: string; st: AgentState }) {
  const [x, y] = POS[id];
  const a = AGENTS[id];
  const text = st.detail || a.role;
  const detail = text.length > 31 ? text.slice(0, 30) + "…" : text;
  return (
    <g className={`node ${st.status} ${id === "guardrails" || id === "judge" ? "gate" : ""}`} transform={`translate(${x},${y})`}>
      <title>{`${a.name}: ${text}`}</title>
      <rect width={W} height={H} rx="10" />
      <circle className="pulse" cx={W - 12} cy={12} r={st.status === "working" ? 5 : 0} />
      {st.status === "done" && <text x={W - 17} y={17} fontSize="12" fill="var(--good-ink)" fontWeight="800">✓</text>}
      <text className="name" x={12} y={21}>{a.name}</text>
      <text className="detail" x={12} y={39}>{detail}</text>
    </g>
  );
}

const pt = (id: string, side: "t" | "b" | "l" | "r") => {
  const [x, y] = POS[id];
  return side === "t" ? [x + W / 2, y] : side === "b" ? [x + W / 2, y + H] : side === "l" ? [x, y + H / 2] : [x + W, y + H / 2];
};

export function AgentFlow({ agents, reworkRounds, planRounds }: {
  agents: Record<string, AgentState>; reworkRounds: number; planRounds: number;
}) {
  const curve = (a: number[], b: number[], cls = "edge") => (
    <path className={cls} d={`M ${a[0]} ${a[1]} C ${a[0]} ${(a[1] + b[1]) / 2}, ${b[0]} ${(a[1] + b[1]) / 2}, ${b[0]} ${b[1]}`} markerEnd="url(#arrow)" />
  );
  const specs = ["financial", "legal", "commercial"];
  return (
    <div className="card flow">
      <h3>The analyst team, live</h3>
      <div className="sub">
        Six agents, a guardrail gate and a Judge for High findings, sharing one deal memory and two graphs. Orange dashes: Red Team rework loop
        ({reworkRounds} round{reworkRounds === 1 ? "" : "s"}). Blue dashes: Deal Lead gap loop ({planRounds} plan round{planRounds === 1 ? "" : "s"}).
      </div>
      <svg viewBox="0 0 800 330" role="img" aria-label="Agent flow diagram">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--line-2)" />
          </marker>
        </defs>
        <path className="edge" d={`M ${pt("librarian", "r")[0]} ${pt("librarian", "r")[1]} L ${pt("deal_lead", "l")[0]} ${pt("deal_lead", "l")[1]}`} markerEnd="url(#arrow)" />
        {specs.map((s) => <g key={s}>{curve(pt("deal_lead", "b"), pt(s, "t"))}</g>)}
        {specs.map((s) => <g key={s + "rt"}>{curve(pt(s, "b"), pt("red_team", "t"))}</g>)}
        <path className="edge" d={`M ${pt("red_team", "r")[0]} ${pt("red_team", "r")[1]} L ${pt("guardrails", "l")[0]} ${pt("guardrails", "l")[1]}`} markerEnd="url(#arrow)" />
        <path className="edge loop" d={`M ${POS.red_team[0]} ${POS.red_team[1] + 30} C 60 310, 20 250, ${POS.financial[0] + 30} ${POS.financial[1] + H}`} markerEnd="url(#arrow)" />
        <text className="edge-label" x="12" y="322">rework: weak evidence</text>
        <path className="edge" d={`M ${pt("guardrails", "r")[0]} ${pt("guardrails", "r")[1]} L ${pt("judge", "l")[0]} ${pt("judge", "l")[1]}`} markerEnd="url(#arrow)" />
        <path className="edge loop gap" d={`M ${POS.judge[0] + W} ${POS.judge[1] + 26} C 795 290, 795 50, ${POS.deal_lead[0] + W} ${POS.deal_lead[1] + 26}`} markerEnd="url(#arrow)" />
        <text className="edge-label" x="640" y="322">memo, or gaps → new work</text>
        <text className="edge-label" x="210" y="15">triage + knowledge graph</text>
        {Object.keys(POS).map((id) => <Node key={id} id={id} st={agents[id] || { status: "idle" }} />)}
      </svg>
    </div>
  );
}
