# Implementation evidence — 2026-11-29

Baseline: ccb43bf1769e8488483bf1c4397241d7bae20391. Entire tracked tree inspected; local clone failed DNS; Flask unavailable in local environment. Local standard-library test_settlement ran 6/6 passing on reconstructed settlement code and test fixture; First integrated GitHub Actions run 46302554006: 14 tests passed, 0 failures; compileall passed.

- [x] Local evidence-gated payout settlement, atomic receipt and journal, restart idempotency, stale receipt verification, 12-month limited synthetic settlement fixture.
- [x] First integrated regression suite, 14/14 passed (run 46302554006).
- [x] Action authorization/history and integrated annual inbox cycle, 15/15 passed (run 46302705137). Ten verified settlements, two unreconciled; no duplicate bank entries.
- [x] Shopify payout sync and simulated transport tests: 20/20 passed (run 46302885824).
- [ ] Native bank OFX and persistent discrepancy discovery awaiting CI. No live provider credentials used.
- [ ] Live provider validation.
- [ ] Existing shadow ledger migration: old payout rows used Bank directly. Do not reuse legacy ledger as verified; preserve it, rebuild from reviewed source exports in a fresh database. No silent rewrite.
- [ ] AI tool-selection, durable accounting memory, bank and Wave live connections, complete accounting and statements, tenant isolation, live write authorization, 90% pilot measurement, production deployment.

No paid infrastructure or provider writes.

## Verified API documentation
Shopify payout fields and permissions: https://shopify.dev/docs/api/admin-graphql/latest/objects/ShopifyPaymentsPayout ; account connection: https://shopify.dev/docs/api/admin-graphql/latest/objects/ShopifyPaymentsAccount . Only paid CAD deposits are posted to local transit. Wave moneyTransactionCreate is documented, but standard bank-to-bank transfers are not supported by that mutation: https://developer.waveapps.com/hc/en-us/articles/360057230751-Mutation-Create-Money-Transaction . No Wave write code enabled.
