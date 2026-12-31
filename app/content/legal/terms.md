# Terms of Service

**Last updated:** {{UPDATED}}

These Terms are an agreement between you and **Divine Group Holdings LLC**, a Wyoming limited liability company that runs RAMVORA ("**RAMVORA**", "**we**", "**us**"). By creating an account, choosing a plan or using an API key, you agree to them. If you accept for a business, you confirm you are allowed to bind it.

**RAMVORA is for businesses and professionals**, not for personal, family or household use.

Questions: [{{EMAIL}}](mailto:{{EMAIL}}).

# 1. What RAMVORA does

1.1 RAMVORA reads business documents and turns them into structured data:

- **Invoices and receipts** (PDF, scans, photos and pasted text), in the web app and through the API: supplier, invoice number, dates, currency, amounts, tax and line items.
- **Bank statements** (PDF), in the web app and through the API: each transaction's date, description, money in, money out and balance, with checks against the statement's opening and closing balances.

1.2 RAMVORA also suggests categories and makes files you can import into spreadsheets and accounting software. It does not connect to your bank or to your accounting software, and it never asks for bank log-in details.

1.3 RAMVORA does **not** give accounting, tax, customs, legal or financial advice. It does not file anything for you, calculate duties, classify goods, or move money.

1.4 Features marked **Beta**, **Preview** or **Coming soon** may change or be withdrawn, and are not covered by any service commitment.

# 2. You must check the results

2.1 Reading is automated and **can be incomplete or wrong**, especially for scans and photos. RAMVORA flags values it is unsure of, but a value that is not flagged can still be wrong.

2.2 **Check every result against the original document** before you rely on it for payments, bookkeeping, tax returns, lending, audits or any other decision. We do not promise any accuracy rate; accuracy figures we publish describe test conditions only.

# 3. Your account and API keys

3.1 You must be at least 18, give accurate account details and keep them up to date. If you sign up for an organization, you confirm you are allowed to act for it. Keep your password and API keys secret. You are responsible for activity under your account and keys until you tell us they have been compromised.

3.2 We store API keys only as a one-way hash, so we cannot show you a lost key. You can create a new key, or revoke one, in your dashboard under **Developer API**.

3.3 We may suspend an account or key to protect the service, other customers or third parties, to comply with the law, or as described in sections 5 and 6.

3.4 **API use.** API keys belong to your account; don't share them outside your organization. Rate limits and usage limits are described in the [docs](/docs) and may be adjusted to protect the service. If we change the API in a way that breaks existing integrations, we will give reasonable notice before removing anything you actively use, except for urgent security fixes.

# 4. Plans, usage and billing

4.1 **Plans.** The plans, monthly prices and monthly page allowances are shown on the [pricing page](/pricing) and at checkout. Today they are:

{{PLANS}}

4.2 **Pages.** Usage is counted in pages. Each PDF page counts as one page, and an image or pasted text counts as one page. Invoice pages and bank statement pages come out of the same monthly allowance. Files that are rejected (for example unsupported, empty or unreadable) are not counted.

4.3 **Allowance.** On the Free plan, your allowance resets at the start of each calendar month (00:00 UTC). On a paid plan, it resets each month on your subscription's billing date. Unused pages do not roll over. When you reach your allowance, new uploads are refused until the next reset or until you upgrade. **There are no overage charges.**

4.4 **Payment.** Payments are processed by Stripe. By choosing a paid plan you authorise a monthly charge to your payment method until you cancel. Prices are in US dollars and do not include taxes; any tax we are required to collect is shown at checkout.

4.5 **Failed payments.** If a renewal payment fails, your access continues for 72 hours while the payment is retried, and is then paused until payment succeeds.

4.6 **Changing plans.** You can upgrade or downgrade from your account. Moving from the Free plan to a paid plan starts a new monthly period on the day you pay, with that plan's full allowance; pages used on the Free plan before then do not count against it. Upgrades between paid plans take effect straight away, Stripe charges the prorated difference, and pages already used in the current period stay counted. Downgrades take effect at the end of the period you have already paid for.

4.7 **Price changes.** We will give you at least 30 days' notice by email before a price change affects your plan. You can cancel before it takes effect.

# 5. Cancellation and refunds

5.1 **Cancel any time** from **Billing** in your account (through Stripe's billing portal). Your paid plan stays active until the end of the period you have paid for, and your account then moves to the Free plan. Your saved documents are not deleted when you cancel.

5.2 **Refunds.** Fees already paid are not refundable, including for partly used months, except: (a) where the law requires a refund; (b) if we shut down RAMVORA before the end of a period you paid for, we refund the unused part; and (c) duplicate or mistaken charges, which we refund in full. To ask for a refund, email [{{EMAIL}}](mailto:{{EMAIL}}) within 30 days of the charge.

5.3 **Disputes and chargebacks.** If a payment is refunded or disputed with your card issuer, paid access on that account is paused while we review it. We restore access when the review is complete and the account is in good standing.

# 6. Acceptable use

Do not:

- upload documents you are not allowed to process, including another person's bank statements without their permission;
- use RAMVORA for anything unlawful, fraudulent or that infringes someone else's rights;
- try to reach other customers' data, or get around security, rate limits or usage limits;
- overload, disrupt, scrape or reverse-engineer the service;
- resell or white-label RAMVORA without our written permission; or
- use RAMVORA's results, by systematic querying, to build a competing document-reading service.

We may limit, suspend or close accounts that break these rules.

# 7. Your data

7.1 **You own your documents** and the data read from them.

7.2 We use your documents only to provide, secure and support RAMVORA, as described in our [Privacy Policy](/legal/privacy). We **do not sell** your data and **do not use your documents to train AI models**.

7.3 Files sent through the API are processed in memory and not stored. The one exception is the background endpoint for large files (`/v1/invoices/jobs`): the file is kept encrypted only while it is being read and is then deleted, and its results are kept encrypted for 7 days so you can collect them. Documents and results in the web app are saved encrypted for up to 90 days, then deleted automatically. You can delete them sooner at any time.

7.4 You confirm you have the right, and any permission or notice needed, to upload the documents you send, including the personal information in them.

# 8. Security

We protect your data with the measures described in the Privacy Policy, including encryption in transit and at rest, hashed passwords and API keys, encrypted backups and limited access. No system is perfectly secure. If we learn that your data has been accessed without permission, we will tell you without undue delay.

# 9. Availability and changes

9.1 RAMVORA is a new service. We work to keep it running reliably, but we do not guarantee uninterrupted availability or response times unless we agree that in writing.

9.2 We may change or remove features. We will give reasonable notice before a change that reduces what a paid plan includes, and you may cancel if you disagree.

# 10. Disclaimer

To the fullest extent the law allows, RAMVORA is provided "**as is**" and "**as available**". We disclaim all implied warranties, including merchantability, fitness for a particular purpose, accuracy and non-infringement.

# 11. Limitation of liability

11.1 Neither party is liable for indirect, incidental, special, consequential or punitive damages, or for lost profits, revenue, goodwill or data, to the extent the law allows.

11.2 Our total liability for all claims relating to RAMVORA is limited to the amount you paid us in the **12 months** before the event that led to the claim.

11.3 We are not liable for losses caused by relying on a result that was not checked against the original document (section 2).

11.4 Nothing in these Terms limits liability that cannot be limited by law.

# 12. Indemnity

You will defend and compensate RAMVORA against claims by third parties that arise from documents you had no right to upload, or from your breach of section 6.

# 13. Ending the agreement

13.1 You can stop using RAMVORA and **delete your account** at any time from **Account** in the web app (or with `DELETE /v1/account` in the API). Deleting your account cancels any subscription and deletes your account, documents and results. Copies in encrypted backups expire within 90 days.

13.2 We may suspend or close an account for a serious breach of these Terms, non-payment, or for legal or security reasons. Where practical, we will tell you first and give you a chance to fix the problem, and give you time to download your data.

13.3 Download anything you want to keep before you delete your account. Sections 2, 5, 7, 10, 11, 12 and 14 continue to apply after the agreement ends.

# 14. Governing law and disputes

These Terms are governed by the laws of the **State of Wyoming, USA**, without regard to its conflict-of-law rules. Any dispute will be heard by the state or federal courts located in Wyoming, and both parties agree to their jurisdiction. Either party may bring a claim in small-claims court where it qualifies. Before starting a claim, please contact us so we can try to resolve it informally.

# 15. General

- These Terms, together with the Privacy Policy, are the whole agreement between us about RAMVORA.
- RAMVORA's software, documentation and brand belong to Divine Group Holdings LLC. While you have an account you have a limited, non-exclusive, non-transferable right to use RAMVORA under these Terms. If you send us feedback, we may use it to improve RAMVORA without any obligation to you.
- We may update these Terms. We will post the new version here with a new date and, for material changes, email account holders at least 30 days before they take effect.
- Neither party may transfer this agreement without the other's consent, except to a successor of its business.
- If part of these Terms cannot be enforced, the rest still applies. Not enforcing a right is not a waiver of it.
- Notices to RAMVORA: [{{EMAIL}}](mailto:{{EMAIL}}). Notices to you: the email address on your account.
