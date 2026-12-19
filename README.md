# Countarc · AI tax filing for Canadian businesses

[Open the free GST/HST worksheet](https://ownerboundhq.github.io/Countarc/brand/filing.html) · [Business plan](PROJECT_CHARTER.md) · [Product site](https://ownerboundhq.github.io/Countarc/)

Start with reviewed regular-method totals. Choose the reporting dates, enter source lines, check the calculation and print a draft before leaving. Submit separately through your CRA account. No T1, T2, QST, special methods, additional schedules, payment or direct transmission.

The browser guide uses nearest-neighbour text classification to retrieve fixed explanations. No external model receives worksheet entries. The optional records workspace below runs separately. Its AI features require configuration and consent.

Run locally with `python -m http.server 8000 --bind 127.0.0.1` in a clean checkout without secrets, then open http://127.0.0.1:8000/brand/filing.html.

See [Finance](FINANCE.md) for bank reconciliation, internal closes, financial statements, payroll, GST/HST and hosted integrations.

## Start the private desktop pilot

[Open the desktop guide](DESKTOP.md) for Windows and Mac launchers, supported imports and data storage. Use this version for a single CAD business without cloud credentials. It includes supplier journals, payment allocation, period controls and month-end checks.

## Public website

The public homepage uses index.html, app-config.js and the brand folder. Hosted registration requires a configured application URL.

## Optional evidence tools

## Use your own records locally without API credentials

Run `docker compose --profile local up --build accountant`. Open http://localhost:8082 and enter the access key printed in the logs. Start record checks and upload Wave accounting CSV, Shopify Orders CSV, and CAD OFX bank statement. Confirm the account mapping once. Workpapers update automatically. Data persists in the private Docker volume; do not delete it. Linux/macOS: install requirements-agent.txt and run `python local_files.py` instead. Windows: Docker or WSL.

Local-only pilot. Supported flat Wave export layouts need validation on actual customer files. Shopify order totals are cohorts, not recognized sales; date/amount matches are candidates, not verified reconciliation. No complete books, final close, live AI, or accounting write-back. Raw financial evidence is stored without database encryption; use an encrypted disk and restrict local access.

## Try the actual product offline
No credentials, subscriptions or financial records required. On a computer with Docker Desktop / Docker Compose:

```sh
docker compose up --build demo
```
Open http://localhost:8081. The disposable demonstration runs the actual accounting engine on a fictional 12-month merchant, not a screenshot. Inspect overdue invoices, processor settlements, verified cash journals and recurring expense policies. Simulate arrival of a missing bank deposit to observe the accountant resolving the discrepancy. All data is synthetic; deterministic mode is explicitly labeled. Stop with Ctrl+C. The demo binds the host port to localhost only. Do not publish it publicly.

On Linux/macOS with Python 3.11+: `pip install -r requirements-agent.txt`, then `python demo.py`. Windows users can use Docker or WSL because the pilot uses POSIX file locking.

## Run the connected customer pilot
Configure the private directory, generated session/token keys and OAuth credentials in CUSTOMER_CONNECTIVITY.md. For local use set COUNTARC_PUBLIC_URL=http://localhost:8081, install requirements-agent.txt, and run `python launch_pilot.py`. The local portal and worker start together. Google login, accounting/banking/Shopify authorization, source retrieval and ongoing accounting require registered provider apps and appropriate permissions. No live credentials are included.

The pilot is not production ready. It supports read-only QBO/Xero/Wave, Shopify Payments and Plaid evidence, local receivables and bookkeeping, optional consented Gemini coordinator, and exact approved QuickBooks sandbox journal write-back only. No production financial writes, funds movement, tax filing, complete books, or proven live autonomous accounting. Never commit financial data or secrets. The separate legacy app remains available under LOCAL_PILOT.md.

## Verification
`python -m unittest discover -v` runs the suite. See IMPLEMENTATION_STATUS.md for actual CI evidence and limitations. See SECURITY.md before any customer deployment.

## Browser-assisted Wave report retrieval (local Linux/macOS/WSL)

Install requirements-agent.txt and run `python -m playwright install chromium`. Use the same `COUNTARC_FILE_DATA` directory as `local_files.py`. Activate the local accountant. Create a private JSON file (mode 0600) with keys `url` (exact HTTPS Wave report URL), `company`, `report`, `period` (exact visible report labels), and `signed` (false unless debit-positive signed amounts have been confirmed). Configure a full-history report and verify its company, accrual basis, CAD, and filters; this importer replaces the active Wave snapshot. Run `python browser_reports.py login --plan /path/to/private.json` to sign in yourself, then `python browser_reports.py once --plan /path/to/private.json` or `watch` to retrieve daily while running. Use `reset` after resolving an attention state. Browser profile contains authenticated cookies; keep it on a private encrypted disk. This is a controlled read-only export adapter, not a live-validated Wave integration or general computer-use agent. Wave layouts not recognized by the existing importer are rejected. No API charges, no posting. Do not run the login and worker concurrently. Provider terms and authorization must permit automated access.
