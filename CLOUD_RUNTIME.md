# Hosted Countarc runtime

## Runtime additions (2026-11-30)

Customer cycles now use a persistent registry queue with expiring claims,
15-minute healthy intervals and bounded failure backoff. A new workspace request
wakes a healthy tenant; failed tenants retain backoff. Requests created during a
cycle survive its completion. Set `COUNTARC_WORKER_PAUSED=yes` to stop all cycles.
Customer pause stops retrieval, reasoning and posting on the next tenant cycle.
An already running provider request is not cancelled. `/internal/cycle` returns
failure counts and HTTP 503 on failed tenant work rather than unconditional success.

The hosted coordinator supports `COUNTARC_AI_PROVIDER=gemini|openai` (Gemini default).
OpenAI uses `OPENAI_API_KEY` and `OPENAI_MODEL`; Gemini retains its existing settings.
Both require `COUNTARC_AI_RATES_CAD`, a JSON object keyed by `provider:model`, with
positive `input` and `output` CAD rates per million tokens. Review current provider
pricing and include exchange-rate/tax margin before configuring these rates.
Missing rates disable AI activation rather than permit unpriced requests.
`COUNTARC_AI_MONTHLY_CAD` defaults to 2 and must not exceed 10. The allowance is
shared by all customers; conservative reservations persist across crashes and
unknown provider outcomes. Valid usage settles reservations. A usage overrun
stops further requests until operator review. Input and output are bounded, and
daily call ceilings remain enforced. These are application-level model controls,
not a guarantee covering cloud, storage or bank-provider charges. No live model
request or monetary billing verification has been performed.

`/app/approvals` exposes existing exact QuickBooks sandbox posting approvals and
cancellation. Production posting remains disabled. `/app/payables` shows current
retrieved QuickBooks/Xero supplier balances, due dates and possible duplicate
references. Historical cutover limits coverage; these are not verified payments
or tax-credit determinations. Wave bill retrieval is not implemented.

`/app/reports` renders existing close-engine profit/loss, balance sheet and trial
balance workpapers, with source differences and provisional labels. The integrated
workspace smoke check now exercises a known close through import, worker execution,
HTML report rendering and JSON download on both SQLite and PostgreSQL.

`Dockerfile.cloud` runs the customer application on Cloud Run's `PORT`. The original Dockerfile retains the local demo for existing users and regression checks. Production startup rejects a missing persistent database URL.

Required environment:

- `DATABASE_URL`: existing PostgreSQL database connection (TLS for remote connections).
- `COUNTARC_SESSION_KEY`: random session-signing secret, at least 32 characters.
- `COUNTARC_TOKEN_KEY`: Fernet key for OAuth tokens and saved documents.
- `COUNTARC_PUBLIC_URL`: exact HTTPS origin, no trailing path.
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`: registered Google OAuth web application.
- `COUNTARC_SCHEDULER_EMAIL`: service account authorized to invoke the worker.

Store sensitive values in Secret Manager and grant the runtime account access only to those secrets. PostgreSQL must be persistent and backed up; no database is automatically provisioned. Workspace schemas are selected exclusively from the authenticated Google identity. Saved documents are encrypted inside the database; a Storage bucket is not necessary for this beta.

Google sign-in uses `/oauth/google/callback`. Accounting redirects are `/oauth/wave/callback`, `/oauth/quickbooks/callback`, `/oauth/xero/callback` and `/oauth/shopify/callback`. Provider client IDs/secrets retain the names documented in CUSTOMER_CONNECTIVITY.md. Actual provider registration and live verification are still required.

Schedule POST `/internal/cycle` using a Google OIDC token, with audience equal to `COUNTARC_PUBLIC_URL` and email equal to `COUNTARC_SCHEDULER_EMAIL`. A five-minute interval is suitable for a single-business beta. The handler validates the signed token before work. Cloud Run request CPU allocation does not support relying on an idle background thread. Database advisory locks serialize refresh and execution between requests and workers. The cycle currently iterates all customers; a tenant queue is needed before scaling beyond a small pilot.

Gemini requires `GEMINI_API_KEY`, `GEMINI_MODEL`, `COUNTARC_AI_CONSENT=yes`, `COUNTARC_AI_DAILY_CALLS`, and optional `COUNTARC_AI_OPERATOR_DAILY_CALLS` (default 200). These are call ceilings, not a guaranteed dollar limit. AI is also opt-in per customer. Rules-based accounting remains available without a model. Business notes are stored for reference; they never grant posting authority or enter model instructions.

Deployment workflow is disabled until `COUNTARC_DEPLOY_APPROVED=yes` is set. It updates only an existing service and existing Artifact Registry repository; it does not enable APIs, provision a paid database, alter public access, create secrets or create a scheduler. Configure the referenced GitHub variables and workload-identity trust only after the Google Cloud resources and expenditure are approved. Existing provider secrets remain mounted across deploys.

Once hosting, login and callbacks are exercised, set `app-config.js` to the verified HTTPS origin and publish it with the marketing site. The hosted copy uses its own origin automatically. GitHub Pages retains the local beta links until a real application URL is supplied.

Known limits: no live deployment or provider/AI verification is implied by CI. Wave production posting, complete AP automation, inventory/COGS, finalized statements/tax/year-end, and document extraction are not completed by this change. Existing supported workpapers and sandbox posting controls are retained.

