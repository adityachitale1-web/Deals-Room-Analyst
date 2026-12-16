import os
import sys
from pathlib import Path

import pytest

os.environ["STEP_DELAY_S"] = "0"
os.environ["OPENAI_API_KEY"] = ""  # tests always run the deterministic offline path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def team_run(tmp_path_factory):
    from app.data.meetings import ingest_sample_meetings
    from app.graph.runner import start_run
    from app.memory.store import DealMemory, get_memory, set_memory

    set_memory(DealMemory(str(tmp_path_factory.mktemp("mem") / "m.duckdb")))
    mem = get_memory()
    mem.upsert_deal("t", "Test", "TechNova Inc.", "Assess a buyout of TechNova.")
    ingest_sample_meetings("t")
    run = start_run("t", "Assess a buyout of TechNova.", background=False)
    return run, mem
