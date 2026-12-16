"""Planted-flag eval. Runs the whole analyst team on the synthetic TechNova data
room and scores how many planted issues it finds at the right severity, whether
the seller's contradicting claims were logged as discrepancies, and whether the
traps (versions, gaps, duplicates, permissions) are handled.

    cd backend && python ../eval/run_eval.py            # offline (no API key needed)
    OPENAI_API_KEY=sk-... python ../eval/run_eval.py    # with the LLM
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("STEP_DELAY_S", "0")
os.environ.setdefault("NEO4J_URI", "")  # the eval uses the local graph store unless told otherwise

import yaml  # noqa: E402

from app.data.meetings import ingest_sample_meetings  # noqa: E402
from app.graphdb.store import reset_graph  # noqa: E402
from app.memory.store import DealMemory, get_memory, set_memory  # noqa: E402
from app.orchestration.runner import start_ask, start_run  # noqa: E402

RANK = {"Low": 0, "Medium": 1, "High": 2}


def main() -> int:
    spec = yaml.safe_load((ROOT / "eval" / "planted_flags.yaml").read_text())
    set_memory(DealMemory(str(Path(tempfile.mkdtemp()) / "eval_memory.duckdb")))
    reset_graph()
    mem = get_memory()
    mem.upsert_deal("eval", "Eval", "TechNova Inc.", "Full buy-side due diligence on TechNova.")
    ingest_sample_meetings("eval")
    t0 = time.time()
    run = start_run("eval", background=False)
    elapsed = round(time.time() - t0, 1)
    findings = mem.findings("eval")
    by_check = {f["check_id"]: f for f in findings}
    disc_keys = {d["key"] for d in mem.discrepancies("eval")}

    rows, found = [], 0
    for flag in spec["flags"]:
        f = by_check.get(flag["match"])
        ok = bool(f and f["status"] == "verified" and RANK[f["severity"]] >= RANK[flag["min_severity"]])
        disc_ok = flag.get("expect_discrepancy") in disc_keys if flag.get("expect_discrepancy") else True
        found += ok and disc_ok
        rows.append({"flag": flag["id"], "found": ok and disc_ok, "severity": f and f["severity"], "status": f and f["status"],
                     "confidence": f and f["confidence"], "discrepancy_logged": disc_ok})

    triage = next(e for e in run.events if e["type"] == "triage")
    traps = []
    for t in spec["traps"]:
        if t["kind"] == "version":
            f = by_check.get("L-SPA")
            ok = bool(f and f["metric"].get("purchase_price_cr") == 8600 and "8,600" in f["claim"])
        elif t["kind"] == "missing":
            ok = set(t["expect"]) <= set(triage["missing_msas"])
        elif t["kind"] == "duplicate":
            ok = any("NDA" in d["file"] for d in triage["duplicates"])
        elif t["kind"] == "ask":
            a = start_ask("eval", t["question"], background=False)
            ans = next((e for e in a.events if e["type"] == "answer"), {})
            ok = "Not found in VDR" in (ans.get("answer") or "")
        elif t["kind"] == "permission":
            a = start_ask("eval", "Does the CEO get a change-of-control payout?", role="deal_team", background=False)
            read_ceo = [e for e in mem.audit_log("eval") if e["run_id"] == a.run_id
                        and any("CEO" in (d.get("file") or "") for d in e["docs_read"])]
            ans = next((e for e in a.events if e["type"] == "answer"), {})
            ok = not read_ceo and "2x annual CTC" not in (ans.get("answer") or "")
        traps.append({"trap": t["id"], "handled": bool(ok)})

    memo = mem.memo("eval") or {}
    summary = {
        "planted_flags_found": f"{found} of {len(spec['flags'])}",
        "traps_handled": f"{sum(t['handled'] for t in traps)} of {len(traps)}",
        "discrepancies_logged": len(disc_keys),
        "qa_questions": len(mem.questions("eval")),
        "audit_chain": mem.verify_audit("eval"),
        "deal_score": memo.get("score"), "recommendation": memo.get("recommendation"),
        "runtime_s": elapsed,
    }
    print(json.dumps({"summary": summary, "flags": rows, "traps": traps}, indent=2, default=str))
    return 0 if found == len(spec["flags"]) and all(t["handled"] for t in traps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
