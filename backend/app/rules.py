"""The deal profile and the packs that configure the engine for it.

Nothing in the agents names a company, a file, a country or a deal type. Each deal is:

- a **profile** (`deal.yaml` in the deal's folder): who is buying what, the currency, the
  as-of date, and three choices: `deal_type`, `jurisdiction` and (optionally) `sector`;
- a **deal-type pack** (`packs/deal_types/<id>.yaml`): which checks run, the seller claims
  to hunt for, the request list, the follow-up angles and how the memo frames the answer;
- a **jurisdiction pack** (`packs/jurisdictions/<id>.yaml`): local rules with their public
  sources (tax rates, labour-law formulas, quotas, licences), plus the checks and claims
  that only make sense there;
- an optional **sector pack** (`packs/sectors/<id>.yaml`): extra claims and checks for an
  industry (for example SaaS retention metrics).

`deal()` returns the profile merged with its packs, so callers read one dictionary.
Adding a country, deal type or sector is a new YAML file, not new code.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from app.config import get_settings

PACKS = Path(__file__).resolve().parents[1] / "packs"
LIST_KEYS = ("checks", "request_list", "missed_angles", "focus_areas", "kpis", "red_flags")
# focus_areas: [owner, task, why]  structure-, sector- or country-specific diligence tasks the Deal Lead adds to every
#              full review as open work items (a LangChain agent investigates them when a Claude key is set)
# kpis:        the metrics a specialist in this sector or structure should look at
# red_flags:   short patterns of trouble the agents should watch for when they read documents


def available_packs() -> dict[str, list[dict]]:
    """Every pack on disk, for the new-deal form."""
    out: dict[str, list[dict]] = {}
    for kind in ("deal_types", "jurisdictions", "sectors"):
        out[kind] = []
        for p in sorted((PACKS / kind).glob("*.yaml")):
            d = yaml.safe_load(p.read_text()) or {}
            out[kind].append({"id": d.get("id", p.stem), "name": d.get("name", p.stem),
                              "summary": d.get("summary") or d.get("question") or ""})
    return out


def _pack(kind: str, pid: str | None) -> dict:
    """Load a pack. A pack with `extends: <id>` inherits that pack's lists, facts and claims and adds its own."""
    if not pid:
        return {}
    p = PACKS / kind / f"{pid}.yaml"
    if not p.exists():
        return {}
    d = yaml.safe_load(p.read_text()) or {}
    parent = _pack(kind, d.get("extends")) if d.get("extends") and d.get("extends") != pid else {}
    if not parent:
        return d
    out = {**parent, **{k: v for k, v in d.items() if k not in LIST_KEYS + ("fact_keys", "claims")}}
    for k in LIST_KEYS:
        out[k] = list(parent.get(k) or []) + list(d.get(k) or [])
    out["fact_keys"] = {**(parent.get("fact_keys") or {}), **(d.get("fact_keys") or {})}
    out["claims"] = {c: list((parent.get("claims") or {}).get(c) or []) + list((d.get("claims") or {}).get(c) or [])
                     for c in ("numeric", "qualitative")}
    return out


def _sub(obj, cur: str):
    if isinstance(obj, str):
        return obj.replace("{cur}", cur)
    if isinstance(obj, list):
        return [_sub(x, cur) for x in obj]
    if isinstance(obj, dict):
        return {k: _sub(v, cur) for k, v in obj.items()}
    return obj


@lru_cache(maxsize=8)
def _merged(deal_yaml: str, mtime: float) -> dict:
    prof = yaml.safe_load(Path(deal_yaml).read_text()) or {}
    prof.setdefault("deal_type", "buyout")
    prof.setdefault("jurisdiction", "generic")
    prof.setdefault("currency", "USD")
    tgt = prof.get("target") or {}
    if isinstance(tgt, str):
        tgt = {"name": tgt}
    tgt.setdefault("name", prof.get("name", "Target"))
    tgt.setdefault("short", tgt["name"].split()[0])
    tgt.setdefault("description", "")
    prof["target"] = tgt
    prof.setdefault("buyer", "the investor")
    prof.setdefault("name", f"Project {tgt['short']}")
    prof.setdefault("mandate", f"Assess an investment in {tgt['name']}.")
    packs = [_pack("deal_types", prof["deal_type"]), _pack("jurisdictions", prof["jurisdiction"]),
             _pack("sectors", prof.get("sector"))]
    out = dict(prof)
    for k in LIST_KEYS:
        out[k] = [x for pk in packs for x in (pk.get(k) or [])] + list(prof.get(k) or [])
    out["fact_keys"] = {k: v for pk in packs for k, v in (pk.get("fact_keys") or {}).items()} | (prof.get("fact_keys") or {})
    out["claims"] = {kind: [c for pk in packs for c in ((pk.get("claims") or {}).get(kind) or [])]
                     + list(((prof.get("claims") or {}).get(kind)) or []) for kind in ("numeric", "qualitative")}
    out["document_hints"] = {k: v for pk in packs if pk for k, v in (pk.get("document_hints") or {}).items()} \
        | (prof.get("document_hints") or {})
    out["checks"] = list(dict.fromkeys(out["checks"]))
    out["pack_names"] = {"deal_type": packs[0].get("name", prof["deal_type"]),
                         "jurisdiction": packs[1].get("name", prof["jurisdiction"]),
                         "sector": packs[2].get("name") if packs[2] else None}
    out["deal_type_pack"] = {k: v for k, v in packs[0].items() if k not in LIST_KEYS + ("fact_keys", "claims")}
    return _sub(out, prof["currency"])


def deal() -> dict:
    p = get_settings().deal_dir / "deal.yaml"
    return _merged(str(p), p.stat().st_mtime if p.exists() else 0.0)


def rules(pack: str | None = None) -> dict:
    d = _pack("jurisdictions", pack or deal()["jurisdiction"])
    return d or {"id": "generic", "name": "No local rule pack", "checked_on": "", "currency": deal()["currency"]}


def has_rule(section: str) -> bool:
    return isinstance(rules().get(section), dict)


def rule_ref(section: str) -> dict:
    """Evidence item that cites a rule in the pack, shown next to the numbers it drives."""
    r = rules()[section]
    return {"type": "rule", "rule_id": r["id"], "title": r["title"], "pack": rules()["name"],
            "checked_on": rules().get("checked_on"), "links": r.get("sources", []),
            "params": {k: v for k, v in r.items() if k not in ("id", "title", "sources")}}


def company() -> str:
    return deal()["target"]["name"]


def money(v: float, nd: int = 1) -> str:
    """'AED 64.0m' style for amounts in millions of the deal currency."""
    return f"{deal()['currency']} {v:,.{nd}f}m"


def reload() -> None:
    """Forget cached deal state after switching the active deal."""
    from app.tools import sql

    _merged.cache_clear()
    sql.table_sources.cache_clear()
    try:
        from app.vdr import retrieval
        retrieval.reset()
    except Exception:  # noqa: BLE001
        pass
