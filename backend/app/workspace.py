"""Deals the analyst can work on, and how a new one is created from uploaded files.

A deal is a folder with a `deal.yaml` profile and a `dataroom/` of documents, plus
optional `meetings/` (transcripts) and `seller_responses/`. The bundled samples live
in `data/` and `data/samples/*`; a deal created from the upload section lives in
`.work/deals/<deal_id>/input/`. One deal is active at a time; switching re-indexes
its data room and re-runs the Data Room Mapper. Used by the API and by the Streamlit app.
"""
from __future__ import annotations

import io
import re
import shutil
import zipfile
from pathlib import Path

import yaml

from app.config import get_settings

PROFILE_FIELDS = ("deal_id", "name", "deal_type", "jurisdiction", "sector", "currency", "as_of", "fiscal_year_end",
                  "buyer", "target", "mandate")
SKIP = re.compile(r"(^|/)(__MACOSX|\.DS_Store|~\$|\.)")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:40] or "deal"


def _roots() -> list[Path]:
    s = get_settings()
    roots = [s.data_dir] + sorted(p for p in (s.data_dir / "samples").glob("*") if (p / "deal.yaml").exists())
    roots += sorted(p for p in (s.work_dir / "deals").glob("*/input") if (p / "deal.yaml").exists())
    return roots


def list_deals() -> list[dict]:
    s = get_settings()
    active = s.deal_dir.resolve()
    out = []
    for root in _roots():
        prof = yaml.safe_load((root / "deal.yaml").read_text()) or {}
        tgt = prof.get("target") or {}
        out.append({"deal_id": prof.get("deal_id") or root.name, "name": prof.get("name") or root.name,
                    "target": tgt.get("name") if isinstance(tgt, dict) else tgt, "deal_type": prof.get("deal_type"),
                    "jurisdiction": prof.get("jurisdiction"), "sector": prof.get("sector"), "currency": prof.get("currency"),
                    "documents": sum(1 for f in (root / "dataroom").rglob("*") if f.is_file()),
                    "sample": not str(root).startswith(str(s.work_dir)), "active": root.resolve() == active,
                    "path": str(root)})
    return out


def _deal_root(deal_id: str) -> Path:
    for d in list_deals():
        if d["deal_id"] == deal_id:
            return Path(d["path"])
    raise KeyError(f"Unknown deal {deal_id}")


def _index_fresh(root: Path) -> bool:
    """The deal's index is newer than every file in its data room, so switching back to it needs no rebuild."""
    s = get_settings()
    db = s.deal_work_dir / "vdr.duckdb"
    if not db.exists():
        return False
    built = db.stat().st_mtime
    newest = max((f.stat().st_mtime for f in root.rglob("*") if f.is_file()), default=0)
    ups = s.deal_work_dir / "uploads"
    if ups.exists():
        newest = max([newest] + [f.stat().st_mtime for f in ups.rglob("*") if f.is_file()])
    return built >= newest


def activate(deal_id: str) -> dict:
    """Make a deal the active one: index its data room, map it, load its meetings."""
    from app.data.meetings import ingest_sample_meetings
    from app.memory.store import get_memory
    from app.rules import deal, reload
    from app.vdr.ingest import build_vdr

    from app.config import set_active_deal_dir

    s = get_settings()
    root = _deal_root(deal_id)
    s.work_dir.mkdir(parents=True, exist_ok=True)
    set_active_deal_dir(root)                       # this session's deal
    (s.work_dir / "active_deal.txt").write_text(str(root))  # default for scripts and new sessions
    reload()
    if not _index_fresh(root):
        build_vdr()
        reload()  # the mapper has written a fresh deal map; drop anything cached from before it
    d = deal()
    mem = get_memory()
    mem.upsert_deal(d["deal_id"], d["name"], d["target"]["name"], " ".join(str(d.get("mandate", "")).split()))
    ingest_sample_meetings(d["deal_id"])
    return {"deal_id": d["deal_id"], "name": d["name"], "path": str(root)}


def _safe_name(name: str) -> str | None:
    parts = [p for p in Path(name.replace("\\", "/")).parts if p not in ("", ".", "..", "/")]
    rel = "/".join(parts)
    return None if not parts or SKIP.search(rel) else rel


def _unzip(data: bytes, dest: Path) -> list[str]:
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if not n.endswith("/") and _safe_name(n)]
        # Drop one wrapping folder ("dataroom.zip" -> "dataroom/..."), so folders inside it become categories.
        tops = {n.split("/")[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)
        for n in names:
            rel = _safe_name(n.split("/", 1)[1] if strip else n)
            if not rel:
                continue
            p = dest / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(z.read(n))
            out.append(rel)
    return out


def _csv_to_xlsx(p: Path) -> None:
    import csv

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = p.stem[:31]
    with p.open(newline="", encoding="utf-8-sig", errors="ignore") as f:
        for row in csv.reader(f):
            ws.append([_num(v) for v in row])
    wb.save(p.with_suffix(".xlsx"))
    p.unlink()


def _num(v: str):
    t = v.strip().replace(",", "")
    try:
        return float(t) if re.fullmatch(r"-?\d+(\.\d+)?", t) else v
    except ValueError:
        return v


def create_deal(profile: dict, files: list[tuple[str, bytes]], meetings: list[tuple[str, bytes]] | None = None,
                activate_now: bool = True) -> dict:
    """A new deal from a profile and uploaded files (any mix of documents, spreadsheets and zip archives).

    Meeting transcripts (.md/.txt) go to meetings/; everything else is the data room.
    """
    s = get_settings()
    prof = {k: v for k, v in profile.items() if k in PROFILE_FIELDS and v not in (None, "")}
    name = prof.get("name") or (prof.get("target") or "New deal")
    prof["name"] = name
    prof["deal_id"] = slug(prof.get("deal_id") or name)
    if isinstance(prof.get("target"), str):
        prof["target"] = {"name": prof["target"]}
    prof.setdefault("target", {"name": name})
    if isinstance(prof.get("buyer"), str):
        prof["buyer"] = {"name": prof["buyer"]}
    root = s.work_dir / "deals" / prof["deal_id"] / "input"
    if root.exists():
        shutil.rmtree(root)
    room = root / "dataroom"
    room.mkdir(parents=True)
    saved = []
    for fname, data in files:
        if fname.lower().endswith(".zip"):
            saved += _unzip(data, room)
        elif (rel := _safe_name(Path(fname).name)):
            (room / rel).write_bytes(data)
            saved.append(rel)
    for csv in list(room.rglob("*.csv")):  # the index reads workbooks; a CSV becomes a one-sheet workbook
        _csv_to_xlsx(csv)
    for fname, data in meetings or []:
        (root / "meetings").mkdir(exist_ok=True)
        (root / "meetings" / Path(fname).name).write_bytes(data)
    (root / "deal.yaml").write_text(yaml.safe_dump(prof, sort_keys=False, allow_unicode=True))
    # A fresh index for this deal id.
    shutil.rmtree(s.work_dir / "deals" / prof["deal_id"] / "uploads", ignore_errors=True)
    (s.work_dir / "deals" / prof["deal_id"] / "vdr.duckdb").unlink(missing_ok=True)
    from app.memory.store import get_memory

    get_memory().reset_analysis(prof["deal_id"])
    from app.memory import episodic

    ep = episodic.start(prof["deal_id"], "upload", "upload", f"Load the data room for {name}")
    episodic.finish(ep, "complete", f"Data room uploaded: {len(saved)} files, {len(meetings or [])} meeting transcripts",
                    {"files": len(saved), "meetings": len(meetings or [])}, ["librarian"])
    from app import storage

    storage.push(root)
    out = {"deal_id": prof["deal_id"], "files": saved, "path": str(root)}
    if activate_now:
        out |= activate(prof["deal_id"])
    return out


def add_documents(deal_id: str, files: list[tuple[str, bytes]]) -> dict:
    """New documents for an existing deal (a later batch from the seller). They go into a dated folder in the data
    room, the index is rebuilt, and the next review compares against the last one: the model reads only the new or
    changed text, and the memo says what changed."""
    from datetime import date

    from app import storage

    info = next((d for d in list_deals() if d["deal_id"] == deal_id), None)
    if info is None:
        raise KeyError(f"Unknown deal {deal_id}")
    if info["sample"]:
        raise PermissionError("Sample deals are fixed; send documents through Seller Q&A, or upload a new deal.")
    room = Path(info["path"]) / "dataroom" / f"Added {date.today().isoformat()}"
    room.mkdir(parents=True, exist_ok=True)
    saved = []
    for fname, data in files:
        if fname.lower().endswith(".zip"):
            saved += [f"{room.name}/{x}" for x in _unzip(data, room)]
        elif (rel := _safe_name(Path(fname).name)):
            (room / rel).write_bytes(data)
            saved.append(f"{room.name}/{rel}")
    for csv in list(room.rglob("*.csv")):
        _csv_to_xlsx(csv)
    storage.push(room)
    from app.memory import episodic

    ep = episodic.start(deal_id, "upload", "upload", f"Add {len(saved)} documents to the data room")
    episodic.finish(ep, "complete", f"{len(saved)} new documents added: " + ", ".join(Path(x).name for x in saved[:8]),
                    {"files": saved}, ["librarian"])
    activate(deal_id)  # re-index and re-map with the new files
    return {"deal_id": deal_id, "added": saved}


def deal_map() -> dict:
    from app.vdr.mapper import load_map

    return load_map()


def save_overrides(overrides: dict) -> dict:
    """User corrections to the deal map (document types, column mappings), kept in _deal_map.yaml."""
    s = get_settings()
    p = s.dataroom_dir / "_deal_map.yaml"
    cur = yaml.safe_load(p.read_text()) if p.exists() else {}
    cur.setdefault("documents", {}).update(overrides.get("documents") or {})
    for ds, ov in (overrides.get("datasets") or {}).items():
        d = cur.setdefault("datasets", {}).setdefault(ds, {})
        if ov.get("file"):
            d["file"] = ov["file"]
        d.setdefault("columns", {}).update(ov.get("columns") or {})
    p.write_text(yaml.safe_dump(cur, sort_keys=False))
    from app import storage

    storage.push(p)
    from app.rules import reload
    from app.vdr.ingest import build_vdr

    build_vdr(force=True)
    reload()
    return deal_map()


def delete_deal(deal_id: str, who: str = "") -> dict:
    """Delete an uploaded deal and everything derived from it: the uploaded files, the search index, the deal
    memory (findings, memo, Q&A, audit trail, usage, verdicts), both graphs (locally and in Neo4j) and the saved
    LangGraph run state. Sample deals that ship with the app cannot be deleted. A one-line record of the
    deletion (deal id, time, row counts, no content) is kept in work_dir/deletions.log."""
    import json
    import shutil
    from datetime import datetime, timezone

    from app.graphdb.store import get_graph
    from app.memory.store import get_memory

    s = get_settings()
    info = next((d for d in list_deals() if d["deal_id"] == deal_id), None)
    if info is None:
        raise KeyError(f"Unknown deal {deal_id}")
    if info["sample"]:
        raise PermissionError("Sample deals that ship with the app can't be deleted.")
    get_graph().clear_deal(deal_id)
    purged = get_memory().purge_deal(deal_id)
    try:
        from app.orchestration.team import TEAM_GRAPH

        saver = TEAM_GRAPH.checkpointer
        for rid in purged["run_ids"]:
            saver.delete_thread(rid)
    except Exception:  # noqa: BLE001  checkpoints are best effort; the deal's rows and files are already gone
        pass
    folder = s.work_dir / "deals" / deal_id
    shutil.rmtree(folder, ignore_errors=True)
    from app import auth, storage

    try:
        storage.delete_prefix(folder)
    except Exception:  # noqa: BLE001  the local copy is gone; a failed remote delete is retried by the next purge
        pass
    auth.forget_deal(deal_id, who)
    if s.deal_dir.resolve() == Path(info["path"]).resolve() or not folder.exists():
        (s.work_dir / "active_deal.txt").unlink(missing_ok=True)
    rec = {"deal_id": deal_id, "deleted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "rows": purged["rows"], "checkpoints": len(purged["run_ids"]), "files": not folder.exists()}
    with open(s.work_dir / "deletions.log", "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    storage.push(s.work_dir / "deletions.log")
    return rec


def purge_expired() -> list[dict]:
    """Delete every deal past its retention period (see app.auth.expired_deals). Safe to call on every start."""
    from app import auth

    out = []
    for did in auth.expired_deals():
        try:
            out.append(delete_deal(did, "retention policy"))
        except KeyError:
            auth.forget_deal(did, "retention policy")
    return out
