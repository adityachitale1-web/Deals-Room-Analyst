"""Jurisdiction rule packs and the deal profile.

`rules()` returns the rule pack for the deal's jurisdiction (backend/rulepacks/<id>.yaml):
tax rates, labour-law formulas, quotas and licence rules. Agents cite a rule by its id
(for example UAE-EOSB) and pass its parameters to the deterministic calculator, so
no rate or formula is ever typed into an agent.

`deal()` returns the deal profile (data/deal.yaml): who is buying whom, the currency,
and the seller's claims the Red Team tests.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from app.config import get_settings

PACKS = Path(__file__).resolve().parents[1] / "rulepacks"


@lru_cache(maxsize=1)
def deal() -> dict:
    return yaml.safe_load((get_settings().data_dir / "deal.yaml").read_text())


@lru_cache(maxsize=4)
def rules(pack: str | None = None) -> dict:
    return yaml.safe_load((PACKS / f"{pack or deal()['jurisdiction']}.yaml").read_text())


def rule_ref(section: str) -> dict:
    """Evidence item that cites a rule in the pack, shown next to the numbers it drives."""
    r = rules()[section]
    return {"type": "rule", "rule_id": r["id"], "title": r["title"], "pack": rules()["name"],
            "checked_on": rules()["checked_on"], "links": r.get("sources", []),
            "params": {k: v for k, v in r.items() if k not in ("id", "title", "sources")}}


def company() -> str:
    return deal()["target"]["name"]


def money(v: float, nd: int = 1) -> str:
    """'AED 64.0m' style for amounts in millions."""
    return f"{deal()['currency']} {v:,.{nd}f}m"
