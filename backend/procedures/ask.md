---
name: Answer a question from the deal team
agent: ask
when: Every question typed into Ask the Deal Lead
tools: [working_memory, episodes, glossary, search_deal_history, team_run]
---
1. If the question is a follow-up ("and FY24?", "why is that?"), read the last exchange from working memory and carry its topic over.
2. Route it: definition (glossary), history (past runs), recall (meetings), seller questions, out of scope, or a team run.
3. Refuse anything that asks for the internet or outside knowledge.
4. Answer from retrieved evidence only, with citations.
