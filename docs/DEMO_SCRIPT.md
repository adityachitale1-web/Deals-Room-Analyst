# Demo script (about 6 minutes): Project Najm, then any deal

The story: a Gulf PE fund is about to pay AED 655m for a Dubai cold-chain business. The seller's numbers look
clean. In five minutes the analyst team shows the deal is worth about AED 89m less, plus debt-like items, and
proves it line by line.

Before you start: run the backend and open the UI, or the Streamlit app (see the README). Leave "Viewing as" on **Clean team**.
Restart the backend between rehearsals so the seller's documents are taken back out of the data room.

## 1. The deal and the claim (30 s)

Top bar: *Project Najm · Najm Cold Chain Group*. Say: "The CIM says adjusted EBITDA of AED 88m, top 10 customers
at 46%, fully Emiratisation-compliant, related-party deals at arm's length. The SPA asks AED 655m. Let's check."

## 2. Run the team (60 s)

Press **Run full review**. The **Live team** tab shows the six agents working:

- the Librarian files 38 documents, flags two missing top-10 customer contracts, a duplicate NDA and an unsigned
  "final" SPA that is not the latest draft;
- the Financial, Legal and Commercial agents run in parallel;
- the Red Team pulls the seller's claims out of the CIM, the QoE workbook, the tax paper and the three meeting
  transcripts, and challenges weak findings (watch the rework loop);
- the Deal Lead turns missed angles into a second plan round: free zone tax leads to the **licence** check,
  concentration leads to **top-customer renewals**, change of control leads to **revenue exposed**.

## 3. Overview: claims vs reality (60 s)

- **Deal score 35/100, "Do not proceed at the current price"; value gap AED 89m.**
- *Seller's claims vs the data room*: hollow dot is what they said, filled dot is what the data says. EBITDA 88 vs
  70.5, top-10 share 46% vs 59.5%, gratuity 10.9 vs 18.12, Emiratis in skilled jobs 12 vs 5.
- *EBITDA bridge*: the summary tab types 88 over formulas that give 85.76; orange add-backs are unsupported or
  recur (the Emiratisation fines are not a one-off); the related-party rent repriced to market.
- *Price implications*: same 7.64x multiple on diligence EBITDA gives about AED 566m; below it, the debt-like items
  (gratuity shortfall, unprovided corporate tax, the Chairman's loan, 2026 Emiratisation contributions), red where
  SPA v3 does not cover them.
- *Monthly revenue by channel*: the orange slice is mainland revenue billed by the free zone company.

## 4. Open one finding and trace it (45 s)

**Findings** tab, open *"Free zone 0% tax is lost"*. Show the evidence: the ledger SQL, the tax paper quote with the
page highlighted, the `de_minimis` and `corporate_tax` calculations with visible formulas, and the **UAE-QFZP rule
card** with its sources. Then the **United Arab Emirates rules** tab: every rule the agents used, its parameters and sources, and
the findings that cite it. "No tax rate lives in a prompt."

## 5. The seller answers back (75 s)

**Seller Q&A** tab: 40-plus questions generated from the discrepancies and gaps, each with who raised it.
Press **Load the seller's round-1 answers**. Watch the Live team: the Librarian files the new contract and renewal
letter, the Legal and Commercial checks re-run, the Red Team rules on each answer. Back on Seller Q&A:

- FZE billing: **Closed**, the seller now agrees with the ledger;
- gratuity: **Reopened**, the answer restates 10.9 with no calculation;
- SkyServe: **Reopened**, the seller's own renewal letter says AED 9.6m a year, not 14.5m;
- missing contracts: **Partly answered**, Desert Rose Hotels is still missing, and the new Gulf Fresh contract
  adds a change-of-control clause (revenue exposed goes from 31.3% to 36.1%);
- Emiratisation: **Needs evidence**, and even if 4 hires are confirmed the 2026 quota is still 7 short.

Optional: click *Answer as the seller* on any question, type an answer and **Send to the Red Team**.

## 6. Ask, and refuse to guess (30 s)

In the Ask bar: *"What did the CFO say about the Emiratisation contributions?"* (recalls meeting 2 with the quote),
then *"Is there a pension scheme deficit?"*: **Not found in VDR**, with the folders searched.
Switch "Viewing as" to **Deal team** and open the CEO change-of-control finding: withheld by the clean-team
boundary.

## 7. Any deal (60 s)

**Deals & upload** tab. Open **Project Ledger**: a UK software company raising a growth round, in pounds, with
different folders, file names and spreadsheet headers. The "How the Librarian read the room" panel shows each file's
type and how "Client", "CSM" and "ARR 31-Dec-2025 (£000)" were mapped. Press **Run full review**: same agents, but
the growth-equity, UK and SaaS packs switch on runway, net revenue retention, the UK tax rate and R&D credits. The
team finds the runway is 11 months, not "over 30"; retention is 99%, not 118%; most of EBITDA is an R&D tax credit
under HMRC enquiry; and the forecast is taxed at 19% instead of 25%.

Then show the upload form: name, deal type, country, sector, currency, and a zip or loose files. "Folder and file
names don't matter, and a check whose data is missing says Not found in VDR and becomes a seller question."

## 8. Close (20 s)

**Memo** tab: the IC memo (price implications, red flags, UAE exposure, where the seller's story differs, the
seller Q&A outcomes, questions for round 2), every line cited. **Audit trail**: hash-chained, intact.
Line to end on: "Every number traces to a file, a cell or a rule. Nothing is invented, and when it is missing, it
says so."
