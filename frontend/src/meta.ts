export const AGENTS: Record<string, { name: string; short: string; role: string }> = {
  deal_lead: { name: "Deal Lead", short: "DL", role: "Plans, assigns, decides" },
  intake: { name: "Intake Analyst", short: "IN", role: "Maps the data room" },
  financial: { name: "Financial Analyst", short: "FI", role: "Revenue quality, margins, costs" },
  commercial: { name: "Commercial Analyst", short: "CO", role: "Customers, churn, contracts" },
  risk: { name: "Risk & Compliance", short: "RC", role: "Audit, security, vendors, privacy" },
  people: { name: "People & Ops", short: "PO", role: "Key people, burnout, attrition" },
  red_team: { name: "Red Team", short: "RT", role: "Challenges every finding" },
  verifier: { name: "Verifier", short: "VE", role: "Re-runs evidence, keeps or drops" },
  memo_writer: { name: "Memo Writer", short: "MW", role: "IC memo, score, questions" },
};

export const WORKSTREAMS = [
  { owner: "financial", category: "Financial", color: "var(--series-1)" },
  { owner: "commercial", category: "Commercial", color: "var(--series-2)" },
  { owner: "risk", category: "Risk & Compliance", color: "var(--series-3)" },
  { owner: "people", category: "People & Operations", color: "var(--series-4)" },
];

export const SEV_ICON: Record<string, string> = { High: "▲", Medium: "◆", Low: "●", Strength: "✓", Info: "i" };

export const KIND_LABEL: Record<string, string> = {
  contradiction: "Contradiction",
  weak_evidence: "Weak evidence",
  missed_angle: "Missed angle",
  question: "IC question",
};
