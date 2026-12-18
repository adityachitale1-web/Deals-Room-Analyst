# Data and confidentiality: the one-page answer

What happens to a seller's data room when it goes into the Deal Room Analyst, as built today. The same answer is
in the app under **Data room > Data and privacy**, with the live status of each service.

## Where the documents are kept
- Each deal gets its own workspace on the server that runs the app: the uploaded files, its own search index and
  its own deal map. Deals never share an index.
- Findings, the memo, the Q&A tracker, the audit trail and model usage are stored in the deal memory database,
  keyed by deal.
- The hosted demo runs on Streamlit Community Cloud. Its disk is temporary: a restart clears uploaded deals.

## Who can see what
- Two roles: the **clean team** sees everything, and the **deal team** cannot open restricted documents
  (customer pricing, payroll, executive pay). The rule is enforced in every tool the agents use, not just on screen.
- **Not built yet:** sign-in. In the demo, anyone with the app link can open any deal and switch roles. A real
  deployment needs single sign-on, so roles come from the user's account.

## What leaves the server, and only when it is switched on
| Service | What it receives | When |
|---|---|---|
| Anthropic Claude API | The passages, table rows and questions an agent is working on | Only with `ANTHROPIC_API_KEY`. Without a key, nothing is sent and the fixed checks run locally. |
| Neo4j Aura | The knowledge and context graphs: companies, people, contracts, clause types, findings | Only with `NEO4J_URI`. Otherwise the graphs stay in the local database. |
| LangSmith | Full traces of each run, **including document text** | Only with `LANGSMITH_API_KEY`. Turn it off for real deals. |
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
Sign-in and per-user permissions, a host in the client's region (for example the UAE), encryption keys the
client controls, zero data retention with Anthropic, and a log of who viewed what.
