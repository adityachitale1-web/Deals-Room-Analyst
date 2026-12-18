---
name: Check evidence and permissions
agent: guardrails
when: After the Red Team, before any finding reaches the memo
tools: [quote_check, number_check, permissions]
---
1. Every quote must appear verbatim in the cited block; drop findings whose quotes do not.
2. Every number in a claim must appear in its evidence or come from a calc tool call.
3. Remove anything the current role may not see (for example salaries for the deal team).
4. Mark findings without evidence "Not found in VDR".
