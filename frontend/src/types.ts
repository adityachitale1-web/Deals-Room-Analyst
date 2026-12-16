export type Severity = "High" | "Medium" | "Low";

export interface Evidence {
  type: "sql" | "doc" | "meeting" | "compare" | "follow_up";
  note?: string;
  sql?: string;
  columns?: string[];
  rows?: (string | number | null)[][];
  doc?: string;
  page?: number;
  quote?: string;
  meeting_no?: number;
  meeting_title?: string;
  speaker?: string;
  date?: string;
  label?: string;
  claimed?: number;
  actual?: number;
  check_id?: string;
}

export interface Finding {
  finding_id: string;
  run_id: string;
  owner: string;
  check_id: string;
  title: string;
  category: string;
  kind: "risk" | "strength" | "observation";
  severity: Severity;
  claim: string;
  so_what: string;
  metric: Record<string, unknown>;
  evidence: Evidence[];
  confidence: number;
  status: "open" | "verified" | "dropped";
  status_reason: string | null;
  rework_count: number;
}

export interface Debate {
  debate_id: string;
  run_id: string;
  round: number;
  challenger: string;
  target_owner: string;
  finding_id: string | null;
  kind: "contradiction" | "weak_evidence" | "missed_angle" | "question";
  message: string;
  evidence: Evidence[];
  outcome: string;
  created_at: string;
}

export interface WorkItem {
  item_id: string;
  owner: string;
  title: string;
  check_id: string | null;
  source: string;
  plan_round: number;
  status: string;
}

export interface TimelineEntry {
  entry_id: string;
  ts: string;
  kind: "meeting" | "question" | "answer";
  meeting_no: number | null;
  meeting_title: string | null;
  speaker: string | null;
  text: string;
  meta: Record<string, any>;
}

export interface Memo {
  markdown: string;
  score: number;
  recommendation: string;
  breakdown: Record<string, number>;
  questions: { question: string; finding_id: string | null; owner: string; severity: Severity }[];
}

export interface Deal {
  deal_id: string;
  name: string;
  target: string;
  mandate: string;
  status: string;
}

export interface AgentEvent {
  type: string;
  agent: string;
  seq?: number;
  run_id?: string;
  [k: string]: any;
}

export interface Snapshot {
  deal: Deal;
  plan: WorkItem[];
  findings: Finding[];
  debates: Debate[];
  timeline: TimelineEntry[];
  memo: Memo | null;
  intake: AgentEvent | null;
  events: AgentEvent[];
  active_run: string | null;
}

export interface Citation {
  type: "meeting" | "finding" | "doc";
  meeting_no?: number;
  meeting_title?: string;
  speaker?: string;
  quote?: string;
  date?: string;
  finding_id?: string;
  title?: string;
  severity?: Severity;
  doc?: string;
  page?: number;
}

export interface ChatTurn {
  id: string;
  question: string;
  answer?: string;
  citations?: Citation[];
  route?: string;
  owner?: string;
  pending: boolean;
  steps: string[];
}

export interface Charts {
  revenue: Record<string, string | number>[];
  concentration: { rank: number; customer: string; arr_cr: number; cumulative_pct: number }[];
  audit: Record<string, string | number>[];
  burnout: { engineer: string; avg_burnout: number; pages: number }[];
  renewals: { bucket: string; arr_cr: number; customers: number }[];
}
