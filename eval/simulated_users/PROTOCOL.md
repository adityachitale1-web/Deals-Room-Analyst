# Simulated user test: rules fixed before the first run

Written and committed on 23 Dec 2026, before any session ran. Nothing below changes after the results are seen.
Everything here is **simulated**: the users are AI personas, the companies are fictional. We simulate because we have no
real users yet and real deal teams cannot share live data rooms. It does not replace interviews or pilots.

## The one number
**Planted problems found per session, out of 12.** A problem counts only if the written submission meets that problem's
strict "counts as found if" sentence in the answer key.

## Compared with what
The **same persona, same data room and same effort limit, without the agent**.
- *Without:* 12 steps. Each step opens one source document in full.
- *With:* 12 steps. Each step opens one page of the app, asks the app one question, downloads one export, or opens one
  source document in full.
- *Reference:* one session per room that opens every document with no limit and no agent. This shows how much the limit
  costs, so the comparison cannot hide behind it.

The list of files is free in every session. Every session may submit at most 15 problems.

## How bias is kept out
1. **Unseen rooms.** Two 24-document rooms, each with 12 issues and 4 traps, written by separate AI authors who were told
   nothing about the app and chose the issues themselves. The builder of the app has not read the answer keys.
2. **Sealed keys.** SHA-256 of each answer key, recorded now:
   - room A (UAE facilities management buyout): `fbf0b2e76c4bda01be8ba4a679f21b1054d84c3c1de465bb03545230d2775e0c`
   - room B (UK homeware retail buyout): `af485dc5cfb5cca6d83072ac90bf68494f09ff2046e699905f4f4c938c989ab7`
3. **Fresh users.** Each session is a new AI chat with no memory of other sessions. Users are not told who built the tool, what
   we hope for, how many problems exist, or that there is another arm.
4. **Same words.** The task text is identical in both arms except the paragraph that lists the steps available.
5. **Blind scoring.** A separate scorer gets the answer key and shuffled submissions with no persona or arm on them.
6. **No tuning.** The app is frozen at commit `f9c7da9` until every session is scored. Any later fix is reported separately
   and never replaces these results.
7. **Everything is reported**, including sessions where the agent did not help.

## The five personas
| | Who | Room | How they work and write |
|---|---|---|---|
| P1 | Sara, associate at a lean Dubai buyout fund | A | Careful, builds the model herself, short bullet points |
| P2 | Khalid, investment partner at a Gulf family office | A | Impatient, sceptical of software, blunt one-liners |
| P3 | Priya, financial due diligence manager at an advisory firm | A | Numbers first, wants every figure tied to a source |
| P4 | Tom, M&A lawyer acting for buyers | B | Reads wording closely, precise and formal |
| P5 | Helen, operating partner with a retail background | B | Not technical, asks plain questions about how the shop runs |

## Also counted
- traps raised as problems (false alarms), out of 4 per session
- problems raised that are in neither list: reported as "other", neither right nor wrong
- each persona's own rating and complaints after the with-agent session

## Known limits, stated in advance
- Five personas and two rooms is small. AI users read faster and more evenly than people, so **no time saving is claimed
  from this test**.
- The personas and the room authors are AI models from the same family, which may share blind spots.
- The app runs on its built-in rules, without its Claude model, because this test environment has no model key. This is what a
  visitor without the access code gets.
- The deal is uploaded and the review is run before the with-agent user starts, so upload effort is not counted.
- A step limit stands in for limited time. An app page can summarise many documents, which is the product's purpose, but it
  means a step is not the same amount of reading in both arms.

## Amendment 1 (23 Dec 2026, before any session was run or scored)
Setting up the first with-agent session found a failure: on both new rooms the app **crashed at upload**, because a spreadsheet
had a title above its table. A user would have got nothing from the agent at all. That is reported as a result of this test.
Only the crash is fixed (`_load_sheet_table` in `backend/app/vdr/ingest.py`); no check, wording or page is changed. The app is
frozen again at this commit for every session. The answer keys are still sealed.

## Round 2: rules fixed before the retest (23 Dec 2026)
Round 1 is reported in `round1/RESULTS.md` and is not replaced by this round. The causes it exposed were then fixed.
- **Rooms A and B were used to find and check the fixes, so the app's score on them is not evidence** and is not quoted as such.
- **Room C** (US precision components buyout, 24 documents, 12 issues, 4 traps) was written by a separate AI author before the
  fixes and has not been opened by the builder. SHA-256 of its answer key:
  `45a8150592c2d0dca1f84b38fb3e224d3936d4b9c78bcebcdd000fc8d53ad3de`.
- The app is frozen at the commit that adds this section. If it crashes on room C, that is the result; no fix is made first.
- **Step 1, the app alone:** its findings on room C are marked against the key with the same strict sentences by a separate
  scorer. **Gate:** if it finds fewer than 3 of 12, the user sessions are not run and that is the reported result.
- **Step 2, users:** the same five personas, both arms, all on room C, same prompts, limits, counting and blind scoring: 10 sessions.
- Extra limit: one room, so round 2 says less about variety than round 1.
