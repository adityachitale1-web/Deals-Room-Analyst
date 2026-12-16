export type Severity = "High" | "Medium" | "Low";

export interface Evidence {
  type: "sql" | "doc" | "search" | "cells" | "calc" | "meeting" | "compare" | "graph" | "follow_up" | "gap" | "rule" | "seller_answer";
  note?: string;
  // rule pack and seller answers
  rule_id?: string; title?: string; pack?: string; checked_on?: string; params?: Record<string, any>; links?: string[];
  answer?: string; sender?: string;
  // documents
  file?: string;
  path?: string;
  page?: number;
  section?: string;
  bbox?: number[] | string;
  quote?: string;
  status?: string;
  version?: number;
  doc_date?: string;
  access?: string;
  // sql
  sql?: string;
  columns?: string[];
  rows?: (string | number | null)[][];
  sources?: { file: string; path: string; table: string; access: string }[];
  // cells
  sheet?: string;
  range?: string;
  cells?: { address: string; value: string; num: number | null; formula: string | null; label: string }[];
  // calc
  name?: string;
  formula?: string;
  inputs?: Record<string, unknown>;
  result?: number;
  steps?: { label: string; value: number }[];
  // meeting
  meeting_no?: number;
  meeting_title?: string;
  speaker?: string;
  date?: string;
  // compare
  label?: string;
  claimed?: number;
  actual?: number;
  unit?: string;
  claimed_by?: string;
  actual_from?: string;
  check_id?: string;
  detail?: string;
  query?: string;
}

export interface Finding {
  finding_id: string;
  run_id: string;
  owner: string;
  check_id: string;
  title: string;
  category: string;
  kind: "risk" | "strength" | "observation" | "gap" | "restricted";
  severity: Severity;
  claim: string;
  so_what: string;
  metric: Record<string, unknown>;
  evidence: Evidence[];
  confidence: number;
  status: "open" | "verified" | "withheld";
  status_reason: string | null;
  rework_count?: number;
  access?: string;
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
}

export interface WorkItem {
  item_id: string;
  run_id: string;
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
  kind: string;
  meeting_no: number | null;
  meeting_title: string | null;
  speaker: string | null;
  text: string;
  meta: Record<string, any>;
}

export interface Memo {
  run_id: string;
  markdown: string;
  score: number;
  recommendation: string;
  breakdown: Record<string, number>;
  questions: string[];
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
  triage: AgentEvent | null;
  events: AgentEvent[];
  active_run: string | null;
  role: string;
}

export interface Fact {
  fact_id: string;
  key: string;
  label: string;
  value: number;
  unit: string;
  kind: "claim" | "data";
  asserted_by: string;
  agent: string;
  source: Evidence;
}

export interface Discrepancy {
  disc_id: string;
  key: string;
  label: string;
  fact_a: string | null;
  fact_b: string | null;
  value_a: number | null;
  value_b: number | null;
  unit: string;
  delta: number | null;
  severity: Severity;
  summary: string;
  status: string;
  finding_id: string | null;
  question_id: string | null;
}

export interface Question {
  question_id: string;
  question: string;
  category: string;
  priority: Severity;
  owner: string;
  source: string;
  linked_id: string | null;
  status: string;
  answer: string | null;
}

export interface AuditEntry {
  seq: number;
  ts: string;
  run_id: string;
  agent: string;
  action: string;
  inputs: Record<string, any>;
  outputs: Record<string, any>;
  docs_read: { file: string; status?: string; version?: number }[];
  prev_hash: string;
  hash: string;
}

export interface GraphNode {
  id: string;
  label: string;
  name: string;
  props: Record<string, any>;
}
export interface GraphData {
  nodes: GraphNode[];
  edges: { source: string; target: string; rel: string }[];
  backend: string;
}

export interface DocRow {
  doc_id: string;
  path: string;
  file: string;
  folder: string;
  category: string;
  kind: string;
  family: string | null;
  version: number | null;
  status: string | null;
  status_raw: string | null;
  doc_date: string | null;
  counterparty: string | null;
  access: string;
  pages: number | null;
  duplicate_of: string | null;
  superseded_by: string | null;
  is_latest: boolean;
  visible: boolean;
}

export interface Override {
  file: string;
  sheet: string;
  cell: string;
  typed_value: number;
  expected_formula: string | null;
  expected_value: number | null;
  reason: string;
}

export interface Charts {
  currency: string;
  years: { prior: number | null; current: number | null };
  revenue: { series: { key: string; highlight: boolean }[]; rows: Record<string, string | number>[] } | null;
  concentration: { rank: number; customer: string; revenue: number; cumulative_pct: number }[];
  cohort: { customer: string; prior: number; current: number; yoy_change_pct: number }[];
  renewals: { bucket: string; revenue: number; customers: number }[];
  ebitda_bridge: null | {
    steps: { label: string; value: number; kind: string; supported?: boolean; cell: string }[];
    formula_total: number;
    typed_summary: number | null;
    diligence: { label: string; value: number }[];
    diligence_total: number | null;
  };
  heatmap?: { categories: string[]; severities: Severity[]; cells: { category: string; severity: Severity; count: number; titles: string[] }[] };
  claims_vs_reality?: { key: string; label: string; unit: string; claimed: number; actual: number; claimed_by: string; actual_from: string; severity: Severity }[];
  price_bridge?: {
    price: number; mgmt_ebitda: number; diligence_ebitda: number; implied_multiple: number; value_on_diligence_ebitda: number; gap: number;
    debt_like: { label: string; value: number; covered: string; check_id: string }[]; debt_like_total: number; basis?: string;
  } | null;
}

export interface ActiveDeal {
  deal_id: string; name: string; deal_type: string; jurisdiction: string; sector: string | null; currency: string; as_of: string;
  buyer: { name: string } | string; target: { name: string }; pack_names: { deal_type: string; jurisdiction: string; sector: string | null };
}

export interface DealSummary {
  deal_id: string; name: string; target: string; deal_type: string; jurisdiction: string; sector: string | null; currency: string;
  documents: number; sample: boolean; active: boolean; analysed: boolean;
}

export interface Pack { id: string; name: string; summary: string }

export interface DealMap {
  documents: Record<string, string | null>;
  type_labels: Record<string, string>;
  type_categories: Record<string, string>;
  dataset_labels: Record<string, string>;
  by_type: Record<string, string[]>;
  datasets: Record<string, { table: string; file?: string; columns: Record<string, { column: string; year?: number; scale?: number }>; unmapped_fields?: string[] }>;
  missing_datasets: string[];
  unclassified: string[];
}

export interface RulePack {
  deal: { deal_id: string; name: string; jurisdiction: string; currency: string; as_of: string; buyer: string; target: { name: string; short: string; description: string } };
  rules: Record<string, any> & { id: string; name: string; currency: string; checked_on: string };
}

export interface ChatTurn {
  id: string;
  question: string;
  answer?: string;
  route?: string;
  pending: boolean;
  steps: string[];
  runId?: string;
}
