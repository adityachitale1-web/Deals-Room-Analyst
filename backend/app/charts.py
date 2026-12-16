"""Data for the dashboard visuals. Data-room charts read the Mapper's standard views
(std_customers, std_ledger, ...) or locate rows in the seller's workbook by label, and
deal charts read shared deal memory, so the visuals and the findings can never disagree.
A chart whose data is not in the room is simply left out."""
from __future__ import annotations

import re

from app.agents.playbook import FORWARD, RECURRING, workbooks
from app.memory.store import get_memory
from app.rules import deal
from app.tools import grid
from app.tools.cells import overrides
from app.tools.sql import records
from app.vdr.mapper import has, load_map

SEVERITIES = ["High", "Medium", "Low"]
FZ = r"\bfz(e|co|-?llc)\b|free ?zone"


def _years() -> dict:
    cols = load_map().get("datasets", {}).get("customers", {}).get("columns", {})
    return {"prior": (cols.get("revenue_prior") or {}).get("year"), "current": (cols.get("revenue_current") or {}).get("year")}


def _ebitda_bridge(deal_id: str | None) -> dict | None:
    """Reported -> management adjusted (from the workbook's formulas) -> diligence adjusted (from the verified finding)."""
    wb = next(iter(workbooks()), None)
    br = grid.ebitda_bridge(wb) if wb else None
    if not br:
        return None
    col = grid._col_letter(br.amount_col)
    steps = [{"label": br.start.label, "value": br.start.num_at(br.amount_col), "kind": "start", "cell": f"{br.sheet}!{col}{br.start.row}"}]
    for label, amt, ok, cat, r in br.items:
        bad = re.search(RECURRING, label, re.I) or re.search(FORWARD, f"{label} {cat or ''}", re.I)
        steps.append({"label": label, "value": amt, "kind": "addback", "supported": bool(ok and not bad),
                      "cell": f"{br.sheet}!{col}{r.row}"})
    total = br.end.num_at(br.amount_col) if br.end else round(sum(s["value"] for s in steps), 2)
    typed = next((o["typed_value"] for o in overrides() if o["file"] == wb and re.search(r"adjusted ebitda", o.get("label") or "", re.I)), None)
    out = {"steps": steps, "formula_total": total, "typed_summary": typed, "diligence": [], "diligence_total": None}
    if deal_id:
        f = next((f for f in get_memory().findings(deal_id) if f["check_id"] == "F-QOE-ADDBACKS" and f["status"] == "verified"), None)
        if f:
            m = f["metric"]
            if m.get("rent_gap_m"):
                out["diligence"] = [{"label": "Related-party rent at market", "value": -m["rent_gap_m"]}]
            out["diligence_total"] = m.get("diligence_adjusted_m")
    return out


def _price_bridge(deal_id: str) -> dict | None:
    from app.agents.memo import price_implications

    px = price_implications(get_memory().findings(deal_id), deal_id)
    if not px:
        return None
    return {k: v for k, v in px.items() if k != "calcs"}


def _revenue_mix() -> dict | None:
    if not has("ledger", "period", "amount", "category"):
        return None
    loc = "location" if has("ledger", "location") else "NULL"
    ent = "entity" if has("ledger", "entity") else "NULL"
    rows = records(f"""SELECT CAST(period AS VARCHAR) AS month, {loc} AS channel, {ent} AS entity, ROUND(SUM(amount),2) AS amount
        FROM std_ledger WHERE regexp_matches(lower(category), 'revenue|sales|turnover') AND NOT regexp_matches(lower(category), 'cost|cogs|expense') GROUP BY 1,2,3 ORDER BY 1""", limit=2000)
    if not rows:
        return None
    months: dict[str, dict] = {}
    series: dict[str, bool] = {}
    for r in rows:
        ch = str(r["channel"] or "Revenue")
        flagged = bool(r["entity"] and re.search(FZ, str(r["entity"]), re.I) and re.search(r"mainland|onshore", ch, re.I))
        key = "Free zone entity billing mainland customers" if flagged else ch
        series[key] = series.get(key, False) or flagged
        q = months.setdefault(r["month"][:7], {"month": r["month"][:7]})
        q[key] = round(q.get(key, 0) + r["amount"], 2)
    keys = sorted(series, key=lambda k: (series[k], k))
    return {"series": [{"key": k, "highlight": series[k]} for k in keys], "rows": list(months.values())}


def chart_data(deal_id: str | None = None) -> dict:
    out: dict = {"currency": deal()["currency"], "years": _years(), "revenue": _revenue_mix(),
                 "ebitda_bridge": _ebitda_bridge(deal_id), "concentration": [], "cohort": [], "renewals": []}
    if has("customers", "customer", "revenue_current"):
        out["concentration"] = records("""WITH r AS (SELECT customer, revenue_current AS rev,
            ROW_NUMBER() OVER (ORDER BY revenue_current DESC) AS rank FROM std_customers WHERE revenue_current IS NOT NULL)
            SELECT rank, customer, ROUND(rev,2) AS revenue,
            ROUND(100*SUM(rev) OVER (ORDER BY rank)/(SELECT SUM(rev) FROM r),1) AS cumulative_pct
            FROM r WHERE rank <= 15 ORDER BY rank""")
    ds = "cohort" if has("cohort", "customer", "revenue_prior", "revenue_current") else \
        "customers" if has("customers", "customer", "revenue_prior", "revenue_current") else None
    if ds:
        out["cohort"] = records(f"""WITH t AS (SELECT customer, revenue_prior, revenue_current FROM std_{ds}
            WHERE revenue_prior > 0 ORDER BY revenue_prior DESC LIMIT 20)
            SELECT customer, ROUND(revenue_prior,2) AS prior, ROUND(revenue_current,2) AS current,
            ROUND(100*(revenue_current-revenue_prior)/revenue_prior,1) AS yoy_change_pct FROM t ORDER BY yoy_change_pct ASC LIMIT 8""")
    if has("customers", "contract_end", "revenue_current"):
        as_of = deal()["as_of"]
        out["renewals"] = records(f"""SELECT CASE WHEN CAST(contract_end AS DATE) < DATE '{as_of}' THEN 'Past due'
            WHEN CAST(contract_end AS DATE) < DATE '{as_of}' + INTERVAL 6 MONTH THEN '0-6 months'
            WHEN CAST(contract_end AS DATE) < DATE '{as_of}' + INTERVAL 12 MONTH THEN '6-12 months'
            ELSE 'Over 12 months' END AS bucket, ROUND(SUM(revenue_current),1) AS revenue, COUNT(*) AS customers
            FROM std_customers WHERE contract_end IS NOT NULL GROUP BY 1""")
        order = ["Past due", "0-6 months", "6-12 months", "Over 12 months"]
        out["renewals"].sort(key=lambda r: order.index(r["bucket"]))

    if deal_id:
        mem = get_memory()
        findings = [f for f in mem.findings(deal_id) if f["status"] == "verified" and f["kind"] == "risk"]
        cats = sorted({f["category"] for f in mem.findings(deal_id)})
        out["heatmap"] = {"categories": cats, "severities": SEVERITIES,
                          "cells": [{"category": c, "severity": s,
                                     "count": sum(1 for f in findings if f["category"] == c and f["severity"] == s),
                                     "titles": [f["title"] for f in findings if f["category"] == c and f["severity"] == s]}
                                    for c in cats for s in SEVERITIES]}
        facts = {f["fact_id"]: f for f in mem.facts(deal_id)}
        seen, claims = set(), []
        for d in mem.discrepancies(deal_id):
            if d["value_a"] is None or d["key"] in seen:
                continue
            seen.add(d["key"])
            a, b = facts.get(d["fact_a"]) or {}, facts.get(d["fact_b"]) or {}
            claims.append({"key": d["key"], "label": d["label"], "unit": d["unit"], "claimed": d["value_a"],
                           "actual": d["value_b"], "claimed_by": a.get("asserted_by"), "actual_from": b.get("asserted_by"),
                           "severity": d["severity"]})
        out["claims_vs_reality"] = claims
        out["price_bridge"] = _price_bridge(deal_id)
    return out
