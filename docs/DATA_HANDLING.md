# Data handling: what a firm signs off

How the Deal Room Analyst handles a seller's data room, written for a firm's compliance or IT reviewer. Each
statement describes the code in this repository. Where a setting changes the behaviour, its name is given. The live
status of each item is shown in the app under **Data room > Data and privacy**.

## 1. Who can see a deal
- **Firm workspaces.** A firm signs up and its first member is a partner. Partners add colleagues with one of three
  roles:

  | Role | Document access | Can manage members | Can approve the IC memo | Can delete deals |
  |---|---|---|---|---|
  | Partner | Clean team (everything) | Yes | Yes | Yes |
  | Associate | Deal team (no customer pricing, payroll or executive pay) | No | No | No |
  | Clean team | Clean team (everything) | No | No | No |

- **Deal walls.** Every uploaded deal belongs to one firm. Only that firm's members can list it, open it, run a
  review, ask about it or delete it. Other firms and guests do not see that it exists. Deal ids are made unique, so
  one firm's upload can never overwrite another's.
- **Document permissions.** The deal-team limit is enforced in every tool the agents use (search, SQL, spreadsheet
  reads), not only on screen. A deal-team user's question never reaches restricted text.
- **Guests (judges and demo visitors).** No account is needed to open the bundled sample deals, which are fictional.
  A deal a guest uploads is private to that browser session and is deleted after `GUEST_RETENTION_HOURS` (default 24).
- **Sign-in.** Accounts are held by the app. Passwords are stored only as scrypt hashes with a per-user salt; new
  members get a temporary password that they must change. Creating a firm can require `SIGNUP_CODE`.
- **Access log.** Sign-ins, failed sign-ins, membership and role changes, and deals created and deleted are recorded
  with a time and the account, and partners can see their firm's log on **Team and access**.

## 2. Where data is kept
- **Working copy:** on the app server's disk while the app runs.
- **Permanent copy:** an S3-compatible bucket (Cloudflare R2 by default). Each file is encrypted on the app server
  before upload, with Fernet (AES-128-CBC with an HMAC-SHA256 integrity check). The key is derived with scrypt from
  `DATA_ENCRYPTION_PASSPHRASE`, which is held only in the app's secret settings. The storage provider holds
  ciphertext only. Losing the passphrase makes the stored data unreadable.
- **What is kept:** accounts and deal ownership, uploaded documents and meeting transcripts, seller uploads, findings,
  memos, Q&A, reviewer verdicts, interviews, the audit trail, model spend, and paused review state. Search indexes
  are rebuilt from the documents, so they are not stored.
- **Region:** the bucket can be pinned to a jurisdiction (`R2_JURISDICTION = "eu"` keeps it in the EU). The hosted
  demo runs on Streamlit Community Cloud, whose trust page says data is encrypted in transit (TLS 1.2 or higher) and at
  rest (AES-256), and names no region
  ([source](https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/trust-and-security), checked
  19 Dec 2026). A firm that needs a specific region runs the same app on its own cloud account in that region,
  with its own bucket and Neo4j instance.

## 3. What leaves the app server
| Service | What it receives | When |
|---|---|---|
| Anthropic Claude API | The passages, table rows and questions an agent is working on | Only with `ANTHROPIC_API_KEY`, and only for signed-in members of invited firms or visitors with the judge access code. Otherwise the agents run on built-in rules and nothing is sent. |
| Neo4j Aura | Knowledge and context graphs: companies, people, contracts, clause types, findings | Only with `NEO4J_URI`. |
| LangSmith | Run traces: step names, timing, token counts and cost. **Inputs and outputs are hidden by default**, so no document text or answers are sent. | Only with `LANGSMITH_API_KEY`. `TRACE_DOCUMENT_TEXT = true` turns full traces back on, for test data only. |
| Cloudflare R2 (or another S3 bucket) | Encrypted files only | Only with the R2 settings. |
| Hugging Face | Nothing. The small embedding model is downloaded once. | At start-up |

Anthropic's API data page says retained API data "is never used for model training without your express
permission", and that zero data retention is available through Anthropic's sales team
([source](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention), checked 18 Dec 2026).

## 4. How long data is kept, and deletion
- **Firm deals:** kept until a partner deletes them, or automatically after `RETENTION_DAYS` days when that is set.
- **Guest uploads:** deleted after `GUEST_RETENTION_HOURS`.
- **Expired deals** are deleted when the server starts, with the same full delete as the button.
- **Delete this deal** (partners only for firm deals) removes the uploaded files from the server and the bucket,
  the search index, every row in the deal memory (findings, memo, Q&A, audit trail, usage, verdicts), both graphs
  (in Neo4j too) and the saved review state. A one-line record is kept in `deletions.log`, with the deal id, the time
  and the row counts but no content.

## 5. Not yet in place
- Single sign-on with the firm's identity provider (Microsoft Entra ID, Google, Okta) and multi-factor sign-in.
- Encryption keys held in the firm's own key management service rather than a passphrase in the app's settings.
- A per-document view log (the access log covers sign-ins, membership and deal lifecycle, not every page viewed).
- Zero data retention with Anthropic, which needs an agreement with Anthropic.
- An independent security review or penetration test.

Sign-off: ______________________  Role: ______________________  Date: __________
