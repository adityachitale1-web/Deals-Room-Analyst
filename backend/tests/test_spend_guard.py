"""Spend protection: a locked session never calls the model (also from background runs and LangGraph branches),
and the daily budget switches every agent to its rules. Runs in its own process so the fake model never leaks."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = r'''
import json, sys
sys.path.insert(0, ".")
from app import llm, workspace
from app.rules import deal
calls = []
def fake(system, user):
    calls.append(system[:40])
    return {}
workspace.activate(deal()["deal_id"])
llm.set_fake_llm(fake)
from app.orchestration.runner import start_run
from app.memory.store import get_memory
d = deal()["deal_id"]
out = {}
llm.set_live(False)
run = start_run(d, background=True)          # background thread + LangGraph Send branches
run.done.wait(600)
out["locked_calls"] = len(calls)
out["locked_available"] = llm.llm_available()
out["locked_memo"] = bool(get_memory().memo(d))
llm.set_live(True)
out["open_answer"] = llm.ask_json("x", "y") is not None
get_memory().add_usage(d, "r", "claude-opus-5-5", "main", 1, 1, 0, 0, 1.0, 999.0)
out["budget_gate"] = llm.gate()
out["budget_answer"] = llm.ask_json("x", "y")
print(json.dumps(out))
'''


def test_locked_session_and_daily_budget_never_reach_the_model():
    work = tempfile.mkdtemp(prefix="dra-spend-")
    env = {**os.environ, "WORK_DIR": work, "NEO4J_URI": "", "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "",
           "EMBEDDING_MODEL": "", "STEP_DELAY_S": "0", "DAILY_BUDGET_USD": "5"}
    p = subprocess.run([sys.executable, "-c", SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env,
                       capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["locked_calls"] == 0
    assert out["locked_available"] is False
    assert out["locked_memo"] is True            # the team still finishes the review on its rules
    assert out["open_answer"] is True
    assert out["budget_gate"] == [False, "budget"]
    assert out["budget_answer"] is None
