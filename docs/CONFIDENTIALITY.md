# Data and confidentiality: the one-page answer

What happens to a seller's data room when it goes into the Deal Room Analyst, as built today. The same answer is
in the app under **Data room > Data and privacy**, with the live status of each service. The fuller version for a
firm's compliance sign-off is [DATA_HANDLING.md](DATA_HANDLING.md).

## Where the documents are kept
- Each deal gets its own workspace on the server that runs the app: the uploaded files, its own search index and
  its own deal map. Deals never share an index.
- Findings, the memo, the Q&A tracker, the audit trail and model usage are stored in the deal memory database,
  keyed by deal.
- With the storage settings in place, everything that matters is encrypted on the server and copied to a
  Cloudflare R2 bucket (EU jurisdiction available), so restarts lose nothing. Without them the disk is temporary.

## Who can see what
- Two roles: the **clean team** sees everything, and the **deal team** cannot open restricted documents
  (customer pricing, payroll, executive pay). The rule is enforced in every tool the agents use, not just on screen.
- Firms sign in to their own workspace; each uploaded deal is visible only to its firm, and a member's role
  (partner, associate, clean team) sets their document access. Guests see the sample deals and their own uploads only.

## What leaves the server, and only when it is switched on
| Service | What it receives | When |
|---|---|---|
| Anthropic Claude API | The passages, table rows and questions an agent is working on | Only with `ANTHROPIC_API_KEY`. Without a key, nothing is sent and the fixed checks run locally. |
| Neo4j Aura | The knowledge and context graphs: companies, people, contracts, clause types, findings | Only with `NEO4J_URI`. Otherwise the graphs stay in the local database. |
| LangSmith | Run traces (steps, timing, cost) **without document text or answers** by default | Only with `LANGSMITH_API_KEY`. `TRACE_DOCUMENT_TEXT = true` sends full text, for test data only. |
| Hugging Face | Nothing. The app only downloads the small embedding model once. | Always, at start-up |

Anthropic's API data page says that retained API data "is never used for model training without your express
permission". It also says prompts and outputs are not retained by default, except for certain models that
require 30-day retention. Zero data retention is available through Anthropic's sales team
([source](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention), checked 18 Dec 2026).

## Deleting a deal
**Data and privacy > Delete this deal** removes the uploaded files, the search index, every row in the deal memory
(findings, memo, Q&A, audit trail, usage, verdicts), both graphs (in Neo4j too), and the saved LangGraph run
state. A one-line record of the deletion is kept in `deletions.log`, with the deal id, the time and the row counts but no
content. Sample deals that ship with the app cannot be deleted.

## Not yet in place (needed before live client data)
Single sign-on with the firm's identity provider, a host in the client's region (for example the UAE), encryption
keys the client controls, zero data retention with Anthropic, and a per-document view log.
