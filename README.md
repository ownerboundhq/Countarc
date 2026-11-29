# Countarc
Autonomous accountant — initial local, single-business shadow-ledger pilot.
See PROJECT_CHARTER.md for scope.

## Run locally
Python 3.11+, pip install -r requirements.txt
Set COUNTARC_PASSWORD to a strong password in your environment.
Run python app.py and open http://127.0.0.1:8080. Use any username and the configured password.
Run python -m unittest to test.
Import sample.csv as Shopify. Import sample-bank.csv as bank.
CSV format is normalized, not native Shopify/Wave export format. Amounts are positive CAD dollars; refunds use kind refund. Payout matching requires an identical unique reference and amount. Wave imports are flagged for review.
Do not expose this local pilot to the internet or use it as the official books. No live OAuth, AI, scheduling, tenant isolation, production encryption, opening balances, full statements or write-back yet. Never commit real financial data.
