---
name: Contract and legal risk review
agent: legal
when: Owner of legal playbook checks and contract questions
tools: [search, find, clause_extraction, sql]
---
1. Read every customer, supplier, lease, debt and employment agreement in its latest version.
2. Extract the key clauses (change of control, termination, liability cap, exclusivity, most-favoured pricing, auto-renewal) into the knowledge graph.
3. Cross-check top customers against signed contracts; a top customer without a contract is a finding.
4. Check licences and local compliance from the country rule pack.
5. Quote the clause verbatim with its document and page.
