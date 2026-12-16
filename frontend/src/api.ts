import type { AgentEvent, Charts, Snapshot } from "./types";

async function j<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, { headers: { "content-type": "application/json" }, ...init });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const api = {
  health: () => j<{ ok: boolean; llm: boolean; model: string | null; mode: string }>("/api/health"),
  snapshot: (deal: string) => j<Snapshot>(`/api/deals/${deal}`),
  charts: (deal: string) => j<Charts>(`/api/deals/${deal}/charts`),
  run: (deal: string, mandate?: string) =>
    j<{ run_id: string }>(`/api/deals/${deal}/run`, { method: "POST", body: JSON.stringify({ mandate }) }),
  ask: (deal: string, question: string) =>
    j<{ run_id: string }>(`/api/deals/${deal}/ask`, { method: "POST", body: JSON.stringify({ question }) }),
  addMeeting: (deal: string, body: { text: string; title?: string; date?: string }) =>
    j(`/api/deals/${deal}/meetings`, { method: "POST", body: JSON.stringify(body) }),
};

/** Subscribe to a run's live event stream. Returns an unsubscribe function. */
export function streamRun(runId: string, onEvent: (e: AgentEvent) => void, onEnd: () => void): () => void {
  const es = new EventSource(`/api/runs/${runId}/events`);
  es.addEventListener("agent", (m) => onEvent(JSON.parse((m as MessageEvent).data)));
  es.addEventListener("end", () => {
    es.close();
    onEnd();
  });
  es.onerror = () => {
    es.close();
    onEnd();
  };
  return () => es.close();
}
