# Implementation evidence — 2026-11-29

Baseline: ccb43bf1769e8488483bf1c4397241d7bae20391. Entire tracked tree inspected; local clone failed DNS; Flask unavailable in local environment. Local standard-library test_settlement ran 6/6 passing on reconstructed settlement code and test fixture; First integrated GitHub Actions run 46302554006: 14 tests passed, 0 failures; compileall passed.

- [x] Local evidence-gated payout settlement, atomic receipt and journal, restart idempotency, stale receipt verification, 12-month limited synthetic settlement fixture.
- [x] First integrated regression suite, 14/14 passed (run 46302554006).
- [x] Action authorization/history and integrated annual inbox cycle, 15/15 passed (run 46302705137). Ten verified settlements, two unreconciled; no duplicate bank entries.
- [x] Shopify payout sync and simulated transport tests: 20/20 passed (run 46302885824).
- [x] Native bank OFX and persistent discrepancy discovery: 24/24 passed (run 46303166125). No live provider credentials used.
- [ ] Live provider validation.
- [ ] Existing shadow ledger migration: old payout rows used Bank directly. Do not reuse legacy ledger as verified; preserve it, rebuild from reviewed source exports in a fresh database. No silent rewrite.
- [ ] AI tool-selection, durable accounting memory, bank and Wave live connections, complete accounting and statements, tenant isolation, live write authorization, 90% pilot measurement, production deployment.

No paid infrastructure or provider writes.

## Verified API documentation
Shopify payout fields and permissions: https://shopify.dev/docs/api/admin-graphql/latest/objects/ShopifyPaymentsPayout ; account connection: https://shopify.dev/docs/api/admin-graphql/latest/objects/ShopifyPaymentsAccount . Only paid CAD deposits are posted to local transit. Wave moneyTransactionCreate is documented, but standard bank-to-bank transfers are not supported by that mutation: https://developer.waveapps.com/hc/en-us/articles/360057230751-Mutation-Create-Money-Transaction . No Wave write code enabled.

## Verification boundary
Last functional commit: fcffc40c5a60da8e833ef741f107d3b55b4ab3c1. Four implementation commits; 24 tests passed, zero failed in the final functional GitHub Actions run. The synthetic annual scenario verified 10 of 12 payouts; the other two are exceptions, not completed work. This is not a measured live-business autonomy rate. No external accounting write, tax filing, money movement, paid infrastructure, live provider credential, or live Gemini call occurred. This is a single-business local shadow-ledger pilot, not production-ready. Keep the original ledger preserved and review legacy postings before adopting the new settlement scheme.

## Agent-first objective loop
Implemented persistent evidence-fingerprinted objectives, automatic escalation/reopening, objective decision memory used on subsequent reasoning, explicit native Gemini tool selection behind deterministic controls, retry budget and durable AI daily call cap. Local policy mode is deterministic, not AI. Verified in local-policy and simulated Gemini tests. Live Gemini remains unverified. No external writes.

Initial agent integration run 46303584749: 27 passed, one regression assertion failed because the agent records an extra intermediate settlement discrepancy. Updated regression to require both expected issue types resolved and none open; added native SDK simulated response tests, interrupted-decision recovery and amount mismatch investigation. Retest run 46303709303: 31 tests passed, 0 failed; compilation passed. Latest functional commit fb50e31e994de166cf3eb65f6dd9cc2973d5497c. Seven new agent tests verified decision rejection, persistent memory, changed evidence, retry/recovery, amount mismatch and mocked Gemini SDK function-call boundary. Native Gemini API live calls and a live-business autonomy rate remain unverified. Default local mode is deterministic. No production deployment or paid infrastructure.

## Accounting provider independence
Added registry and normalized read-only account/invoice evidence contract for Wave, QuickBooks Online and Xero. Official docs: https://developer.intuit.com/docs/api/accounting/account ; https://static.developer.intuit.com/output_html/qbo/docs/learn/explore-the-quickbooks-online-api/data-queries.html ; https://developer.xero.com/documentation/api/accounting/accounts ; https://developer.xero.com/documentation/api/accounting/invoices ; https://developer.waveapps.com/hc/en-us/articles/360038426192-Query-List-invoices . Single-company binding and complete-fetch-before-commit. Verified GitHub Actions run 46305189870: 36 tests passed, zero failures, including five new simulated accounting-provider tests; functional commit f0a58d3e40ce00cab850c92be6b61122ddac72bf. No live calls. Invoice balances are source evidence, not a reconciled AR ledger. No universal writes, OAuth refresh or other providers yet.

## Guided onboarding
Local /onboarding profile, provider-neutral selection, real evidence checklist, separate read/shadow consent, activation and pause. No customer API keys collected. Existing pilot without profile remains backward compatible. Production OAuth, secure customer registration, live bank connection, tax policy application, and comprehensive launch acceptance remain outstanding. GitHub Actions run 46305553754: 41 tests passed, zero failures, including five onboarding tests for save/resume, auth and CSRF, invalid and unsupported configuration, activation/pause, and consent revocation. Functional commit f3aff107c63dbe4638fb00f5e16f6b5b23b8fbd2. No real customer data, live provider calls or paid deployment.

## Initial customer assessment
Activation now persists a queued assessment and redirects to /assessment. Worker creates evidence-derived snapshot after objective processing; failure is recorded and retried, pause/revocation respected; full opening balances and historical coverage explicitly unverified. GitHub Actions run 46305786561 passed 53 executions, including 2 new assessment tests and 10 repeated onboarding executions from unittest inheritance/import discovery. Removed duplicate test discovery; final unique suite pending. No live data or paid deployment.

## Customer connectivity pilot
Separate customer_portal.py and customer_sync.py entrypoints, verified Google identity registration, single-use browser-bound OAuth state, encrypted refresh tokens, per-identity private SQLite workspace, QuickBooks/Xero/Wave authorization and Plaid Link, bank cursor-based evidence and bounded historical reads. This is a connectivity pilot separate from the global legacy ledger, NOT public production or autonomous financial write-back. Provider registration, paid bank approval, live tests, cloud storage, tenant-to-ledger integration and security review remain required. Initial run 46307266909: 48 tests passed. Added browser-bound one-time bank link intent, environment binding, tests for organization selection and date-bounded historical sync; Final run 46307387951: 51 tests passed, zero failures, compilation passed. Eight connectivity tests use simulated provider responses. Functional commit 3a98dfd64f2fc5da53ec2ae694215c69953c848d. No live OAuth, bank, or accounting API calls; no paid infrastructure. Separate connectivity workspace is not yet wired to the autonomous ledger.
