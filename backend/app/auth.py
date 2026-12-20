"""Sign-in, firm workspaces and deal walls.

Accounts live in the app itself (no outside identity provider): a firm signs up, its first member is a partner,
and partners add colleagues. Every deal belongs to one firm; only that firm's members can list, open, run, ask
about or delete it. The bundled sample deals are shared and read-only for everyone. Judges and other visitors use
the guest route: no account, sample deals plus any deal they upload, which is private to their browser session and
deleted after `guest_retention_hours`.

Roles
  partner      full data access (clean-team material included), manages members, approves memos, deletes deals
  associate    deal-team access (no customer pricing or individual pay), uploads, runs reviews, asks, rates findings
  clean_team   clean-team access, same actions as an associate

Joining a workspace
  Each firm has its own join code (shown to partners on Team and access, and replaceable at any time). A colleague
  joins by entering that firm's code with their own email and password, and starts with the firm's join role
  (associate unless a partner changes it). A code only opens its own firm; failed attempts are logged and slowed.

Passwords are stored as scrypt hashes with a per-user salt. The account file is synced to permanent storage
(encrypted) by app.storage like every other piece of state.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import get_settings

ROLES = {
    "partner": {"label": "Partner", "data_role": "clean_team", "admin": True},
    "associate": {"label": "Associate", "data_role": "deal_team", "admin": False},
    "clean_team": {"label": "Clean team", "data_role": "clean_team", "admin": False},
}
GUEST = {"email": "", "name": "Guest", "firm_id": None, "role": "guest"}
_LOCK = threading.RLock()
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 10


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def path() -> Path:
    return get_settings().work_dir / "auth" / "accounts.json"


def _load() -> dict:
    p = path()
    data = json.loads(p.read_text()) if p.exists() else {}
    for k in ("firms", "users", "deals"):
        data.setdefault(k, {})
    data.setdefault("events", [])
    return data


def _save(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    tmp.replace(p)
    from app import storage

    storage.push(p)


def _log(data: dict, who: str, action: str, detail: str = "") -> None:
    data["events"].append({"at": _now(), "who": who or "guest", "action": action, "detail": detail})
    data["events"] = data["events"][-2000:]


# ---------------------------------------------------------------- passwords

def _hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def _check(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        return hmac.compare_digest(_hash(password, base64.b64decode(salt)).split("$")[2], h)
    except (ValueError, TypeError):
        return False


def _validate(email: str, password: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL.match(email):
        raise ValueError("Enter a valid email address.")
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Use a password of at least {MIN_PASSWORD} characters.")
    return email


# ---------------------------------------------------------------- accounts

def has_accounts() -> bool:
    return bool(_load()["users"])


def sign_up(firm_name: str, name: str, email: str, password: str, code: str = "") -> dict:
    """Create a firm workspace with the caller as its first partner."""
    need = get_settings().signup_code
    if need and not hmac.compare_digest(code or "", need):
        raise ValueError("That sign-up code isn't right. Ask the app owner for one.")
    email = _validate(email, password)
    if not (firm_name or "").strip():
        raise ValueError("Enter your firm's name.")
    with _LOCK:
        data = _load()
        if email in data["users"]:
            raise ValueError("An account with that email already exists. Sign in instead.")
        firm_id = "f_" + secrets.token_hex(4)
        data["firms"][firm_id] = {"name": firm_name.strip(), "created_at": _now(), "join_code": _new_code(),
                                  "join_role": "associate"}
        data["users"][email] = {"name": (name or email).strip(), "firm_id": firm_id, "role": "partner",
                                "pw": _hash(password), "created_at": _now()}
        _log(data, email, "firm_created", firm_name.strip())
        _save(data)
    return user(email)


CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I
_FAILS: list[float] = []


def _new_code() -> str:
    return "-".join("".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(3))


def _norm_code(code: str) -> str:
    c = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    return "-".join(c[i:i + 4] for i in range(0, len(c), 4))


def join_code(admin: dict) -> dict:
    """The firm's join code and the role new joiners get (partners only). Firms made before codes existed get one now."""
    if not is_admin(admin):
        raise PermissionError("Only a partner can see the workspace join code.")
    with _LOCK:
        data = _load()
        f = data["firms"][admin["firm_id"]]
        if not f.get("join_code"):
            f["join_code"], f["join_role"] = _new_code(), f.get("join_role") or "associate"
            _save(data)
        return {"code": f["join_code"], "role": f.get("join_role") or "associate", "enabled": not f.get("join_disabled")}


def set_join(admin: dict, *, new_code: bool = False, role: str | None = None, enabled: bool | None = None) -> dict:
    """Replace the code (the old one stops working at once), change the joiners' role, or switch joining off."""
    if not is_admin(admin):
        raise PermissionError("Only a partner can change the workspace join code.")
    if role is not None and (role not in ROLES or ROLES[role]["admin"]):
        raise ValueError("Joiners can be associates or clean team; make someone a partner from the member list.")
    with _LOCK:
        data = _load()
        f = data["firms"][admin["firm_id"]]
        if new_code or not f.get("join_code"):
            f["join_code"] = _new_code()
            _log(data, admin["email"], "join_code_replaced")
        if role is not None:
            f["join_role"] = role
            _log(data, admin["email"], "join_role_set", role)
        if enabled is not None:
            f["join_disabled"] = not enabled
            _log(data, admin["email"], "joining_" + ("enabled" if enabled else "disabled"))
        _save(data)
    return join_code(admin)


def join(code: str, name: str, email: str, password: str) -> dict:
    """Join an existing firm workspace with that firm's own join code."""
    import time

    now = time.time()
    _FAILS[:] = [t for t in _FAILS if now - t < 600]
    if len(_FAILS) >= 20:
        raise ValueError("Too many wrong codes. Try again in a few minutes.")
    email = _validate(email, password)
    c = _norm_code(code)
    with _LOCK:
        data = _load()
        firm_id = next((fid for fid, f in data["firms"].items() if f.get("join_code") and not f.get("join_disabled")
                        and hmac.compare_digest(f["join_code"], c)), None)
        if not firm_id:
            _FAILS.append(now)
            time.sleep(0.5)
            raise ValueError("That workspace code isn't right. Ask a partner in your firm for it.")
        if email in data["users"]:
            raise ValueError("An account with that email already exists. Sign in instead.")
        role = data["firms"][firm_id].get("join_role") or "associate"
        data["users"][email] = {"name": (name or email).strip(), "firm_id": firm_id, "role": role,
                                "pw": _hash(password), "created_at": _now(), "joined_with_code": True}
        _log(data, email, "member_joined", f"with the workspace code, as {role}")
        _save(data)
    return user(email)


def sign_in(email: str, password: str) -> dict:
    email = (email or "").strip().lower()
    with _LOCK:
        data = _load()
        u = data["users"].get(email)
        if not u or not _check(password or "", u["pw"]):
            _log(data, email, "sign_in_failed")
            _save(data)
            raise ValueError("Email or password is wrong.")
        _log(data, email, "signed_in")
        _save(data)
    return user(email)


def user(email: str) -> dict:
    u = _load()["users"].get(email)
    if not u:
        return dict(GUEST)
    firm = _load()["firms"].get(u["firm_id"], {})
    return {"email": email, "name": u["name"], "firm_id": u["firm_id"], "firm": firm.get("name", ""), "role": u["role"],
            "must_change": bool(u.get("must_change"))}


def is_admin(u: dict) -> bool:
    return ROLES.get(u.get("role"), {}).get("admin", False)


def data_role(u: dict) -> str | None:
    """The document access a signed-in user gets; None for a guest (the guest picks a view, as before)."""
    return ROLES.get(u.get("role"), {}).get("data_role")


def members(firm_id: str) -> list[dict]:
    return [user(e) for e, u in sorted(_load()["users"].items()) if u["firm_id"] == firm_id]


def add_member(admin: dict, name: str, email: str, role: str) -> str:
    """A partner adds a colleague; returns a one-time temporary password to pass on (changed at first sign-in)."""
    if not is_admin(admin):
        raise PermissionError("Only a partner can add members.")
    if role not in ROLES:
        raise ValueError("Pick a role.")
    temp = secrets.token_urlsafe(9)
    email = _validate(email, temp + "x" * MIN_PASSWORD)
    with _LOCK:
        data = _load()
        if email in data["users"]:
            raise ValueError("That email already has an account.")
        data["users"][email] = {"name": (name or email).strip(), "firm_id": admin["firm_id"], "role": role,
                                "pw": _hash(temp), "must_change": True, "created_at": _now()}
        _log(data, admin["email"], "member_added", f"{email} as {role}")
        _save(data)
    return temp


def set_role(admin: dict, email: str, role: str) -> None:
    if not is_admin(admin) or role not in ROLES:
        raise PermissionError("Only a partner can change roles.")
    with _LOCK:
        data = _load()
        u = data["users"].get(email)
        if not u or u["firm_id"] != admin["firm_id"]:
            raise KeyError("Not a member of your firm.")
        if u["role"] == "partner" and role != "partner" and \
                sum(1 for x in data["users"].values() if x["firm_id"] == admin["firm_id"] and x["role"] == "partner") <= 1:
            raise ValueError("A firm needs at least one partner.")
        u["role"] = role
        _log(data, admin["email"], "role_changed", f"{email} to {role}")
        _save(data)


def remove_member(admin: dict, email: str) -> None:
    if not is_admin(admin) or email == admin["email"]:
        raise PermissionError("Only a partner can remove members, and not themselves.")
    with _LOCK:
        data = _load()
        u = data["users"].get(email)
        if not u or u["firm_id"] != admin["firm_id"]:
            raise KeyError("Not a member of your firm.")
        del data["users"][email]
        _log(data, admin["email"], "member_removed", email)
        _save(data)


def change_password(email: str, old: str, new: str) -> None:
    _validate(email, new)
    with _LOCK:
        data = _load()
        u = data["users"].get(email)
        if not u or not _check(old, u["pw"]):
            raise ValueError("Your current password is wrong.")
        u["pw"], u["must_change"] = _hash(new), False
        _log(data, email, "password_changed")
        _save(data)


def access_log(firm_id: str, limit: int = 200) -> list[dict]:
    data = _load()
    mine = {e for e, u in data["users"].items() if u["firm_id"] == firm_id}
    return [e for e in reversed(data["events"]) if e["who"] in mine][:limit]


# ---------------------------------------------------------------- deal walls

def register_deal(deal_id: str, u: dict, guest_session: str | None = None) -> None:
    """Record who owns a newly created deal: the user's firm, or the guest's browser session."""
    with _LOCK:
        data = _load()
        data["deals"][deal_id] = {"firm_id": u.get("firm_id"), "owner": u.get("email") or "guest",
                                  "guest_session": None if u.get("firm_id") else guest_session, "created_at": _now()}
        _log(data, u.get("email"), "deal_created", deal_id)
        _save(data)


def owner(deal_id: str) -> dict | None:
    return _load()["deals"].get(deal_id)


def can_see(u: dict, deal: dict, guest_session: str | None = None) -> bool:
    """Samples are shared; a firm deal is visible to its firm only; a guest deal to its own browser session only."""
    if deal.get("sample"):
        return True
    rec = owner(deal["deal_id"])
    if rec is None:  # created before sign-in existed: treat as a guest deal nobody owns any more
        return False
    if rec.get("firm_id"):
        return rec["firm_id"] == u.get("firm_id")
    return not u.get("firm_id") and bool(guest_session) and rec.get("guest_session") == guest_session


def can_delete(u: dict, deal: dict, guest_session: str | None = None) -> bool:
    if deal.get("sample") or not can_see(u, deal, guest_session):
        return False
    return is_admin(u) or not u.get("firm_id")


def forget_deal(deal_id: str, who: str = "") -> None:
    with _LOCK:
        data = _load()
        if data["deals"].pop(deal_id, None) is not None:
            _log(data, who, "deal_deleted", deal_id)
            _save(data)


def expired_deals(now: datetime | None = None) -> list[str]:
    """Deals past their retention period: guest deals after `guest_retention_hours`, firm deals after
    `retention_days` (0 keeps firm deals until a partner deletes them)."""
    s = get_settings()
    now = now or datetime.now(timezone.utc)
    out = []
    for did, rec in _load()["deals"].items():
        made = datetime.strptime(rec["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if rec.get("firm_id"):
            if s.retention_days and now - made > timedelta(days=s.retention_days):
                out.append(did)
        elif now - made > timedelta(hours=s.guest_retention_hours):
            out.append(did)
    return out
