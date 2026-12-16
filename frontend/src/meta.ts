export const AGENTS: Record<string, { name: string; short: string; role: string }> = {
  deal_lead: { name: "Deal Lead", short: "DL", role: "Splits questions, routes work, merges the memo" },
  librarian: { name: "Data Room Librarian", short: "LB", role: "Files, versions, gaps, knowledge graph" },
  financial: { name: "Financial & QoE", short: "FQ", role: "Statements, add-backs, debt, cohorts" },
  legal: { name: "Legal & Contract Risk", short: "LC", role: "CoC, indemnities, MFN, tax, compliance" },
  commercial: { name: "Commercial & Market", short: "CM", role: "Deck vs concentration, pipeline, market" },
  red_team: { name: "Red Team", short: "RT", role: "Tests management's claims" },
  guardrails: { name: "Guardrails", short: "GR", role: "Citations, re-runs, versions" },
};

export const SPECIALISTS = [
  { owner: "financial", category: "Financial & QoE", color: "var(--series-1)" },
  { owner: "legal", category: "Legal & Contract", color: "var(--series-2)" },
  { owner: "commercial", category: "Commercial & Market", color: "var(--series-3)" },
];

export const SEV_ICON: Record<string, string> = { High: "▲", Medium: "◆", Low: "●", Strength: "✓", Info: "i", Gap: "?", Restricted: "🔒" };

export const KIND_LABEL: Record<string, string> = {
  contradiction: "Contradiction",
  weak_evidence: "Weak evidence",
  missed_angle: "Missed angle",
  question: "IC question",
};

export const ROLES = [
  { id: "clean_team", label: "Clean team" },
  { id: "deal_team", label: "Deal team" },
];

export const fmt = (v: number | null | undefined, unit = "") =>
  v === null || v === undefined ? "–" : `${Number.isInteger(v) ? v : Number(v.toFixed(2))}${unit}`;
