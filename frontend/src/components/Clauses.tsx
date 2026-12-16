import { useEffect, useState } from "react";
import { api } from "../api";

type Clause = { file: string; counterparty: string | null; clause: string; effect: string | null; detail: string | null;
  page: number | null; quote: string; verified: boolean; check: string; extracted_by: string };
export type ClauseRegister = { method: string | null; contracts: number; clauses: Clause[] };

/** Contract clauses the Legal agent extracted into the knowledge graph, each with a checked quote. */
export function ClauseTable({ deal, version }: { deal: string; version: number }) {
  const [r, setR] = useState<ClauseRegister | null>(null);
  useEffect(() => { api.clauses(deal).then(setR).catch(() => setR(null)); }, [deal, version]);
  if (!r || !r.clauses.length) return null;
  const ok = r.clauses.filter((c) => c.verified).length;
  return (
    <div className="card">
      <h3>Contract clauses in the knowledge graph</h3>
      <div className="muted small">
        {ok} verified clauses from {r.contracts} contracts, extracted by {r.method === "model" ? "the model (patterns fill gaps)" : "sentence patterns (add a model key for full extraction)"}.
        Clauses whose quote does not match the source are kept out of the graph.
      </div>
      <div style={{ overflowX: "auto", marginTop: 8 }}>
        <table className="rows">
          <thead><tr><th>Contract</th><th>Clause</th><th>Effect</th><th>Page</th><th>Quote</th><th>Check</th></tr></thead>
          <tbody>
            {r.clauses.map((c, i) => (
              <tr key={i}>
                <td>{c.counterparty || c.file}<div className="muted small">{c.file}</div></td>
                <td>{c.clause}</td><td>{c.effect || c.detail || ""}</td><td>{c.page ?? ""}</td>
                <td className="small">“{c.quote.slice(0, 220)}{c.quote.length > 220 ? "…" : ""}”</td>
                <td>{c.verified ? "✓ verified" : `✕ ${c.check}`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
