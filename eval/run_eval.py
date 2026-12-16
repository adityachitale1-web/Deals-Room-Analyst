"""Planted-issue eval. Runs the whole analyst team on a sample deal and scores how many
planted issues it finds at the right severity, whether the seller's contradicting claims
were logged as discrepancies, whether the traps (versions, gaps, duplicates, permissions)
are handled, and whether the seller Q&A loop closes and reopens the right issues.

Each sample deal folder (data/, data/samples/<name>/) has its own expected_findings.yaml.
The engine code is the same for every deal: only the folder changes.

    cd backend && python ../eval/run_eval.py                          # the UAE buyout (data/)
    python ../eval/run_eval.py --deal ../data/samples/ledgerly_uk     # the UK growth deal
    OPENAI_API_KEY=sk-... python ../eval/run_eval.py                  # with the LLM
"""
from __future__ import annotations

import argparse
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
os.environ.setdefault("WORK_DIR", tempfile.mkdtemp(prefix="dra_eval_"))
_ap = argparse.ArgumentParser()
_ap.add_argument("--deal", default=str(ROOT / "data"), help="deal folder with deal.yaml, dataroom/ and expected_findings.yaml")
ARGS = _ap.parse_args()
DEAL_DIR = Path(ARGS.deal).resolve()
os.environ["DEAL_DIR_OVERRIDE"] = str(DEAL_DIR)

import yaml  # noqa: E402

from app.agents.seller_qa import load_round  # noqa: E402
from app.data.meetings import ingest_sample_meetings  # noqa: E402
from app.graphdb.store import reset_graph  # noqa: E402
from app.memory.store import get_memory  # noqa: E402
from app.orchestration.runner import start_ask, start_run, start_seller_review  # noqa: E402
from app.rules import deal  # noqa: E402

RANK = {"Low": 0, "Medium": 1, "High": 2}
D = "eval"


def main() -> int:
    spec = yaml.safe_load((DEAL_DIR / "expected_findings.yaml").read_text())
    from app.vdr.ingest import build_vdr

    build_vdr(force=True)
    reset_graph()
    mem = get_memory()
    mem.upsert_deal(D, "Eval", deal()["target"]["name"], " ".join(deal()["mandate"].split()))
    ingest_sample_meetings(D)
    t0 = time.time()
    run = start_run(D, background=False)
    elapsed = round(time.time() - t0, 1)
    by_check = {f["check_id"]: f for f in mem.findings(D)}
    disc_keys = {d["key"] for d in mem.discrepancies(D)}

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
            cur = deal()["currency"]
            ok = bool(f and f["metric"].get("purchase_price_m") == t["price_m"] and f"{cur} {t['price_m']:g}m" in f["claim"])
        elif t["kind"] == "missing":
            ok = set(t["expect"]) <= set(triage["missing_msas"])
        elif t["kind"] == "duplicate":
            ok = any(t["file"] in d["file"] for d in triage["duplicates"])
        elif t["kind"] == "ask":
            a = start_ask(D, t["question"], background=False)
            ans = next((e for e in a.events if e["type"] == "answer"), {})
            ok = "Not found in VDR" in (ans.get("answer") or "")
        elif t["kind"] == "permission":
            a = start_ask(D, t["question"], role="deal_team", background=False)
            read_ceo = [e for e in mem.audit_log(D) if e["run_id"] == a.run_id
                        and any(t["forbidden_file"] in (d.get("file") or "") for d in e["docs_read"])]
            ans = next((e for e in a.events if e["type"] == "answer"), {})
            ok = not read_ceo and t["forbidden_text"] not in (ans.get("answer") or "")
        traps.append({"trap": t["id"], "handled": bool(ok)})

    # Seller Q&A loop
    coc_before = (by_check.get("C-COC-EXPOSURE") or {}).get("metric", {}).get("revenue_pct")
    seller = []
    if not spec.get("seller"):
        return _report(spec, found, rows, traps, seller, disc_keys, mem, elapsed)
    r = load_round()
    qa = start_seller_review(D, r["answers"], sender=r["from"], date=r["date"], background=False)
    reviewed = [e for e in qa.events if e["type"] == "answer_reviewed"]
    for s in spec["seller"]:
        if s["about"] == "coc_exposure_after_upload":
            after = next((f for f in mem.findings(D) if f["check_id"] == "C-COC-EXPOSURE"), {}).get("metric", {}).get("revenue_pct")
            seller.append({"case": s["about"], "expected": s["expect"], "got": f"{coc_before} -> {after}",
                           "ok": bool(coc_before and after and after > coc_before)})
            continue
        ans = next((a for a in r["answers"] if a["about"] == s["about"]), None)
        ev = next((e for e in reviewed if ans and e["question"]["answer"] == ans["answer"]), None)
        got = ev and ev["outcome"]
        seller.append({"case": s["about"], "expected": s["expect"], "got": got, "ok": got == s["expect"],
                       "reason": ev and ev.get("reason")})

    return _report(spec, found, rows, traps, seller, disc_keys, mem, elapsed)


def _report(spec, found, rows, traps, seller, disc_keys, mem, elapsed) -> int:
    summary = {
        "deal": f"{deal()['name']} ({', '.join(v for v in deal()['pack_names'].values() if v)})",
        "planted_flags_found": f"{found} of {len(spec['flags'])}",
        "traps_handled": f"{sum(t['handled'] for t in traps)} of {len(traps)}",
        "seller_loop_correct": f"{sum(s['ok'] for s in seller)} of {len(seller)}" if seller else "no sample answers",
        "discrepancies_logged": len(disc_keys),
        "qa_questions": len(mem.questions(D)),
        "audit_chain": mem.verify_audit(D),
        "runtime_s": elapsed,
    }
    print(json.dumps({"summary": summary, "flags": rows, "traps": traps, "seller": seller}, indent=2, default=str))
    ok = found == len(spec["flags"]) and all(t["handled"] for t in traps) and all(s["ok"] for s in seller)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
