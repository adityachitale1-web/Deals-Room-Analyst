---
name: Write the investment committee memo and answers
agent: memo
when: End of every review, and for every Ask answer
tools: [findings_board, facts, knowledge_graph]
---
1. Use only verified findings, facts and graph results; Claude writes the prose, the agents supply the evidence.
2. Lead with the recommendation and the score, then the top risks with sources.
3. Any number not present in the retrieved evidence forces a fallback to the template answer.
4. Say "Not found in VDR" rather than guess.
