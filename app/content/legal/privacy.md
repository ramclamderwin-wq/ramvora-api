# Privacy Policy

**Last updated:** {{UPDATED}}

This policy explains what **Divine Group Holdings LLC**, a Wyoming limited liability company that runs RAMVORA ("**RAMVORA**", "**we**"), does with information. Privacy questions or requests: [{{EMAIL}}](mailto:{{EMAIL}}).

**In short:** we use your documents only to read them for you. We do not sell your data, do not use it for advertising and **do not use your documents to train AI models**. Web app documents are saved encrypted for up to 90 days and you can delete them at any time. API files are not stored.

RAMVORA is a business service. For the documents you upload, **you decide what is processed and we process it on your behalf** (in legal terms you are the controller and we are your processor or service provider). For our own account, billing and security records, we are the controller.

# 1. What we collect

| What | Examples | Where it comes from |
|---|---|---|
| Account | Email address, a hash of your password, your plan | You |
| Billing | Stripe customer and subscription IDs, plan, payment status. We never see your full card number | You, Stripe |
| API keys | A one-way hash of each key, never the key itself | Created by us |
| Documents you upload | Invoices, receipts and bank statements, and the data read from them | You |
| Your choices | Categories you pick, corrections you make, folders and saved settings | You |
| Usage and security | Pages used per month, request times for rate limits, failed sign-ins and invalid-key events, IP addresses in request logs, admin audit records | Created when you use RAMVORA |
| Email delivery | Whether a confirmation or password-reset email was sent | Resend |
| Waitlist | Email address and the product you asked about | You |

We do not use advertising or tracking cookies. The web app uses one sign-in cookie to keep you signed in. We count visits to our website pages on our own servers, without cookies or outside trackers: each visitor is recorded only as a one-way code made from the address, browser and day, which cannot be turned back into who you are and is deleted after 90 days.

# 2. Bank statements

Bank statements are sensitive. They can show account numbers, balances, income, spending, and the names of the people and businesses you pay or are paid by. This is how we handle them:

- **We never ask for your bank log-in** and never connect to your bank. You upload a PDF statement you already have.
- **Statements are read on our own servers** using the PDF's text, or text recognition for scanned pages. **Statements are never sent to an AI provider** or any other outside service to be read.
- Statements sent **through the API** are processed in memory and **not stored**.
- In the web app, the transactions read from a statement are **saved encrypted** in your account so you can check, correct and export them. Only your account can see them.
- Saved statements are **deleted automatically 90 days** after they are read. You can delete one statement, or all of them, at any time, and they are deleted with your account.
- We never use statements to train models, never sell them and never share them, except with the hosting and backup providers in section 5 who store them encrypted on our behalf.
- You only need the transaction pages. You may black out account numbers before uploading; RAMVORA does not need them.
- Only upload statements you are allowed to process (yours, your business's, or a client's with their permission).

# 3. Invoices and other documents

- **Through the API:** files and text are processed in memory. Neither the file nor the result is kept after the response is sent.
- **The API's background endpoint for large files** (`/v1/invoices/jobs`): the file is stored encrypted only while it is being read, then deleted. The results are kept encrypted for 7 days so your software can collect them, then deleted.
- **Through the web app:** the original file and the result are **saved encrypted** so you can look at them again, correct and export them. They are **deleted automatically 90 days** after they are read, or earlier when you delete them. Deleting your account deletes all of them.
{{AI_INVOICES}}

Our server logs record each request's time, page address, status code and IP address. They leave out anything after "?" in the address (such as words you search for), and they **do not** record document contents, passwords, API keys or card details. Our hosting provider, Render, keeps these logs for a limited time.

# 4. How we use information

- To provide RAMVORA: sign you in, read your documents, count usage, show and export your results.
- To bill you and manage your plan, with Stripe.
- To keep RAMVORA secure: rate limits, preventing abuse and fraud, handling chargebacks, audit records.
- To support you and send messages about your account (for example email confirmation and password resets).
- To meet legal obligations and enforce our [Terms](/legal/terms).

We **do not sell** or rent personal information, do not use it for advertising, and **do not use customer documents to train AI models**, ours or anyone else's.

# 5. Service providers (sub-processors)

We use these providers to run RAMVORA. Each one gets only what it needs for its job.

| Provider | What it does for us | What it handles | Where |
|---|---|---|---|
{{SUBPROCESSORS}}

We will update this list before adding a provider that handles your documents.

# 6. How long we keep information

| Information | How long |
|---|---|
| API uploads and their results | Not stored (processed in memory) |
| Large files sent to the API's background endpoint | File: encrypted, deleted when reading finishes or is cancelled. Results: encrypted, 7 days |
| Web app invoices, receipts and their results | Encrypted; deleted after 90 days, or sooner by you |
| Web app bank statement results | Encrypted; deleted after 90 days, or sooner by you |
| Sign-in sessions | Up to 30 days; ended when you sign out or change your password |
| Email confirmation and password-reset links | 24 hours and 30 minutes, single use |
| Request times used for rate limits | About 1 hour |
| Failed sign-in and invalid-key records | About 24 hours |
| Account, usage and billing records | While your account exists; deleted when you delete it |
| Admin audit records | As long as needed for security and to resolve disputes |
| Encrypted backups | Made daily and kept at most 90 days, then deleted automatically. Original uploaded files are never put in backups |
| Payment records held by Stripe | As long as the law requires Stripe to keep them |

After you delete something, a copy can stay inside an encrypted backup until that backup expires (at most 90 days). Backups are used only to restore RAMVORA after a failure.

# 7. Security

- All traffic to RAMVORA is encrypted with HTTPS (TLS).
- Saved documents and results are encrypted before they are written to disk.
- Passwords and API keys are stored only as one-way hashes.
- Backups are encrypted before they leave our server, with a key kept separately from the service's other keys.
- Sign-in has rate limits and lockout after repeated failures. Admin access needs a long secret key, is locked out after failed attempts, and every admin action is recorded.
- Access to our hosting, payment and email accounts is limited to the people who run RAMVORA.

No system is perfectly secure. If we learn that your data was accessed without permission, we will tell you without undue delay. Please report security problems to [{{EMAIL}}](mailto:{{EMAIL}}).

# 8. Your choices and rights

- **See, correct and download** your documents and results in the web app at any time.
- **Delete** a document, a statement, a folder, or everything, from the web app.
- **Delete your account** from **Account** in the web app (or `DELETE /v1/account` in the API). This cancels any subscription and deletes your account, documents and results.
- Depending on where you live, you may also have the right to ask what personal data we hold about you, to correct or delete it, to restrict or object to its use, or to receive a copy. Email [{{EMAIL}}](mailto:{{EMAIL}}); we reply within 30 days. We will not treat you differently for using these rights.
- If your information appears in a document someone else uploaded (for example on an invoice), please contact that business first; we will help them with your request.

# 9. Where data is processed

RAMVORA is hosted in the United States (Oregon). Our providers may process data in the United States and other countries. Where the law requires it, we rely on appropriate safeguards for international transfers, such as the providers' standard contractual clauses.

# 10. Children

RAMVORA is for businesses. It is not meant for anyone under 18, and we do not knowingly collect their information.

# 11. Changes to this policy

We will post any change here with a new date. For material changes we will email account holders before the change takes effect.
