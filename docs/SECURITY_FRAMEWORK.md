# Security framework

Deal Room Analyst maps its security controls to two frameworks PE firms already use to judge vendors:
**ISO/IEC 27001:2022 Annex A** and the **SOC 2 Trust Services Criteria** (security, confidentiality, availability,
privacy). The same table, with live checks, is in the app under **Data room > Security and governance**
(`backend/app/security_controls.py` is the single source for both).

This is a self-assessment, not a certification. ISO 27001 certifies an organisation's whole management system and
SOC 2 is an independent auditor's report; both also cover people and processes (training, incident response, vendor
reviews) that no app can provide on its own. Those are marked **Organisational** below.

## Who can see a deal

1. **Firm wall.** A deal belongs to one firm workspace. Other firms and guests can't list, open, ask about or delete it.
2. **Deal-team wall (need-to-know).** Inside a firm, associates and clean-team members see only the deals a partner
   put them on (the person who uploads a deal is on its team). Partners oversee every deal in the firm.
3. **Document wall.** Clean-team material (customer pricing, payroll, executive pay) is blocked for the deal team in
   search, citations, findings and answers; every agent tool enforces it.
4. **Session wall.** Guests (judges, visitors) see the fictional sample deals; anything they upload is private to
   their browser session and deleted after 24 hours.

## Sign-in protection

- Named accounts only; people enter a firm through a partner or that firm's own join code.
- Passwords of 10+ characters, stored as salted scrypt hashes.
- Five wrong passwords lock the account for 15 minutes; partners can unlock.
- Two-step sign-in with any authenticator app (RFC 6238); a partner can require it firm-wide.
- Sessions end after 30 minutes without activity.
- Settings: `LOCKOUT_FAILURES`, `LOCKOUT_MINUTES`, `SESSION_IDLE_MINUTES`.

## Control map

| ISO 27001:2022 | SOC 2 | How the app meets it | Status |
|---|---|---|---|
| A.5.15 Access control | CC6.1 | Every deal belongs to one firm workspace; other firms and guests can't list, open, ask about or delete it. The bundled sample deals are the only shared data, and they are fictional. | Implemented |
| A.8.3 Information access restriction | CC6.1, C1.1 | Need-to-know deal teams: inside a firm, associates and clean-team members see only the deals they are on; partners oversee all. Clean-team documents (customer pricing, payroll, executive pay) are blocked for the deal team in every agent tool, the search index, citations and answers. | Implemented |
| A.5.12 Classification of information | C1.1 | Each document is classed standard, clean team or HR restricted when the data room is indexed, and the class travels with every passage, cell and finding. | Implemented |
| A.5.16 Identity management | CC6.2 | One named account per person. People enter a firm only through a partner (temporary password) or the firm's own join code, which a partner can replace or switch off. Removing a member revokes access and deal-team places at once. | Implemented |
| A.5.18 Access rights | CC6.2, CC6.3 | Roles (partner, associate, clean team) set what each person can do and see; partners change roles and deal teams, and every change is logged. Periodic access reviews are a firm process. | Partial |
| A.8.2 Privileged access rights | CC6.3 | Only partners manage members, deal teams and the join code, approve the IC memo and delete deals. A firm always keeps at least one partner. | Implemented |
| A.5.17 Authentication information | CC6.1 | Passwords of 10+ characters, stored only as salted scrypt hashes; temporary passwords must be changed at first sign-in. | Implemented |
| A.8.5 Secure authentication | CC6.1 | Two-step sign-in with an authenticator app (optional, or required firm-wide by a partner); accounts lock after repeated wrong passwords; idle sessions end. Company single sign-on (SAML/OIDC) is not built yet. | Partial |
| A.8.15 Logging | CC7.2 | Access log per firm (sign-ins, failures, lockouts, membership and deal-team changes, deals opened, sources viewed or denied, questions asked, exports downloaded) plus the agents' append-only audit trail of every tool call, finding and approval. | Implemented |
| A.8.16 Monitoring activities | CC7.2 | Partners see failed sign-ins, lockouts and access in the app. There is no automatic alerting to a security team yet. | Partial |
| A.8.24 Use of cryptography | CC6.1, CC6.7 | Data at rest in permanent storage is encrypted on the server before upload (Fernet: AES with HMAC, key derived with scrypt from a passphrase held only in the app's Secrets), so the storage provider holds ciphertext. All traffic to the app and its services is HTTPS. | Partial |
| A.8.11 Data masking | C1.1 | Tracing to LangSmith sends agent steps, timings and costs but not document text; answers and findings are redacted to the reader's document access. | Implemented |
| A.8.12 Data leakage prevention | C1.1 | Restricted sources can't be opened or exported by roles without access, and every export and source view is logged. Downloads aren't watermarked or blocked outright. | Partial |
| A.8.10 Information deletion | C1.2 | Deleting a deal removes its files, index, findings, audit trail, both graphs (Neo4j too), saved run state and the encrypted copies. Guest uploads are deleted automatically. | Implemented |
| A.5.34 Privacy and protection of PII | P1-P8 | Data handling policy (docs/DATA_HANDLING.md), EU storage jurisdiction, interview names only with consent, and no use of documents to train models (Anthropic API terms). A data processing agreement with each firm is an operator task. | Partial |
| A.8.13 Information backup | A1.2 | Every change is copied, encrypted, to permanent storage and restored when the server restarts. | Partial |
| A.5.23 Information security for use of cloud services | CC9.2 | Each outside service and what it receives is listed on Data and privacy: Anthropic (Claude), Neo4j Aura, Cloudflare R2 (ciphertext only), Streamlit Community Cloud (hosting), LangSmith (no document text), Hugging Face (model download only). | Implemented |
| A.8.28 Secure coding | CC8.1 | Secrets live only in the host's Secrets store, never in the repository; access rules have automated tests; changes are versioned in Git. | Implemented |
| A.5.24-A.5.28 Incident management | CC7.3-CC7.5 | An incident response plan (who is told, how fast, how evidence is kept) is a process the operator runs. The access log and audit trail supply the evidence. | Organisational |
| A.6 People controls (screening, training, NDAs) | CC1.4 | Staff vetting, confidentiality agreements and security training are firm processes. | Organisational |

## Known gaps, in the order a firm will ask

1. Company single sign-on (Microsoft Entra ID, Okta) instead of app passwords.
2. Alerts to a security contact on lockouts and unusual exports.
3. Watermarked or blocked downloads of restricted documents.
4. Independent assessment: a penetration test, then a SOC 2 Type I report.
5. Firm processes: incident response plan, data processing agreement, staff training.

See also `docs/DATA_HANDLING.md` (what leaves the server, retention, deletion) and `docs/CONFIDENTIALITY.md`.
