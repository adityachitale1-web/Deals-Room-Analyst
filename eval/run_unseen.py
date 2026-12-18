"""Accuracy on unseen deals.

The planted-issue evals (run_eval.py) use two hand-built sample deals that the checks were
developed against. This eval asks the harder question: on deals the system has never seen,
how many real issues does it miss, and how often does it raise an alarm about something that
is fine?

For each seed, scripts/generate_random_deal.py builds a new fictional company: random names,
folder layout, file names, column headers, size, country and deal type, with a random subset
of 22 issue types planted and the rest left clean. The deal goes through the same upload path
a user would take, the full review runs, and the result is scored against answer_key.json.

    cd backend && python ../eval/run_unseen.py --seeds 20            # seeds 7001..7020
    python ../eval/run_unseen.py --seeds 5 --start 9100

Scoring
- caught:       a planted issue that the team raised (finding at Medium or High, a logged
                discrepancy between a seller claim and the evidence, or a named document request)
- missed:       a planted issue the team did not raise
- false alarm:  an issue type that was NOT planted but the team raised anyway
- recall = caught / planted, precision = caught / (caught + false alarms)
Findings that are context rather than issues (revenue trend, net debt, pipeline) are not scored.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("STEP_DELAY_S", "0")
os.environ.setdefault("NEO4J_URI", "")
os.environ.setdefault("WORK_DIR", tempfile.mkdtemp(prefix="dra_unseen_"))

SEV = {"Low": 0, "Medium": 1, "High": 2}

# How each planted issue type shows up in the team's output.
#   checks: finding check_ids (counted at Medium or High)
#   disc:   regex on discrepancy key or label (a seller claim contradicted by evidence)
#   title:  regex on finding titles (counted at Medium or High), for issues raised by open reading
#   question: regex on the seller request list, for gaps the team raises as a named document request
DETECT: dict[str, dict] = {
    "arr_overstated":   {"disc": r"\barr\b|annual recurring"},
    "nrr_overstated":   {"disc": r"\bnrr\b|net revenue retention"},
    "concentration":    {"disc": r"top.?10|largest customer|concentration"},
    "contraction":      {"checks": ["C-COHORT"], "disc": r"shr[au]nk|down more than|contraction|went down"},
    "runway":           {"checks": ["F-RUNWAY"], "disc": r"runway"},
    "addbacks":         {"checks": ["F-QOE-ADDBACKS"]},
    "typed_over":       {"checks": ["F-QOE-OVERRIDE"]},
    "mgmt_vs_ledger":   {"checks": ["F-LEDGER-TIE"]},
    "debtor_days":      {"checks": ["F-WC"]},
    "tax_rate":         {"checks": ["F-TAX-RATE"]},
    "rd_credit":        {"checks": ["F-RD-CREDIT"]},
    "coc":              {"checks": ["L-COC", "C-COC-EXPOSURE"]},
    "uncapped":         {"checks": ["L-UNCAPPED"]},
    "mfn":              {"checks": ["L-MFN"]},
    "exclusivity":      {"checks": ["L-EXCL"]},
    "ceo_bonus":        {"checks": ["L-EXEC-COC"]},
    "missing_contracts": {"title": r"no (signed |executed )?(agreement|contract)|without (a )?(signed )?(agreement|contract)|missing (customer )?contract",
                          "question": r"upload the signed customer agreements for .+top.?10"},
    "growth_plan":      {"checks": ["C-GROWTH"]},
    "valuation_anchor": {"checks": ["C-VALUATION"]},
    "key_person":       {"checks": ["C-AM"], "disc": r"single (person|account manager)|key.?person|account manager"},
    "lapsed_renewals":  {"checks": ["C-TOP-RENEW"]},
}
LABELS = {
    "arr_overstated": "ARR overstated in the deck", "nrr_overstated": "NRR overstated in the deck",
    "concentration": "Customer concentration understated", "contraction": "Top customer shrank, deck says otherwise",
    "runway": "Cash runway overstated", "addbacks": "Unsupported EBITDA add-backs", "typed_over": "Typed number over a formula",
    "mgmt_vs_ledger": "Management accounts don't tie to ledger", "debtor_days": "Debtor days rising",
    "tax_rate": "Wrong tax rate in forecast", "rd_credit": "R&D credit in EBITDA under enquiry",
    "coc": "Change-of-control rights", "uncapped": "Uncapped indemnities", "mfn": "Most-favoured-customer pricing",
    "exclusivity": "Exclusivity clause", "ceo_bonus": "CEO change-of-control bonus (restricted file)",
    "missing_contracts": "Top customers with no signed contract", "growth_plan": "Growth plan far above market",
    "valuation_anchor": "Valuation anchor above peers", "key_person": "Key account-manager dependence",
    "lapsed_renewals": "Top customers past renewal date",
}


def raised(issue: str, findings: list[dict], discs: list[dict], questions: list[dict] = ()) -> list[str]:
    """Evidence that the team raised this issue type (empty list = not raised)."""
    d = DETECT[issue]
    hits = []
    for f in findings:
        if SEV.get(f["severity"], 0) < 1:
            continue
        if f["check_id"] in d.get("checks", []) or (d.get("title") and re.search(d["title"], f["title"], re.I)):
            hits.append(f"{f['severity']}: {f['title']}")
    if d.get("disc"):
        for x in discs:
            if re.search(d["disc"], f"{x.get('key', '')} {x.get('label', '')} {x.get('summary', '')}", re.I):
                hits.append(f"Discrepancy: {(x.get('summary') or x.get('label'))[:140]}")
    if d.get("question"):
        hits += [f"Seller request: {q['question'][:140]}" for q in questions if re.search(d["question"], q["question"], re.I)]
    return hits


def run_one(seed: int, work: Path) -> dict:
    out = work / f"deal_{seed}"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_random_deal.py"), "--seed", str(seed), "--out", str(out)],
                   check=True, capture_output=True)
    key = json.loads((out / "answer_key.json").read_text())
    from app import workspace
    from app.memory.store import get_memory
    from app.orchestration.runner import start_run

    jur = "uk" if key["country"] == "uk" else "us"
    meta = {"name": f"{key['code']} (seed {seed})", "target": key["company"], "buyer": "Eval Fund", "deal_type": key["deal_type"],
            "jurisdiction": jur, "sector": "saas", "currency": key["currency"], "as_of": "2026-01-31"}
    r = workspace.create_deal(meta, [("Data_room.zip", (out / "Data_room.zip").read_bytes())],
                              [(p.name, p.read_bytes()) for p in out.glob("Meeting*.md")])
    workspace.activate(r["deal_id"])
    t0 = time.time()
    run = start_run(r["deal_id"], background=False)
    secs = round(time.time() - t0, 1)
    mem = get_memory()
    findings = [f for f in mem.findings(r["deal_id"]) if f["status"] == "verified"]
    discs = mem.discrepancies(r["deal_id"])
    qs = mem.questions(r["deal_id"])
    failed = any(e.get("type") == "run_failed" for e in run.events)
    res = {"seed": seed, "code": key["code"], "country": key["country"], "deal_type": key["deal_type"], "seconds": secs,
           "failed": failed, "caught": {}, "missed": [], "false_alarms": {}}
    for k in key["planted"]:
        if k not in DETECT:
            continue
        h = raised(k, findings, discs, qs)
        (res["caught"].__setitem__(k, h) if h else res["missed"].append(k))
    for k in key["not_planted"]:
        if k not in DETECT:
            continue
        h = raised(k, findings, discs, qs)
        if h:
            res["false_alarms"][k] = h
    res["planted"] = len([k for k in key["planted"] if k in DETECT])
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--start", type=int, default=7001)
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()
    from app import workspace
    from app.rules import deal

    workspace.activate(deal()["deal_id"])
    work = Path(tempfile.mkdtemp(prefix="dra_unseen_deals_"))
    results = []
    for seed in range(a.start, a.start + a.seeds):
        r = run_one(seed, work)
        results.append(r)
        print(f"seed {seed} {r['code']:<16} {r['country']} {r['deal_type']:<13} caught {len(r['caught'])}/{r['planted']}  "
              f"missed {r['missed']}  false alarms {list(r['false_alarms'])}  {r['seconds']}s", flush=True)
    planted = sum(r["planted"] for r in results)
    caught = sum(len(r["caught"]) for r in results)
    fa = sum(len(r["false_alarms"]) for r in results)
    clean = sum(len(DETECT) - r["planted"] for r in results)
    by_issue = {}
    for k in DETECT:
        p = sum(1 for r in results if k in r["caught"] or k in r["missed"])
        c = sum(1 for r in results if k in r["caught"])
        f = sum(1 for r in results if k in r["false_alarms"])
        by_issue[k] = {"label": LABELS[k], "planted": p, "caught": c, "false_alarms": f, "clean_deals": len(results) - p}
    summary = {
        "deals": len(results), "seeds": [r["seed"] for r in results], "failed_runs": sum(r["failed"] for r in results),
        "planted": planted, "caught": caught, "missed": planted - caught, "false_alarms": fa, "clean_cases": clean,
        "recall": round(caught / planted, 3) if planted else None,
        "precision": round(caught / (caught + fa), 3) if caught + fa else None,
        "false_alarm_rate": round(fa / clean, 3) if clean else None,
        "avg_seconds": round(sum(r["seconds"] for r in results) / len(results), 1),
        "model": os.environ.get("ANTHROPIC_API_KEY") and "claude" or "rules only (no model key)",
        "run_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "unseen_eval.json").write_text(json.dumps({"summary": summary, "by_issue": by_issue, "deals": results}, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
