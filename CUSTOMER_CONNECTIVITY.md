# Customer connectivity pilot
Run `python launch_pilot.py` to start the private customer portal and worker together at localhost:8081. Alternatively run `python customer_portal.py` and `python customer_sync.py` with the same private directory. Install requirements-agent.txt. Never expose these development servers to the public.

Operator-only setup:
- COUNTARC_CUSTOMER_DATA: absolute private directory (0700), outside repo.
- COUNTARC_SESSION_KEY: randomly generated 32+ character secret; COUNTARC_TOKEN_KEY: Fernet.generate_key() output. Keep outside source control.
- COUNTARC_PUBLIC_URL: http://localhost:8081 for local testing; registered HTTPS origin for staging behind secure proxy.
- GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET: Google web OAuth app, redirect /oauth/google/callback.
- QBO_CLIENT_ID, QBO_CLIENT_SECRET, QBO_ENVIRONMENT=sandbox (default) or production, redirect /oauth/quickbooks/callback.
- XERO_CLIENT_ID, XERO_CLIENT_SECRET: confidential authorization-code app, redirect /oauth/xero/callback, granular read scopes.
- WAVE_CLIENT_ID, WAVE_CLIENT_SECRET: registered Wave app configured for single-business tokens, redirect /oauth/wave/callback. Wave Pro/Advisor subscription required.
- PLAID_CLIENT_ID, PLAID_SECRET, PLAID_ENV=sandbox (default). Production requires explicit COUNTARC_ENABLE_PAID_BANK_API=yes; no paid plan enabled by code.

- SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET: standalone app with read_shopify_payments_payouts permission, redirect /oauth/shopify/callback. Provider authorization and approval required.
- Optional Gemini: COUNTARC_AI_CONSENT=yes, COUNTARC_AI_DAILY_CALLS, GEMINI_API_KEY, GEMINI_MODEL, plus each customer's explicit AI opt-in. API calls may incur costs; leave disabled unless authorized.

Customer: Continue with Google, connect accounting platform, confirm Xero organization if applicable, connect bank and Shopify where applicable, choose history start date and authorize the accountant. Worker syncs independently. One accounting company and one Plaid Item per pilot identity. Plaid requests 730 days but actual history varies; bank data is incremental and can contain pending/removed records. QBO/Xero history is bounded and not complete ledger; Wave reads account/invoice snapshots only. Shopify Payments OAuth and autonomous local accounting are implemented; no order-level tax, revenue or complete accounting coverage. QuickBooks sandbox write-back requires explicit operator realm allowlist and separate exact customer approval. Production financial writes are not enabled. Pause stops retrieval; provider-side revocation is still manual. No real customer data until independent review, managed encrypted cloud database, proper deployment, live sandbox validation, credential rotation and retention controls.

References: https://developers.google.com/identity/openid-connect/openid-connect ; https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/oauth-2.0 ; https://developer.xero.com/documentation/guides/oauth2/scopes/ ; https://developer.waveapps.com/hc/en-us/articles/360019493652-OAuth-Guide ; https://plaid.com/docs/transactions/add-to-app/ .
