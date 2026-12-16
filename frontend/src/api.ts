import type { ClauseRegister } from "./components/Clauses";
import type { Interactions } from "./components/AgentInteractions";
import type { ActiveDeal, DealMap, DealSummary, Pack, AgentEvent, AuditEntry, Charts, Discrepancy, DocRow, Fact, GraphData, Override, Question, RulePack, Snapshot, TimelineEntry } from "./types";

async function j<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, { headers: { "content-type": "application/json" }, ...init });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const api = {
  deal: () => j<ActiveDeal>("/api/deal"),
  deals: () => j<DealSummary[]>("/api/deals"),
  packs: () => j<{ deal_types: Pack[]; jurisdictions: Pack[]; sectors: Pack[] }>("/api/packs"),
  dealMap: () => j<DealMap>("/api/deal-map"),
  activate: (deal: string) => j<{ deal_id: string }>(`/api/deals/${deal}/activate`, { method: "POST" }),
  createDeal: async (form: FormData) => {
    const r = await fetch("/api/deals", { method: "POST", body: form });
    if (!r.ok) throw new Error((await r.json().catch(() => ({ detail: r.statusText }))).detail);
    return r.json() as Promise<{ deal_id: string; files: string[]; map: DealMap }>;
  },
  health: () => j<{ ok: boolean; llm: boolean; model: string | null; mode: string; graph: { backend: string; neo4j_error: string | null } }>("/api/health"),
  snapshot: (deal: string, role: string) => j<Snapshot>(`/api/deals/${deal}?role=${role}`),
  charts: (deal: string) => j<Charts>(`/api/deals/${deal}/charts`),
  clauses: (deal: string) => j<ClauseRegister>(`/api/deals/${deal}/clauses`),
  interactions: (deal: string) => j<Interactions>(`/api/deals/${deal}/interactions`),
  facts: (deal: string) => j<{ facts: Fact[]; discrepancies: Discrepancy[] }>(`/api/deals/${deal}/facts`),
  questions: (deal: string) => j<Question[]>(`/api/deals/${deal}/questions`),
  audit: (deal: string) => j<{ entries: AuditEntry[]; verification: { intact: boolean; entries: number; head?: string; broken_at?: number } }>(`/api/deals/${deal}/audit`),
  graph: (deal: string, kind: "knowledge" | "context") => j<GraphData>(`/api/deals/${deal}/graph?kind=${kind}`),
  dataroom: (role: string) => j<{ documents: DocRow[]; overrides: Override[] }>(`/api/dataroom?role=${role}`),
  blocks: (file: string, role: string, page?: number) =>
    j<{ file: string; blocks: { page: number; kind: string; section: string; text: string; bbox: string }[] }>(
      `/api/dataroom/blocks?file=${encodeURIComponent(file)}&role=${role}${page ? `&page=${page}` : ""}`),
  cells: (file: string, sheet: string, range: string, role: string) =>
    j<{ cells: { address: string; value: string; formula: string | null; label: string }[] }>(
      `/api/dataroom/cells?file=${encodeURIComponent(file)}&sheet=${encodeURIComponent(sheet)}&range=${range}&role=${role}`),
  run: (deal: string, role: string) => j<{ run_id: string }>(`/api/deals/${deal}/run`, { method: "POST", body: JSON.stringify({ role }) }),
  rules: () => j<RulePack>("/api/rules"),
  timeline: (deal: string) => j<TimelineEntry[]>(`/api/deals/${deal}/timeline`),
  sellerSample: (deal: string, role: string) => j<{ run_id: string }>(`/api/deals/${deal}/seller-answers/sample`, { method: "POST", body: JSON.stringify({ role }) }),
  sellerAnswers: (deal: string, answers: { question_id: string; answer: string }[], role: string) =>
    j<{ run_id: string }>(`/api/deals/${deal}/seller-answers`, { method: "POST", body: JSON.stringify({ answers, role, sender: "Seller (typed in the UI)" }) }),
  ask: (deal: string, question: string, role: string) =>
    j<{ run_id: string }>(`/api/deals/${deal}/ask`, { method: "POST", body: JSON.stringify({ question, role }) }),
};

/** Subscribe to a run's live event stream. Returns an unsubscribe function. */
export function streamRun(runId: string, onEvent: (e: AgentEvent) => void, onEnd: () => void): () => void {
  const es = new EventSource(`/api/runs/${runId}/events`);
  es.addEventListener("agent", (m) => onEvent(JSON.parse((m as MessageEvent).data)));
  es.addEventListener("end", () => { es.close(); onEnd(); });
  es.onerror = () => { es.close(); onEnd(); };
  return () => es.close();
}
