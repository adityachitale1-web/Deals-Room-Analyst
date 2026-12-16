"""The model-driven path, with a scripted model so it runs without a key.

The fake model behaves like a careless analyst: alongside a real finding it invents a quote, and
it writes a claim with a figure that is in no source. The test checks that the open reading pass
keeps only quoted findings, the Guardrails withhold the invented figure, clause extraction writes
model-extracted clauses to the knowledge graph, and the Judge rules on every High finding.
Runs in its own process so the fake never leaks into other tests.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = r'''
import json, re, sys
sys.path.insert(0, ".")
from app import llm, workspace
from app.rules import deal

def blocks(user):
    return re.findall(r"^\[(\S+) \| page [^\]]*\] (.+)$", user, re.M)

def fake(system, user):
    if "report MATERIAL issues" in system:
        bl = blocks(user)
        hit = next(((b, t) for b, t in bl if re.search(r"terminat|liabilit|penalt|default", t, re.I)), None)
        if not hit:
            return {"findings": []}
        b, t = hit
        quote = " ".join(t.split()[:18])
        return {"findings": [
            {"title": "Model-read issue in " + b, "severity": "High", "kind": "risk",
             "claim": "The document says: " + quote[:80], "so_what": "Check it.",
             "quotes": [{"block": b, "quote": quote}]},
            {"title": "Invented quote " + b, "severity": "High", "kind": "risk", "claim": "Made up.",
             "so_what": "", "quotes": [{"block": b, "quote": "The company has never paid any tax anywhere at all, ever."}]},
            {"title": "Wrong figure from " + b, "severity": "Medium", "kind": "risk",
             "claim": "This exposure is worth 987654 in total.", "so_what": "",
             "quotes": [{"block": b, "quote": quote}]},
        ]}
    if "extract the clauses below" in system:
        for b, t in blocks(user):
            m = re.search(r"[^.]*change (?:of|in) control[^.]*\.", t, re.I)
            if m:
                return {"clauses": {"change_of_control": {"present": True, "effect": "termination right",
                                                          "detail": "fake", "block": b, "quote": m.group(0).strip()}}}
        return {"clauses": {}}
    if system.startswith("You are the Judge"):
        p = json.loads(user.split("\nReturn")[0])
        if "Model-read issue" in p["title"]:
            return {"verdict": "downgrade", "severity": "Medium", "reason": "Single passage; not High."}
        return {"verdict": "upheld", "severity": p["severity"], "reason": "Evidence supports it."}
    return {}

workspace.activate(deal()["deal_id"])
llm.set_fake_llm(fake)
from app.orchestration.runner import start_run
from app.memory.store import get_memory
from app.agents.clauses import register
from app.interactions import agent_interactions
d = deal()["deal_id"]
start_run(d, background=False)
mem = get_memory()
fs = mem.findings(d)
reads = [f for f in fs if f["check_id"].startswith("READ-")]
judge = [x for x in mem.debates(d) if x["kind"] == "judge"]
reg = register()
ia = agent_interactions(d)
print(json.dumps({
  "reads": [{"title": f["title"], "status": f["status"], "severity": f["severity"], "reason": f["status_reason"]} for f in reads],
  "judge": [x["outcome"] for x in judge],
  "clause_method": reg["method"],
  "model_clauses": sum(1 for c in reg["clauses"] if c["extracted_by"] == "model" and c["verified"]),
  "edges": sorted({(e["source"], e["target"]) for e in ia["edges"]}),
}))
'''


def test_model_path_reads_verifies_and_judges():
    env = {**os.environ, "STEP_DELAY_S": "0", "OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "", "NEO4J_URI": "", "WORK_DIR": tempfile.mkdtemp()}
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT / "backend", env=env, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    titles = [f["title"] for f in out["reads"]]
    assert any(t.startswith("Model-read issue") for t in titles), titles
    assert not any(t.startswith("Invented quote") for t in titles)          # unsupported quote: never drafted
    wrong = [f for f in out["reads"] if f["title"].startswith("Wrong figure")]
    assert wrong and all(f["status"] == "withheld" and "987654" in f["reason"] for f in wrong)
    ok = [f for f in out["reads"] if f["title"].startswith("Model-read issue") and f["status"] == "verified"]
    assert ok and all(f["severity"] == "Medium" for f in ok)                 # the Judge downgraded them
    assert any(o.startswith("downgraded") for o in out["judge"]) and any(o.startswith("upheld") for o in out["judge"])
    assert out["clause_method"] == "model" and out["model_clauses"] >= 3
    assert ["guardrails", "judge"] in out["edges"] and ["judge", "deal_lead"] in out["edges"]
