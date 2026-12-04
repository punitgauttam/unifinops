# Data Strategy

## 1. Chosen reference institution

**University of Oxford** is the primary public reference institution for the prototype. Its public finance/funding material and purchasing information help inform the university setting, financial categories, and procurement-document vocabulary.

The project is independent. It is not affiliated with Oxford and has no assumed access to internal Oracle records, individual invoices, vendor bank details, budgets, purchase orders, goods receipts, or approval histories.

## 2. Four data layers

### A. Public knowledge/reference data

Use official, publicly published sources for:

- institutional income/expenditure categories;
- research funding and grant terminology;
- purchasing and procurement guidance;
- published procurement category totals;
- public tender/contract notices where useful.

Starting sources:

- Oxford finance and funding: https://www.ox.ac.uk/about/how-we-are-run/governance-finance/finance-funding
- Oxford purchasing information: https://finance.admin.ox.ac.uk/purchasing
- UK Open Contracting overview: https://www.gov.uk/government/publications/open-contracting
- Contracts Finder: https://www.contractsfinder.service.gov.uk/
- Find a Tender: https://www.find-tender.service.gov.uk/

Check the latest official publication before quoting a figure, threshold, or policy rule in the presentation. Store source URL, title, publication/version date, retrieval date, and page/section with every ingested document.

### B. Synthetic operational finance data

Public annual reports are not a substitute for operational ledgers. Generate synthetic records for:

- vendors and departments;
- funds and grants;
- budgets, adjustments, and commitments;
- purchase orders and line items;
- goods receipts and line items;
- invoices and invoice line items;
- ledger/transaction entries;
- approval requests/decisions;
- workflow runs, tool invocations, and audit events.

Every synthetic record must have an unmistakable `SYN-` identifier or `is_synthetic=true` marker. Use fictional vendor names and non-real bank/tax identifiers. Never use real personal data.

### C. Documents for OCR and workflow testing

Generate or author synthetic invoice PDFs with varied layouts, tables, taxes, missing fields, inconsistent totals, duplicate numbers, and scan-like image quality. Generate corresponding synthetic PO and GRN documents where needed. Keep ground-truth JSON alongside each file for evaluation.

### D. Labelled ML/evaluation data

Generate deterministic normal and injected-exception cases with labels such as:

- `duplicate_invoice`;
- `po_amount_mismatch`;
- `grn_quantity_mismatch`;
- `budget_exceeded`;
- `restricted_fund_mismatch`;
- `unusual_vendor_frequency`;
- `unusual_amount`.

Keep training, validation, and test splits separate by vendor or synthetic time period where feasible to reduce leakage. Report class balance and baseline performance.

## 3. Recommended initial data volume

These are sprint targets, not claims about public datasets:

| Entity | Initial target |
|---|---:|
| Vendors | 50–100 |
| Departments | 8–12 |
| Funds/grants | 15–30 |
| Purchase orders | 200–500 |
| Goods receipts | 150–400 |
| Invoices | 500–2,000 |
| Historical transactions | 2,000–10,000 |
| Policy documents | 5–20 curated sources/examples |

If generation time becomes a blocker, reduce the row count but retain enough positive and negative cases for deterministic tests.

## 4. Truth and retrieval boundaries

- SQL is authoritative for current balances, invoice status, purchase orders, receipts, commitments, and approval records.
- RAG is for policy/document understanding and cited explanations.
- Public expenditure totals are reference/benchmark facts at the granularity published by the source.
- The model may not invent absent operational data. Missing data must be represented as missing and routed for review.

## 5. Budget calculation

For an illustrative budget view:

`available_budget = approved_budget + approved_adjustments - posted_expenditure - open_commitments`

The underlying service must document whether posted expenditure includes accruals and how commitments are released to avoid double counting. Use `Decimal`, currency-aware fields, and tests. Do not allow an LLM to calculate or persist this value.

## 6. Policy configuration

Do not hardcode an Oxford procurement threshold from memory or from an old web page. Policies and approval thresholds vary by institution and can change. The prototype should use a versioned `finance_rules.yaml` with clearly marked synthetic/illustrative settings. RAG should retrieve the public source for explanation; a deterministic policy engine should execute the configured demonstration rules.

## 7. Data governance

- No confidential or personal financial data without explicit permission and anonymization.
- No secret keys or real banking information in synthetic files.
- No PII in traces or logs unless strictly necessary.
- Keep document hashes and source provenance.
- Keep generated evaluation ground truth separate from model-visible input where possible.
