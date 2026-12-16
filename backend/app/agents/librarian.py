"""Data Room Librarian / Triage agent.

Before any specialist starts, the Librarian:
  1. runs the Data Room Mapper: gives every upload a standard document type
     and category, and maps every spreadsheet onto standard fields,
  2. checks the room against a standard due-diligence request list,
     including a signed contract for each of the top 10 customers,
  3. finds duplicate files and superseded drafts (a "final" SPA vs a later
     redline) and says which version the team will rely on,
  4. lists hardcoded overrides found by the formula-aware spreadsheet reader,
  5. builds the base of the knowledge graph: the company, its documents,
     top customers, account managers, contracts and who is party to them.

Missing items go straight into the Q&A tracker as requests to the seller.
"""
from __future__ import annotations

import re

from app.agents.context import emit, pace
from app.agents.toolbelt import ToolBelt, doc_node, records
from app.graphdb.store import get_graph
from app.memory.store import get_memory
from app.rules import company as company_name, deal, rules
from app.tools.cells import overrides
from app.vdr.ingest import connect
from app.vdr.mapper import has, load_map

AGENT = "librarian"



def request_list() -> list[tuple[str, str, object]]:
    """The deal type's standard request list plus what the jurisdiction and sector packs add."""
    return [tuple(x) for x in deal()["request_list"]]


CONTRACT_TYPES = {"customer_contract": "customer", "supplier_contract": "supplier", "lease": "lease",
                  "debt_agreement": "debt", "shareholder_loan": "debt", "employment_agreement": "employment",
                  "spa": "transaction", "nda": "transaction", "licence": "licence"}


def _documents() -> list[dict]:
    with connect() as con:
        cur = con.execute("SELECT * FROM documents ORDER BY folder, path")
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _norm(name: str | None) -> str:
    return re.sub(r"\b(llc|l\.?l\.?c|ltd|limited|plc|inc|fze|fzco|gmbh|pjsc|psc|co|company|group|holdings?)\b|[^a-z0-9 ]", "",
                  (name or "").lower()).strip()


def _same_party(a: str | None, b: str | None) -> bool:
    x, y = _norm(a), _norm(b)
    return bool(x and y) and (x == y or x in y or y in x)


def run_librarian(deal_id: str, run_id: str, ask: bool = True) -> dict:
    mem, g = get_memory(), get_graph()
    emit("agent_status", AGENT, status="working", detail="Classifying uploads and checking the request list")
    with ToolBelt(deal_id, run_id, AGENT) as belt:
        docs = _documents()
        belt._log("inventory", {"source": "vdr.documents"}, {"documents": len(docs)}, [])
        top = []
        if has("customers", "customer", "revenue_current"):
            am = "account_manager" if has("customers", "account_manager") else "NULL"
            be = "billing_entity" if has("customers", "billing_entity") else "NULL"
            top = records(f"""SELECT customer AS customer_name, revenue_current AS revenue, {am} AS account_manager,
                             {be} AS billing_entity, ROW_NUMBER() OVER (ORDER BY revenue_current DESC) AS rev_rank,
                             ROUND(100*revenue_current/SUM(revenue_current) OVER (),2) AS rev_pct
                             FROM std_customers WHERE revenue_current IS NOT NULL QUALIFY rev_rank <= 20 ORDER BY rev_rank""")
        dmap = load_map()
    pace()

    # 1. Folders
    folders: dict[str, list[dict]] = {}
    for d in docs:
        folders.setdefault(d["category"], []).append(d)

    # 2. Request list
    msa_parties = [d["counterparty"] or d["title"] or d["file"] for d in docs if d["doc_type"] == "customer_contract"]
    top10 = [c for c in top if c["rev_rank"] <= 10]
    missing_msas = [c["customer_name"] for c in top10 if not any(_same_party(c["customer_name"], p) for p in msa_parties)]
    spas = [d for d in docs if d["doc_type"] == "spa" and not d["duplicate_of"]]
    executed_spa = any(d["status"] == "executed" for d in spas)
    checklist = []
    for item, folder, types in request_list():
        if types == "top10_contracts":
            if not top10:
                ok, note = False, "No customer list with revenue, so the top 10 cannot be checked"
            else:
                ok = not missing_msas
                note = (f"{len(top10) - len(missing_msas)} of {len(top10)} found; missing: {', '.join(missing_msas)}"
                        if missing_msas else f"All {len(top10)} found")
        elif types == "executed_spa":
            ok = executed_spa
            drafts = [f"{d['file']} ({d['status_raw'] or d['status']})" for d in spas]
            note = ("Only drafts: " + ", ".join(drafts)) if drafts and not ok else "Executed version present" if ok else "Not found in VDR"
        else:
            hits = [d["file"] for d in docs if d["doc_type"] in (types or [])]
            ok, note = bool(hits), ", ".join(hits[:3]) + (f" and {len(hits) - 3} more" if len(hits) > 3 else "") if hits else "Not found in VDR"
        checklist.append({"item": item, "folder": folder, "present": ok, "note": note})
    missing = [c for c in checklist if not c["present"]]

    # 3. Versions and duplicates
    by_id = {d["doc_id"]: d for d in docs}
    versions = []
    for fam in sorted({d["family"] for d in docs if d["family"] and d["version"] is not None}):
        chain = sorted([d for d in docs if d["family"] == fam and d["version"] is not None], key=lambda d: d["version"])
        if len(chain) < 2:
            continue
        latest = next((d for d in chain if d["is_latest"]), chain[-1])
        versions.append({"family": fam, "files": [{"file": d["file"], "version": d["version"], "status": d["status_raw"],
                                                   "date": str(d["doc_date"] or ""), "latest": d["is_latest"]} for d in chain],
                         "relied_on": latest["file"], "executed": any(d["status"] == "executed" for d in chain)})
    duplicates = [{"file": d["file"], "duplicate_of": by_id[d["duplicate_of"]]["file"]} for d in docs if d["duplicate_of"]]

    # 4. Formula-aware: hardcoded overrides
    ovs = overrides()
    restricted = {a: sum(1 for d in docs if d["access"] == a) for a in ("clean_team", "hr_restricted")}

    # 5. Knowledge graph base
    company = g.node(deal_id, "Company", "target", name=company_name(), role="target", jurisdiction=rules()["name"])
    doc_uid = {}
    for d in docs:
        uid = doc_node(deal_id, d["file"], d["path"], folder=d["folder"], category=d["category"], status=d["status"] or "",
                       version=d["version"] or 0, access=d["access"], doc_date=str(d["doc_date"] or ""),
                       is_latest=bool(d["is_latest"]))
        doc_uid[d["doc_id"]] = uid
        g.edge(company, "HAS_DOCUMENT", uid)
    for d in docs:
        if d["superseded_by"]:
            g.edge(doc_uid[d["superseded_by"]], "SUPERSEDES", doc_uid[d["doc_id"]])
        if d["duplicate_of"]:
            g.edge(doc_uid[d["doc_id"]], "DUPLICATE_OF", doc_uid[d["duplicate_of"]])
    cust_uid = {}
    for c in top:
        uid = g.node(deal_id, "Customer", c["customer_name"], name=c["customer_name"], rev_rank=c["rev_rank"],
                     rev_pct=c["rev_pct"], revenue_m=c["revenue"], billed_by=c["billing_entity"] or "")
        cust_uid[c["customer_name"]] = uid
        g.edge(company, "SERVES", uid)
        if c["billing_entity"]:
            ent = g.node(deal_id, "Entity", c["billing_entity"], name=c["billing_entity"],
                         kind="free zone" if re.search(r"\bfz(e|co|-?llc)\b|free ?zone", c["billing_entity"], re.I) else "onshore")
            g.edge(company, "OWNS", ent)
            g.edge(ent, "BILLS", uid)
        am = c["account_manager"]
        if am:
            p = g.node(deal_id, "Person", am, name=am, role="Account manager")
            g.edge(p, "MANAGES", uid)
    contracts = 0
    for d in docs:
        ctype = CONTRACT_TYPES.get(d["doc_type"] or "")
        if not ctype or d["duplicate_of"]:
            continue
        k = g.node(deal_id, "Contract", d["file"], name=d["title"] or d["file"], contract_type=ctype,
                   status=d["status"] or "", file=d["file"])
        g.edge(k, "DOCUMENTED_IN", doc_uid[d["doc_id"]])
        g.edge(company, "PARTY_TO", k)
        contracts += 1
        party = d["counterparty"]
        if ctype == "employment":
            if party:
                g.edge(g.node(deal_id, "Person", party, name=party, role="Executive"), "PARTY_TO", k)
            continue
        match = next((cname for cname in cust_uid if _same_party(cname, party)), None) if party else None
        if match:
            g.edge(cust_uid[match], "PARTY_TO", k)
        elif party:
            g.edge(g.node(deal_id, "Counterparty", party, name=party, kind=ctype), "PARTY_TO", k)
    for c in missing_msas:
        g.edge(cust_uid[c], "MISSING_DOCUMENT", g.node(deal_id, "Gap", f"msa:{c}", name=f"No signed MSA for {c}"))
    g.flush()

    # Q&A tracker: ask the seller for everything missing.
    for c in (missing if ask else []):
        q = (f"Please upload the signed customer agreements for {', '.join(missing_msas)} (top 10 customers)."
             if c["item"].startswith("Signed contracts") else
             f"Please confirm whether an executed transaction agreement exists; the room holds only drafts ({c['note'].replace('Only drafts: ', '')})."
             if c["item"].startswith("Share purchase") and c["note"].startswith("Only drafts") else f"Please add to the data room: {c['item']}.")
        mem.add_question(deal_id, run_id, {"question": q, "category": "Missing document", "priority":
                                           "High" if c["item"].startswith("Signed contracts") else "Medium",
                                           "owner": AGENT, "source": "librarian", "linked_id": c["item"]})

    result = {
        "documents": len(docs),
        "folders": [{"category": k, "count": len(v), "files": [{"file": d["file"], "path": d["path"], "kind": d["kind"],
                                                                   "status": d["status"], "access": d["access"],
                                                                   "pages": d["pages"]} for d in v]}
                    for k, v in folders.items()],
        "checklist": checklist,
        "missing": [c["item"] for c in missing],
        "missing_msas": missing_msas,
        "coverage_pct": round(100 * (len(checklist) - len(missing)) / len(checklist)),
        "versions": versions,
        "duplicates": duplicates,
        "overrides": [{k: o[k] for k in ("file", "sheet", "cell", "typed_value", "expected_formula", "expected_value", "reason")}
                      for o in ovs],
        "restricted": restricted,
        "graph": {"customers": len(top), "contracts": contracts},
        "mapping": {"classified": sum(1 for d in docs if d["doc_type"]), "unclassified": dmap.get("unclassified", []),
                    "datasets": {k: {"file": next((d["file"] for d in docs if d["doc_id"] == v["doc_id"]), None),
                                     "columns": {f: c["column"] for f, c in v["columns"].items()},
                                     "unmapped": v.get("unmapped_fields", [])} for k, v in dmap.get("datasets", {}).items()},
                    "missing_datasets": dmap.get("missing_datasets", []),
                    "doc_types": {t: len(f) for t, f in dmap.get("by_type", {}).items()}},
    }
    emit("triage", AGENT, **result)
    emit("agent_status", AGENT, status="done",
         detail=f"{len(docs)} files in {len(folders)} folders; {len(missing)} request-list gaps, "
                f"{len(duplicates)} duplicate, {len(versions)} versioned family, {len(ovs)} hardcoded overrides")
    return result
