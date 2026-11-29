# Countarc — Founding Project Charter
Status: Proposed baseline, subject to founder approval.
Positioning: The Autonomous Accountant.

## Mission
Make day-to-day business accounting autonomous, accurate and affordable for small businesses. Do the accounting rather than teach owners how to do it. Operate continuously without routine prompts; escalate genuine exceptions.

## Long-term scope
Bookkeeping, reconciliation, accounts receivable and payable, receipts, inventory accounting and COGS, sales tax tracking, financial reporting, month-end close, error detection, year-end preparation and proactive financial intelligence.

## Principles
Autonomous first; deterministic double-entry accounting and calculations; AI for interpretation and exception handling only; traceable source evidence and audit logs; encrypted and tenant-isolated data; authorization for high-risk actions; simple onboarding; integration with existing systems; low operating cost; no silent failures. Never invent missing financial facts.

## Proposed V1
Canadian Shopify merchants using Wave. Start with one consenting pilot business. Import Shopify orders, refunds, fees and payouts, Wave records where API access permits, and bank statements via CSV. Normalize and deduplicate transactions, reconcile payouts and deposits, propose balanced entries, flag exceptions, and produce a daily summary and month-end reconciliation report. Begin read-only and shadow mode; enable approved writes only after validation. Verify connector capabilities before promising automation. Use Google Cloud with capped costs; no paid infrastructure commitment without approval.

## Out of scope for V1
Autonomous money movement, tax filing, payroll execution, complex multinational accounting, replacement of professional tax or assurance services, generic workflow builders, and unsupported integrations. Do not build unrelated features.

## Proposed acceptance criteria
Every imported transaction is accounted for or explicitly flagged; every proposed journal balances; repeated imports create no duplicates; no unauthorized writes; reconciliation totals agree with source statements to the cent or show an explained exception. Validate against a manually reviewed full month of real pilot records. Target at least 90% of routine eligible transactions processed without manual intervention after validation, and measure actual owner time saved. These are targets, not demonstrated results.

## Scope governance
Every feature must directly reduce accounting work, improve accuracy, or improve required controls. Record scope changes and obtain founder approval before expanding V1. Prioritize a working end-to-end accounting workflow over visual polish or additional integrations. Keep customer data and secrets out of this public repository.
