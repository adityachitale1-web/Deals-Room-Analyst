import os
import sys
from pathlib import Path

import pytest

os.environ["STEP_DELAY_S"] = "0"
os.environ["OPENAI_API_KEY"] = ""  # tests always run the deterministic offline path
os.environ["NEO4J_URI"] = ""       # and the local graph store
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def team_run(tmp_path_factory):
    from app.data.meetings import ingest_sample_meetings
    from app.graphdb.store import reset_graph
    from app.memory.store import DealMemory, get_memory, set_memory
    from app.orchestration.runner import start_run

    set_memory(DealMemory(str(tmp_path_factory.mktemp("mem") / "m.duckdb")))
    reset_graph()
    mem = get_memory()
    mem.upsert_deal("t", "Test", "TechNova Inc.", "Assess a buyout of TechNova.")
    ingest_sample_meetings("t")
    run = start_run("t", background=False)
    return run, mem
