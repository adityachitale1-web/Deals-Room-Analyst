"""Permanent, encrypted storage for everything a hosted server would lose on restart.

The app keeps working files on local disk (work_dir). When a bucket is configured, each file that matters is
encrypted on the server with a key derived from DATA_ENCRYPTION_PASSPHRASE and copied to an S3-compatible bucket
(Cloudflare R2 by default; any S3 endpoint works). On start-up the server restores what it is missing. The storage
provider only ever holds ciphertext.

What is kept: firm accounts and deal ownership (auth/accounts.json), each uploaded deal (deals/<id>/input/...),
seller uploads (deals/<id>/uploads/...), deal memory with findings, verdicts, interviews, episodes, audit trail and
model spend (deal_memory.duckdb), and paused review state (checkpoints.sqlite). Search indexes are rebuilt from the
documents, so they are not stored.

Writes are queued and flushed by a background thread every few seconds (and on demand), so a page never waits on
the network. Without a bucket every function is a no-op and the app behaves as before.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

from app.config import get_settings

log = logging.getLogger(__name__)
SUFFIX = ".enc"
FLUSH_EVERY_S = 5.0
KEEP = ("auth/", "deals/", "deal_memory.duckdb", "checkpoints.sqlite", "deletions.log")
SKIP = ("vdr.duckdb", ".tmp", ".wal", "_deal_map.yaml.bak")

_dirty: set[str] = set()
_lock = threading.Lock()
_flusher: threading.Thread | None = None
_restored = False
_status = {"last_push": None, "last_error": None, "restored_files": 0, "pushed_files": 0}


# ---------------------------------------------------------------- configuration

def enabled() -> bool:
    s = get_settings()
    return bool(s.r2_bucket and s.r2_access_key_id and s.r2_secret_access_key and (s.r2_endpoint or s.r2_account_id)
                and s.data_encryption_passphrase)


def describe() -> dict:
    s = get_settings()
    return {"enabled": enabled(), "provider": "Cloudflare R2" if s.r2_account_id and not s.r2_endpoint else "S3-compatible",
            "bucket": s.r2_bucket or None, "jurisdiction": s.r2_jurisdiction or "automatic", **_status}


def _endpoint() -> str:
    s = get_settings()
    if s.r2_endpoint:
        return s.r2_endpoint
    j = f".{s.r2_jurisdiction}" if s.r2_jurisdiction else ""
    return f"https://{s.r2_account_id}{j}.r2.cloudflarestorage.com"


_client_cache: dict = {}


def _client():
    if "c" not in _client_cache:
        import boto3
        from botocore.config import Config

        s = get_settings()
        _client_cache["c"] = boto3.client("s3", endpoint_url=_endpoint(), aws_access_key_id=s.r2_access_key_id,
                                          aws_secret_access_key=s.r2_secret_access_key, region_name="auto",
                                          config=Config(retries={"max_attempts": 4, "mode": "standard"},
                                                        connect_timeout=10, read_timeout=60))
    return _client_cache["c"]


def _fernet():
    from cryptography.fernet import Fernet

    if "f" not in _client_cache:
        s = get_settings()
        salt = hashlib.sha256(f"deal-room-analyst/{s.r2_bucket}".encode()).digest()
        key = hashlib.scrypt(s.data_encryption_passphrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 2**20,
                             dklen=32)
        _client_cache["f"] = Fernet(base64.urlsafe_b64encode(key))
    return _client_cache["f"]


def reset() -> None:
    """Forget the client and key (tests, or after Secrets change)."""
    _client_cache.clear()


# ---------------------------------------------------------------- paths

def _rel(path: Path) -> str | None:
    try:
        rel = Path(path).resolve().relative_to(get_settings().work_dir.resolve()).as_posix()
    except ValueError:
        return None
    if not rel.startswith(KEEP) or any(x in rel for x in SKIP):
        return None
    return rel


def _key(rel: str) -> str:
    return "v1/" + rel + SUFFIX


# ---------------------------------------------------------------- writes

def push(path: Path) -> None:
    """Queue one file (or every file under a folder) for upload."""
    if not enabled():
        return
    p = Path(path)
    files = [f for f in p.rglob("*") if f.is_file()] if p.is_dir() else [p]
    with _lock:
        for f in files:
            rel = _rel(f)
            if rel:
                _dirty.add(rel)
    _ensure_flusher()


def _snapshot(rel: str) -> bytes | None:
    """The bytes to store for one file. Open databases are checkpointed and copied under their own lock."""
    s = get_settings()
    src = s.work_dir / rel
    if rel == "deal_memory.duckdb":
        from app.memory.store import get_memory

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d) / "m.duckdb"
            get_memory().snapshot(tmp)
            return tmp.read_bytes()
    if rel == "checkpoints.sqlite":
        import sqlite3

        if not src.exists():
            return None
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d) / "c.sqlite"
            with sqlite3.connect(str(src)) as a, sqlite3.connect(str(tmp)) as b:
                a.backup(b)
            return tmp.read_bytes()
    return src.read_bytes() if src.exists() else None


def flush() -> int:
    """Upload every queued file now. Returns how many were written."""
    if not enabled():
        return 0
    with _lock:
        todo = sorted(_dirty)
        _dirty.clear()
    n = 0
    for rel in todo:
        try:
            data = _snapshot(rel)
            if data is None:
                _client().delete_object(Bucket=get_settings().r2_bucket, Key=_key(rel))
            else:
                _client().put_object(Bucket=get_settings().r2_bucket, Key=_key(rel), Body=_fernet().encrypt(data))
            n += 1
        except Exception as e:  # noqa: BLE001
            log.warning("storage push failed for %s: %s", rel, e)
            _status["last_error"] = f"{type(e).__name__}: {e}"[:300]
            with _lock:
                _dirty.add(rel)
    if n:
        _status["last_push"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        _status["pushed_files"] += n
    return n


def _loop() -> None:
    while True:
        time.sleep(FLUSH_EVERY_S)
        try:
            flush()
        except Exception as e:  # noqa: BLE001
            log.warning("storage flush failed: %s", e)


def _ensure_flusher() -> None:
    global _flusher
    if _flusher is None or not _flusher.is_alive():
        _flusher = threading.Thread(target=_loop, name="storage-flusher", daemon=True)
        _flusher.start()


def delete_prefix(path: Path) -> int:
    """Remove a file or a folder (for example a deleted deal) from the bucket."""
    if not enabled():
        return 0
    rel = Path(path).resolve().relative_to(get_settings().work_dir.resolve()).as_posix()
    with _lock:
        for k in [k for k in _dirty if k == rel or k.startswith(rel + "/")]:
            _dirty.discard(k)
    c, bucket, n = _client(), get_settings().r2_bucket, 0
    for prefix in (_key(rel), "v1/" + rel + "/"):
        token = None
        while True:
            kw = {"Bucket": bucket, "Prefix": prefix} | ({"ContinuationToken": token} if token else {})
            page = c.list_objects_v2(**kw)
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                c.delete_objects(Bucket=bucket, Delete={"Objects": keys})
                n += len(keys)
            if not page.get("IsTruncated"):
                break
            token = page.get("NextContinuationToken")
    return n


# ---------------------------------------------------------------- start-up

def restore(force: bool = False) -> int:
    """Download and decrypt everything this server does not have yet. Runs once per process."""
    global _restored
    if (_restored and not force) or not enabled():
        return 0
    s = get_settings()
    c, bucket, n, token = _client(), s.r2_bucket, 0, None
    while True:
        page = c.list_objects_v2(**({"Bucket": bucket, "Prefix": "v1/"} | ({"ContinuationToken": token} if token else {})))
        for o in page.get("Contents", []):
            rel = o["Key"][3:-len(SUFFIX)]
            if rel.startswith("_"):
                continue
            dest = s.work_dir / rel
            if dest.exists() and not force:
                continue
            data = _fernet().decrypt(c.get_object(Bucket=bucket, Key=o["Key"])["Body"].read())
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=dest.parent)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            shutil.move(tmp, dest)
            n += 1
        if not page.get("IsTruncated"):
            break
        token = page.get("NextContinuationToken")
    _restored = True
    _status["restored_files"] = n
    return n


def check() -> tuple[bool, str]:
    """Round-trip a small encrypted test object: the Data and privacy page shows the result."""
    if not enabled():
        return False, "No bucket configured: data lives on this server's disk only and is lost when it restarts."
    try:
        c, bucket = _client(), get_settings().r2_bucket
        c.put_object(Bucket=bucket, Key="v1/_healthcheck.enc", Body=_fernet().encrypt(b"ok"))
        ok = _fernet().decrypt(c.get_object(Bucket=bucket, Key="v1/_healthcheck.enc")["Body"].read()) == b"ok"
        return ok, "Connected: files are encrypted on this server before upload." if ok else "Read-back failed."
    except Exception as e:  # noqa: BLE001
        return False, f"Could not reach the bucket ({type(e).__name__}). Check the R2 values in Secrets."
