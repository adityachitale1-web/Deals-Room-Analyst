export const AGENTS: Record<string, { name: string; short: string; role: string }> = {
  deal_lead: { name: "Deal Lead", short: "DL", role: "Splits questions, routes work, merges the memo" },
  librarian: { name: "Data Room Librarian", short: "LB", role: "Files, versions, gaps, knowledge graph" },
  financial: { name: "Financial & QoE", short: "FQ", role: "Add-backs, debt, debt-like items, tax" },
  legal: { name: "Legal & Contract Risk", short: "LC", role: "CoC, indemnities, licences, local regulation" },
  commercial: { name: "Commercial & Market", short: "CM", role: "CIM vs concentration, cohorts, market" },
  red_team: { name: "Red Team", short: "RT", role: "Tests the seller's claims and answers" },
  guardrails: { name: "Guardrails", short: "GR", role: "Citations, quote checks, re-runs" },
  judge: { name: "Judge", short: "JG", role: "Cross-examines High findings" },
};

export const SPECIALISTS = [
  { owner: "financial", category: "Financial & QoE", color: "var(--series-1)" },
  { owner: "legal", category: "Legal & Regulatory", color: "var(--series-2)" },
  { owner: "commercial", category: "Commercial & Market", color: "var(--series-3)" },
];

export const SEV_ICON: Record<string, string> = { High: "▲", Medium: "◆", Low: "●", Strength: "✓", Info: "i", Gap: "?", Restricted: "🔒" };

export const KIND_LABEL: Record<string, string> = {
  contradiction: "Contradiction",
  weak_evidence: "Weak evidence",
  missed_angle: "Missed angle",
  judge: "Judge",
  question: "IC question",
};

export const ROLES = [
  { id: "clean_team", label: "Clean team" },
  { id: "deal_team", label: "Deal team" },
];

export const fmt = (v: number | null | undefined, unit = "") => {
  if (v === null || v === undefined) return "–";
  const n = Number.isInteger(v) ? v : Number(v.toFixed(2));
  const m = /^([A-Z]{3}) ?m$/.exec(unit.trim());
  return m ? `${m[1]} ${n}m` : `${n}${unit}`;
};
