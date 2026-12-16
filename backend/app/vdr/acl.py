"""Permission boundaries, enforced at retrieval time.

Every document carries an access tag set by the Librarian:
  standard       everyone on the deal
  clean_team     customer-level pricing and contract economics
  hr_restricted  individual compensation and executive contracts

A role sees a fixed set of tags. Retrieval, SQL and the findings API all
filter through `allowed()`, so restricted text never reaches an agent (or a
screen) working for a role that may not see it.
"""
from __future__ import annotations

ROLES: dict[str, set[str]] = {
    "clean_team": {"standard", "clean_team", "hr_restricted"},
    "deal_team": {"standard"},
}
ROLE_LABELS = {
    "clean_team": "Clean team (full access)",
    "deal_team": "Deal team (no customer pricing or individual pay)",
}
DEFAULT_ROLE = "clean_team"


def allowed(role: str, access: str | None) -> bool:
    return (access or "standard") in ROLES.get(role, ROLES["deal_team"])


def _access_by_file() -> dict[str, str]:
    from app.vdr.ingest import connect

    with connect() as con:
        return {f: a for f, a in con.execute("SELECT file, access FROM documents").fetchall()}


def finding_access(f: dict, by_file: dict[str, str] | None = None) -> str:
    """The most restrictive access tag among the documents a finding drew on."""
    by_file = by_file if by_file is not None else _access_by_file()
    order = ["standard", "clean_team", "hr_restricted"]
    tags = {"standard"}
    for e in f.get("evidence") or []:
        for file in [e.get("file")] + [s.get("file") for s in e.get("sources") or []]:
            if file:
                tags.add(by_file.get(file, "standard"))
        if e.get("access"):
            tags.add(e["access"])
    return max(tags, key=lambda t: order.index(t) if t in order else 0)


def visible(f: dict, role: str, by_file: dict[str, str] | None = None) -> bool:
    return allowed(role, finding_access(f, by_file))
