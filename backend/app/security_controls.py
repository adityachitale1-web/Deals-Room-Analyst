"""Security framework: the app's controls mapped to ISO/IEC 27001:2022 Annex A and the SOC 2 Trust Services Criteria,
each with how the app meets it, a status, and (where the app can see it) a live check.

This is a self-assessment against two recognised frameworks, written so a firm's security team can review it. It is
not a certification: ISO 27001 certifies an organisation's management system and SOC 2 is an auditor's report, and
both cover people and processes that sit outside any app (training, incident response, vendor reviews).

Statuses
  Implemented     the app enforces it
  Partial         the app does part of it; the gap is stated
  Organisational  a process the firm or operator runs, not something an app can do on its own
"""
from __future__ import annotations

import os

from app.config import get_settings

IMPLEMENTED, PARTIAL, ORG = "Implemented", "Partial", "Organisational"


def _live() -> dict:
    from app import storage

    s = get_settings()
    return {
        "storage_encrypted": storage.enabled(),
        "trace_text_hidden": os.environ.get("TRACE_DOCUMENT_TEXT", "").lower() not in ("1", "true", "yes"),
        "langsmith_on": bool(os.environ.get("LANGSMITH_API_KEY") or os.environ.get("LANGCHAIN_API_KEY")),
        "judge_code": bool((os.environ.get("JUDGE_ACCESS_CODE") or "").strip()),
        "signup_code": bool(s.signup_code),
        "idle": s.session_idle_minutes,
        "lockout": (s.lockout_failures, s.lockout_minutes),
        "guest_hours": s.guest_retention_hours,
        "retention_days": s.retention_days,
        "jurisdiction": s.r2_jurisdiction or "automatic",
    }


def controls() -> list[dict]:
    """Every control with its framework references, what the app does, status, and a live check where there is one."""
    L = _live()
    on = lambda b: "on" if b else "off"  # noqa: E731
    return [
        {"area": "Access control", "iso": "A.5.15 Access control", "soc2": "CC6.1",
         "how": "Every deal belongs to one firm workspace; other firms and guests can't list, open, ask about or delete it. "
                "The bundled sample deals are the only shared data, and they are fictional.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Access control", "iso": "A.8.3 Information access restriction", "soc2": "CC6.1, C1.1",
         "how": "Need-to-know deal teams: inside a firm, associates and clean-team members see only the deals they are on; "
                "partners oversee all. Clean-team documents (customer pricing, payroll, executive pay) are blocked for the "
                "deal team in every agent tool, the search index, citations and answers.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Access control", "iso": "A.5.12 Classification of information", "soc2": "C1.1",
         "how": "Each document is classed standard, clean team or HR restricted when the data room is indexed, and the "
                "class travels with every passage, cell and finding.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Identity", "iso": "A.5.16 Identity management", "soc2": "CC6.2",
         "how": "One named account per person. People enter a firm only through a partner (temporary password) or the "
                "firm's own join code, which a partner can replace or switch off. Removing a member revokes access and "
                "deal-team places at once.",
         "status": IMPLEMENTED, "live": f"New-firm sign-up code {on(L['signup_code'])}"},
        {"area": "Identity", "iso": "A.5.18 Access rights", "soc2": "CC6.2, CC6.3",
         "how": "Roles (partner, associate, clean team) set what each person can do and see; partners change roles and deal "
                "teams, and every change is logged. Periodic access reviews are a firm process.",
         "status": PARTIAL, "live": ""},
        {"area": "Identity", "iso": "A.8.2 Privileged access rights", "soc2": "CC6.3",
         "how": "Only partners manage members, deal teams and the join code, approve the IC memo and delete deals. A firm "
                "always keeps at least one partner.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Authentication", "iso": "A.5.17 Authentication information", "soc2": "CC6.1",
         "how": "Passwords of 10+ characters, stored only as salted scrypt hashes; temporary passwords must be changed "
                "at first sign-in.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Authentication", "iso": "A.8.5 Secure authentication", "soc2": "CC6.1",
         "how": "Two-step sign-in with an authenticator app (optional, or required firm-wide by a partner); accounts lock "
                "after repeated wrong passwords; idle sessions end. Company single sign-on (SAML/OIDC) is not built yet.",
         "status": PARTIAL,
         "live": f"Lockout after {L['lockout'][0]} wrong passwords for {L['lockout'][1]} min; idle sign-out {L['idle']} min"},
        {"area": "Logging and monitoring", "iso": "A.8.15 Logging", "soc2": "CC7.2",
         "how": "Access log per firm (sign-ins, failures, lockouts, membership and deal-team changes, deals opened, "
                "sources viewed or denied, questions asked, exports downloaded) plus the agents' append-only audit trail "
                "of every tool call, finding and approval.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Logging and monitoring", "iso": "A.8.16 Monitoring activities", "soc2": "CC7.2",
         "how": "Partners see failed sign-ins, lockouts and access in the app. There is no automatic alerting to a "
                "security team yet.",
         "status": PARTIAL, "live": ""},
        {"area": "Cryptography", "iso": "A.8.24 Use of cryptography", "soc2": "CC6.1, CC6.7",
         "how": "Data at rest in permanent storage is encrypted on the server before upload (Fernet: AES with HMAC, key "
                "derived with scrypt from a passphrase held only in the app's Secrets), so the storage provider holds "
                "ciphertext. All traffic to the app and its services is HTTPS.",
         "status": IMPLEMENTED if L["storage_encrypted"] else PARTIAL,
         "live": f"Encrypted permanent storage {on(L['storage_encrypted'])}"},
        {"area": "Data protection", "iso": "A.8.11 Data masking", "soc2": "C1.1",
         "how": "Tracing to LangSmith sends agent steps, timings and costs but not document text; answers and findings "
                "are redacted to the reader's document access.",
         "status": IMPLEMENTED if L["trace_text_hidden"] else PARTIAL,
         "live": f"LangSmith {on(L['langsmith_on'])}, document text in traces {'hidden' if L['trace_text_hidden'] else 'SENT'}"},
        {"area": "Data protection", "iso": "A.8.12 Data leakage prevention", "soc2": "C1.1",
         "how": "Restricted sources can't be opened or exported by roles without access, and every export and source "
                "view is logged. Downloads aren't watermarked or blocked outright.",
         "status": PARTIAL, "live": ""},
        {"area": "Data protection", "iso": "A.8.10 Information deletion", "soc2": "C1.2",
         "how": "Deleting a deal removes its files, index, findings, audit trail, both graphs (Neo4j too), saved run "
                "state and the encrypted copies. Guest uploads are deleted automatically.",
         "status": IMPLEMENTED,
         "live": f"Guest uploads deleted after {L['guest_hours']} h; firm deals "
                 + (f"after {L['retention_days']} days" if L["retention_days"] else "kept until a partner deletes them")},
        {"area": "Data protection", "iso": "A.5.34 Privacy and protection of PII", "soc2": "P1-P8",
         "how": "Data handling policy (docs/DATA_HANDLING.md), EU storage jurisdiction, interview names only with "
                "consent, and no use of documents to train models (Anthropic API terms). A data processing agreement "
                "with each firm is an operator task.",
         "status": PARTIAL, "live": f"Storage jurisdiction {L['jurisdiction']}"},
        {"area": "Resilience", "iso": "A.8.13 Information backup", "soc2": "A1.2",
         "how": "Every change is copied, encrypted, to permanent storage and restored when the server restarts.",
         "status": IMPLEMENTED if L["storage_encrypted"] else PARTIAL,
         "live": f"Permanent copy {on(L['storage_encrypted'])}"},
        {"area": "Suppliers", "iso": "A.5.23 Information security for use of cloud services", "soc2": "CC9.2",
         "how": "Each outside service and what it receives is listed on Data and privacy: Anthropic (Claude), Neo4j Aura, "
                "Cloudflare R2 (ciphertext only), Streamlit Community Cloud (hosting), LangSmith (no document text), "
                "Hugging Face (model download only).",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Development", "iso": "A.8.28 Secure coding", "soc2": "CC8.1",
         "how": "Secrets live only in the host's Secrets store, never in the repository; access rules have automated "
                "tests; changes are versioned in Git.",
         "status": IMPLEMENTED, "live": ""},
        {"area": "Operations", "iso": "A.5.24-A.5.28 Incident management", "soc2": "CC7.3-CC7.5",
         "how": "An incident response plan (who is told, how fast, how evidence is kept) is a process the operator runs. "
                "The access log and audit trail supply the evidence.",
         "status": ORG, "live": ""},
        {"area": "Operations", "iso": "A.6 People controls (screening, training, NDAs)", "soc2": "CC1.4",
         "how": "Staff vetting, confidentiality agreements and security training are firm processes.",
         "status": ORG, "live": ""},
    ]


def summary() -> dict:
    cs = controls()
    return {k: sum(1 for c in cs if c["status"] == k) for k in (IMPLEMENTED, PARTIAL, ORG)} | {"total": len(cs)}


def markdown() -> str:
    """The control table as Markdown, for docs/SECURITY_FRAMEWORK.md."""
    rows = ["| ISO 27001:2022 | SOC 2 | How the app meets it | Status |", "|---|---|---|---|"]
    rows += [f"| {c['iso']} | {c['soc2']} | {c['how']} | {c['status']} |" for c in controls()]
    return "\n".join(rows)
