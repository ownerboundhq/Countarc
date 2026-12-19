# Mandatory autonomy release gate

Countarc focuses on [AI tax filing](PROJECT_CHARTER.md). The [GST/HST worksheet](https://ownerboundhq.github.io/Countarc/brand/filing.html) prepares a draft. File separately through the CRA. The following historical notes describe the supporting accounting engine and its original goals.

Autonomy is pass/fail, not optional. After initial onboarding and authorization, routine accounting must run without prompts, manual imports where live connectors are supported, or manual initiation. Countarc owns scheduling, durable task state, retries, source synchronization, deterministic posting, reconciliation, exception investigation, verification and reporting. Gemini is an interchangeable reasoning provider, not the scheduler or ledger authority.

## Release acceptance
- Automatically retrieve supported source records and detect missing or stale feeds.
- Process routine transactions under approved policies, with balanced journals, idempotency and source evidence.
- Initiate exception investigations automatically; request human input only when evidence or authority is insufficient.
- Execute authorized decisions and verify outcomes; never silently mark failed work complete.
- Resume interrupted jobs without duplicate postings; alert on exhausted retries.
- Automatically produce daily summaries and month-end reconciliation reports.
- Demonstrate one full month of representative pilot accounting against independently verified records, with at least 90% of eligible routine transactions processed without human intervention, zero unauthorized actions and all discrepancies explained or explicitly outstanding.
- Do not claim autonomous readiness until these tests pass. Current local pilot does not meet this gate.

No expansion into unrelated workflows or autonomous money movement. Existing charter remains authoritative.