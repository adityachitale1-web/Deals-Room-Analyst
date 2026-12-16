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
