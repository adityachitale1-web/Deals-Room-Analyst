import { useEffect, useState } from "react";
import { api } from "../api";
import type { DealMap, DealSummary, Pack } from "../types";

const CURRENCIES = ["USD", "GBP", "EUR", "AED", "SAR", "INR", "SGD"];

/** Open a sample deal, or create a new one: profile + upload any data room (files or a zip). */
export function NewDeal({ busy, onOpened }: { busy: boolean; onOpened: () => void }) {
  const [deals, setDeals] = useState<DealSummary[]>([]);
  const [packs, setPacks] = useState<{ deal_types: Pack[]; jurisdictions: Pack[]; sectors: Pack[] } | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [meetings, setMeetings] = useState<File[]>([]);
  const [f, setF] = useState({ name: "", target: "", buyer: "", deal_type: "buyout", jurisdiction: "generic", sector: "", currency: "USD", as_of: "", mandate: "" });
  const [status, setStatus] = useState<string>("");
  const [working, setWorking] = useState(false);

  const load = () => api.deals().then(setDeals).catch(() => {});
  useEffect(() => { load(); api.packs().then(setPacks).catch(() => {}); }, []);

  const open = async (id: string) => {
    setWorking(true); setStatus("Indexing the data room and mapping it…");
    try { await api.activate(id); setStatus(""); onOpened(); } catch (e) { setStatus(String(e)); }
    setWorking(false); load();
  };

  const create = async () => {
    if (!f.name.trim() || !files.length) { setStatus("Give the deal a name and add at least one file."); return; }
    const form = new FormData();
    Object.entries(f).forEach(([k, v]) => form.append(k, v));
    files.forEach((x) => form.append("files", x, x.name));
    meetings.forEach((x) => form.append("meetings", x, x.name));
    setWorking(true); setStatus(`Uploading ${files.length} file${files.length > 1 ? "s" : ""}, then the Librarian files and maps them…`);
    try {
      const r = await api.createDeal(form);
      setStatus(`Created ${r.deal_id}: ${r.files.length} documents. Review the mapping below, then press Run full review.`);
      onOpened();
    } catch (e) { setStatus(String(e)); }
    setWorking(false); load();
  };

  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const disabled = busy || working;
  return (
    <div className="grid-2 deals">
      <div className="card">
        <h3>Deals</h3>
        <div className="sub">Bundled samples and deals you have uploaded. Opening a deal indexes its data room and maps it to standard fields.</div>
        <table className="rows">
          <thead><tr><th>Deal</th><th>Type</th><th>Country</th><th>Docs</th><th /></tr></thead>
          <tbody>
            {deals.map((d) => (
              <tr key={d.deal_id}>
                <td><b>{d.name}</b><div className="muted">{d.target}{d.sample ? " · sample" : ""}</div></td>
                <td>{d.deal_type}{d.sector ? ` · ${d.sector}` : ""}</td>
                <td>{d.jurisdiction} · {d.currency}</td>
                <td className="num">{d.documents}</td>
                <td>{d.active ? <span className="tag">Open</span> : <button className="btn" disabled={disabled} onClick={() => open(d.deal_id)}>Open</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card upload">
        <h3>New deal: upload a data room</h3>
        <div className="sub">Drop in any mix of PDFs, Word files, spreadsheets (xlsx or csv) or one zip of the whole room. Folder and file names do not matter: the Librarian classifies each document and maps spreadsheet columns by their headers.</div>
        <div className="form">
          <label>Deal name<input value={f.name} onChange={set("name")} placeholder="Project Falcon" /></label>
          <label>Target company<input value={f.target} onChange={set("target")} placeholder="Falcon Software Ltd" /></label>
          <label>Investor<input value={f.buyer} onChange={set("buyer")} placeholder="Your fund" /></label>
          <label>Deal type<select value={f.deal_type} onChange={set("deal_type")}>{packs?.deal_types.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label>Country rules<select value={f.jurisdiction} onChange={set("jurisdiction")}>{packs?.jurisdictions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label>Sector<select value={f.sector} onChange={set("sector")}><option value="">General</option>{packs?.sectors.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label>Currency<select value={f.currency} onChange={set("currency")}>{CURRENCIES.map((c) => <option key={c}>{c}</option>)}</select></label>
          <label>Data as of<input type="date" value={f.as_of} onChange={set("as_of")} /></label>
          <label className="wide">Mandate (optional)<textarea rows={2} value={f.mandate} onChange={set("mandate")} placeholder="What the investment committee wants to know" /></label>
          <label className="wide drop">Data room files or a zip
            <input type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files || []))} />
            <span className="muted">{files.length ? `${files.length} selected: ${files.slice(0, 4).map((x) => x.name).join(", ")}${files.length > 4 ? "…" : ""}` : "PDF, DOCX, XLSX, CSV or ZIP"}</span>
          </label>
          <label className="wide drop">Meeting transcripts (optional)
            <input type="file" multiple accept=".md,.txt" onChange={(e) => setMeetings(Array.from(e.target.files || []))} />
            <span className="muted">{meetings.length ? `${meetings.length} selected` : "Markdown or text, one file per meeting"}</span>
          </label>
        </div>
        <div className="row-end">
          {status && <span className="muted">{status}</span>}
          <button className="btn primary" disabled={disabled} onClick={create}>{working ? "Working…" : "Create deal and map the room"}</button>
        </div>
      </div>
    </div>
  );
}

/** How the Data Room Mapper read the open deal: document types, and spreadsheet columns mapped to standard fields. */
export function DealMapPanel({ version }: { version: number }) {
  const [m, setM] = useState<DealMap | null>(null);
  useEffect(() => { api.dealMap().then(setM).catch(() => {}); }, [version]);
  if (!m) return null;
  const docs = Object.entries(m.documents);
  return (
    <div className="grid-2">
      <div className="card">
        <h3>How the Librarian read the room</h3>
        <div className="sub">{docs.length} documents, {docs.length - m.unclassified.length} classified.{m.unclassified.length ? ` Not recognised: ${m.unclassified.join(", ")}.` : ""} Checks that need a document type that is missing say “Not found in VDR” and become seller questions.</div>
        <table className="rows">
          <thead><tr><th>Document</th><th>Read as</th><th>Workstream</th></tr></thead>
          <tbody>{docs.map(([file, t]) => <tr key={file}><td>{file}</td><td>{t ? m.type_labels[t] || t : <span className="muted">unclassified</span>}</td><td>{t ? m.type_categories[t] : ""}</td></tr>)}</tbody>
        </table>
      </div>
      <div className="card">
        <h3>Spreadsheet columns mapped to standard fields</h3>
        <div className="sub">The checks read these standard fields, so any seller's headers work.{m.missing_datasets.length ? ` Not in this room: ${m.missing_datasets.map((d) => m.dataset_labels[d] || d).join(", ")}.` : ""}</div>
        {Object.entries(m.datasets).map(([ds, d]) => (
          <div key={ds} className="map-ds">
            <b>{m.dataset_labels[ds] || ds}</b> <span className="muted">from {d.file}</span>
            <table className="rows"><tbody>
              {Object.entries(d.columns).map(([field, c]) => (
                <tr key={field}><td>{field.replace(/_/g, " ")}</td><td><code>{c.column}</code>{c.year ? <span className="muted"> · FY{c.year}</span> : null}{c.scale && c.scale !== 1 ? <span className="muted"> · ×{c.scale}</span> : null}</td></tr>
              ))}
            </tbody></table>
          </div>
        ))}
      </div>
    </div>
  );
}
