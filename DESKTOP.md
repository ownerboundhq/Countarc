# Countarc private desktop pilot

Countarc focuses on [AI tax filing](PROJECT_CHARTER.md). The [GST/HST worksheet](https://ownerboundhq.github.io/Countarc/brand/filing.html) prepares a draft. File separately through the CRA. The tools below support record review. Transfer reviewed totals manually.


Use a private computer with Python 3.11 or 3.12. Extract the complete project folder. On Windows open **Start-Countarc.bat**. On a Mac, open Terminal in the extracted folder and run `sh Start-Countarc.command`. The first launch downloads Python dependencies. Later launches reuse the environment if the requirements are unchanged.

1. Enter the access key printed in the launch window at http://127.0.0.1:8083. Each restart generates a fresh key.
2. Set up one Canadian business in CAD. Start record checks and open **Documents**. Begin with sample data in a separate operating system account if you want to evaluate the pilot without mixing test and business records.
3. Upload supported Wave or Shopify exports, CAD OFX/QFX statements and supplier bills. Check the required layouts under **File format details**. Each Wave or Shopify export replaces that source's active history. Bank uploads accumulate.
4. Check invoice fields under **Approvals**. For a bill paid after issue, record it as payable first and then apply the bank withdrawal under **Bills**. Check the payee independently. Use **Reports** to compare open bills with the payable balance, download entries and lock reviewed months.
5. Keep the launch window open for local review. Press Ctrl+C in that window to stop. Signing out locks the browser session.

## Data and limits

The private folder `.countarc-desktop` inside your home folder contains both local records and the encryption key for original documents and supplier entries. Some imported accounting records are stored in plaintext. Use disk encryption, a private OS login and an encrypted backup of the entire folder while Countarc is stopped. Anyone with access to your user account or backup may have access to your records. Keep the folder out of shared drives and version control.

This file-based pilot runs deterministic checks. Live provider login, cloud AI, provider collections and automatic external posting are disabled. It does not send emails, move funds, file taxes or produce certified financial statements. Keep your source ledger. Supplier entries and imported statements are separate and can overlap.
