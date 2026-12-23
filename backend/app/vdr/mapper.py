"""Data Room Mapper: turns any seller's data room into one standard picture of the company.

Checks never name a file, sheet or column. They ask for a document type
("the CIM", "the audited accounts") or a standard dataset ("std_customers"
with columns `customer`, `revenue_current`, ...). This module decides, for
whatever was uploaded:

1. the standard type of every document (from its file name, title and first
   page; the LLM breaks ties when a key is set),
2. which spreadsheet is which standard dataset, and which of its columns is
   which standard field (header synonyms, units read from the header, the
   latest two years found in the headers),
3. and writes the result as read-only SQL views (`std_*`) next to the raw
   tables, with the same access tags, plus `deal_map.json` in the work dir.

A person can correct the mapping by placing `_deal_map.yaml` at the root of
the data room (same shape as `deal_map.json`); anything it names wins.
Whatever cannot be mapped is reported as a gap, never guessed.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ document types
# Order matters: the first type whose pattern matches wins. Patterns are read against
# "file name + title + first page" in lower case.
DOC_TYPES: list[tuple[str, str, str, str]] = [
    # (type, category, label, pattern)
    ("tsa", "Legal", "Transition services agreement", r"transition(al)? services? agreement|\btsa\b"),
    ("employment_agreement", "HR", "Executive employment agreement", r"employment agreement|executive service agreement|employment contract|"
     r"director'?s service (agreement|contract)|service (agreement|contract)\W{0,4}(-|–|for|with)?\W{0,4}(dr|mr|mrs|ms|mx)\b|"
     r"service (agreement|contract).{0,40}\b(ceo|cfo|coo|cto|chief executive|chief financial|managing director)\b"),
    ("spa", "Legal", "Transaction agreement (SPA or investment agreement)", r"share purchase agreement|\bspa[_ v\d.-]|sale and purchase agreement|stock purchase agreement|investment agreement|share subscription agreement|subscription and shareholders"),
    ("nda", "Legal", "Non-disclosure agreement", r"non-disclosure|\bnda\b|confidentiality agreement"),
    ("shareholder_loan", "Legal", "Shareholder or related-party loan", r"shareholder loan|related[- ]party loan|loan from (the )?(chairman|founder|shareholder)"),
    ("debt_agreement", "Legal", "Debt facility agreement", r"facility agreement|credit agreement|loan agreement|term loan|revolving credit"),
    ("supplier_contract", "Legal", "Supplier contract", r"fleet lease|equipment lease|vehicle lease|lease of (vehicles|trucks|equipment)"),
    ("lease", "Legal", "Property lease", r"\blease\b(?!.*fleet)|tenancy|leases? the (premises|property|warehouse)"),
    ("licence", "Legal", "Trade or operating licence", r"trade licen[cs]e(?! register)|business licen[cs]e|free zone licen[cs]e|commercial registration|operating licen[cs]e|licensed activities"),
    ("licence_register", "Legal", "Licence register", r"licen[cs]es? register"),
    ("contracts_register", "Legal", "Contracts register", r"contracts? register|contract schedule|contract summary"),
    ("customer_contract", "Legal", "Customer contract", r"\bmsa\b|master (services|supply) agreement|customer agreement|supply agreement|subscription agreement|"
     r"client agreement|customer contract|provider agreement|payer agreement|framework agreement with"),
    ("supplier_contract", "Legal", "Supplier contract", r"supplier|vendor|maintenance agreement|fleet lease|services agreement|outsourcing|materials? purchase agreement|purchase of (?:raw )?materials"),
    ("audited_accounts", "Financials", "Audited financial statements", r"audited|independent auditor|auditor'?s report|annual report and accounts"),
    ("management_accounts", "Financials", "Management accounts", r"management accounts|mgmt\.? accounts|mgmt\.? a/cs|monthly accounts|management report|"
     r"flash report|management information pack|\bmi pack"),
    ("qoe_workbook", "Financials", "Quality of earnings workbook", r"quality of earnings|\bqoe\b|ebitda bridge|ebitda adjustments|adjusted ebitda bridge|add-?backs|normali[sz]ed ebitda|ebitda normali[sz]ation"),
    ("general_ledger", "Financials", "General ledger or trial balance", r"general ledger|nominal ledger|trial balance|\bgl\b|\bledger\b"),
    ("cim", "Commercial", "Information memorandum or management presentation", r"information memorandum|\bcim\b|management presentation|investor presentation|teaser|pitch deck"),
    ("cohort", "Commercial", "Customer cohort or retention data", r"cohort|retention|net revenue retention|\bnrr\b"),
    ("pipeline", "Commercial", "Sales pipeline", r"pipeline|opportunit"),
    ("market_benchmarks", "Commercial", "Market and peer benchmarks", r"benchmark|market data|comparables|peer"),
    ("customer_list", "Commercial", "Customer list with revenue", r"customer|client|payer mix|payor mix|revenue by (payer|payor|commissioner|insurer)|"
     r"commissioner|income by (payer|source)"),
    ("tax_paper", "Tax", "Tax position or filing", r"tax position|tax memo|tax opinion|tax return|corporat(e|ion) tax|\bvat\b|tax computation|r&d (tax )?(credit|claim)|\brdec\b"),
    ("employee_roster", "HR", "Employee roster or census", r"roster|employee list|employee census|payroll|staff list"),
    ("headcount_summary", "HR", "Headcount summary", r"headcount"),
    ("regulator_notice", "HR", "Regulator notice or penalty", r"notice of (?:violation|penalty|assessment|inspection)|penalt(?:y|ies) (?:notice|assessment)|ministry of|regulator'?s? (?:letter|notice|report)|inspection (?:report|notice)|fine notice"),
    ("board_minutes", "Corporate", "Board minutes", r"board minutes|minutes of (the )?(meeting of the )?board"),
    ("litigation_summary", "Legal", "Litigation and claims summary", r"litigation|claims summary|disputes"),
    ("insurance", "Legal", "Insurance policy or schedule", r"insurance|policy schedule"),
    ("gratuity_schedule", "HR", "End-of-service or pension schedule", r"gratuity|end[- ]of[- ]service|pension scheme|actuarial"),
    # Buyout structures (carve-outs, take-privates, secondaries, MBOs, distressed) and sector documents.
    ("standalone_financials", "Financials", "Carve-out or standalone financials", r"carve[- ]out financials|standalone (cost|financials|p&l|accounts)|stranded cost|allocation of group costs"),
    ("separation_plan", "Corporate", "Separation or integration plan", r"separation plan|separation costs?|integration plan|day[- ]one readiness|synerg"),
    ("ip_schedule", "Legal", "IP and IT asset schedule", r"intellectual property|\bip schedule|patent|trademark|software licen[cs]e schedule|it systems"),
    ("vdd_report", "Financials", "Vendor due diligence report", r"vendor due diligence|\bvdd\b|financial due diligence report|due diligence report"),
    ("mip", "HR", "Management incentive plan", r"management (incentive|equity) plan|\bmip\b|sweet equity|share option plan|\besop\b|ratchet"),
    ("covenant_compliance", "Financials", "Covenant compliance certificate", r"compliance certificate|covenant (test|compliance|headroom)"),
    ("restructuring", "Legal", "Restructuring or creditor document", r"restructuring|standstill|forbearance|waiver letter|creditor|insolvency|administration order"),
    ("public_filing", "Corporate", "Public filing or offer document", r"10-k|10-q|annual report|interim results|offer document|scheme document|rule 2\.7|prospectus|takeover"),
    ("business_plan", "Financials", "Business plan, budget or cash forecast", r"business plan|budget|13[- ]week|cash flow forecast|financial model|\blbo model|(?:five|5|three|3)[- ]year (?:projections?|plan|forecast)|financial projections"),
    ("environmental", "Legal", "Environmental, health and safety report", r"environmental|phase (i|1|ii|2) (esa|report)|\behs\b|health and safety"),
    ("permit", "Legal", "Regulatory permit, accreditation or inspection rating", r"permit|accreditation|cqc|inspection rating|iso 9001|certification|registration certificate"),
    ("group_structure", "Corporate", "Group structure", r"group structure|legal structure|structure chart|org(anisation|anization)? chart|ownership structure|cap(italisation|italization)? table"),
]
TYPE_LABEL = {t: label for t, _, label, _ in reversed(DOC_TYPES)}
TYPE_CATEGORY = {t: cat for t, cat, _, _ in reversed(DOC_TYPES)}
SPREADSHEET_TYPES = {"general_ledger", "qoe_workbook", "customer_list", "cohort", "pipeline", "market_benchmarks",
                     "employee_roster", "headcount_summary", "licence_register", "contracts_register"}

# ------------------------------------------------------------------ standard datasets
# For each dataset: the document type it comes from, and the standard fields with the header
# patterns that map to them. `money: True` fields are converted to millions of the deal currency.
DATASET_LABELS = {"customers": "Customer list", "cohort": "Customer cohorts", "ledger": "General ledger",
                  "pipeline": "Sales pipeline", "benchmarks": "Market benchmarks", "roster": "Employee roster",
                  "headcount": "Headcount summary", "licences": "Licence register", "contracts": "Contract register"}
DATASETS: dict[str, dict] = {
    "customers": {"from": ["customer_list"], "fields": {
        "customer": {"p": r"^(customer|client|account|payer|payor|commissioner|insurer)(_?name)?$|customer_name|client_name|account_name|"
                     r"^(payer|payor)_|^payer_commissioner$|commissioner|counterparty"},
        "customer_id": {"p": r"customer_id|client_id|account_id|^id$"},
        "segment": {"p": r"segment|industry|vertical|sector"},
        "region": {"p": r"emirate|region|country|state|territory"},
        "billing_entity": {"p": r"billing_entity|contracting_entity|billed_by|legal_entity|^entity$"},
        "location": {"p": r"customer_location|location|onshore|mainland"},
        "revenue": {"p": r"revenue|sales|turnover|(^|_)arr(_|$)|billings|income|fees", "money": True, "by_year": True},
        "account_manager": {"p": r"account_manager|relationship_manager|relationship_lead|relationship_owner|owner|(^|_)kam(_|$)|sales_rep|(^|_)csm(_|$)|customer_success"},
        "contract_end": {"p": r"contract_end|end_date|expiry|renewal_date|agreement_end|term_end"},
    }},
    "cohort": {"from": ["cohort"], "fields": {
        "customer": {"p": r"customer|client|account"},
        "billing_entity": {"p": r"billing_entity|entity"},
        "revenue": {"p": r"revenue|sales|(^|_)arr(_|$)|fy\d{2,4}|\b20\d\d\b", "money": True, "by_year": True},
    }},
    "ledger": {"from": ["general_ledger"], "fields": {
        "period": {"p": r"month|period|date"},
        "entity": {"p": r"entity|company"},
        "category": {"p": r"^category$|account_type|account_group|account_class|line_item|fs_line|class|(^|_)group$|heading|p_l_line|statement_line"},
        "subcategory": {"p": r"subcategory|sub_category|account(_name)?$|description|nominal"},
        "location": {"p": r"customer_location|location|channel"},
        "amount": {"p": r"amount|value|balance|net", "money": True},
    }},
    "pipeline": {"from": ["pipeline"], "fields": {
        "opportunity": {"p": r"opportunity|deal_id|^id$"},
        "segment": {"p": r"segment|industry"},
        "stage": {"p": r"stage|status"},
        "value": {"p": r"^(annual_)?value|amount|tcv|acv", "money": True},
        "weighted_value": {"p": r"weighted", "money": True},
    }},
    "benchmarks": {"from": ["market_benchmarks"], "fields": {
        "metric": {"p": r"metric|measure|item|kpi"},
        "value": {"p": r"^value$|figure|amount"},
        "unit": {"p": r"unit"},
        "source": {"p": r"source"},
    }},
    "roster": {"from": ["employee_roster"], "fields": {
        "employee": {"p": r"employee_id|staff_id|^id$"},
        "name": {"p": r"^name$|employee_name|full_name"},
        "department": {"p": r"department|function|team"},
        "nationality": {"p": r"nationality|citizenship"},
        "skill_level": {"p": r"skill_level|grade|band|level"},
        "skilled": {"p": r"^skilled$|is_skilled"},
        "join_date": {"p": r"join|start_date|hire_date|date_of_joining"},
        "basic_salary_month": {"p": r"basic_salary|base_salary|basic_pay|monthly_basic"},
    }},
    "headcount": {"from": ["headcount_summary"], "fields": {
        "department": {"p": r"department|function"},
        "headcount": {"p": r"^headcount$|^employees$|total_staff"},
        "skilled_jobs": {"p": r"^skilled_jobs|skilled_roles"},
        "nationals_in_skilled_jobs": {"p": r"nationals_in_skilled|emiratis?_in_skilled|citizens_in_skilled"},
        "nationals_total": {"p": r"nationals_total|emiratis?_total|citizens_total"},
    }},
    "licences": {"from": ["licence_register"], "fields": {
        "entity": {"p": r"entity|company|licensee"},
        "licence_type": {"p": r"licen[cs]e_type|type"},
        "authority": {"p": r"authority|issuer|regulator"},
        "activities": {"p": r"activit|scope"},
        "mainland_permitted": {"p": r"mainland|onshore|domestic_trading"},
        "expiry": {"p": r"expiry|expires|valid_until"},
    }},
    "contracts": {"from": ["contracts_register"], "fields": {
        "customer": {"p": r"customer|counterparty|client"},
        "entity": {"p": r"contracting_entity|entity"},
        "contract_end": {"p": r"end_date|expiry|contract_end"},
        "revenue": {"p": r"revenue|value|sales", "money": True, "by_year": True},
        "coc_consent": {"p": r"change_of_control|coc"},
        "signed_on_file": {"p": r"signed|on_file|executed"},
        "pricing_basis": {"p": r"pricing|price_basis|mfn"},
    }},
}

YEAR = re.compile(r"(?:fy|y)?[_ ]?(20\d\d|\d\d)(?!\d)", re.I)


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h).lower()).strip("_")


def _year_of(col: str) -> int | None:
    m = re.search(r"(?:^|_)(?:fy|y)?(20\d\d)(?:_|$)", col) or re.search(r"(?:^|_)fy(\d\d)(?:_|$)", col)
    if not m:
        return None
    y = int(m.group(1))
    return y + 2000 if y < 100 else y


def _scale(col: str, values: list, sheet_unit: float | None = None) -> float:
    """Multiplier that turns a column into millions, read from its header (or its size when the header says nothing)."""
    if re.search(r"(^|_)(m|mn|mm|million|millions|m_aed|aed_m|usd_m|gbp_m|eur_m)(_|$)", col):
        return 1.0
    if re.search(r"(^|_)(k|000s?|thousands?)(_|$)", col):
        return 1e-3
    if re.search(r"(^|_)(bn|billion)(_|$)", col):
        return 1e3
    if sheet_unit is not None:  # the unit written above the table
        return sheet_unit
    nums = sorted(abs(float(v)) for v in values if isinstance(v, (int, float)))
    raw_cur = re.search(r"(^|_)(gbp|usd|eur|aed|sar|inr|sgd)(_|$)", col)
    if nums and (nums[len(nums) // 2] >= 1e5 or (raw_cur and nums[len(nums) // 2] >= 1e3)):  # raw currency units
        return 1e-6
    return 1.0


EITHER_KIND = {"qoe_workbook", "management_accounts", "business_plan", "tax_paper"}  # as a document or a workbook
CUSTOMER_COL = r"customer|client|account|payer|payor|commissioner|insurer|scheme|counterparty|buyer|member"
REVENUE_COL = r"revenue|sales|arr|turnover|income|fees|billings?"


def _type_patterns() -> list[tuple[str, str]]:
    """The built-in document types, preceded by the open deal's sector vocabulary (packs: `document_hints`)."""
    try:
        from app.rules import deal

        hints = [(t, pat) for t, pat in (deal().get("document_hints") or {}).items() if t in TYPE_LABEL]
    except Exception:  # noqa: BLE001  (no deal open, e.g. in a unit test)
        hints = []
    return hints + [(t, pat) for t, _, _, pat in DOC_TYPES]


def classify(file: str, title: str, head: str, kind: str, columns: list[str] | None = None) -> str | None:
    """The document type whose vocabulary best fits the file. A match in the file name counts most, then the title,
    then the first page, so a board minute that mentions a regulator stays board minutes. Ties keep the list order."""
    name = Path(file).stem.replace("_", " ").lower()
    ttl, body = (title or "").lower(), (head or "")[:1500].lower()
    best, best_score = None, 0
    for t, pat in _type_patterns():
        if kind == "xlsx" and t not in SPREADSHEET_TYPES | EITHER_KIND:
            continue
        if kind != "xlsx" and t in SPREADSHEET_TYPES and t not in EITHER_KIND:
            continue
        # A spreadsheet is a customer list only if it has a customer (or payer) column and a revenue (or income) column.
        if t == "customer_list" and not (columns and any(re.search(CUSTOMER_COL, c) for c in columns)
                                         and any(re.search(REVENUE_COL, c) or _year_of(c) for c in columns)):
            continue
        score = 4 * bool(re.search(pat, name)) + 2 * bool(ttl and re.search(pat, ttl)) + bool(re.search(pat, body))
        if score > best_score:
            best, best_score = t, score
    return best


def _llm_classify(file: str, title: str, head: str) -> str | None:
    """Ask the model when the rules found nothing (only when an API key is set)."""
    from app.llm import ask_json, llm_available

    if not llm_available():
        return None
    try:
        out = ask_json("You classify due-diligence data room documents. Answer JSON {\"type\": <one of the ids, or null>}.",
                       f"Types: {', '.join(t for t, *_ in DOC_TYPES)}\nFile: {file}\nTitle: {title}\nStart: {head[:1200]}", tier="light")
        t = (out or {}).get("type")
        return t if t in TYPE_LABEL else None
    except Exception:  # noqa: BLE001
        return None


def map_columns(dataset: str, df_cols: list[str], sample: dict[str, list], unit: float | None = None) -> dict:
    """Standard field -> source column (and, for by-year money fields, the latest two years)."""
    spec = DATASETS[dataset]["fields"]
    used: set[str] = set()
    out: dict[str, dict] = {}
    for field, f in spec.items():
        if f.get("by_year"):
            cands = [(c, _year_of(c)) for c in df_cols if c not in used and not re.search(r"budget|forecast|plan|growth|change|share|pct|%|of_total", c) and (re.search(f["p"], c) or _year_of(c))
                     and _year_of(c) and isinstance((sample.get(c) or [None])[0], (int, float))]
            if not cands:
                plain = next((c for c in df_cols if c not in used and re.search(f["p"], c)
                              and isinstance((sample.get(c) or [None])[0], (int, float))), None)
                if plain:
                    used.add(plain)
                    out[f"{field}_current"] = {"column": plain, "scale": _scale(plain, sample.get(plain, []), unit)}
                continue
            cands.sort(key=lambda x: x[1])
            cur, *_ = cands[-1:]
            out[f"{field}_current"] = {"column": cur[0], "year": cur[1], "scale": _scale(cur[0], sample.get(cur[0], []), unit)}
            used.add(cur[0])
            prior = [c for c in cands if c[1] < cur[1]]
            if prior:
                p = prior[-1]
                out[f"{field}_prior"] = {"column": p[0], "year": p[1], "scale": _scale(p[0], sample.get(p[0], []), unit)}
                used.add(p[0])
            continue
        col = next((c for c in df_cols if c not in used and re.search(f["p"], c)), None)
        if col:
            used.add(col)
            out[field] = {"column": col}
            if f.get("money"):
                out[field]["scale"] = _scale(col, sample.get(col, []), unit)
    return out


def _view_sql(dataset: str, table: str, cols: dict) -> str:
    parts = []
    for field, m in cols.items():
        expr = f'"{m["column"]}"'
        if m.get("scale") not in (None, 1.0):
            expr = f"({expr} * {m['scale']})"
        parts.append(f"{expr} AS {field}")
    return f'CREATE OR REPLACE VIEW std_{dataset} AS SELECT {", ".join(parts)} FROM "{table}"'


# What a dataset must have before a sheet from a file of another type may stand in for it.
KEY_FIELDS = {"customers": ("customer", "revenue_current"), "cohort": ("customer", "revenue_current", "revenue_prior"),
              "roster": ("join_date", "basic_salary_month")}


def _best_table(con, ds: str, docs: list[str], tables: dict, units: dict, strict: bool = False) -> tuple[str, str] | None:
    """The sheet that fills the dataset's key fields best. A first sheet wins ties, so one-table files behave as before."""
    best, score = None, 0.0
    for d in docs:
        for i, t in enumerate(tables[d]):
            df_cols = [r[0] for r in con.execute(f'DESCRIBE "{t}"').fetchall()]
            sample = {c: [r[0] for r in con.execute(f'SELECT "{c}" FROM "{t}" WHERE "{c}" IS NOT NULL LIMIT 25').fetchall()] for c in df_cols}
            cols = map_columns(ds, df_cols, sample, units.get(t))
            keys = KEY_FIELDS.get(ds, ())
            if strict and (not keys or not all(k in cols for k in keys)):
                continue
            s = 10 * sum(k in cols for k in keys) + len(cols) - 0.1 * i
            if cols and s > score:
                best, score = (d, t), s
    return best


def build_map(con, dataroom_root: Path, work_dir: Path, use_llm: bool = False) -> dict:
    """Classify documents and build the `std_*` views inside an open (writable) VDR connection."""
    override = {}
    ov_path = dataroom_root / "_deal_map.yaml"
    if ov_path.exists():
        override = yaml.safe_load(ov_path.read_text()) or {}
    docs = con.execute("""SELECT d.doc_id, d.file, d.title, d.kind, d.is_latest, d.duplicate_of,
                                 COALESCE((SELECT string_agg(text, ' ') FROM (SELECT text FROM blocks b
                                   WHERE b.doc_id=d.doc_id ORDER BY seq LIMIT 8)), '') AS head
                          FROM documents d""").fetchall()
    tables: dict[str, list[str]] = {}
    for t, doc_id in con.execute("SELECT table_name, doc_id FROM table_acl").fetchall():
        tables.setdefault(doc_id, []).append(t)
    units = dict(con.execute("SELECT table_name, to_millions FROM table_units").fetchall())
    types: dict[str, str | None] = {}
    for doc_id, file, title, kind, *_rest, head in docs:
        cols = None
        if doc_id in tables:
            sheets = [[r[0] for r in con.execute(f'DESCRIBE "{t}"').fetchall()] for t in tables[doc_id]]
            cols = next((c for c in sheets if any(re.search(CUSTOMER_COL, x) for x in c) and any(re.search(REVENUE_COL, x) or _year_of(x) for x in c)), sheets[0])
        t = (override.get("documents") or {}).get(file) or classify(file, title or "", head, kind, cols)
        if t is None and use_llm:
            t = _llm_classify(file, title or "", head)
        types[doc_id] = t
        con.execute("UPDATE documents SET doc_type=? WHERE doc_id=?", [t, doc_id])
        if t:
            con.execute("UPDATE documents SET category=? WHERE doc_id=? AND category='Other'", [TYPE_CATEGORY[t], doc_id])

    datasets: dict[str, dict] = {}
    gaps: list[str] = []
    for ds, spec in DATASETS.items():
        ov = (override.get("datasets") or {}).get(ds) or {}
        cands = [d for d, t in types.items() if t in spec["from"] and d in tables]
        if ov.get("file"):
            cands = [d for d, f, *_ in docs if f == ov["file"] and d in tables] or cands
        pick = _best_table(con, ds, cands, tables, units) or (
            None if ov.get("file") else _best_table(con, ds, [d for d in tables if types.get(d) not in ("business_plan",)], tables, units, strict=True))
        if not pick:
            gaps.append(ds)
            continue
        doc_id, table = pick
        df_cols = [r[0] for r in con.execute(f'DESCRIBE "{table}"').fetchall()]
        sample = {c: [r[0] for r in con.execute(f'SELECT "{c}" FROM "{table}" WHERE "{c}" IS NOT NULL LIMIT 25').fetchall()]
                  for c in df_cols}
        cols = map_columns(ds, df_cols, sample, units.get(table))
        for field, col in (ov.get("columns") or {}).items():
            cols[field] = {"column": col, **({"scale": _scale(col, sample.get(col, []))}
                                             if DATASETS[ds]["fields"].get(field.split("_current")[0].split("_prior")[0], {}).get("money") else {})}
        if not cols:
            gaps.append(ds)
            continue
        con.execute(_view_sql(ds, table, cols))
        access = con.execute("SELECT access FROM table_acl WHERE table_name=?", [table]).fetchone()[0]
        con.execute("INSERT INTO table_acl VALUES (?,?,?)", [f"std_{ds}", doc_id, access])
        missing = [f for f in spec["fields"] if not any(k == f or k.startswith(f + "_") for k in cols)]
        datasets[ds] = {"table": table, "doc_id": doc_id, "file": next(f for d, f, *_ in docs if d == doc_id),
                        "columns": cols, "unmapped_fields": missing}

    by_type: dict[str, list[str]] = {}
    for doc_id, file, *_ in docs:
        if types.get(doc_id):
            by_type.setdefault(types[doc_id], []).append(file)
    m = {"documents": {f: types.get(d) for d, f, *_ in docs}, "by_type": by_type, "datasets": datasets,
         "missing_datasets": gaps, "unclassified": [f for d, f, *_ in docs if not types.get(d)],
         "overrides_from": str(ov_path) if override else None,
         "type_labels": {t: TYPE_LABEL[t] for t in TYPE_LABEL}, "type_categories": TYPE_CATEGORY,
         "dataset_labels": DATASET_LABELS}
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "deal_map.json").write_text(json.dumps(m, indent=1, default=str))
    return m


def load_map() -> dict:
    from app.config import get_settings
    from app.vdr.ingest import build_vdr

    build_vdr()
    p = get_settings().deal_work_dir / "deal_map.json"
    return json.loads(p.read_text()) if p.exists() else {"by_type": {}, "datasets": {}}


def years(dataset: str = "customers", field: str = "revenue") -> tuple[int | None, int | None]:
    cols = load_map().get("datasets", {}).get(dataset, {}).get("columns", {})
    return (cols.get(f"{field}_prior") or {}).get("year"), (cols.get(f"{field}_current") or {}).get("year")


def has(dataset: str, *fields: str) -> bool:
    cols = load_map().get("datasets", {}).get(dataset, {}).get("columns", {})
    return dataset in load_map().get("datasets", {}) and all(f in cols for f in fields)
