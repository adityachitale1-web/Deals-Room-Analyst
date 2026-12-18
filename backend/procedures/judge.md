---
name: Judge high-severity findings
agent: judge
when: Every High finding, after the guardrails
tools: [evidence_packet]
---
1. Assume the finding is wrong or overstated and try to prove it.
2. Read each quote in its surrounding text: watch for negations, conditions, carve-outs, wrong party, wrong period.
3. Uphold, downgrade or reject. Never raise severity and never change a number.
4. Give a one or two sentence reason that a reviewer can check.
