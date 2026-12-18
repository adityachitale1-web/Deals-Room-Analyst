"""The same engine on other deals: a different deal type, country, sector and file layout, and an
uploaded data room with neutral file names and a CSV. Each runs in its own process so the active
deal of the main test session is untouched."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "STEP_DELAY_S": "0", "OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "", "NEO4J_URI": ""}


def _run(args: list[str], work: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=ROOT / "backend", env={**ENV, "WORK_DIR": work},
                          capture_output=True, text=True, timeout=600)


def test_uk_growth_equity_sample_finds_every_planted_issue():
    r = _run(["../eval/run_eval.py", "--deal", str(ROOT / "data" / "samples" / "ledgerly_uk")], tempfile.mkdtemp())
    out = json.loads(r.stdout)
    assert r.returncode == 0, out["flags"]
    assert out["summary"]["traps_handled"] == "5 of 5"


UPLOAD = r'''
import csv, io, sys, zipfile
from pathlib import Path
sys.path.insert(0, ".")
import openpyxl
from app import workspace
from app.vdr.mapper import load_map
src = Path("../data/dataroom")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for i, p in enumerate(sorted(x for x in src.rglob("*") if x.is_file())):
        if p.name == "Customers.xlsx":   # a CSV with the seller's own headers
            rows = list(openpyxl.load_workbook(p, data_only=True).active.iter_rows(values_only=True))
            h = next(j for j, r in enumerate(rows) if r and sum(isinstance(c, str) for c in r) >= 4)
            names = {"customer_name": "Client", "revenue_fy2024_aed_m": "Sales 2024 (AED m)", "revenue_fy2025_aed_m": "Sales 2025 (AED m)"}
            out = io.StringIO(); w = csv.writer(out)
            w.writerow([names.get(str(c), c) for c in rows[h]]); [w.writerow(r) for r in rows[h + 1:]]
            z.writestr("room/clients.csv", out.getvalue())
        else:
            z.write(p, f"room/doc_{i:02d}{p.suffix}")
r = workspace.create_deal({"name": "Neutral names", "target": "Najm Cold Chain Group", "deal_type": "buyout",
                           "jurisdiction": "uae", "currency": "AED", "as_of": "2026-03-31"}, [("room.zip", buf.getvalue())])
m = load_map()
print({"unclassified": m["unclassified"], "missing": m["missing_datasets"], "customers": m["datasets"]["customers"]["file"],
       "rev": m["datasets"]["customers"]["columns"]["revenue_current"]["column"]})
'''


def test_upload_with_neutral_names_and_a_csv_is_mapped():
    r = _run(["-c", UPLOAD], tempfile.mkdtemp())
    assert r.returncode == 0, r.stderr[-2000:]
    out = eval(r.stdout.strip().splitlines()[-1])
    assert out["unclassified"] == [] and out["missing"] == []
    assert out["customers"] == "clients.xlsx" and out["rev"].startswith("sales_2025")


CARVE_OUT = r'''
import io, json, sys, zipfile
from pathlib import Path
sys.path.insert(0, ".")
from app import workspace
from app.memory.store import get_memory
from app.orchestration.runner import start_run
from app.rules import deal
src = Path("../data/dataroom")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for p in sorted(x for x in src.rglob("*") if x.is_file()):
        z.write(p, str(p.relative_to(src)))
r = workspace.create_deal({"name": "Project Frost", "target": "Najm Cold Chain Group", "deal_type": "carve_out",
                           "jurisdiction": "uae", "sector": "logistics", "currency": "AED", "as_of": "2026-03-31"},
                          [("room.zip", buf.getvalue())])
d = deal()
run = start_run(r["deal_id"], background=False)
mem = get_memory()
items = [w["title"] for w in mem.work_items(r["deal_id"])]
plan = next(e for e in run.events if e["type"] == "plan")
qs = [q["question"] for q in mem.questions(r["deal_id"])]
fs = [f["title"] for f in mem.findings(r["deal_id"])]
print(json.dumps({"type": d["pack_names"]["deal_type"], "sector": d["pack_names"]["sector"], "rationale": plan["rationale"],
                  "focus": sum(1 for t in items if any(t == f[1] for f in d["focus_areas"])), "n_focus": len(d["focus_areas"]),
                  "tsa": any("ransition services" in x for x in qs + fs), "memo": bool(mem.memo(r["deal_id"]))}))
'''


def test_carve_out_of_a_logistics_business_adds_structure_and_sector_work():
    r = _run(["-c", CARVE_OUT], tempfile.mkdtemp())
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["type"].startswith("Carve-out") and out["sector"] == "Logistics and transport"
    assert out["focus"] == out["n_focus"] >= 8 and "focus areas" in out["rationale"]
    assert out["tsa"] and out["memo"]          # the missing transition services agreement is raised


DELETE = r'''
import io, json, zipfile, os
from pathlib import Path
from app import workspace
from app.config import get_settings
from app.memory.store import get_memory
from app.orchestration.runner import start_run
src = Path("../data/samples/ledgerly_uk/dataroom")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for p in sorted(x for x in src.rglob("*") if x.is_file()):
        z.write(p, str(p.relative_to(src)))
r = workspace.create_deal({"name": "Project Delete Me", "target": "Ledgerly Ltd", "deal_type": "growth_equity",
                           "jurisdiction": "uk", "sector": "saas", "currency": "GBP", "as_of": "2026-01-31"}, [("room.zip", buf.getvalue())])
workspace.activate(r["deal_id"])
start_run(r["deal_id"], background=False)
mem = get_memory()
before = len(mem.findings(r["deal_id"]))
try:
    workspace.delete_deal(next(d["deal_id"] for d in workspace.list_deals() if d["sample"]))
    sample_blocked = False
except PermissionError:
    sample_blocked = True
rec = workspace.delete_deal(r["deal_id"])
left = {t: mem._rows(f"SELECT COUNT(*) AS n FROM {t} WHERE deal_id=?", [r["deal_id"]])[0]["n"] for t in ("findings", "audit_log", "memo", "episodes")}
print(json.dumps({"before": before, "left": left, "listed": any(d["deal_id"] == r["deal_id"] for d in workspace.list_deals()),
                  "folder": (get_settings().work_dir / "deals" / r["deal_id"]).exists(), "sample_blocked": sample_blocked,
                  "logged": (get_settings().work_dir / "deletions.log").exists()}))
'''


def test_delete_an_uploaded_deal_removes_everything():
    r = _run(["-c", DELETE], tempfile.mkdtemp())
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["before"] > 0 and sum(out["left"].values()) == 0
    assert not out["listed"] and not out["folder"] and out["sample_blocked"] and out["logged"]
