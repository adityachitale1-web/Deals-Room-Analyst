"""Planted-flag eval. Runs the whole analyst team on the TechNova data room and
scores how many planted issues it finds, at what severity, and whether the
traps are correctly dropped.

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

import yaml  # noqa: E402

from app.data.meetings import ingest_sample_meetings  # noqa: E402
from app.graph.runner import start_run  # noqa: E402
from app.memory.store import DealMemory, get_memory, set_memory  # noqa: E402

RANK = {"Low": 0, "Medium": 1, "High": 2}


def main() -> int:
    spec = yaml.safe_load((ROOT / "eval" / "planted_flags.yaml").read_text())
    set_memory(DealMemory(str(Path(tempfile.mkdtemp()) / "eval_memory.duckdb")))
    mem = get_memory()
    mem.upsert_deal("eval", "Eval", "TechNova Inc.", "Full buy-side due diligence on TechNova ahead of its IPO.")
    ingest_sample_meetings("eval")
    t0 = time.time()
    start_run("eval", "Full buy-side due diligence on TechNova ahead of its IPO.", background=False)
    elapsed = round(time.time() - t0, 1)
    findings = mem.findings("eval")
    debates = mem.debates("eval")
    by_check = {f["check_id"]: f for f in findings}

    def find(flag):
        if flag.get("match") in by_check:
            return by_check[flag["match"]]
        kws = [k.lower() for k in flag.get("keywords", [])]
        for f in findings:
            text = (f["title"] + " " + f["claim"]).lower()
            if kws and all(k in text for k in kws):
                return f
        return None

    rows, found = [], 0
    for flag in spec["flags"]:
        f = find(flag)
        ok = bool(f and f["status"] == "verified" and RANK[f["severity"]] >= RANK[flag["min_severity"]])
        contra_ok = True
        if flag.get("expect_contradiction") and f:
            contra_ok = any(d["finding_id"] == f["finding_id"] and d["kind"] == "contradiction" for d in debates)
        ok = ok and contra_ok
        found += ok
        rows.append({"flag": flag["id"], "found": ok, "severity": f and f["severity"], "status": f and f["status"],
                     "confidence": f and f["confidence"], "contradiction_caught": contra_ok})
    traps_ok = 0
    for trap in spec.get("traps", []):
        f = find(trap)
        ok = bool(f and f["status"] == trap["expected_status"])
        traps_ok += ok
        rows.append({"trap": trap["id"], "handled": ok, "status": f and f["status"]})

    memo = mem.memo("eval") or {}
    summary = {
        "planted_flags_found": f"{found} of {len(spec['flags'])}",
        "traps_dropped": f"{traps_ok} of {len(spec.get('traps', []))}",
        "contradictions_caught": sum(1 for d in debates if d["kind"] == "contradiction"),
        "rework_requests": sum(1 for d in debates if d["kind"] == "weak_evidence"),
        "deal_score": memo.get("score"), "recommendation": memo.get("recommendation"),
        "runtime_s": elapsed,
    }
    print(json.dumps({"summary": summary, "details": rows}, indent=2))
    return 0 if found == len(spec["flags"]) and traps_ok == len(spec.get("traps", [])) else 1


if __name__ == "__main__":
    raise SystemExit(main())
