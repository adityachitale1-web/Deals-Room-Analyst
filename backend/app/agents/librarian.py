"""Data Room Librarian / Triage agent.

Before any specialist starts, the Librarian:
  1. files every upload under Financials, Legal, Commercial, Tax, HR,
     Compliance & Security or Corporate,
  2. checks the room against a standard due-diligence request list,
     including a signed contract for each of the top 10 customers,
  3. finds duplicate files and superseded drafts (SPA v3 "final" vs the
     v4 redline) and says which version the team will rely on,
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
from app.tools.cells import overrides
from app.vdr.ingest import connect

AGENT = "librarian"
ACTIVE = "account_status <> 'Churned'"

# (request item, folder, filename regex). An empty regex marks a special rule below.
REQUEST_LIST: list[tuple[str, str, str]] = [
    ("Audited financial statements", "Financials", r"Audited_Financial"),
    ("Quarterly management accounts", "Financials", r"Financial_Report"),
    ("General ledger", "Financials", r"Financial_Transactions"),
    ("Quality of earnings workbook", "Financials", r"QoE_Workbook"),
    ("Customer list with ARR", "Commercial", r"Customers"),
    ("Customer cohort / retention data", "Commercial", r"Cohort"),
    ("Sales pipeline", "Commercial", r"Pipeline"),
    ("Management presentation (CIM)", "Commercial", r"CIM|Management_Presentation"),
    ("Customer contracts register", "Legal", r"Customer_Contracts"),
    ("Signed contracts for the top 10 customers", "Legal", r""),
    ("Supplier and partner agreements", "Legal", r"Supplier_Agreements|Partner_Agreement|Services_Agreement"),
    ("Debt and financing agreements", "Legal", r"Facility_Agreement|Loan"),
    ("Property leases", "Legal", r"Lease_"),
    ("Share purchase agreement (executed)", "Legal", r""),
    ("Tax filings and open disputes", "Tax", r"Tax_"),
    ("Employment agreements for key executives", "HR", r"Employment_Agreement"),
    ("Employee roster", "HR", r"Employees"),
    ("Cap table and ESOP register", "Corporate", r"Cap_Table|ESOP_Register"),
    ("Board minutes", "Corporate", r"Board_Minutes"),
    ("Litigation and claims summary", "Legal", r"Litigation"),
    ("Insurance policies", "Legal", r"Insurance"),
    ("Audit findings tracker", "Compliance & Security", r"Audit_Findings"),
    ("Security incident log", "Compliance & Security", r"Incidents"),
    ("Information security policy", "Compliance & Security", r"ISMS"),
]

CONTRACT_TYPES = [("Customer_Agreements", "customer"), ("Supplier_Agreements", "supplier"), ("Leases", "lease"),
                  ("Debt", "debt"), ("Employment_Agreements", "employment"), ("Transaction_Documents", "transaction")]


def _documents() -> list[dict]:
    with connect() as con:
        cur = con.execute("SELECT * FROM documents ORDER BY folder, path")
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _contract_type(path: str) -> str | None:
    for part, t in CONTRACT_TYPES:
        if f"/{part}/" in path:
            return t
    return None


def run_librarian(deal_id: str, run_id: str) -> dict:
    mem, g = get_memory(), get_graph()
    emit("agent_status", AGENT, status="working", detail="Classifying uploads and checking the request list")
    with ToolBelt(deal_id, run_id, AGENT) as belt:
        docs = _documents()
        belt._log("inventory", {"source": "vdr.documents"}, {"documents": len(docs)}, [])
        top = records(f"""SELECT customer_name, arr_inr_lakhs, account_manager_employee_id,
                          ROW_NUMBER() OVER (ORDER BY arr_inr_lakhs DESC) AS arr_rank,
                          ROUND(100*arr_inr_lakhs/SUM(arr_inr_lakhs) OVER (),2) AS arr_pct
                          FROM customers WHERE {ACTIVE} QUALIFY arr_rank <= 20 ORDER BY arr_rank""")
        ams = {r["employee_id"]: r["name"] for r in records(
            "SELECT employee_id, first_name || ' ' || last_name AS name FROM employees")}
    pace()

    # 1. Folders
    folders: dict[str, list[dict]] = {}
    for d in docs:
        folders.setdefault(d["category"], []).append(d)

    # 2. Request list
    names = " ".join(d["path"] for d in docs)
    msa_parties = {d["counterparty"] for d in docs if _contract_type(d["path"]) == "customer" and d["counterparty"]}
    top10 = [c for c in top if c["arr_rank"] <= 10]
    missing_msas = [c["customer_name"] for c in top10 if c["customer_name"] not in msa_parties]
    executed_spa = any(d["family"] == "SPA" and d["status"] == "executed" for d in docs)
    checklist = []
    for item, folder, rx in REQUEST_LIST:
        if item.startswith("Signed contracts for the top 10"):
            ok = not missing_msas
            note = (f"{10 - len(missing_msas)} of 10 found; missing: {', '.join(missing_msas)}" if missing_msas
                    else "All 10 found")
        elif item.startswith("Share purchase agreement"):
            ok = executed_spa
            note = "Only drafts: SPA v3 (marked final, unsigned) and SPA v4 (redline)" if not ok else "Executed version present"
        else:
            hits = [d["file"] for d in docs if re.search(rx, d["path"], re.I)]
            ok, note = bool(hits), ", ".join(hits[:3]) if hits else "Not found in VDR"
        checklist.append({"item": item, "folder": folder, "present": ok, "note": note})
    missing = [c for c in checklist if not c["present"]]

    # 3. Versions and duplicates
    by_id = {d["doc_id"]: d for d in docs}
    versions = []
    for fam in sorted({d["family"] for d in docs if d["family"] and d["version"] is not None}):
        chain = sorted([d for d in docs if d["family"] == fam and d["version"] is not None], key=lambda d: d["version"])
        latest = next((d for d in chain if d["is_latest"]), chain[-1])
        versions.append({"family": fam, "files": [{"file": d["file"], "version": d["version"], "status": d["status_raw"],
                                                   "date": str(d["doc_date"] or ""), "latest": d["is_latest"]} for d in chain],
                         "relied_on": latest["file"], "executed": any(d["status"] == "executed" for d in chain)})
    duplicates = [{"file": d["file"], "duplicate_of": by_id[d["duplicate_of"]]["file"]} for d in docs if d["duplicate_of"]]

    # 4. Formula-aware: hardcoded overrides
    ovs = overrides()
    restricted = {a: sum(1 for d in docs if d["access"] == a) for a in ("clean_team", "hr_restricted")}

    # 5. Knowledge graph base
    company = g.node(deal_id, "Company", "target", name="TechNova Inc.", role="target")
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
        uid = g.node(deal_id, "Customer", c["customer_name"], name=c["customer_name"], arr_rank=c["arr_rank"],
                     arr_pct=c["arr_pct"], arr_inr_lakhs=c["arr_inr_lakhs"])
        cust_uid[c["customer_name"]] = uid
        g.edge(company, "SERVES", uid)
        am = ams.get(c["account_manager_employee_id"])
        if am:
            p = g.node(deal_id, "Person", am, name=am, role="Account manager")
            g.edge(p, "MANAGES", uid)
    contracts = 0
    for d in docs:
        ctype = _contract_type(d["path"])
        if not ctype or d["duplicate_of"]:
            continue
        k = g.node(deal_id, "Contract", d["file"], name=d["title"] or d["file"], contract_type=ctype,
                   status=d["status"] or "", file=d["file"])
        g.edge(k, "DOCUMENTED_IN", doc_uid[d["doc_id"]])
        g.edge(company, "PARTY_TO", k)
        contracts += 1
        party = d["counterparty"]
        if ctype == "employment":
            m = re.search(r"Employment_Agreement_(\w+?)_(.+)\.docx", d["file"])
            if m:
                party = m.group(2).replace("_", " ")
                g.edge(g.node(deal_id, "Person", party, name=party, role=m.group(1)), "PARTY_TO", k)
            continue
        if party and party in cust_uid:
            g.edge(cust_uid[party], "PARTY_TO", k)
        elif party:
            g.edge(g.node(deal_id, "Counterparty", party, name=party, kind=ctype), "PARTY_TO", k)
    for c in missing_msas:
        g.edge(cust_uid[c], "MISSING_DOCUMENT", g.node(deal_id, "Gap", f"msa:{c}", name=f"No signed MSA for {c}"))
    g.flush()

    # Q&A tracker: ask the seller for everything missing.
    for c in missing:
        q = (f"Please upload the signed customer agreements for {', '.join(missing_msas)} (top 10 customers)."
             if c["item"].startswith("Signed contracts") else
             "Please confirm whether an executed SPA exists; the room holds only drafts (v3 unsigned, v4 redline)."
             if c["item"].startswith("Share purchase") else f"Please add to the data room: {c['item']}.")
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
    }
    emit("triage", AGENT, **result)
    emit("agent_status", AGENT, status="done",
         detail=f"{len(docs)} files in {len(folders)} folders; {len(missing)} request-list gaps, "
                f"{len(duplicates)} duplicate, {len(versions)} versioned family, {len(ovs)} hardcoded overrides")
    return result
