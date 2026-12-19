# Countarc Finance pilot

Countarc focuses on [AI tax filing](PROJECT_CHARTER.md). The [GST/HST worksheet](https://ownerboundhq.github.io/Countarc/brand/filing.html) prepares a draft. File separately through the CRA. The tools below support record review. Transfer reviewed totals manually.


Install the [desktop edition](DESKTOP.md) for private file review or use the authenticated web application. Activate a CAD business and select **Finance**. The local worker runs while the desktop process is open. Hosted work needs the authenticated scheduler described in [Cloud runtime](CLOUD_RUNTIME.md).

## Bank and close

1. Import CAD OFX or QFX files in Documents. A statement should include the bank's reference number on every transaction. An amount and date alone are insufficient. Re-import older files to capture reference data.
2. In Reports, import one completed calendar month at a time. Use the trial balance and journal headers shown in the form. Use debit-positive opening and closing balances, CAD dollars, a stable chart, and the same full company and period for both reports. Include independent statement opening and closing amounts for every bank account. Use pre-closing balances and exclude manual nominal-account closing entries from this input.
3. Use the optional final journal column named `bank_reference` for the OFX REFNUM on each bank line. Otherwise the journal entry ID is used. Never invent a reference to force a match.
4. In Finance, map the statement source to the bank account and classify cash-flow counterpart accounts. Review mixed-use accounts separately. Classification applies across the imported history. Keep cash-equivalent account coverage consistent. Accounts with a mix of operating, financing and investing activity need separate source accounts.
5. Review exceptions. Each source transaction must have a unique reference, matching date and signed amount within its account and month. Blank, absent and ambiguous references, empty statements, split settlements and timing differences may require investigation. Use corrected source records and re-import. Control totals alone do not certify completeness.
6. The worker retains checked internal months. Changes require a documented restatement. Year-end requires twelve continuous checked months through a calendar month-end. Review and map the proposed retained earnings line separately. The process does not post closing journals, lock external books, determine accounting policies, prepare disclosures or make adjusting entries. Prior snapshots remain in the archive.

The financial statement package uses only close imports. Supplier journals, unposted adjustments, payroll proposals and tax workpapers are separate to prevent double counting. Report amounts in JSON are CAD cents. Download exports only to a private location. If a business has changed account IDs or fiscal year-end, review the mapping before relying on comparative balances.

Cash projections use eight to thirteen recent full weeks of matched transactions and start at the last checked month-end. Review internal transfers, seasonality, loans, upcoming obligations and large one-time receipts. This is a historical scenario, not a guarantee or a rolling real-time balance. Anomaly checks run against imported bank evidence, not unconnected accounts.

## Canada

Use Finance for the regular-method GST/HST worksheet and non-Quebec payroll preparation. Exact CSV headers appear in the forms. Input values are CAD dollars. Use unique invoice-level references, verified classifications and approved credits. Include lines 101, 103 and 106 explicitly even if zero. Optional lines default to zero. Do not use the worksheet for special methods or unsupported supplements. See [CRA GST/HST instructions](https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/gst-hst-businesses/calculate-prepare-report/instructions-preparing-return.html).

Use confirmed employee and employer amounts from payroll software or the [CRA payroll guide](https://www.canada.ca/en/revenue-agency/services/forms-publications/publications/t4001/employers-guide-payroll-deductions-remittances.html). Use aliases instead of personal identifiers. Include one consolidated cash-pay row per employee and pay date. Net pay, remittance totals and proposed payroll journals are calculated. Only standard 2026 employee annual CPP, CPP2 and EI ceilings are checked against supplied history. CRA tax withholding, exemptions, insurability, taxable benefits, remitter deadlines, provincial requirements, T4 slips and payments require separate handling. No taxes are filed or paid.

## Hosted connections

Configure secrets outside the repository. Never paste tokens in public issues or fixtures. Test on an isolated account and confirm the HTTPS origin, persistent database, backups, authentication and scheduled cycle before live use.

- Gmail requires a Google OAuth web client with Gmail API access, GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET. Register the public origin plus /oauth/gmail/callback. Sign in separately under Finance. Google grants mailbox-wide read access. The worker queries only messages under the exact Countarc label with PDF attachments and stores original documents in the authorized workspace. Disconnecting removes local credentials, not imported evidence. Revoke the grant at Google as well. Mailbox consent and any required verification are separate from Countarc sign-in.
- Wave writes default off. COUNTARC_WAVE_WRITE=yes and COUNTARC_WAVE_BUSINESS must both match the intended workflow and business. Reauthorize for transaction:write. Use a separate test business first. A supported expense must have been recorded with a same-day bank withdrawal, no tax and a non-inventory expense account, at most CAD 10,000. Verify the bank feed has not recorded it already. Each action requires a current Wave snapshot and explicit review of the exact mapped accounts and amount. An interrupted write remains unresolved with no automatic resend. A receipt requires independent review in Wave. No remote edits or reversals are enabled.
- Stripe requires STRIPE_SECRET_KEY and COUNTARC_STRIPE_PRICE for an operator-selected recurring price. Configure the Stripe customer portal in the same account and test mode first. Checkout is voluntary. Status is retrieved from Stripe on page load and by the scheduled worker. No access paywall or pricing is imposed. No card details are collected by Countarc.

These integrations have synthetic test coverage. The source package does not supply live credentials, a hosted URL or evidence of successful live operation.
