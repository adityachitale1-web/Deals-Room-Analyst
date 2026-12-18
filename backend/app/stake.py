"""Money at stake for each finding, in the deal currency (millions), so the team's findings can be
ranked by what they could cost the investor rather than by severity alone.

Three kinds of amount, kept apart because they mean different things:
- "price":       value the evidence takes off the price (unsupported EBITDA times the deal multiple,
                 or a valuation anchor above peers)
- "debt-like":   an amount the buyer pays pound for pound (unprovided tax, a gratuity shortfall,
                 shareholder loans due on a change of control)
- "at risk":     worst case if the customers or relationships concerned were lost, valued at the deal
                 multiple; a ceiling, not a forecast
Findings that cannot be put in money (a missing contract, an exclusivity clause) stay unquantified.
"""
from __future__ import annotations


def _m(metric: dict, *keys: str) -> float | None:
    for k in keys:
        v = (metric or {}).get(k)
        if isinstance(v, (int, float)):
            return float(v)
    return None


def estimate(findings: list[dict], price_bridge: dict | None) -> dict[str, dict]:
    """{finding_id: {"amount_m", "kind", "method"}} for the findings that can be priced."""
    pb = price_bridge or {}
    mult = pb.get("implied_multiple")
    base = pb.get("diligence_ebitda")
    basis = pb.get("basis", "EBITDA")
    out: dict[str, dict] = {}
    # EBITDA items can only be priced with an EBITDA multiple; on an ARR-priced deal they stay unquantified.
    emult = mult if basis == "EBITDA" else None

    def put(f, amount, kind, method):
        if amount is not None and amount > 0:
            out[f["finding_id"]] = {"amount_m": round(amount, 2), "kind": kind, "method": method}

    for f in findings:
        m, c = f.get("metric") or {}, f["check_id"]
        if c == "F-QOE-ADDBACKS" and emult:
            d = _m(m, "disallowed_m")
            put(f, d and d * emult, "price", f"{d:g}m unsupported add-backs x {emult:g}x deal multiple" if d else "")
        elif c == "F-LEDGER-TIE" and emult:
            a, b = _m(m, "mgmt_accounts_ebitda_m"), _m(m, "ledger_ebitda_m")
            if a is not None and b is not None:
                put(f, (a - b) * emult, "price", f"{a - b:.2f}m EBITDA gap to the ledger x {emult:g}x")
        elif c == "C-VALUATION":
            # What matters is the multiple actually on the table, not the seller's opening anchor.
            a, p = (mult or _m(m, "anchor_multiple")), _m(m, "peer_multiple")
            if a and p and base:
                put(f, (a - p) * base, "price", f"({a:g}x {'offered' if mult else 'seller anchor'} - {p:g}x peers) x {base:g}m diligence {basis}")
        elif c == "F-GRATUITY":
            v = _m(m, "shortfall_m")
            put(f, v, "debt-like", "gratuity shortfall, paid pound for pound")
        elif c == "F-CT":
            v = _m(m, "tax_exposure_m")
            put(f, v, "debt-like", "unprovided corporate tax")
        elif c == "F-RD-CREDIT":
            v = _m(m, "rd_credit_m", "amount_m")
            put(f, v and emult and v * emult, "price", f"{v:g}m R&D credit inside EBITDA x {emult:g}x" if v and emult else "")
        elif c == "F-DEBT":
            v = _m(m, "shareholder_loan_m")
            put(f, v, "debt-like", "shareholder loans due on a change of control")
        elif c == "L-EMIRATISATION":
            v = _m(m, "contribution_m")
            put(f, v, "debt-like", "Emiratisation contributions due this year if roles stay unfilled")
        elif c in ("C-COC-EXPOSURE", "C-CONC", "C-AM") and mult and base:
            pct = _m(m, {"C-COC-EXPOSURE": "revenue_pct", "C-CONC": "largest_pct", "C-AM": "top_am_pct"}[c])
            what = {"C-COC-EXPOSURE": "revenue with change-of-control rights", "C-CONC": "the largest customer",
                    "C-AM": "revenue held by one account manager"}[c]
            if pct:
                put(f, pct / 100 * base * mult, "at risk",
                    f"worst case: {pct:g}% ({what}) x {base:g}m {basis} x {mult:g}x, assuming average profitability")
    return out


def ranked(findings: list[dict], price_bridge: dict | None) -> list[dict]:
    """Verified findings with their money at stake: firm amounts (price, debt-like) first by size, then worst-case
    amounts at risk, then unquantified findings by severity. Worst cases never outrank firm amounts."""
    est = estimate(findings, price_bridge)
    order = {"High": 0, "Medium": 1, "Low": 2}
    tier = {"price": 0, "debt-like": 0, "at risk": 1}
    rows = [dict(f, stake=est.get(f["finding_id"])) for f in findings]
    return sorted(rows, key=lambda f: (tier[f["stake"]["kind"]] if f["stake"] else 2, -(f["stake"] or {}).get("amount_m", 0),
                                       order.get(f["severity"], 3)))
