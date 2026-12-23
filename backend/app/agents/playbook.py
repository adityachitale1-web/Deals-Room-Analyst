"""The specialists' playbooks (Financial & QoE, Legal & Contract Risk, Commercial & Market).

Each `Check` is one work item a specialist knows how to do, written for ANY data room:

- documents are found by their standard type ("the audited accounts", "the CIM"),
  assigned by the Data Room Mapper (app/vdr/mapper.py), never by file name;
- spreadsheets are read through standard views (`std_customers.revenue_current`,
  `std_ledger.amount`, ...) that the Mapper builds over whatever the seller uploaded;
- workbooks are navigated by row labels ("Reported EBITDA", "DSO"), not cell addresses;
- local rules (tax rates, gratuity formula, quotas, licence scope) come from the
  jurisdiction pack and are cited as evidence.

When the data a check needs is not in the room, it returns a *gap* finding ("not found
in VDR") that becomes a request to the seller; it never guesses.

A check returns a draft finding plus any canonical `facts` it established; the fact
store compares them with what the seller claimed and logs discrepancies itself.
Which checks run is decided by the deal's packs (`deal()["checks"]`).
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Callable

from app.agents.toolbelt import belt, calc, ev_cells, ev_doc, ev_sql
from app.agents.wording import WORDING, lines as wording_lines
from app.rules import deal, has_rule, money, rule_ref, rules
from app.tools import grid
from app.tools.extract import first_number, money_after, table_value, unit_scale
from app.vdr.ingest import connect
from app.vdr.mapper import TYPE_LABEL, has, load_map

OWNERS = {
    "financial": "Financial & QoE Agent",
    "legal": "Legal & Contract Risk Agent",
    "commercial": "Commercial & Market Agent",
}
CATEGORY = {"financial": "Financial & QoE", "legal": "Legal & Regulatory", "commercial": "Commercial & Market"}


# ================================================================= helpers: find things in any data room

def files_of(doc_type: str, latest: bool = True) -> list[str]:
    """Files of a standard document type, newest first."""
    with connect() as con:
        rows = con.execute(f"""SELECT file FROM documents WHERE doc_type=? AND duplicate_of IS NULL
                               {'AND is_latest' if latest else ''} ORDER BY doc_date DESC NULLS LAST, file""",
                           [doc_type]).fetchall()
    return [r[0] for r in rows]


def find_in(types: str | list[str], pattern: str, note: str) -> dict | None:
    """First sentence (or table line) matching `pattern` in documents of the given types."""
    denied = None
    for t in [types] if isinstance(types, str) else types:
        for f in files_of(t):
            try:
                ev = ev_doc(f, pattern, note)
            except PermissionError as e:
                denied = e
                continue
            if ev:
                return ev
    if denied:
        raise denied
    return None


LOOKALIKE = [(r"customer|revenue", r"customer|client|revenue|sales"), (r"roster|headcount|gratuity", r"census|payroll|headcount|employee|staff"),
             (r"ebitda", r"ebitda|qoe|quality of earnings|bridge"), (r"debt", r"net debt|balance sheet|management accounts|facility"),
             (r"pipeline", r"pipeline|opportunit"), (r"ledger", r"ledger|trial balance")]


def lookalikes(need: str) -> list[str]:
    """Spreadsheets whose name or sheet names suggest they hold what a check needs, although they could not be mapped."""
    rx = next((f for n, f in LOOKALIKE if re.search(n, need, re.I)), None)
    if not rx:
        return []
    with connect() as con:
        rows = con.execute("""SELECT d.file, string_agg(DISTINCT c.sheet, ' ') FROM documents d JOIN cells c USING (doc_id)
                              WHERE d.is_latest AND d.duplicate_of IS NULL GROUP BY 1 ORDER BY 1""").fetchall()
    by_name = [f for f, _ in rows if re.search(rx, f.replace("_", " "), re.I)]
    return (by_name or [f for f, sheets in rows if re.search(rx, sheets or "", re.I)])[:2]


def gap(title: str, needs: str, owner_hint: str = "") -> dict:
    """An honest 'not found in VDR' result, which becomes a request to the seller."""
    near = lookalikes(title + " " + needs)
    if near:   # say "I could not read it", never "the seller did not provide it"
        names = ", ".join(near)
        return {"title": f"Could not read {title} from {names}", "kind": "gap", "severity": "Low",
                "claim": f"{names} looks like the right file, but the agents could not match its layout to what this check needs "
                         f"({needs}), so this was not assessed. {owner_hint}".strip(),
                "so_what": "Open the file yourself. This is a limit of the tool, not a missing document.",
                "metric": {"unread": len(near)}, "evidence": [{"type": "gap", "note": "Not assessed: layout not recognised", "detail": names}]}
    return {"title": f"Not found in VDR: {title}", "kind": "gap", "severity": "Low",
            "claim": f"The data room has no {needs}, so this was not assessed. {owner_hint}".strip(),
            "so_what": "Ask the seller for it before relying on management's numbers in this area.",
            "metric": {}, "evidence": [{"type": "gap", "note": "Not found in VDR", "detail": f"No {needs} in the data room"}]}


def fact(key: str, value: float, source: dict, asserted_by: str = "data room", kind: str = "data") -> dict | None:
    spec = deal()["fact_keys"].get(key)
    if not spec or value is None:
        return None
    return {"key": key, "label": spec["label"], "value": float(value), "unit": spec["unit"], "kind": kind,
            "asserted_by": asserted_by, "source": source}


def facts(*fs) -> list[dict]:
    return [f for f in fs if f]


def src(ev: dict) -> dict:
    """Compact citation for a fact, taken from an evidence item."""
    if ev.get("type") == "sql":
        s = (ev.get("sources") or [{}])[0]
        return {"type": "sql", "file": s.get("file"), "path": s.get("path"), "table": s.get("table"), "sql": ev["sql"]}
    keep = ("type", "file", "path", "page", "bbox", "sheet", "range", "quote", "status", "version", "doc_date")
    return {k: ev.get(k) for k in keep if ev.get(k) is not None}


def num(ev: dict | None, pattern: str) -> float | None:
    """The number captured by group 1 of `pattern` in a cited quote (number and citation are the same text)."""
    return first_number((ev or {}).get("quote"), pattern)


def years() -> tuple[int | None, int | None]:
    cols = load_map().get("datasets", {}).get("customers", {}).get("columns", {}) or \
        load_map().get("datasets", {}).get("cohort", {}).get("columns", {})
    return (cols.get("revenue_prior") or {}).get("year"), (cols.get("revenue_current") or {}).get("year")


def fy(y: int | None) -> str:
    return f"FY{y}" if y else "the latest year"


def period_end() -> str:
    d = deal()
    if d.get("fiscal_year_end"):
        return str(d["fiscal_year_end"])
    y = years()[1]
    return f"{y}-12-31" if y else str(d.get("as_of"))


def as_of() -> str:
    return str(deal().get("as_of") or dt.date.today().isoformat())


def benchmark(metric_rx: str, note: str) -> tuple[dict | None, float | None]:
    if not has("benchmarks", "metric", "value"):
        return None, None
    e = ev_sql(f"SELECT metric, value FROM std_benchmarks WHERE regexp_matches(lower(metric), '{metric_rx}') ORDER BY metric", note)
    return (e, e["rows"][0][1]) if e["rows"] else (None, None)


def doc_scale(file: str) -> float:
    """Multiplier from a document's table figures to millions: 0.001 when it says its amounts are in thousands."""
    with connect() as con:
        text = " ".join(r[0] or "" for r in con.execute(
            "SELECT b.text FROM blocks b JOIN documents d USING (doc_id) WHERE d.file=? ORDER BY b.seq LIMIT 60", [file]).fetchall())
    return unit_scale(text) or 1.0


def line_amount(types: list[str], label: str, note: str) -> tuple[dict | None, float | None]:
    """An amount from a statement line ('Bank borrowings | 70.0 | 60.0') or a sentence ('a term loan of AED 60.0m')."""
    ev = find_in(types, label, note)
    if not ev:
        return None, None
    q = ev.get("quote") or ""
    if "|" in q:
        v = table_value(q)
        v = v * doc_scale(ev["file"]) if v is not None else None
    else:
        v = money_after(q, label)
    return ev, v


def workbooks() -> list[str]:
    return files_of("qoe_workbook") + [f for f in files_of("management_accounts") if f.lower().endswith(".xlsx")]


def _forecast_books() -> list[str]:
    """Workbooks that may hold the seller's forecast: the QoE and management workbooks, then any business plan."""
    return workbooks() + [f for f in files_of("business_plan") if f.lower().endswith((".xlsx", ".xlsm"))]


@dataclass
class Check:
    id: str
    owner: str
    title: str
    run: Callable[[], dict | None]
    corroborate: Callable[[dict], list[dict]] | None = None
    follow_up: bool = False
    question: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def category(self) -> str:
        return CATEGORY[self.owner]

    @property
    def agent(self) -> str:
        return OWNERS[self.owner]


# ================================================================= FINANCIAL & QoE

def _ledger_revenue() -> tuple[dict | None, float | None]:
    if not has("ledger", "category", "amount"):
        return None, None
    led = ev_sql("SELECT ROUND(SUM(amount),2) AS revenue FROM std_ledger WHERE regexp_matches(lower(category), 'revenue|sales|turnover|income') "
                 "AND NOT regexp_matches(lower(category), 'cost|cogs|expense|other income|finance|interest')", "Revenue in the general ledger")
    v = led["rows"][0][0] if led["rows"] else None
    return (led, abs(v)) if v else (None, None)   # ledgers often book revenue as a credit (negative)


def partial_list(listed: float) -> tuple[dict, float, float, float] | None:
    """The accounts' total revenue when the customer list covers clearly less of it (for example wholesale customers
    only), as (evidence, latest, prior, list's share in %). None when the list is the whole business or nothing shows it."""
    for wb in workbooks():
        for r in grid.rows(wb):
            if not re.fullmatch(r"\s*(?:total |net )?(?:revenue|turnover|sales)\s*", r.label, re.I) or len(r.numbers) < 2:
                continue
            head = grid.header(wb, r.sheet, r.row)
            ys = {c: y for c, _n, _a in r.numbers if (y := grid._year(head.get(c))) and not re.search(r"budget|forecast|plan", head.get(c) or "", re.I)}
            p, c = years()
            now, was = next((x for x, y in ys.items() if y == c), None), next((x for x, y in ys.items() if y == p), None)
            if not now or not was or len(set(ys.values())) != len(ys):
                continue   # several columns per year: a monthly table, not annual totals
            scale = grid.sheet_scale(wb, r.sheet)
            tot, prev = r.num_at(now) * scale, r.num_at(was) * scale
            if tot and prev and listed < 0.9 * tot:
                return (ev_cells(wb, r.sheet, f"{r.values[0][2]}:{r.values[-1][2]}", "Total revenue in the accounts"), round(tot, 3), round(prev, 3),
                        round(100 * listed / tot, 1))
            return None
    return None


def f_rev_trend():
    p, c = years()
    if not has("customers", "revenue_current", "revenue_prior"):
        out = gap("revenue by customer for two years", "customer list with revenue for the last two years")
        led, v = _ledger_revenue()
        if led:   # the seller's revenue claim can still be tested against the books
            out["facts"] = facts(fact("revenue_m", v, src(led), "general ledger"))
        return out
    e = ev_sql("""SELECT ROUND(SUM(revenue_prior),1) AS prior_year, ROUND(SUM(revenue_current),1) AS latest_year
                  FROM std_customers""", f"Revenue {fy(p)} and {fy(c)}, customer list")
    a, b = e["rows"][0]
    part = partial_list(b or 0)
    tie = ""
    if part:
        tie = f" The customer list covers only {money(b)} of this ({part[3]:g}%), so customer figures describe that part of the business."
        listed, a, b = e, part[2], part[1]
        e = part[0]
    g = calc("change_pct", old=a, new=b)
    ev = [e, g] + ([listed] if part else [])
    if has("ledger", "category", "amount"):
        led = ev_sql("SELECT ROUND(SUM(amount),1) AS revenue FROM std_ledger WHERE regexp_matches(lower(category), 'revenue|sales|turnover|income') AND NOT regexp_matches(lower(category), 'cost|cogs|expense|other income|finance|interest')",
                     f"{fy(c)} revenue in the general ledger")
        if led["rows"] and led["rows"][0][0] is not None:
            ev.append(led)
            tie = f" The general ledger shows {money(led['rows'][0][0])}."
    kind, sev = ("strength", "Low") if g["result"] >= 5 else ("risk", "Medium") if g["result"] < 0 else ("observation", "Low")
    return {"title": f"Revenue {'grew' if g['result'] >= 0 else 'fell'} {abs(g['result'])}% to {money(b)} in {fy(c)}",
            "kind": kind, "severity": sev,
            "claim": f"Revenue moved from {money(a)} in {fy(p)} to {money(b)} in {fy(c)} ({g['result']:+g}%).{tie}",
            "so_what": "Growth supports the equity story only if the quality of the earnings behind it holds up.",
            "metric": {"growth_pct": g["result"], "revenue_m": b}, "evidence": ev,
            "facts": facts(fact("arr_m", b, src(e), "customer list"),
                           fact("revenue_m", abs(led["rows"][0][0]), src(led), "general ledger") if tie else fact("revenue_m", b, src(e), "customer list"))}


RECURRING = r"contribution|fine|penalt|levy|levies|recurring"
FORWARD = r"run[- ]rate|savings|synerg|pro ?forma|annuali[sz]ed|expected"


def _related_lease() -> dict | None:
    """A lease from a related party, priced against the market-rent benchmark when the room has one."""
    lease = find_in("lease", r"(?:annual |yearly )?rent of", "Lease: rent and area")
    files = files_of("lease")
    rel = None
    for f in files:
        hit = ev_doc(f, r"related party|owned by|chairman|shareholder|director|founder|family", "Lease: landlord is a related party")
        if hit:
            rel = hit
            lease = ev_doc(f, r"rent of", "Related-party lease: rent and area") or lease
            break
    if not rel or not lease:
        return None
    rent = money_after(lease["quote"], r"rent of")
    sqm = num(lease, r"([\d,]+) (?:square met|sq\.? ?m|sqm|square f)")
    bench, per = benchmark("market rent", "Market rent benchmark")
    out = {"lease": lease, "rel": rel, "rent": rent, "sqm": sqm, "bench": bench}
    if rent and sqm and per:
        market = calc("product", a=sqm, b=per / 1e6)
        out |= {"market": market, "gap": calc("total", values=[market["result"], -rent])}
    return out


def f_qoe_addbacks():
    wb = next(iter(workbooks()), None)
    br = grid.ebitda_bridge(wb) if wb else None
    if not br:
        return gap("EBITDA bridge", "quality of earnings workbook with an EBITDA bridge")
    rep = br.amount(br.start)
    e = ev_cells(wb, br.sheet, br.range, "Management's EBITDA bridge, with support references")
    items = br.items
    unsupported = [(n, v) for n, v, ok, cat, _ in items if not ok]
    forward = [(n, v) for n, v, ok, cat, _ in items if ok and re.search(FORWARD, f"{n} {cat or ''}", re.I)]
    history = {n for n, v, ok, cat, r in items if not re.search(r"exceptional|remuneration|compensation|salary|personal|\brent", n, re.I)
               and (len(grid.earlier_years(wb, br, r)) >= 2 or grid.same_cost_before([w for w in workbooks() if w != wb], n))}
    recurring = [(n, v) for n, v, ok, cat, _ in items if ok and (n, v) not in forward and (re.search(RECURRING, n, re.I) or n in history)]
    accepted = [(n, v) for n, v, ok, *_ in items if ok and (n, v) not in forward + recurring]
    mgmt = calc("bridge", start=rep, items={n: v for n, v, *_ in items}, label="Management adjusted EBITDA")
    dil_items = {n: v for n, v in accepted}
    rp = _related_lease()
    ev = [e, mgmt]
    rent_txt = ""
    if rp and rp.get("gap") and rp["gap"]["result"] > 0:
        dil_items["Related-party rent at market"] = -rp["gap"]["result"]
        ev += [rp["lease"], rp["bench"], rp["market"], rp["gap"]]
        rent_txt = f", and charging the related-party lease at market rent ({money(rp['gap']['result'])} more a year)"
    dil = calc("bridge", start=rep, items=dil_items, label="Diligence-adjusted EBITDA")
    out_items = unsupported + recurring + forward
    unsup = calc("total", values=[v for _, v in out_items] or [0])
    ev += [dil, unsup]
    reasons = []
    if unsupported:
        reasons.append(f"{len(unsupported)} cite no support ({', '.join(n for n, _ in unsupported)})")
    if recurring:
        reasons.append(f"{len(recurring)} recur every year ({', '.join(n for n, _ in recurring)})")
    if forward:
        reasons.append(f"{len(forward)} are forward-looking savings, not earnings ({', '.join(n for n, _ in forward)})")
    if not reasons and not rent_txt and not br.support_column:
        return {"title": f"{money(mgmt['result'] - rep, 2)} of EBITDA add-backs come without a support reference", "kind": "risk", "severity": "Medium",
                "claim": f"The bridge goes from reported EBITDA of {money(rep)} to {money(mgmt['result'], 2)} with {len(items)} add-backs "
                         f"({', '.join(n for n, *_ in items)}). The sheet does not say what supports them, so they were not tested here.",
                "so_what": "Ask for the invoice or agreement behind each one, and check whether the same cost appears in earlier years.",
                "metric": {"reported_ebitda_m": rep, "mgmt_adjusted_m": mgmt["result"]}, "evidence": [x for x in ev if x],
                "facts": facts(fact("adjusted_ebitda_m", mgmt["result"], src(e), "management's bridge, untested"))}
    if not reasons and not rent_txt:
        return {"title": "Management's EBITDA add-backs are supported", "kind": "strength", "severity": "Low",
                "claim": f"All {len(items)} add-backs from reported EBITDA of {money(rep)} to {money(mgmt['result'], 2)} cite support.",
                "so_what": "Adjusted EBITDA can be used as the pricing base, subject to testing the support.",
                "metric": {"reported_ebitda_m": rep, "mgmt_adjusted_m": mgmt["result"], "diligence_adjusted_m": mgmt["result"]},
                "evidence": ev, "facts": facts(fact("adjusted_ebitda_m", mgmt["result"], src(e), "diligence-adjusted EBITDA"))}
    sev = "High" if unsup["result"] >= 0.05 * mgmt["result"] else "Medium"
    return {"title": f"{money(unsup['result'], 2)} of EBITDA add-backs do not hold up", "kind": "risk", "severity": sev,
            "claim": f"Management adds {money(round(mgmt['result'] - rep, 2), 2)} to reported EBITDA of {money(rep)}. Of the "
                     f"{len(items)} add-backs, " + "; ".join(reasons) + f". Removing them{rent_txt} gives diligence-adjusted "
                     f"EBITDA of {money(dil['result'])} against {money(mgmt['result'], 2)} on management's formulas.",
            "so_what": "Price is a multiple of adjusted EBITDA, so every unit added back without support inflates the price by that multiple.",
            "metric": {"reported_ebitda_m": rep, "mgmt_adjusted_m": mgmt["result"], "diligence_adjusted_m": dil["result"],
                       "disallowed_m": unsup["result"], "rent_gap_m": (rp or {}).get("gap", {}).get("result") if rp and rp.get("gap") else 0},
            "evidence": [x for x in ev if x],
            "facts": facts(fact("adjusted_ebitda_m", dil["result"], {"type": "calc", "file": wb, "sheet": br.sheet,
                                                                      "range": br.range, "note": "Diligence bridge"},
                                asserted_by="diligence-adjusted EBITDA"))}


def f_qoe_override():
    from app.tools.cells import overrides

    books = set(workbooks()) | set(files_of("cim"))
    ovs = [o for o in overrides(belt().role) if o["file"] in books]
    belt()._log("list_overrides", {"files": sorted(books)}, {"overrides": len(ovs)}, [{"file": f} for f in books])
    if not ovs:
        return None
    ev, parts, fs = [], [], []
    for o in ovs[:6]:
        ev.append(ev_cells(o["file"], o["sheet"], f"{o['cell']}:{o['cell']}", f"Hardcoded value in {o['sheet']}!{o['cell']}"))
        label = (o.get("label") or "").split(" / ")[0] or o["cell"]
        if o.get("expected_value") is not None:
            parts.append(f"{o['sheet']}!{o['cell']} ({label}) is typed as {o['typed_value']:g} where its row's formula "
                         f"({o.get('expected_formula')}) gives {o['expected_value']:.2f}")
        else:
            parts.append(f"{o['sheet']}!{o['cell']} ({label}) is a typed {o['typed_value']:g} where a link or formula is expected")
        if re.search(r"adjusted ebitda", label, re.I):
            br = grid.ebitda_bridge(o["file"])
            if br and br.end and br.amount(br.end) is not None:
                val = br.amount(br.end)
                b = ev_cells(o["file"], br.sheet, grid.span(br.end, [br.amount_col]), "Adjusted EBITDA from the bridge formulas")
                d = calc("change_pct", old=val, new=o["typed_value"] * br.scale)
                parts[-1] += f"; the bridge itself computes {money(val, 2)} ({d['result']:+g}%)"
                ev += [b, d]
                fs.append(fact("adjusted_ebitda_m", o["typed_value"] * br.scale, src(ev[0]), "management (QoE summary)", "claim"))
    up = sum(1 for o in ovs if o.get("expected_value") is None or o["typed_value"] > o["expected_value"])
    return {"title": f"{len(ovs)} hardcoded overrides in the seller's model", "kind": "risk",
            "severity": "High" if up else "Medium",
            "claim": "In the workbook, " + "; ".join(parts) + ".",
            "so_what": "Typing over formulas is a classic way to flatter a model; test every figure that feeds the price.",
            "metric": {"overrides": len(ovs), "upward": up}, "evidence": ev, "facts": facts(*fs)}


def _ledger_ebitda() -> tuple[dict | None, float | None]:
    if not has("ledger", "amount"):
        return None, None
    excl = "depreciation|amorti[sz]ation|interest|finance cost|income tax|corporate tax|d&a"
    where = f"WHERE NOT regexp_matches(lower(COALESCE(category,'') || ' ' || COALESCE(subcategory,'')), '{excl}')" \
        if has("ledger", "category") else ""
    e = ev_sql(f"SELECT ROUND(SUM(amount),2) AS ebitda FROM std_ledger {where}", "EBITDA from the general ledger")
    return e, e["rows"][0][0]


def f_ledger_tie():
    e, led = _ledger_ebitda()
    d, ma = line_amount(["management_accounts"], r"\bEBITDA\b(?! margin)(?: for the (?:year|period))?(?: was)?", "EBITDA in the management accounts")
    if e is None or ma is None or led is None:
        return None
    gap_ = calc("total", values=[ma, -led])
    if abs(gap_["result"]) < max(0.05, 0.01 * abs(led)):
        return {"title": "Management accounts tie to the ledger", "kind": "strength", "severity": "Low",
                "claim": f"EBITDA of {money(ma)} in the management accounts agrees with the ledger ({money(led)}).",
                "so_what": "The monthly reporting can be relied on as a base.", "metric": {}, "evidence": [e, d, gap_]}
    return {"title": f"Management accounts {'overstate' if gap_['result'] > 0 else 'understate'} EBITDA against the ledger",
            "kind": "risk", "severity": "Medium",
            "claim": f"The management accounts report EBITDA of {money(ma)}, but the general ledger gives {money(led)}, "
                     f"a difference of {money(abs(gap_['result']))}. " + ((d or {}).get("quote") or "")[:0],
            "so_what": "The board has been looking at a different number from the books; underwrite the ledger figure.",
            "metric": {"ledger_ebitda_m": led, "mgmt_accounts_ebitda_m": ma}, "evidence": [e, d, gap_]}


DEBT_LBL = r"(?:bank borrowings|borrowings|term loan|bank loans?|loans and borrowings|senior debt|bank debt)"
RP_LBL = r"(?:due to related part(?:y|ies)|amounts due to related parties|shareholder loans?|loans? from (?:the )?(?:shareholders?|chairman|founder|director))"
CASH_LBL = r"cash and (?:cash )?equivalents|^cash\b|cash at bank"


def _book_debt():
    """Bank debt and cash from one sheet of a workbook: every borrowing line in the latest column."""
    for wb in workbooks():
        by_sheet: dict[str, list] = {}
        for r in grid.rows(wb):
            by_sheet.setdefault(r.sheet, []).append(r)
        for sheet, rs in by_sheet.items():
            debt = [r for r in rs if r.numbers and re.search(r"term loan|revolving|overdraft|" + DEBT_LBL, r.label, re.I)
                    and not re.search(r"\btotal\b|\bnet\b|interest|finance (?:cost|charge)|repa(?:id|yment)|drawn|proceeds|related|shareholder|limit", r.label, re.I)]
            cash = next((r for r in rs if r.numbers and re.search(CASH_LBL + r"|cash and bank", r.label, re.I)), None)
            if not debt or not cash:
                continue
            col = grid.latest_column(debt[0], grid.header(wb, sheet, debt[0].row))
            scale = grid.sheet_scale(wb, sheet)
            vals = [abs(r.num_at(col)) * scale for r in debt if r.num_at(col) is not None]
            c = cash.num_at(col)
            if not vals or c is None:
                continue
            return (ev_cells(wb, sheet, f"{debt[0].values[0][2]}:{debt[-1].values[-1][2]}", "Bank borrowings"), round(sum(vals), 6),
                    ev_cells(wb, sheet, f"{cash.values[0][2]}:{cash.values[-1][2]}", "Cash"), round(abs(c) * scale, 6))
    return None


def f_debt():
    acc = ["audited_accounts", "management_accounts"]
    loan, bank = line_amount(acc, r"^(?!.*(?:finance (?:cost|expense|charge)|interest|repayment|proceeds|drawdown)).*" + DEBT_LBL, "Bank borrowings")
    bank = abs(bank) if bank is not None else None
    rp, sh = line_amount(acc, RP_LBL, "Loans from related parties")
    cash_ev, cash = line_amount(acc, CASH_LBL, "Cash")
    book = _book_debt()
    if book:   # the latest balance sheet in a workbook beats last year's signed accounts
        loan, bank, cash_ev, cash = book
    if bank is None and sh is None:
        return gap("debt schedule", "balance sheet or debt schedule showing borrowings")
    nd = calc("total", values=[bank or 0, sh or 0, -(cash or 0)])
    coc = find_in(["shareholder_loan", "debt_agreement"], r"change of control", "Debt: change-of-control repayment")
    parts = [f"bank debt of {money(bank)}" if bank else None, f"{money(sh)} owed to related parties" if sh else None]
    return {"title": f"Net debt is {money(nd['result'])}" + (" once related-party loans are counted" if sh else ""),
            "kind": "risk", "severity": "Medium",
            "claim": f"The accounts show {' and '.join(p for p in parts if p)}, less cash of {money(cash or 0)}: net debt of "
                     f"{money(nd['result'])}." + (" Debt falls due on a change of control." if coc else ""),
            "so_what": "On a cash-free, debt-free basis every unit of debt and debt-like item comes off the equity price.",
            "metric": {"net_debt_m": nd["result"], "shareholder_loan_m": sh or 0, "bank_debt_m": bank or 0},
            "evidence": [x for x in [loan, rp, cash_ev, coc, nd] if x],
            "facts": facts(fact("net_debt_m", nd["result"], src(loan or rp), "audited accounts"))}


RATIO = r"(\d{1,2}(?:\.\d{1,2})?)\s*(?:x\b|times|:\s*1|to 1)?"


def f_covenant():
    """Debt covenant on earnings as reported. Lenders often limit or refuse add-backs, so headroom on the seller's
    adjusted EBITDA may not exist on the definition in the loan agreement."""
    book = _book_debt()
    br = wb = None
    for wb in workbooks():
        br = grid.ebitda_bridge(wb)
        if br:
            break
    if not book or not br or not br.amount(br.start):
        return None
    limit = ev = None
    for x in wording_lines():
        if x.file not in files_of("debt_agreement") + files_of("covenant_compliance") or \
                not re.search(r"debt\b.{0,30}(?:to|/|:).{0,20}ebitda|leverage", x.text + " " + x.context, re.I):
            continue
        if not re.search(r"(?:not |no )(?:more|greater|exceed|higher)|maximum|exceed|at most", x.text + " " + x.context, re.I):
            continue
        year = re.search(r"\b20\d\d\b", period_end())
        said = re.search(r"(?:(?:more|greater|higher) than|maximum(?: of)?|exceed|at most)\D{0,20}(\d{1,2}\.\d{1,2})", x.text, re.I)
        if not said and x.file not in files_of("debt_agreement"):
            continue   # a certificate lists past results; only its stated limit counts
        if not said and x.context and year and year.group() not in x.text and re.search(r"20\d\d", x.context):
            continue   # a table of test dates: read the row for the balance sheet date
        nums = [float(n) for n in re.findall(r"(?<![\d.,-])" + RATIO, re.sub(r"\d{1,2} [A-Z][a-z]+ 20\d\d", "", x.text)) if 1 < float(n) < 10 and "." in n]
        if nums or said:
            limit, ev = (float(said.group(1)) if said else nums[0]), x.ev
            break
    if not limit:
        return None
    loan, bank, cash_ev, cash = book
    rep, adj = br.amount(br.start), br.amount(br.end) if br.end else None
    nd = calc("total", values=[bank, -cash])
    on_rep = calc("multiple", value=nd["result"], base=rep)
    if on_rep["result"] <= limit:
        return None
    on_adj = round(nd["result"] / adj, 2) if adj else None
    return {"title": f"Leverage is {on_rep['result']}x on reported EBITDA, above the {limit:g}x covenant", "kind": "risk", "severity": "High",
            "claim": f"Net debt of {money(nd['result'])} is {on_rep['result']}x reported EBITDA of {money(rep)}, against a limit of {limit:g}x."
                     + (f" It is {on_adj}x on the seller's adjusted EBITDA of {money(adj)}." if adj else "")
                     + " Read the loan's definition of EBITDA to see which add-backs the lender accepts.",
            "so_what": "If the lender does not accept the add-backs the covenant is breached, and the bank can demand repayment.",
            "metric": {"leverage_reported_x": on_rep["result"], "covenant_x": limit},
            "evidence": [ev, loan, cash_ev, ev_cells(wb, br.sheet, br.range, "Reported and adjusted EBITDA"), on_rep]}


def f_related_party():
    rp = _related_lease()
    rp_ev, loan = line_amount(["audited_accounts"], RP_LBL, "Related-party loan")
    if not rp:  # no lease in the room: the accounts' related-party note may still disclose one
        note = find_in(["audited_accounts", "management_accounts", "cim"],
                       r"leases?\b.{0,160}\b(?:related party|owned by (?:the|its|a) (?:chief|ceo|founder|director|chair|shareholder|owner))"
                       r"|related party.{0,160}\bleases?\b", "Accounts: related-party lease")
        if note:
            rent = money_after(note["quote"], r"rent of")
            mk = ev_doc(note["file"], r"market rent", "Accounts: market rent for the related-party property")
            mkt = money_after(mk["quote"], r"market rent[^.]{0,80}?at") if mk else None
            rp = {"rel": note, "lease": note, "rent": rent, "sqm": None, "bench": mk}
            if rent and mkt and rent > mkt:
                rp["gap"] = calc("total", values=[mkt, -rent])
                rp["market"] = {"result": mkt}
    if not rp and not loan:
        return None
    ev = [x for x in [(rp or {}).get("rel"), (rp or {}).get("lease"), (rp or {}).get("bench"), (rp or {}).get("market"),
                      (rp or {}).get("gap"), rp_ev] if x]
    coc = next((ev_doc(f, r"change of control", "Related-party lease: change of control") for f in files_of("lease")
                if rp and f == rp["lease"]["file"]), None)
    if coc:
        ev.append(coc)
    lines, metric = [], {"shareholder_loan_m": loan or 0}
    if rp and rp.get("gap") and not rp.get("sqm"):
        g = rp["gap"]["result"]
        lines.append(f"The accounts disclose a property leased from a related party at {money(rp['rent'])} a year against a market rent of "
                     f"about {money(rp['market']['result'])}: {money(abs(g))} a year {'below' if g > 0 else 'above'} market.")
        metric |= {"lease_rent_m": rp["rent"], "market_rent_m": rp["market"]["result"], "rent_gap_m": g}
    elif rp and rp.get("gap"):
        lines.append(f"A property ({rp['sqm']:,.0f} sqm) is leased from a related party at {money(rp['rent'])} a year; market rent "
                     f"is about {money(rp['market']['result'])}, {money(rp['gap']['result'])} more.")
        metric |= {"lease_rent_m": rp["rent"], "market_rent_m": rp["market"]["result"], "rent_gap_m": rp["gap"]["result"]}
    elif rp:
        lines.append(f"A property is leased from a related party{" at " + money(rp["rent"]) + " a year" if (rp["rent"] or 0) >= 0.05 else ""}; no market benchmark is in the room.")
        metric |= {"lease_rent_m": rp["rent"] or 0}
    if coc:
        lines.append("The landlord can terminate or reset the rent on a change of control.")
    if loan:
        lines.append(f"Related parties have also lent the business {money(loan)}.")
    below = bool(rp and rp.get("gap") and rp["gap"]["result"] > 0)
    return {"title": (f"Related-party rent is {money(rp['gap']['result'])} a year below market" if below
                      else "Related-party arrangements need review"),
            "kind": "risk", "severity": "High" if below else "Medium", "claim": " ".join(lines),
            "so_what": "Related-party terms the sellers can reset at closing flatter EBITDA; price in arm's-length terms.",
            "metric": metric, "evidence": ev}


def f_wc():
    for wb in workbooks():
        s = grid.series(wb, r"\bDSO\b|days sales outstanding|debtor days")
        if len(s) >= 2:
            r = grid.find_row(wb, r"\bDSO\b|days sales outstanding|debtor days")
            e = ev_cells(wb, r.sheet, grid.span(r), "Days sales outstanding")
            first, last = s[0], s[-1]
            ch = calc("change_pct", old=first[1], new=last[1])
            if ch["result"] <= 10:
                return None
            return {"title": f"Customers are paying slower: DSO up from {first[1]:g} to {last[1]:g} days", "kind": "risk",
                    "severity": "Medium",
                    "claim": f"Days sales outstanding rose from {first[1]:g} ({first[0]}) to {last[1]:g} days ({last[0]}), "
                             f"a {ch['result']}% increase.",
                    "so_what": "Slower collection ties up cash and can hide disputed invoices; set a normal working capital peg.",
                    "metric": {"dso_days": last[1]}, "evidence": [e, ch]}
    return None


# ---- jurisdiction: UAE (only run when the deal's jurisdiction pack enables them)

FREE_ZONE_ENTITY = r"\bfz(e|co|-?llc)\b|free ?zone"
MAINLAND = r"mainland|onshore|domestic"


def _free_zone_entity() -> str | None:
    if has("licences", "entity", "licence_type"):
        rows = belt().sql("SELECT entity, licence_type FROM std_licences")["rows"]
        hit = next((e for e, t in rows if re.search(FREE_ZONE_ENTITY, f"{t} {e}", re.I)), None)
        if hit:
            return hit
    if has("ledger", "entity"):
        rows = belt().sql("SELECT DISTINCT entity FROM std_ledger")["rows"]
        return next((r[0] for r in rows if r[0] and re.search(FREE_ZONE_ENTITY, r[0], re.I)), None)
    return None


def f_gratuity():
    if not has_rule("gratuity"):
        return None
    r = rules()["gratuity"]
    if not has("roster", "join_date", "basic_salary_month"):
        return gap("employee roster with join dates and basic salary", "employee roster with join dates and basic salaries")
    end = period_end()
    nat = "nationality" if has("roster", "nationality") else None
    e = ev_sql(f"""SELECT {nat or "'all'"} AS group_, COUNT(*) AS employees, ROUND(AVG(basic_salary_month),0) AS avg_basic,
                  ROUND(AVG(date_diff('day', join_date, DATE '{end}')/365.25),1) AS avg_years
                  FROM std_roster GROUP BY 1 ORDER BY 1""", f"Roster by nationality group ({end})")
    excl = f"WHERE {nat} <> '{r['excludes']}'" if nat and r.get("excludes") else ""
    rows = belt().sql(f"""SELECT ROUND(date_diff('day', join_date, DATE '{end}')/365.25, 4) AS years, basic_salary_month
                          FROM std_roster {excl}""", limit=20000)["rows"]
    liab = calc("gratuity", employees=[[y, b] for y, b in rows], days_first_5=r["days_per_year_first_5"],
                days_after_5=r["days_per_year_after_5"], daily_divisor=r["daily_wage_divisor"],
                cap_years=r["cap_years_of_wages"], min_years=r["min_service_years"])
    note, prov = line_amount(["audited_accounts", "management_accounts"], r"end[- ]of[- ]service (?:benefits?|gratuity)", "Gratuity provision in the accounts")
    if prov is None:
        return {"title": f"Gratuity liability is {money(liab['result'], 2)}; no provision found", "kind": "risk", "severity": "High",
                "claim": f"Applying the local end-of-service rules to {len(rows)} employees gives {money(liab['result'], 2)} at {end}. "
                         "No provision was found in the accounts.",
                "so_what": "An unprovided liability is debt-like and comes off the equity price.",
                "metric": {"liability_m": liab["result"], "provision_m": 0, "shortfall_m": liab["result"]},
                "evidence": [e, rule_ref("gratuity"), liab], "facts": facts(fact("eosb_liability_m", liab["result"], src(e), "roster under local gratuity rules"))}
    g = calc("total", values=[liab["result"], -prov])
    if g["result"] <= max(0.1, 0.03 * prov):
        return None
    return {"title": f"Gratuity is under-provided by {money(g['result'])}", "kind": "risk", "severity": "High",
            "claim": f"Applying the UAE end-of-service rules ({r['days_per_year_first_5']} days' basic pay a year for the first five "
                     f"years, {r['days_per_year_after_5']} after, capped at {r['cap_years_of_wages']} years' pay"
                     + (f"; {r['excludes']} excluded" if r.get("excludes") else "") + f") to the {len(rows)} eligible employees on the "
                     f"roster gives a liability of {money(liab['result'], 2)} at {end}. The accounts provide {money(prov)}.",
            "so_what": "The shortfall is debt-like: the buyer would pay it to leavers after closing, so it comes off the equity price.",
            "metric": {"liability_m": liab["result"], "provision_m": prov, "shortfall_m": g["result"]},
            "evidence": [e, rule_ref("gratuity"), liab, note, g],
            "facts": facts(fact("eosb_liability_m", liab["result"], src(e), "roster under UAE gratuity rules"))}


def f_ct():
    if not (has_rule("corporate_tax") and has_rule("free_zone")):
        return None
    ct, fz = rules()["corporate_tax"], rules()["free_zone"]
    fze = _free_zone_entity()
    if not fze or not has("ledger", "entity", "location", "amount", "category"):
        return None
    e = ev_sql(f"""SELECT location, ROUND(SUM(amount),1) AS revenue FROM std_ledger
                  WHERE regexp_matches(lower(category), 'revenue|sales|turnover') AND NOT regexp_matches(lower(category), 'cost|cogs|expense') AND entity='{fze}' GROUP BY 1 ORDER BY 1""",
               f"{fze} revenue by customer location")
    by = {k: v for k, v in e["rows"]}
    total = round(sum(by.values()), 1)
    mainland = round(sum(v for k, v in by.items() if k and re.search(MAINLAND, k, re.I)), 1)
    if not total or not mainland:
        return None
    share = calc("pct", part=mainland, whole=total)
    test = calc("de_minimis", non_qualifying=mainland, revenue=total, limit_pct=fz["de_minimis_pct"],
                limit_abs=fz["de_minimis_aed"] / 1e6)
    if test["passes"]:
        return None
    # Taxable income of the free zone entity: a table line per year in the tax paper.
    incomes, paper = [], None
    for f in files_of("tax_paper"):
        for y in range(2020, 2031):
            hit = ev_doc(f, rf"^(?:FY)?{y}\b[^|]*\|", "Tax paper: taxable income")
            v = table_value((hit or {}).get("quote"))
            if v is not None:
                incomes.append((y, v))
                paper = paper or hit
    tax = [calc("corporate_tax", taxable_income=v, rate_pct=ct["standard_rate_pct"], zero_band=ct["zero_rate_band_aed"] / 1e6)
           for _, v in incomes]
    exp = calc("total", values=[x["result"] for x in tax] or [0])
    fc_ev = None
    for wb in workbooks():
        r = grid.find_row(wb, r"tax rate")
        if r:
            fc_ev = ev_cells(wb, r.sheet, grid.span(r), "Forecast: tax rate applied")
            break
    yrs = f"{incomes[0][0]}-{str(incomes[-1][0])[-2:]}" if incomes else ""
    return {"title": f"Free zone 0% tax is lost" + (f": {money(exp['result'], 2)} unprovided for {yrs}" if incomes else ""),
            "kind": "risk", "severity": "High",
            "claim": f"{fze} billed mainland customers {money(mainland)}, {share['result']}% of its {money(total)} revenue. The "
                     f"de minimis limit is the lower of {fz['de_minimis_pct']}% of revenue or {money(fz['de_minimis_aed'] / 1e6, 0)} "
                     f"({money(test['limit'])}), so it fails the Qualifying Free Zone test and is taxed at {ct['standard_rate_pct']}% "
                     f"on all its income for this year and the next {fz['failure_lockout_years'] - 1}."
                     + (f" Corporate tax on its income for {yrs} would be {money(exp['result'], 2)}, none of it provided." if incomes else "")
                     + (" The forecast still applies 0%." if fc_ev and all((c.get("num") or 0) == 0 for c in fc_ev["cells"] if c.get("num") is not None) else ""),
            "so_what": "This is an unprovided tax liability (a specific indemnity or price cut) and a permanent drop in after-tax cash flow.",
            "metric": {"free_zone_mainland_m": mainland, "non_qualifying_pct": share["result"], "tax_exposure_m": exp["result"],
                       "free_zone_revenue_m": total},
            "evidence": [x for x in [e, rule_ref("free_zone"), share, test, rule_ref("corporate_tax"), paper, *tax, exp, fc_ev] if x],
            "facts": facts(fact("free_zone_non_qualifying_pct", share["result"], src(e), "general ledger"))}


def f_ct_corroborate(_):
    e = find_in(["board_minutes"], r"de minimis|qualifying free zone|corporate tax", "Board minutes: tax discussed")
    return [e] if e else []


# ================================================================= LEGAL & REGULATORY

CLAUSE_TYPES = {
    "change_of_control": ("change of control terminate consent", r"change of control|change in control"),
    "mfn": ("rates no less favourable than other customer", r"most favou?red|no less favou?rable"),
    "uncapped_indemnity": ("indemnity uncapped not apply limitation", r"uncapped|not subject to any (limitation|cap)|unlimited liability"),
    "exclusivity": ("exclusive provider shall not provide competitor",
                    r"exclusiv(?!e jurisdiction)|shall not (?:provide|supply|sell|license)\b.{0,60}\b(?:to )?any competitor|"
                    r"not (?:to )?(?:provide|supply|sell) .{0,60}competitors? of the customer|"
                    r"(?:purchas|buy|sourc|procur|obtain|order)\w*\b.{0,80}\b(?:solely|exclusively) from|sole (?:and exclusive )?(?:supplier|provider|source)"),
    "auto_renewal": ("renews automatically notice of non-renewal", r"renew(s|ed)? automatically|automatically renew|auto-renew"),
}
CONTRACT_TYPES = ["customer_contract", "supplier_contract", "lease", "debt_agreement", "shareholder_loan",
                  "employment_agreement", "licence"]


def scan_clauses(clause_type: str, types: list[str] | None = None) -> list[dict]:
    """Hybrid search for the clause, then confirm each hit with the clause pattern; one hit per document."""
    q, pat = CLAUSE_TYPES[clause_type]
    res = belt().search(q, k=60, doc_types=types or CONTRACT_TYPES)
    out, seen = [], set()
    for h in res["results"]:
        if h["file"] in seen or not re.search(pat, h["quote"], re.I):
            continue
        seen.add(h["file"])
        out.append({**h, "note": f"{clause_type.replace('_', ' ')} clause", "clause_type": clause_type})
    return out


def _doc_meta(file: str) -> tuple[str, str | None]:
    with connect() as con:
        r = con.execute("SELECT counterparty, doc_type FROM documents WHERE file=?", [file]).fetchone()
    return ((r[0] if r else None) or file), (r[1] if r else None)


def counterparty(file: str) -> str:
    return _doc_meta(file)[0]


def l_coc():
    hits = scan_clauses("change_of_control")
    if not hits:
        return None
    customers = [h for h in hits if _doc_meta(h["file"])[1] == "customer_contract"]
    others = [h for h in hits if h not in customers]
    return {"title": f"{len(hits)} agreements have change-of-control rights", "kind": "risk", "severity": "High",
            "claim": f"Change-of-control clauses appear in {len(customers)} customer agreements "
                     f"({', '.join(counterparty(h['file']) for h in customers) or 'none matched the usual wording, so read the main ones'}) and {len(others)} other agreements "
                     f"({', '.join(counterparty(h['file']) for h in others) or 'none'}).",
            "so_what": "The deal is itself a change of control, so these counterparties can walk, reprice or call debt at closing.",
            "metric": {"agreements": len(hits), "customer_agreements": len(customers)}, "evidence": hits, "clauses": hits}


def _clause_check(clause_type: str, title_fmt: str, severity: str, so_what: str, types: list[str] | None = None):
    def run():
        hits = scan_clauses(clause_type, types)
        if not hits:
            return None
        names = [counterparty(h["file"]) for h in hits]
        return {"title": title_fmt.format(n=len(hits)), "kind": "risk", "severity": severity,
                "claim": f"Found in the agreements with {', '.join(names)}. For example: \"{hits[0]['quote'][:240]}\"",
                "so_what": so_what, "metric": {"agreements": len(hits), "counterparties": ", ".join(names)},
                "evidence": hits, "clauses": hits}
    return run


l_uncapped = _clause_check("uncapped_indemnity", "{n} uncapped indemnities", "High",
                           "A single claim under an uncapped indemnity could cost more than the contract is worth.")
l_mfn = _clause_check("mfn", "{n} most-favoured-customer pricing clauses", "Medium",
                      "A discount given to win a new customer may have to be passed back to these customers.", ["customer_contract"])
l_excl = _clause_check("exclusivity", "{n} exclusivity restriction(s)", "Medium",
                       "Exclusivity limits who else the company can sell to, which the growth plan may count on.")
l_autorenew = _clause_check("auto_renewal", "{n} auto-renewals", "Low",
                            "Auto-renewals lock both sides in; check the economics before each notice window.")


def l_exec_coc():
    hit = find_in(["employment_agreement"], r"(?:on|upon|following) (?:a|the|any) change (?:of|in) control", "Executive employment agreement")
    if not hit:
        return None
    months = num(hit, r"(\d+) months")
    q = hit["quote"]
    single = bool(re.search(r"whether or not|regardless|single[- ]trigger", q, re.I)) or (
        bool(re.search(r"on (?:a|the) change (?:of|in) control,? (?:the|he|she)", q, re.I))
        and not re.search(r"terminat|good reason|double", q, re.I))
    who = counterparty(hit["file"])
    return {"title": f"{'Single-trigger c' if single else 'C'}hange-of-control payout for {who}", "kind": "risk",
            "severity": "Medium" if single else "Low",
            "claim": f"{who}'s employment agreement pays out on a change of control"
                     + (f" ({months:g} months' remuneration)" if months else "")
                     + (", whether or not they stay." if single else "."),
            "so_what": "A payout at closing removes a key executive's reason to stay; replace it with a retention package.",
            "metric": {"months": months or 0}, "evidence": [hit], "restricted": True}


def l_spa_versions():
    files = files_of("spa", latest=False)
    if not files:
        return gap("transaction documents", "share purchase or investment agreement")
    with connect() as con:
        rows = con.execute(f"""SELECT file, version, status, status_raw, doc_date, is_latest FROM documents
                              WHERE file IN ({','.join('?' * len(files))}) ORDER BY COALESCE(version,0), doc_date""", files).fetchall()
    latest = next((r for r in reversed(rows) if r[5]), rows[-1])
    price_rx = r"enterprise value|purchase price|consideration|subscription price|pre-money"
    ev_l = ev_doc(latest[0], price_rx, "Price in the latest draft")
    price = money_after((ev_l or {}).get("quote"), price_rx)
    older = [r for r in rows if r[0] != latest[0]]
    ev_o = ev_doc(older[-1][0], price_rx, "Price in the earlier draft") if older else None
    old = money_after((ev_o or {}).get("quote"), price_rx) if ev_o else None
    executed = any(r[2] == "executed" for r in rows)
    drafts = ", ".join(f"{r[0]} ({r[3] or r[2]})" for r in rows)
    return {"title": "No executed agreement: the latest is a draft" if not executed else "Executed transaction agreement on file",
            "kind": "observation", "severity": "Low",
            "claim": f"The room holds {drafts}. The latest ({latest[0]}) sets the price at {money(price, 0) if price else 'an amount not stated'}"
                     + (f" (earlier draft: {money(old, 0)})" if old else "") + ".",
            "so_what": "The analysis uses the latest draft. Nothing binds until an executed version exists.",
            "metric": {"purchase_price_m": price or 0}, "evidence": [x for x in [ev_l, ev_o] if x],
            "facts": facts(fact("purchase_price_m", price, src(ev_l), "latest SPA draft") if ev_l and price else None)}


def l_emiratisation():
    if not has_rule("emiratisation"):
        return None
    r = rules()["emiratisation"]
    if not has("headcount", "skilled_jobs", "nationals_in_skilled_jobs"):
        return gap("Emiratisation headcount", "headcount summary of skilled jobs and UAE nationals")
    e = ev_sql("""SELECT SUM(headcount) AS headcount, SUM(skilled_jobs) AS skilled_jobs,
                  SUM(nationals_in_skilled_jobs) AS nationals_skilled FROM std_headcount""", "Headcount and skilled jobs")
    head, skilled, nat = e["rows"][0]
    if head is not None and head < r.get("applies_from_employees", 0):
        return None
    y = int(as_of()[:4])
    tgt = r["skilled_target_pct"]
    pr, cu = tgt.get(y - 1, tgt[max(tgt)]), tgt.get(y, tgt[max(tgt)])
    q1 = calc("quota_shortfall", skilled_jobs=skilled, nationals=nat, target_pct=pr)
    q2 = calc("quota_shortfall", skilled_jobs=skilled, nationals=nat, target_pct=cu)
    fee = r["contribution_per_missing_aed"]
    c1 = calc("product", a=q1["result"], b=fee.get(y - 1, fee[max(fee)]) / 1e6)
    c2 = calc("product", a=q2["result"], b=fee.get(y, fee[max(fee)]) / 1e6)
    notice = find_in(["regulator_notice"], r"have been collected|did not meet|contributions? of", "Regulator notice of contributions")
    if not q2["result"] and not q1["result"]:
        return None
    return {"title": f"Emiratisation quota missed: {q2['result']} skilled roles short for {y}", "kind": "risk", "severity": "High",
            "claim": f"{nat} of {skilled} skilled jobs are held by UAE nationals. The {y - 1} target of {pr}% required "
                     f"{q1['required']}, so contributions of about {money(c1['result'], 3)} applied to {q1['result']} unfilled positions. "
                     f"The {y} target of {cu}% requires {q2['required']}: {q2['result']} short, about {money(c2['result'], 2)} unless filled.",
            "so_what": "This is a recurring cost, not a one-off, and repeated misses can lead to a lower classification and higher permit fees.",
            "metric": {"nationals_skilled": nat, "shortfall_prior": q1["result"], "shortfall": q2["result"],
                       "contribution_m": c2["result"]},
            "evidence": [x for x in [e, rule_ref("emiratisation"), q1, c1, q2, c2, notice] if x],
            "facts": facts(fact("nationals_in_skilled_jobs", nat, src(e), "HR headcount summary"))}


def l_licence():
    if not has_rule("licensing"):
        return None
    fze = _free_zone_entity()
    if not fze:
        return None
    cond = None
    for f in files_of("licence"):
        if re.search(r"fz|free ?zone", f, re.I) or ev_doc(f, FREE_ZONE_ENTITY, "Free zone licence"):
            cond = ev_doc(f, r"shall not|not permitted|prohibited|except through", "Free zone licence: conditions")
            if cond:
                break
    if not cond or not has("customers", "billing_entity", "location", "revenue_current"):
        return None
    reg = ev_sql("SELECT * FROM std_licences", "Group licence register") if has("licences") else None
    rev = ev_sql(f"""SELECT customer, revenue_current FROM std_customers WHERE billing_entity='{fze}'
                    AND regexp_matches(lower(location), '{MAINLAND}') ORDER BY 2 DESC""", f"Mainland customers billed by {fze}")
    if not rev["rows"]:
        return None
    total = calc("total", values=[r[1] for r in rev["rows"]])
    return {"title": "Free zone entity trades with mainland customers its licence does not allow", "kind": "risk", "severity": "High",
            "claim": f"The licence of {fze} restricts trading with mainland customers, yet it invoiced {len(rev['rows'])} mainland "
                     f"customers ({', '.join(r[0] for r in rev['rows'][:3])}{' and others' if len(rev['rows']) > 3 else ''}) "
                     f"{money(total['result'])} last year.",
            "so_what": "Licence breaches risk fines and suspension, and also cause the corporate tax problem. Move the billing before closing.",
            "metric": {"free_zone_mainland_m": total["result"], "customers": len(rev["rows"])},
            "evidence": [x for x in [reg, cond, rule_ref("licensing"), rev, total] if x]}


# ================================================================= COMMERCIAL & MARKET

Q_TOP10 = """WITH r AS (SELECT customer, revenue_current AS rev, ROW_NUMBER() OVER (ORDER BY revenue_current DESC) AS rank
 FROM std_customers WHERE revenue_current IS NOT NULL) SELECT rank, customer, rev, ROUND(100*rev/(SELECT SUM(rev) FROM r),1) AS pct,
 ROUND(100*SUM(rev) OVER (ORDER BY rank)/(SELECT SUM(rev) FROM r),1) AS cumulative_pct FROM r WHERE rank<=10 ORDER BY rank"""


def c_concentration():
    if not has("customers", "customer", "revenue_current"):
        return gap("customer concentration", "customer list with revenue by customer")
    e = ev_sql(Q_TOP10, f"Top 10 customers by {fy(years()[1])} revenue with cumulative share")
    if not e["rows"]:
        return None
    top10, largest = e["rows"][-1][4], e["rows"][0][3]
    bench, peer = benchmark("top-?10|top ten|concentration", "Peer benchmark: top 10 share")
    note = find_in(["audited_accounts"], r"ten largest|top (?:10|ten) customers|largest customer", "Accounts: concentration note")
    total = sum(r[2] for r in e["rows"]) / top10 * 100 if top10 else 0
    part = partial_list(total)
    if part:   # restate against the whole business, not the part of it the list covers
        top10, largest = round(top10 * part[3] / 100, 1), round(largest * part[3] / 100, 1)
        note = part[0]
    sev = "High" if top10 >= 50 or largest >= 15 else "Medium" if top10 >= 30 else "Low"
    return {"title": f"Top 10 customers are {top10}% of revenue; the largest alone is {largest}%", "kind": "risk", "severity": sev,
            "claim": f"The 10 largest customers hold {top10}% of {fy(years()[1])} revenue" + (f", against a peer median of {peer:g}%" if peer else "")
                     + f". {e['rows'][0][1]} alone is {largest}%." + (f" The customer list covers {part[3]:g}% of total revenue; these shares are of the total." if part
                        else " The accounts' concentration note agrees." if note else ""),
            "so_what": "Losing one or two of these accounts would dent revenue materially.",
            "metric": {"top10_pct": top10, "largest_pct": largest, "peer_pct": peer},
            "evidence": [x for x in [e, bench, note] if x],
            "facts": facts(fact("top10_customer_share_pct", top10, src(e), "customer list"),
                           fact("largest_customer_pct", largest, src(e), "customer list"))}


def c_cohort_drop():
    ds = "cohort" if has("cohort", "customer", "revenue_prior", "revenue_current") else \
        "customers" if has("customers", "customer", "revenue_prior", "revenue_current") else None
    if not ds:
        return gap("customer revenue over time", "revenue by customer for at least two years")
    p, c = years()
    q = f"""WITH t AS (SELECT customer, revenue_prior, revenue_current FROM std_{ds} WHERE revenue_prior > 0
            ORDER BY revenue_prior DESC LIMIT 20)
            SELECT customer, ROUND(revenue_prior,2) AS prior_year, ROUND(revenue_current,2) AS latest_year,
            ROUND(100*(revenue_current-revenue_prior)/revenue_prior,1) AS change_pct FROM t
            WHERE revenue_current < 0.95*revenue_prior ORDER BY change_pct"""
    e = ev_sql(q, f"Top-20 customers whose revenue fell more than 5% ({fy(p)} to {fy(c)})")
    if not e["rows"]:
        return None
    worst = e["rows"][0]
    drop = abs(round(worst[3], 1))
    return {"title": f"Key customer {worst[0]} " + ("left last year" if drop >= 99.9 else f"shrank {drop:g}% last year"), "kind": "risk", "severity": "High" if drop >= 20 else "Medium",
            "claim": f"{worst[0]} fell from {money(worst[1])} to {money(worst[2])} of revenue ({-drop:g}%). "
                     f"{len(e['rows'])} top-20 customer(s) contracted by more than 5%.",
            "so_what": "A large account shrinking this fast is often the first step to losing it.",
            "metric": {"worst_drop_pct": drop, "customers": len(e["rows"]), "customer": worst[0]}, "evidence": [e],
            "facts": facts(fact("max_top20_contraction_pct", drop, src(e), "cohort data"))}


def c_growth_plan():
    claim = find_in(["cim"], r"(\d+(?:\.\d+)?)\s?% (?:revenue |annual )?(?:growth|CAGR)|CAGR of (\d+(?:\.\d+)?)\s?%", "Management growth plan")
    if not claim:
        return None
    plan = num(claim, r"(\d+(?:\.\d+)?)\s?% (?:revenue |annual )?(?:growth|CAGR)") or num(claim, r"CAGR of (\d+(?:\.\d+)?)")
    bench, mkt = benchmark("market.*(cagr|growth)|(cagr|growth).*market", "Market growth benchmark")
    ev = [claim]
    hist = ""
    if has("customers", "revenue_prior", "revenue_current"):
        h = ev_sql("SELECT ROUND(SUM(revenue_prior),1), ROUND(SUM(revenue_current),1) FROM std_customers", "Revenue, last two years")
        past = calc("change_pct", old=h["rows"][0][0], new=h["rows"][0][1])
        ev += [h, past]
        hist = f" and last year's growth was {past['result']}%"
    if not mkt:
        return {"title": f"Plan assumes {plan:g}% growth a year; no market benchmark in the room", "kind": "observation", "severity": "Low",
                "claim": f"The CIM plans {plan:g}% annual revenue growth{hist}. The room has no independent market data to test it.",
                "so_what": "Commission a market study or use public sources before relying on the plan.", "metric": {"plan_cagr": plan},
                "evidence": ev}
    ev.append(bench)
    sev = "High" if plan >= 2 * mkt else "Medium" if plan > mkt + 3 else "Low"
    return {"title": f"Plan assumes {plan:g}% a year in a market growing {mkt:g}%", "kind": "risk" if sev != "Low" else "observation",
            "severity": sev,
            "claim": f"The CIM plans {plan:g}% annual revenue growth while the market grows about {mkt:g}% a year{hist}.",
            "so_what": "Hitting the plan needs large share gains or acquisitions; underwrite a lower case.",
            "metric": {"plan_cagr": plan, "market_cagr": mkt}, "evidence": ev}


def c_valuation():
    claim = find_in(["cim"], r"(\d+(?:\.\d+)?)\s?(?:-|–|to)\s?(\d+(?:\.\d+)?)\s?x|(\d+(?:\.\d+)?)\s?x\s+(?:EBITDA|revenue|ARR|sales)", "Seller's valuation anchor")
    if not claim:
        return None
    hi = num(claim, r"(?:-|–|to)\s?(\d+(?:\.\d+)?)\s?x") or num(claim, r"(\d+(?:\.\d+)?)\s?x")
    bm = re.search(r"x\s+(revenue|ARR|sales)", claim["quote"], re.I)
    basis = ("ARR" if bm.group(1).upper() == "ARR" else "revenue") if bm else "EBITDA"
    rx = {"ARR": "ev/arr|arr multiple", "revenue": "ev/revenue|ev/sales|revenue multiple", "EBITDA": "ev/ebitda|ebitda multiple"}[basis]
    bench, peer = benchmark(rx, "Peer and precedent multiples")
    if not peer:
        return None
    gap_ = calc("change_pct", old=peer, new=hi)
    return {"title": f"Seller's {hi:g}x {basis} anchor vs peers at {peer:g}x", "kind": "risk", "severity": "Medium" if hi > peer else "Low",
            "claim": f"The CIM points to up to {hi:g}x {basis}; the benchmark in the room is {peer:g}x ({gap_['result']:+g}%).",
            "so_what": "An anchor above the range, applied to numbers that may not survive diligence, inflates the asking price twice.",
            "metric": {"anchor_multiple": hi, "peer_multiple": peer}, "evidence": [claim, bench, gap_]}


def c_am():
    if not has("customers", "account_manager", "revenue_current"):
        return None
    e = ev_sql("""SELECT account_manager, COUNT(*) AS accounts,
                  ROUND(100*SUM(revenue_current)/(SELECT SUM(revenue_current) FROM std_customers),1) AS revenue_pct
                  FROM std_customers GROUP BY 1 ORDER BY revenue_pct DESC LIMIT 5""", "Revenue by account manager")
    top = e["rows"][0]
    n = ev_sql("SELECT COUNT(DISTINCT account_manager) FROM std_customers", "Number of account managers")["rows"][0][0] or 1
    even = 100 / n
    # Dependence means one person holds far more than an even split, not just a big book in a small team.
    if top[2] < max(20, 1.5 * even):
        return None
    return {"title": f"One account manager owns {top[2]}% of revenue", "kind": "risk", "severity": "Medium",
            "claim": f"{top[0]} manages {top[1]} accounts worth {top[2]}% of revenue, against {even:.0f}% if the "
                     f"{n} account managers shared it evenly.",
            "so_what": "If key relationship owners leave after the deal, customers may follow; put retention into the deal terms.",
            "metric": {"top_am_pct": top[2], "account_manager": top[0]}, "evidence": [e]}


def c_pipeline():
    if not has("pipeline", "stage"):
        return None
    e = ev_sql("""SELECT stage, COUNT(*) AS deals FROM std_pipeline GROUP BY 1 ORDER BY 2 DESC""", "Pipeline by stage")
    won = sum(r[1] for r in e["rows"] if re.search(r"won|closed[- ]?won|signed", str(r[0]), re.I))
    lost = sum(r[1] for r in e["rows"] if re.search(r"lost|closed[- ]?lost", str(r[0]), re.I))
    if not won + lost:
        return None
    wr = calc("pct", part=won, whole=won + lost)
    good = wr["result"] >= 25
    return {"title": f"Pipeline converts at a {wr['result']}% win rate", "kind": "strength" if good else "risk",
            "severity": "Low" if good else "Medium",
            "claim": f"{won} deals won and {lost} lost ({wr['result']}% win rate).",
            "so_what": "Conversion tells you how much of the pipeline the forecast can count on.", "metric": {"win_rate": wr["result"]},
            "evidence": [e, wr]}


def c_top_renewal():
    if not has("customers", "contract_end", "revenue_current"):
        return gap("contract end dates of the top customers", "contract end dates by customer")
    d = as_of()
    e = ev_sql(f"""WITH r AS (SELECT customer, contract_end, ROW_NUMBER() OVER (ORDER BY revenue_current DESC) AS rank FROM std_customers)
                   SELECT rank, customer, contract_end, CASE WHEN CAST(contract_end AS DATE) < DATE '{d}' THEN 'Contract end date passed'
                   WHEN CAST(contract_end AS DATE) <= DATE '{d}' + INTERVAL 1 YEAR THEN 'Ends within 12 months' ELSE 'Secure' END AS status
                   FROM r WHERE rank<=10 ORDER BY rank""", "Contract status of the top 10 customers")
    lapsed = [r[1] for r in e["rows"] if r[3] == "Contract end date passed"]
    soon = [r[1] for r in e["rows"] if r[3] == "Ends within 12 months"]
    if not lapsed and not soon:
        return None
    return {"title": f"{len(lapsed)} of the top 10 customers are past their contract end date" if lapsed
            else f"{len(soon)} of the top 10 contracts end within 12 months",
            # Lapsed paper is a risk; a renewal falling due within the year is routine (annual terms) and only noted.
            "kind": "risk" if lapsed else "observation", "severity": "High" if lapsed else "Low",
            "claim": (f"{len(lapsed)} of the 10 largest customers ({', '.join(lapsed)}) show a contract end date that has passed. " if lapsed else "")
                     + (f"{len(soon)} more end within 12 months ({', '.join(soon)})." if soon else ""),
            "so_what": "Customers on expired paper can leave easily; ask for the signed renewals.",
            "metric": {"lapsed": len(lapsed), "ending_soon": len(soon)}, "evidence": [e]}


def c_coc_exposure():
    """Knowledge-graph query: which customers hold change-of-control rights, and how much revenue that is."""
    from app.agents.context import current_deal
    from app.graphdb.store import get_graph

    rows = list({r["customer"]: r for r in get_graph().customers_with_clause(current_deal(), "change_of_control")}.values())
    belt()._log("query_graph", {"pattern": "(Customer)-[:PARTY_TO]->(Contract)-[:CONTAINS]->(Clause {change_of_control})"},
                {"rows": len(rows)}, [])
    if not rows:
        return None
    top = [r for r in rows if (r.get("rev_rank") or 99) <= 10]
    share = calc("total", values=[round(r.get("rev_pct") or 0, 1) for r in rows])
    return {"title": f"{share['result']:g}% of revenue can walk away on a change of control", "kind": "risk", "severity": "High",
            "claim": f"The knowledge graph links change-of-control clauses to {len(rows)} customers, {len(top)} of them in the "
                     f"top 10 ({', '.join(r['customer'] for r in top)}), together {share['result']:g}% of revenue.",
            "so_what": "The deal triggers these rights at closing. Get consents or price the risk before signing.",
            "metric": {"revenue_pct": share["result"], "top10": len(top)},
            "evidence": [{"type": "graph", "note": "Customer -PARTY_TO-> Contract -CONTAINS-> Clause (change of control)",
                          "columns": ["customer", "rank", "revenue_pct", "contract"],
                          "rows": [[r["customer"], r.get("rev_rank"), r.get("rev_pct"), r["contract"]] for r in rows]},
                         share]}


# ---- jurisdiction-generic: any pack with a corporate_tax rule

def f_tax_rate():
    """The tax rate the seller's forecast applies, against the statutory rate in the jurisdiction pack."""
    if not has_rule("corporate_tax"):
        return None
    r = rules()["corporate_tax"]
    main = r.get("main_rate_pct", r.get("standard_rate_pct"))
    if main is None:
        return None
    for wb in _forecast_books():
        row = grid.find_row(wb, r"tax rate")
        if not row:
            continue
        pbt = grid.find_row(wb, r"profit before tax|pre-?tax profit|\bPBT\b", row.sheet)
        rates = grid.series(wb, r"tax rate", row.sheet)
        if not rates:
            continue
        applied = [(h, v * 100 if v <= 1 else v, a) for h, v, a in rates]
        low = [(h, v) for h, v, _ in applied if v < main - 0.01]
        if not low:
            return None
        ev = [ev_cells(wb, row.sheet, grid.span(row), "Forecast: tax rate applied"), rule_ref("corporate_tax")]
        gaps, years_txt = [], []
        if pbt:
            ev.append(ev_cells(wb, pbt.sheet, grid.span(pbt), "Forecast: profit before tax"))
            head = grid.header(wb, pbt.sheet, pbt.row)
            unit = 1e6  # workbook amounts are in millions of the deal currency
            for c, v, _ in pbt.numbers:
                rate = next((x for h, x, a in applied if h == head.get(c)), None)
                if rate is None or rate >= main - 0.01 or v <= 0:
                    continue
                due = calc("banded_tax", profit=v * unit, main_rate_pct=main, small_rate_pct=r.get("small_profits_rate_pct"),
                           lower=r.get("small_profits_limit"), upper=r.get("upper_limit"), relief_fraction=r.get("marginal_relief_fraction"))
                shown = calc("product", a=v, b=rate / 100)
                g = calc("total", values=[round(due["result"] / unit, 3), -shown["result"]])
                ev += [due, shown, g]
                gaps.append(g["result"])
                years_txt.append(str(head.get(c, "")))
        tot = calc("total", values=gaps or [0])
        if gaps:
            ev.append(tot)
        return {"title": f"Forecast applies {low[0][1]:g}% tax where the rate is {main:g}%"
                         + (f": {money(tot['result'], 2)} of tax missing" if gaps else ""),
                "kind": "risk", "severity": "High" if gaps and tot["result"] > 0 else "Medium",
                "claim": f"The model applies a tax rate of {', '.join(f'{v:g}% ({h})' for h, v in low[:4])}. {rules()['name']} "
                         f"corporation tax is {main:g}% on profits at this level" + (f", so tax is understated by {money(tot['result'], 2)} "
                         f"over {', '.join(years_txt)}" if gaps else "") + ".",
                "so_what": "Under-forecast tax overstates the after-tax cash flows the valuation is built on.",
                "metric": {"applied_rate_pct": low[0][1], "statutory_rate_pct": main, "tax_gap_m": tot["result"]},
                "evidence": [x for x in ev if x]}
    for wb in _forecast_books():  # years down the rows, measures across: the rate sits in a column
        col = grid.column(wb, r"tax rate")
        if not col:
            continue
        sheet, addr, vals = col
        applied = [(v * 100 if v <= 1 else v, a) for v, a in vals]
        low = [(v, a) for v, a in applied if v < main - 0.01]
        if not low:
            continue
        first, last = low[0][1], low[-1][1]
        return {"title": f"Forecast applies {low[0][0]:g}% tax where the rate is {main:g}%",
                "kind": "risk", "severity": "Medium",
                "claim": f"The model applies a tax rate of {low[0][0]:g}% in {len(low)} forecast years. {rules()['name']} "
                         f"corporate tax is {main:g}% before any state or local tax.",
                "so_what": "Under-forecast tax overstates the after-tax cash flows the valuation is built on.",
                "metric": {"applied_rate_pct": low[0][0], "statutory_rate_pct": main},
                "evidence": [x for x in [ev_cells(wb, sheet, f"{first}:{last}", "Forecast: tax rate applied"), rule_ref("corporate_tax")] if x]}
    return None


# ---- jurisdiction: UK (enabled by packs/jurisdictions/uk.yaml)

RD = r"r&d (?:tax )?credit|rdec|research and development (?:expenditure )?credit"


def f_rd_credit():
    """R&D tax credits counted inside EBITDA, and whether the claim is under enquiry."""
    if not has_rule("rd_relief"):
        return None
    amt, ev = None, []
    if has("ledger", "amount"):
        e = ev_sql(f"""SELECT ROUND(SUM(amount),2) AS rd_credit FROM std_ledger
                      WHERE regexp_matches(lower(COALESCE(category,'') || ' ' || COALESCE(subcategory,'')), '{RD}')""",
                   "R&D credit booked in the ledger")
        amt = e["rows"][0][0] if e["rows"] else None
        if amt:
            ev.append(e)
    for wb in workbooks():
        br = grid.ebitda_bridge(wb)
        if br and not amt:
            hit = next((i for i in br.items if re.search(RD, i[0], re.I)), None)
            if hit:
                amt = hit[1]
                ev.append(ev_cells(wb, br.sheet, grid.span(hit[4]), "R&D credit in the EBITDA bridge"))
    enquiry = find_in(["tax_paper"], r"enquiry|compliance check|under review|opened an? (?:enquiry|investigation)", "R&D claim: HMRC enquiry")
    if not amt and not enquiry:
        return None
    e_ebitda, led = _ledger_ebitda()
    share = calc("pct", part=amt, whole=led) if amt and led else None
    r = rules()["rd_relief"]
    parts = []
    if amt:
        parts.append(f"EBITDA includes {money(amt, 2)} of R&D expenditure credit" + (f", {share['result']}% of ledger EBITDA" if share else "")
                     + f". Under the {r['title']} the credit is a government incentive at {r['credit_rate_pct']}% of qualifying spend, not trading profit.")
    if enquiry:
        parts.append("The tax adviser's paper says HMRC has opened an enquiry into the claim.")
    return {"title": (f"{money(amt, 2)} of EBITDA is an R&D tax credit" if amt else "R&D tax credit claim is under HMRC enquiry")
                     + (" under HMRC enquiry" if amt and enquiry else ""),
            "kind": "risk", "severity": "High" if enquiry or (share and share["result"] >= 10) else "Medium",
            "claim": " ".join(parts),
            "so_what": "Strip the credit out of EBITDA before applying a multiple, and get an indemnity for any clawback.",
            "metric": {"rd_credit_m": amt or 0, "share_of_ebitda_pct": share["result"] if share else None},
            "evidence": [x for x in [*ev, e_ebitda, share, rule_ref("rd_relief"), enquiry] if x]}


# ---- deal type: growth equity

def f_runway():
    """Months of cash left at the recent burn rate, against what the seller says."""
    cash_ev, cash = line_amount(["management_accounts", "audited_accounts"], CASH_LBL, "Cash")
    if cash is None or not has("ledger", "period", "amount"):
        return gap("cash runway", "cash balance and a monthly ledger") if cash is None else None
    e = ev_sql("""WITH m AS (SELECT CAST(period AS VARCHAR) AS month, SUM(amount) AS net FROM std_ledger GROUP BY 1 ORDER BY 1 DESC LIMIT 3)
                  SELECT ROUND(-AVG(net),3) AS avg_monthly_burn, COUNT(*) AS months FROM m""", "Average monthly net burn, last 3 months")
    burn = e["rows"][0][0]
    if not burn or burn <= 0:
        return {"title": "The business is cash generative", "kind": "strength", "severity": "Low",
                "claim": "The last three months of the ledger show net inflows.", "so_what": "No funding gap to close.",
                "metric": {}, "evidence": [cash_ev, e]}
    rw = calc("runway", cash=cash, monthly_burn=burn)
    sev = "High" if rw["result"] < 12 else "Medium" if rw["result"] < 18 else "Low"
    return {"title": f"Cash lasts about {rw['result']:g} months at the current burn", "kind": "risk" if sev != "Low" else "observation",
            "severity": sev,
            "claim": f"Cash of {money(cash)} and an average net burn of {money(burn, 2)} a month over the last three months give "
                     f"a runway of {rw['result']:g} months.",
            "so_what": "A short runway weakens the company's negotiating position and may need a larger round or tranches.",
            "metric": {"runway_months": rw["result"], "monthly_burn_m": burn, "cash_m": cash},
            "evidence": [cash_ev, e, rw], "facts": facts(fact("runway_months", rw["result"], src(e), "ledger and accounts"))}


# ---- sector: SaaS (enabled by packs/sectors/saas.yaml)

def c_nrr():
    if not has("cohort", "customer", "revenue_prior", "revenue_current"):
        return gap("net revenue retention", "revenue by customer for two years (cohort data)")
    e = ev_sql("""SELECT ROUND(100*SUM(revenue_current)/SUM(revenue_prior),1) AS nrr_pct,
                  ROUND(100*SUM(CASE WHEN revenue_current=0 OR revenue_current IS NULL THEN revenue_prior ELSE 0 END)/SUM(revenue_prior),1) AS churned_pct
                  FROM std_cohort WHERE revenue_prior > 0""", "Net revenue retention of last year's customers")
    nrr, churn = e["rows"][0]
    good = nrr >= 100
    return {"title": f"Net revenue retention is {nrr}%", "kind": "strength" if good else "risk",
            "severity": "Low" if good else ("High" if nrr < 90 else "Medium"),
            "claim": f"Customers who paid last year now pay {nrr}% as much in total; {churn}% of last year's revenue left entirely.",
            "so_what": "Retention above 100% means growth compounds without new logos; below it, the plan leans on new sales.",
            "metric": {"nrr_pct": nrr, "churned_pct": churn}, "evidence": [e],
            "facts": facts(fact("nrr_pct", nrr, src(e), "cohort data"))}


# ================================================================= registry

CHECKS: list[Check] = [
    Check("F-REV-TREND", "financial", "Revenue trend and growth", f_rev_trend,
          question="Provide revenue by customer and by month for the last three years."),
    Check("F-QOE-ADDBACKS", "financial", "Quality of earnings: management add-backs", f_qoe_addbacks,
          question="Provide support for each EBITDA add-back without a reference, and explain why recurring costs are treated as one-off."),
    Check("F-QOE-OVERRIDE", "financial", "Model integrity: hardcoded overrides", f_qoe_override,
          question="Why are figures typed into the model rather than linked, and what supports each override?"),
    Check("F-LEDGER-TIE", "financial", "Reconcile ledger to management accounts", f_ledger_tie,
          question="Reconcile EBITDA in the management accounts to the general ledger and the audited accounts."),
    Check("F-DEBT", "financial", "Net debt and debt-like items", f_debt,
          question="Confirm all debt and debt-like items, and each lender's position on a change of control."),
    Check("F-COVENANT", "financial", "Debt covenant on reported earnings", f_covenant,
          question="Provide the loan's definition of EBITDA and the lender's written acceptance of any add-back in the covenant test."),
    Check("F-RELATED-PARTY", "financial", "Related-party leases and loans", f_related_party,
          question="Will related-party leases move to market terms before closing, and will related-party loans be waived or repaid?"),
    Check("F-WC", "financial", "Working capital and collections", f_wc,
          question="Provide an aged receivables listing and explain the rise in collection days."),
    Check("F-GRATUITY", "financial", "End-of-service gratuity provision", f_gratuity, tags=["uae"],
          question="Provide the employee-level end-of-service calculation behind the provision, and the actuarial report if any."),
    Check("F-CT", "financial", "Corporate tax and free zone status", f_ct, corroborate=f_ct_corroborate, tags=["uae"],
          question="Provide the free zone entity's tax registration, the de minimis calculation for each year, and the tax adviser's written advice."),
    Check("L-COC", "legal", "Change-of-control clauses", l_coc,
          question="List every agreement with a change-of-control right and the consent strategy for each."),
    Check("L-UNCAPPED", "legal", "Uncapped indemnities", l_uncapped,
          question="Why were uncapped indemnities given ({counterparties}), and what insurance covers them?"),
    Check("L-MFN", "legal", "Most-favoured-customer clauses", l_mfn,
          question="Has any customer received rates that would trigger the most-favoured-customer clauses?"),
    Check("L-EXCL", "legal", "Exclusivity restrictions", l_excl,
          question="Confirm the scope and end date of each exclusivity commitment ({counterparties})."),
    Check("L-AUTORENEW", "legal", "Auto-renewal terms", l_autorenew),
    Check("L-EXEC-COC", "legal", "Executive change-of-control payouts", l_exec_coc,
          question="Will the executives accept retention packages in place of change-of-control payouts?"),
    Check("L-SPA", "legal", "Transaction documents and price", l_spa_versions),
    Check("L-EMIRATISATION", "legal", "Emiratisation quota and contributions", l_emiratisation, tags=["uae"],
          question="Provide MoHRE and WPS records of UAE nationals in skilled jobs, and the hiring plan with names and start dates."),
    Check("L-LICENCE", "legal", "Free zone licence scope", l_licence, follow_up=True, tags=["uae"],
          question="Has the free zone authority been notified of mainland trading, and when will all mainland billing move to a mainland entity?"),
    Check("C-CONC", "commercial", "Customer concentration", c_concentration,
          question="Provide revenue by customer for three years and signed contracts for every top-10 customer."),
    Check("C-COHORT", "commercial", "Customer contraction in the cohort data", c_cohort_drop,
          question="Explain the decline at {customer} and provide its signed renewal terms."),
    Check("C-GROWTH", "commercial", "Growth plan vs market benchmarks", c_growth_plan,
          question="Bridge the growth plan to named customers, new products and pricing; provide a downside case."),
    Check("C-VALUATION", "commercial", "Valuation anchor vs peers", c_valuation),
    Check("C-AM", "commercial", "Account manager key-person risk", c_am,
          question="What retention arrangements exist for {account_manager} and the other key account managers?"),
    Check("C-PIPE", "commercial", "Pipeline and win rate", c_pipeline),
    Check("C-TOP-RENEW", "commercial", "Contract status of the top 10 customers", c_top_renewal, follow_up=True,
          question="Which top-10 customers trade on expired or expiring contracts, and what renewal terms are being negotiated?"),
    Check("C-COC-EXPOSURE", "commercial", "Revenue exposed to change-of-control rights", c_coc_exposure, follow_up=True,
          question="Which customers have been approached for change-of-control consent, and what is their position?"),
    Check("F-TAX-RATE", "financial", "Tax rate in the forecast vs the statutory rate", f_tax_rate,
          question="Explain the tax rate used in the forecast and provide the latest tax computations."),
    Check("F-RD-CREDIT", "financial", "R&D tax credits in EBITDA", f_rd_credit, tags=["uk"],
          question="Provide the R&D claims for the last three years, HMRC correspondence, and how the credit is shown in EBITDA."),
    Check("F-RUNWAY", "financial", "Cash runway", f_runway, tags=["growth"],
          question="Provide the 13-week cash flow forecast and the use of proceeds for this round."),
    Check("C-NRR", "commercial", "Net revenue retention", c_nrr, tags=["saas"],
          question="Provide monthly revenue by customer for three years, with churned and expansion revenue separated."),
]

CHECKS += [Check(i, owner, title, run, question=q) for i, owner, title, q, run in WORDING]
BY_ID = {c.id: c for c in CHECKS}


def active_checks() -> list[Check]:
    """The checks the deal's packs switch on (all of them when a pack names none)."""
    ids = deal().get("checks") or [c.id for c in CHECKS]
    return [BY_ID[i] for i in ids if i in BY_ID]


def opening_plan() -> list[Check]:
    return [c for c in active_checks() if not c.follow_up]


def question_for(check_id: str, metric: dict) -> str | None:
    c = BY_ID.get(check_id)
    if not c or not c.question:
        return None
    try:
        return c.question.format(**(metric or {}))
    except (KeyError, IndexError, ValueError):
        return re.sub(r"\s*\(\{[^}]+\}\)|\{[^}]+\}", "", c.question)


__all__ = ["CHECKS", "BY_ID", "CATEGORY", "OWNERS", "Check", "active_checks", "opening_plan", "question_for",
           "files_of", "find_in", "TYPE_LABEL"]
