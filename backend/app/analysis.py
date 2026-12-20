"""Analytical schedules for the Due diligence pages: financial performance, customers and revenue, pipeline,
contracts and compliance, people, and the deal's risk profile.

Every schedule reads the Mapper's standard views (std_ledger, std_customers, ...) or shared deal memory, the same
sources the agents' checks use, so a chart can never disagree with a finding. A schedule whose data is not in the
room returns an empty list, and the page leaves it out.
"""
from __future__ import annotations

import re
from datetime import date

from app.memory.store import get_memory
from app.rules import deal
from app.tools.sql import records
from app.vdr.mapper import has

REV = re.compile(r"revenue|sales|turnover", re.I)
OTHER_INCOME = re.compile(r"other (operating )?income", re.I)
COGS = re.compile(r"cost of (sales|goods|revenue)|cogs|direct cost", re.I)
BELOW = re.compile(r"depreciation|amorti[sz]ation|interest|finance (cost|income)|income tax|tax expense|corporation tax", re.I)


def _safe(fn):
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except Exception:  # noqa: BLE001 - a schedule whose data is missing or odd is left out, never breaks the page
            return []
    run.__name__ = fn.__name__
    return run


def _bucket(category: str, amount: float) -> str:
    c = category or ""
    if BELOW.search(c):
        return "below"
    if OTHER_INCOME.search(c):
        return "other_income"
    if REV.search(c) and not COGS.search(c):
        return "revenue"
    if COGS.search(c):
        return "cogs"
    return "opex" if amount <= 0 else "other_income"


# ------------------------------------------------------------------ financial performance
@_safe
def pnl_monthly() -> list[dict]:
    """Month by month: revenue, cost of sales, operating costs, EBITDA and margins, from the general ledger."""
    if not has("ledger", "period", "amount", "category"):
        return []
    rows = records("SELECT SUBSTR(CAST(period AS VARCHAR), 1, 7) AS month, category, SUM(amount) AS amount "
                   "FROM std_ledger GROUP BY 1, 2 ORDER BY 1", limit=5000)
    months: dict[str, dict] = {}
    for r in rows:
        m = months.setdefault(r["month"], {"month": r["month"], "revenue": 0.0, "cogs": 0.0, "opex": 0.0, "other_income": 0.0})
        b = _bucket(r["category"], r["amount"] or 0)
        if b != "below":
            m[b] += r["amount"] or 0
    out = []
    for m in months.values():
        gp = m["revenue"] + m["cogs"]
        ebitda = gp + m["opex"] + m["other_income"]
        out.append({"month": m["month"], "revenue": round(m["revenue"], 3), "cost_of_sales": round(-m["cogs"], 3),
                    "operating_costs": round(-m["opex"], 3), "gross_profit": round(gp, 3), "ebitda": round(ebitda, 3),
                    "gross_margin_pct": round(100 * gp / m["revenue"], 1) if m["revenue"] else None,
                    "ebitda_margin_pct": round(100 * ebitda / m["revenue"], 1) if m["revenue"] else None})
    return out


@_safe
def cost_structure() -> list[dict]:
    """Each cost line for the year, and its share of revenue."""
    if not has("ledger", "amount", "category"):
        return []
    rows = records("SELECT category, SUM(amount) AS amount FROM std_ledger GROUP BY 1", limit=500)
    rev = sum(r["amount"] for r in rows if _bucket(r["category"], r["amount"]) == "revenue")
    out = [{"line": r["category"], "amount": round(-r["amount"], 2),
            "pct_of_revenue": round(100 * -r["amount"] / rev, 1) if rev else None,
            "type": {"cogs": "Cost of sales", "opex": "Operating cost", "below": "Below EBITDA"}[_bucket(r["category"], r["amount"])]}
           for r in rows if _bucket(r["category"], r["amount"]) in ("cogs", "opex", "below")]
    return sorted(out, key=lambda x: -x["amount"])


@_safe
def revenue_by_entity() -> list[dict]:
    if not has("ledger", "entity", "amount", "category"):
        return []
    rows = records("SELECT entity, category, SUM(amount) AS amount FROM std_ledger GROUP BY 1, 2", limit=2000)
    tot: dict[str, float] = {}
    for r in rows:
        if _bucket(r["category"], r["amount"]) == "revenue":
            tot[r["entity"] or "Unassigned"] = tot.get(r["entity"] or "Unassigned", 0) + r["amount"]
    return [{"entity": k, "revenue": round(v, 2)} for k, v in sorted(tot.items(), key=lambda x: -x[1])]


# ------------------------------------------------------------------ customers and revenue
@_safe
def top_customers(n: int = 10) -> list[dict]:
    if not has("customers", "customer", "revenue_current"):
        return []
    prior = "revenue_prior" if has("customers", "revenue_prior") else "NULL"
    rows = records(f"""SELECT customer, revenue_current AS current, {prior} AS prior FROM std_customers
                      WHERE revenue_current IS NOT NULL ORDER BY revenue_current DESC""", limit=5000)
    total = sum(r["current"] or 0 for r in rows) or 1
    return [{"rank": i + 1, "customer": r["customer"], "revenue": round(r["current"], 2),
             "prior": round(r["prior"], 2) if r["prior"] is not None else None,
             "share_pct": round(100 * r["current"] / total, 1),
             "growth_pct": round(100 * (r["current"] - r["prior"]) / r["prior"], 1) if r["prior"] else None}
            for i, r in enumerate(rows[:n])]


@_safe
def concentration_summary() -> dict:
    rows = records("SELECT revenue_current AS r FROM std_customers WHERE revenue_current IS NOT NULL ORDER BY 1 DESC",
                   limit=10000) if has("customers", "revenue_current") else []
    if not rows:
        return {}
    v = [x["r"] for x in rows]
    tot = sum(v) or 1
    shares = [x / tot for x in v]
    return {"customers": len(v), "top1_pct": round(100 * shares[0], 1), "top5_pct": round(100 * sum(shares[:5]), 1),
            "top10_pct": round(100 * sum(shares[:10]), 1), "hhi": round(10000 * sum(s * s for s in shares))}


@_safe
def revenue_by(dim: str) -> list[dict]:
    """Revenue this year and last by a customer attribute (segment, region, location, billing entity, account manager)."""
    if not has("customers", dim, "revenue_current"):
        return []
    prior = "SUM(revenue_prior)" if has("customers", "revenue_prior") else "NULL"
    rows = records(f"""SELECT COALESCE(CAST({dim} AS VARCHAR), 'Unassigned') AS k, SUM(revenue_current) AS cur, {prior} AS pri,
                      COUNT(*) AS n FROM std_customers GROUP BY 1 ORDER BY 2 DESC""", limit=500)
    tot = sum(r["cur"] or 0 for r in rows) or 1
    return [{dim: r["k"], "revenue": round(r["cur"] or 0, 2), "prior": round(r["pri"], 2) if r["pri"] is not None else None,
             "customers": r["n"], "share_pct": round(100 * (r["cur"] or 0) / tot, 1),
             "growth_pct": round(100 * (r["cur"] - r["pri"]) / r["pri"], 1) if r["pri"] else None} for r in rows]


@_safe
def revenue_movement() -> list[dict]:
    """Prior-year revenue to this year's: churned, shrinking, growing and new customers (a revenue walk)."""
    if not has("customers", "revenue_current", "revenue_prior"):
        return []
    r = records("""SELECT
        SUM(COALESCE(revenue_prior,0)) AS start,
        SUM(CASE WHEN COALESCE(revenue_current,0)=0 AND revenue_prior>0 THEN -revenue_prior ELSE 0 END) AS churned,
        SUM(CASE WHEN revenue_current>0 AND revenue_prior>0 AND revenue_current<revenue_prior THEN revenue_current-revenue_prior ELSE 0 END) AS contraction,
        SUM(CASE WHEN revenue_current>0 AND revenue_prior>0 AND revenue_current>revenue_prior THEN revenue_current-revenue_prior ELSE 0 END) AS expansion,
        SUM(CASE WHEN COALESCE(revenue_prior,0)=0 AND revenue_current>0 THEN revenue_current ELSE 0 END) AS new,
        SUM(COALESCE(revenue_current,0)) AS finish FROM std_customers""")[0]
    return [{"step": "Prior year", "value": round(r["start"], 2), "kind": "total"},
            {"step": "Lost customers", "value": round(r["churned"], 2), "kind": "down"},
            {"step": "Customers that shrank", "value": round(r["contraction"], 2), "kind": "down"},
            {"step": "Customers that grew", "value": round(r["expansion"], 2), "kind": "up"},
            {"step": "New customers", "value": round(r["new"], 2), "kind": "up"},
            {"step": "This year", "value": round(r["finish"], 2), "kind": "total"}]


@_safe
def retention() -> dict:
    if not has("customers", "revenue_current", "revenue_prior"):
        return {}
    r = records("""SELECT SUM(revenue_prior) AS p, SUM(LEAST(revenue_current, revenue_prior)) AS kept,
        SUM(revenue_current) AS c FROM std_customers WHERE revenue_prior > 0""")[0]
    if not r["p"]:
        return {}
    return {"nrr_pct": round(100 * r["c"] / r["p"], 1), "grr_pct": round(100 * r["kept"] / r["p"], 1)}


# ------------------------------------------------------------------ pipeline and growth
@_safe
def pipeline_by_stage() -> list[dict]:
    if not has("pipeline", "stage", "value"):
        return []
    w = "SUM(weighted_value)" if has("pipeline", "weighted_value") else "NULL"
    rows = records(f"SELECT stage, COUNT(*) AS n, SUM(value) AS v, {w} AS w FROM std_pipeline GROUP BY 1", limit=100)
    order = ["discovery", "qualified", "proposal", "negotiation", "closed won", "closed-won", "closed lost", "closed-lost"]
    rank = lambda s: next((i for i, o in enumerate(order) if o == (s or "").lower()), 50)  # noqa: E731
    return sorted([{"stage": r["stage"], "opportunities": r["n"], "value": round(r["v"] or 0, 2),
                    "weighted": round(r["w"], 2) if r["w"] is not None else None} for r in rows], key=lambda x: rank(x["stage"]))


@_safe
def win_rate() -> dict:
    st = pipeline_by_stage()
    won = sum(s["opportunities"] for s in st if re.search(r"won", s["stage"] or "", re.I))
    lost = sum(s["opportunities"] for s in st if re.search(r"lost", s["stage"] or "", re.I))
    open_v = sum(s["value"] for s in st if not re.search(r"won|lost", s["stage"] or "", re.I))
    return {"win_rate_pct": round(100 * won / (won + lost), 1) if won + lost else None, "open_pipeline": round(open_v, 2)}


@_safe
def benchmarks() -> list[dict]:
    if not has("benchmarks", "metric", "value"):
        return []
    return records("SELECT metric, value, unit, source FROM std_benchmarks", limit=200)


# ------------------------------------------------------------------ contracts and compliance
@_safe
def contract_terms() -> dict:
    """Revenue under contracts by change-of-control consent, signed copy on file, pricing basis and expiry year."""
    ds = "contracts" if has("contracts", "revenue_current") else None
    if not ds:
        return {}
    out = {}
    for col, label in (("coc_consent", "Change-of-control consent needed"), ("signed_on_file", "Signed copy on file"),
                       ("pricing_basis", "Pricing basis")):
        if has("contracts", col):
            out[col] = {"label": label, "rows": records(f"""SELECT COALESCE(CAST({col} AS VARCHAR), 'Not stated') AS value,
                COUNT(*) AS contracts, ROUND(SUM(revenue_current),2) AS revenue FROM std_contracts GROUP BY 1 ORDER BY 3 DESC""")}
    if has("contracts", "contract_end"):
        out["expiry"] = records("""SELECT CAST(YEAR(TRY_CAST(contract_end AS DATE)) AS VARCHAR) AS year, COUNT(*) AS contracts,
            ROUND(SUM(revenue_current),2) AS revenue FROM std_contracts WHERE TRY_CAST(contract_end AS DATE) IS NOT NULL
            GROUP BY 1 ORDER BY 1""")
    return out


@_safe
def licences() -> list[dict]:
    if not has("licences", "entity", "expiry"):
        return []
    as_of = date.fromisoformat(str(deal()["as_of"])[:10])
    out = []
    for r in records("SELECT * FROM std_licences", limit=200):
        try:
            d = date.fromisoformat(str(r["expiry"])[:10])
        except ValueError:
            continue
        out.append({"entity": r["entity"], "licence": r.get("licence_type"), "authority": r.get("authority"),
                    "expiry": d.isoformat(), "days_left": (d - as_of).days})
    return sorted(out, key=lambda x: x["days_left"])


# ------------------------------------------------------------------ people
@_safe
def headcount() -> list[dict]:
    """Headcount by department, with the average basic salary as stated in the roster (its own currency and period)."""
    if not has("roster", "department"):
        return []
    pay = "AVG(basic_salary_month)" if has("roster", "basic_salary_month") else "NULL"
    rows = records(f"SELECT department, COUNT(*) AS n, {pay} AS pay FROM std_roster GROUP BY 1 ORDER BY 2 DESC", limit=200)
    tot = sum(r["n"] for r in rows) or 1
    return [{"department": r["department"] or "Unassigned", "headcount": r["n"], "share_pct": round(100 * r["n"] / tot, 1),
             "avg_basic_salary": round(r["pay"]) if r["pay"] is not None else None} for r in rows]


@_safe
def tenure() -> list[dict]:
    if not has("roster", "join_date"):
        return []
    as_of = str(deal()["as_of"])[:10]
    rows = records(f"""SELECT CASE WHEN y < 1 THEN 'Under 1 year' WHEN y < 3 THEN '1-3 years' WHEN y < 5 THEN '3-5 years'
        ELSE '5+ years' END AS band, COUNT(*) AS headcount FROM (SELECT DATE_DIFF('day', TRY_CAST(join_date AS DATE),
        DATE '{as_of}')/365.25 AS y FROM std_roster WHERE TRY_CAST(join_date AS DATE) IS NOT NULL) GROUP BY 1""")
    order = ["Under 1 year", "1-3 years", "3-5 years", "5+ years"]
    return sorted(rows, key=lambda r: order.index(r["band"]))


@_safe
def workforce_mix() -> list[dict]:
    if not has("roster", "nationality"):
        return []
    return records("SELECT nationality AS group_, COUNT(*) AS headcount FROM std_roster GROUP BY 1 ORDER BY 2 DESC")


# ------------------------------------------------------------------ risk profile (from deal memory)
@_safe
def risk_profile(deal_id: str, stakes: dict | None = None) -> dict:
    mem = get_memory()
    memo = mem.memo(deal_id)
    fs = [f for f in mem.findings(deal_id) if f["status"] == "verified" and (not memo or f["run_id"] == memo["run_id"])]
    by_ws: dict[str, dict] = {}
    for f in fs:
        w = by_ws.setdefault(f["category"], {"workstream": f["category"], "High": 0, "Medium": 0, "Low": 0, "at_stake": 0.0})
        w[f["severity"]] = w.get(f["severity"], 0) + 1
        sk = (stakes or {}).get(f["finding_id"])
        if sk:
            w["at_stake"] += sk["amount_m"]
    qs = mem.questions(deal_id)
    q_by: dict[str, dict] = {}
    for q in qs:
        k = q.get("category") or q.get("workstream") or "General"
        row = q_by.setdefault(k, {"workstream": k})
        row[q["status"]] = row.get(q["status"], 0) + 1
    return {"by_workstream": sorted(by_ws.values(), key=lambda x: -(x["High"] * 3 + x["Medium"] * 2 + x["Low"])),
            "by_agent": [{"agent": a, "findings": sum(1 for f in fs if f["owner"] == a)} for a in sorted({f["owner"] for f in fs})],
            "questions": list(q_by.values()),
            "confidence": [{"confidence": f.get("confidence") or 0, "severity": f["severity"], "title": f["title"]} for f in fs]}


def claims_deviation(claims: list[dict]) -> list[dict]:
    out = []
    for c in claims or []:
        try:
            a, b = float(c["claimed"]), float(c["actual"])
        except (TypeError, ValueError):
            continue
        if a:
            out.append({"metric": c["label"], "claimed": a, "actual": b, "deviation_pct": round(100 * (b - a) / abs(a), 1),
                        "severity": c.get("severity")})
    return sorted(out, key=lambda x: x["deviation_pct"])
