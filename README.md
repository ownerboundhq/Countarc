# Countarc
Autonomous accounting employee — private connected-customer pilot.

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
