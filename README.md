<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/ramvora-wordmark-white.svg?v=2">
    <img src="docs/brand/ramvora-wordmark.svg?v=2" alt="RAMVORA" width="320">
  </picture>
</p>

<p align="center"><strong>RAMVORA: APIs that read business documents</strong><br><em>Built for what's next.</em></p>

# RAMVORA

> **Platform (2026-11-29):** RAMVORA is a multi-product platform. Products are defined in one
> registry, [`app/products/products.yaml`](app/products/products.yaml); the website, dashboard,
> docs, scopes, usage and billing are generated from it. First product: **RAMVORA Invoices**
> (below). Next: RAMVORA Price Watch (coming soon). To add a product, follow
> [`docs/ADDING_A_PRODUCT.md`](docs/ADDING_A_PRODUCT.md).
>
> | Page | Path |
> |---|---|
> | Home (product grid) | `/` (browsers; scripts calling `/` still get JSON) |
> | Product pages | `/products/{id}` |
> | Pricing | `/pricing` |
> | Docs (shared + per product) | `/docs`, `/docs/{docs_slug}` |
> | Interactive API reference | `/docs/reference` (moved from `/docs`) |
> | Dashboard | `/dashboard` |

A global invoice extraction API from RAMVORA, built for businesses and developers processing invoices across markets and currencies. It accepts pasted invoice text, text-based PDFs, scanned PDFs, and common invoice photos, then returns structured JSON for review. It is designed for businesses and developers processing invoices across markets and currencies.

> **Important:** This is an early-stage extraction tool, not accounting, tax, audit, or payment-approval software. OCR and rule-based extraction can make mistakes. Always compare results with the original invoice.

## Features

- Extract supplier, invoice number, date, currency, subtotal, tax, and total.
- Accept PDF, PNG, JPG/JPEG, WEBP, TIFF, and BMP uploads.
- OCR scanned PDFs and phone photos with Tesseract (English and Spanish language data in the Docker image).
- Detect explicit currency codes and symbols including BZD; ambiguous dollar symbols remain unknown.
- Return warnings when required fields are missing, the date is ambiguous, the document looks like a credit note, or subtotal − discount + shipping + tax does not match the total.
- Enforce upload-size and PDF-page limits.
- Process API uploads in memory; the API does not save invoice files. Uploads made in the web app are kept encrypted with their result for 90 days (`KEEP_ORIGINAL_FILES`, `ORIGINALS_DIR`, `ORIGINALS_MIN_FREE_MB`).

## Run locally (macOS)

Install Python 3.11+ and Tesseract OCR:

```bash
brew install tesseract
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs.

## Run locally (Ubuntu/Debian)

```bash
sudo apt-get update
sudo apt-get install -y tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Health check |
| GET | `/v1/products` | Public product catalogue (from the registry) |
| GET | `/v1/account` | Your products, scopes, usage per product, products you can add |
| POST | `/v1/billing/add-product` | Add a product to your subscription (one bill) |
| POST | `/v1/waitlist` | Join a coming-soon product's waitlist |
| POST | `/v1/invoices/extract-text` | Extract from JSON text (new path; old paths below still work) |
| POST | `/v1/invoices/extract-file` | Extract from PDF or image upload |
| POST | `/v1/invoices/commercial-invoice/extract-text`, `.../extract-file` | **Beta.** Line items |
| GET | `/v1/invoices/usage` | Invoices usage this period |
| GET | `/v1/price-watch/*` | Coming soon: 501 after key and scope checks |
| POST | `/v1/extract-text` | Extract from JSON text |
| POST | `/v1/extract-file` | Extract from PDF or image upload |
| POST | `/v1/extract-pdf` | Backward-compatible PDF upload route |
| POST | `/v1/commercial-invoice/extract-text` | **Beta.** Seller, buyer, trade terms and line items from JSON text |
| POST | `/v1/commercial-invoice/extract-file` | **Beta.** Same, from a PDF or image upload |

### Extract text example

```bash
curl -X POST http://127.0.0.1:8000/v1/extract-text \
  -H "Content-Type: application/json" \
  -d '{"text":"NORTHSTAR SUPPLIES LLC\nINVOICE\nInvoice No: NS-1048\nDate: 2026-11-15\nCurrency: USD\nSubtotal: 100.00\nTax: 8.25\nGrand Total: 108.25"}'
```

### Upload an invoice

```bash
curl -X POST http://127.0.0.1:8000/v1/extract-file \
  -F "file=@invoice-scan.pdf"
```

The response contains `fields` (`supplier_name`, `invoice_number`, `invoice_date`, `currency`, `subtotal`, `tax`, `discount`, `shipping`, `total`), `confidence`, `confidence_type`, `warnings`, `review_required` (always true), `fields_needing_review` (missing, ambiguous or inconsistent fields to check first), `extraction_metadata` (including `document_type`: `invoice` or `credit_note`), and `source` metadata. Confidence is currently unavailable (null) because it has not been calibrated against a representative labelled invoice corpus. Every result must be reviewed against the original.

### Commercial invoices with line items (beta)

`POST /v1/commercial-invoice/extract-file` (multipart `file`) and
`POST /v1/commercial-invoice/extract-text` (JSON `{"text": ...}`) return the
`commercial_invoice.v1` schema: `seller`, `buyer`, `invoice_number`, `invoice_date`,
`currency`, `incoterm`, `incoterm_place`, `country_of_origin`, `subtotal`, `discount`,
`freight`, `insurance`, `tax`, `total`, `line_items` (description, SKU, quantity, unit of
measure, unit price, line total, origin and `hs_code_as_printed` only when printed),
`line_items_total`, `issues`, `fields_needing_review` and `review_required` (always true).

- Same upload limits, OCR and **page billing** as `/v1/extract-file`; rejected uploads are not billed.
- **Never invents values or tariff codes.** Row arithmetic and line-sum vs subtotal problems are
  flagged in `issues`, never corrected.
- At most `MAX_LINE_ITEMS` rows are returned (default 500; `line_items_truncated` is set beyond that).
- Beta: rule-based table reading. Tables whose rows wrap onto several lines, rotated scans or rows
  without a numeric quantity/price/total may be missed and are flagged for review. Accuracy on real
  invoices has not been measured yet.

## Configuration

- `MAX_UPLOAD_BYTES`: maximum invoice file size (default 25 MiB).
- `MAX_WEBHOOK_BODY_BYTES`: maximum Stripe webhook request body (default 1 MiB).
- `MAX_LINE_ITEMS`: maximum line items returned by the beta commercial-invoice endpoints (default 500).
- `MAX_PDF_PAGES`: maximum PDF pages (default 50).
- `MAX_IMAGE_PIXELS`: maximum image pixels (default 25 million).
- `MAX_PDF_PAGE_PIXELS`: maximum rasterized pixels per scanned PDF page (default 16 million).
- `MAX_JOB_PAGES` (5000), `MAX_JOB_UPLOAD_BYTES` (200 MB), `MAX_ACTIVE_JOBS_PER_ACCOUNT` (3): large PDFs read in the background (`app/jobs.py`, `POST /v1/invoices/jobs`). `JOB_PAGE_SECONDS` (90) is the time limit per page, `JOB_SLICE_PAGES` (5) the pages per turn before another file, `JOBS_MIN_FREE_MB` (300) the free disk space always kept, `JOB_RESULT_DAYS` (7) how long API results are kept, `JOBS_DIR` where the encrypted files wait (default: `jobs/` next to the database). `JOBS_WORKER=off` disables the background worker.
- `MAX_STATEMENT_JOB_PAGES` (5000), `MAX_STATEMENT_JOB_SCANNED` (500), `MAX_STATEMENT_JOB_BYTES` (200 MB), `MAX_ACTIVE_STATEMENT_JOBS` (3): bank statements over the normal limits are read in the background on the website with page-by-page progress (`app/statement_jobs.py`). Pages are checked against the plan up front and charged only when the statement is saved; one long statement is read at a time and normal uploads go first.
- `QUICKBOOKS_EXPORT` (off): `on` shows a "QuickBooks…" button in Invoice history (`app/quickbooks.py`). The customer chooses QuickBooks Desktop (IIF file) or QuickBooks Online (CSV), and bills (not paid) or paid receipts (bank or credit card account), and can rename the expense account used for each tax category. Invoices that cannot be imported safely (no total or date, credit notes, statements, other currencies) are left out with the reason. The existing CSV/JSON exports are unchanged. Not yet tested inside real QuickBooks.
- Currency choice on the website upload page (`app/currency_choice.py`): "Auto" (default: the website reads it from each document, unchanged) or one currency for everything in that upload. The choice replaces the currency the reader found, needs no review, warns if the document printed another currency, and never converts amounts. Kept for large files read in the background (`background_jobs.currency`, schema v10).
- `MAX_OCR_PAGES`: maximum pages requiring OCR in one PDF (default 15; each extra scanned page adds `OCR_SECONDS_PER_EXTRA_PAGE` (35) seconds to the time limit, up to `OCR_MAX_REQUEST_BUDGET_SECONDS` (420)).
- `OWNER_EMAILS`: comma-separated sign-in emails that can open the private Owner dashboard at `/owner` (website visitors, sign-ups, use, plans). Not set = nobody can. Visitors are counted on our own server without cookies; robots are skipped; a visitor is a daily one-way hash, kept 90 days.
- `GOOGLE_SITE_VERIFICATION`: optional. The code from Google Search Console's "HTML tag" verification method; adds the tag to every public page so the owner can verify the site without a DNS change. `/robots.txt` and `/sitemap.xml` are served automatically.
- `OCR_TIMEOUT_SECONDS`: upper limit for any single Tesseract call (default 30 seconds).
- `OCR_REQUEST_BUDGET_SECONDS`: one time budget for the whole upload, shared by every OCR pass and page (default 30). When it runs out the Tesseract process is stopped and the request ends with `408`; no pages are charged.
- `OCR_MAX_PIXELS`: images larger than this are scaled down before OCR (default 12 million).
- `MAX_CONCURRENT_FILE_JOBS`: files processed at the same time (default 2).
- `FILE_QUEUE_WAIT_SECONDS`: how long an upload waits for a free slot before `503` with `Retry-After: 15` (default 20).
- `MAX_FILE_JOBS_PER_KEY`: files one account can process at the same time (default 1; more gets `429`).
- `OCR_MIN_TEXT_HEIGHT_PX`: median OCR word height below which a "text is very small" warning is added (default 10).
- `OCR_FIELD_MIN_CONFIDENCE`: values whose OCR words were read below this confidence (0-100) are flagged per field (default 70).
- `AMBIGUOUS_DATE_ORDER`: how a date like 03/04/2026 is read when nothing on the document settles day vs month
  (due date + terms, another unambiguous date, language or country clues). **Owner decision 2026-12-01: `MDY` (US style),
  always flagged for review.** `DMY` reads day first; an empty value returns no date instead.

What a scanned upload can return (never "200 with nothing"):
- `200`: fields found; `source.pages_charged` says what was billed. If the time budget cut the reading short but some details were found, `extraction_metadata.status` is `partial`, a "Reading stopped at the time limit" warning is added and **no pages are charged**.
- `408`: the time budget ran out before any invoice details were read; not charged.
- `422`: no readable text, or text with no invoice details (with a "too small to read" explanation when the image had to be reduced); not charged.
- Amounts: a trailing minus (`50.00-`) is negative; KWD, BHD, OMR, JOD and TND keep three decimals.

Scanned PDFs: at most `MAX_OCR_PAGES` (15) pages that need OCR per file, within the overall `MAX_PDF_PAGES` (50) limit; a file over either limit is refused with `413` and is not charged.
- `OCR_LANGUAGES`: Tesseract language codes (default `eng+spa`).
- `MAX_CONCURRENT_FILE_JOBS`: concurrent file decode/OCR jobs (default 1).
- `TESSERACT_CMD`: optional absolute path to the Tesseract executable.
- `CORS_ORIGINS`: comma-separated allowed origins. Cross-origin access is disabled by default; set only exact frontend origins if needed.

## Deploy with Docker

```bash
docker build -t ramvora-api .
docker run --rm -p 8000:8000 ramvora-api
```

A `render.yaml` is included for a simple Render Docker deployment. The public brand is RAMVORA (see `docs/brand/BRAND_GUIDE.md`); Divine Group Holdings LLC remains the legal company. After pushing the repository, create a new Blueprint in Render and select this repository. Confirm the service URL and test `/health` and `/docs`.

## PDF dependency and licensing

The runtime uses pypdfium2/PDFium for PDF text extraction and rendering instead of PyMuPDF. Review THIRD_PARTY_NOTICES.md and retain the upstream PDFium bundled license materials in any distributed container image. The exact wheel/build and bundled dependencies still require legal review before commercial launch.

## Development tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

A test suite is included in `tests/`. Tests use synthetic invoices only; they do not establish real-world extraction accuracy.

## Next milestones before selling access

1. Test OCR and extraction against permissioned real invoices from multiple industries, countries, layouts, and currencies.
2. Improve extraction for line items, discounts, delivery charges, sales taxes, VAT/GST, and varied date formats.
3. Build a representative benchmark of at least 200 permissioned real invoices and measure field-level accuracy by format, country, language, and layout.
4. Complete privacy/terms, retention and deletion controls, operational logging, monitoring, backups and restore tests.
5. Verify the full Stripe Sandbox lifecycle and a staging Render deployment before public paid access.
6. Add an optional AI extraction provider behind a configurable interface, with strict privacy controls and validation.

Valid invoice uploads are metered by page count; failed uploads are rate-limited but not billed. Do not put API secrets or customer invoices in source control. Do not use extracted data to automatically pay or approve invoices.


## API authentication and customer usage

Invoice extraction endpoints require a customer API key in the HTTP Authorization header:

```http
Authorization: Bearer iia_live_your_key
```

- `POST /v1/extract-text` and `POST /v1/extract-file` require a valid key.
- `GET /v1/usage` returns billable page usage for the active Stripe subscription billing period when Stripe period boundaries are present; a pasted-text request counts as one page. Legacy/non-subscription keys fall back to the UTC calendar month.
- `DELETE /v1/account` cancels non-terminal Stripe subscriptions for the authenticated customer, then deletes that customer's local API keys, usage, checkout-delivery records, and recovery codes. Stripe may retain payment/invoice records as legally required.
- `POST /v1/admin/api-keys` creates a customer key. All `/v1/admin/*` routes require `X-Admin-Key` (the server-side `API_ADMIN_KEY`, at least 32 characters), changes also require `X-Admin-Actor`, and every request is audited. See `ADMIN_GUIDE.md`.
- Customer API keys are authenticated by SHA-256 hashes. A separately Fernet-encrypted copy is retained for webhook email retries; keep API_KEY_ENCRYPTION_KEY secret and backed up. Email-based recovery verifies a one-time code and rotates the key.
- `DEFAULT_MONTHLY_LIMIT` sets the default monthly page allowance (default 1,000).
- `DATABASE_PATH` sets the SQLite database file location. Production deployments must use persistent storage and backups.

Example: create a customer key (run only from a trusted administrator environment):

```bash
curl -X POST https://YOUR_API_HOST/v1/admin/api-keys \
  -H "Content-Type: application/json" \
  -H "X-Admin-Key: $API_ADMIN_KEY" \
  -H "X-Admin-Actor: Your Name" \
  -d '{"label":"Acme Books","monthly_limit":1000}'
```

Open `/dashboard` on the deployed service to use the lightweight developer dashboard. It does not save API keys in browser storage.

## Render deployment notes

Step-by-step staging instructions are in `RENDER_STAGING.md`. Every configuration variable is listed in `.env.example`. Administrator operations (customer review, access holds, billing events, audit log) are documented in `ADMIN_GUIDE.md`; backups in `BACKUP_RUNBOOK.md`; the security review in `SECURITY_REVIEW.md`; corrected Stripe plan wording in `STRIPE_PLAN_DESCRIPTIONS.md`; and launch recommendations in `COMMERCIAL_LAUNCH_PLAN.md`.

The included Blueprint config uses a paid always-on service and a persistent disk because customer keys and usage records must survive restarts. Before creating the Blueprint, review Render's current service and disk charges. Set the secret `API_ADMIN_KEY` and a comma-separated `CORS_ORIGINS` value in Render's environment settings. Never commit secrets to GitHub.

## Stripe subscription billing

Stripe Checkout is designed for public customer signup. New customers do not need an API key before choosing a plan.

- `POST /v1/billing/checkout` — public endpoint accepting a plan and email, then returning a hosted Stripe Checkout URL.
- `POST /v1/billing/portal` — creates a Stripe Customer Portal session for an active API key linked to a Stripe customer.
- `POST /v1/billing/recovery/request` — sends a short-lived verification code to the email on an eligible Stripe customer account.
- `POST /v1/billing/recovery/confirm` — verifies the one-time code, rotates the API key in place, and emails the replacement. If the email provider fails, retry with the same code to deliver the same encrypted pending key without rotating again.
- `POST /v1/keys/rotate` and `POST /v1/keys/revoke` — rotate or revoke the currently authenticated key.
- `POST /v1/billing/webhook` — verifies Stripe signatures, deduplicates events, ignores older subscription events, maps current Stripe Price IDs to plan quotas, applies a configurable payment-failure grace period, suspends access on refunds/disputes and paused subscriptions, and emails newly provisioned keys on successful checkout.

Checkout is disabled unless the API-key encryption key and email provider are configured. The signed Stripe webhook is the sole key-delivery path; the dashboard does not receive a Checkout session ID or claim token. The API key hash is used for authentication; a separately encrypted copy is retained so webhook retries can safely deliver the same key. Keep the encryption key backed up and secret.

Planned subscription tiers (confirm the matching Stripe Sandbox products and prices before launch):
- Starter: $19/month, 1,000 pages.
- Professional: $49/month, 5,000 pages.
- Business: $149/month, 20,000 pages.

Required environment variables:
- `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` (keep these only in Render secret settings).
- `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_PROFESSIONAL`, `STRIPE_PRICE_BUSINESS`.
- `CHECKOUT_SUCCESS_URL`, `CHECKOUT_CANCEL_URL`, `CUSTOMER_PORTAL_RETURN_URL`.
- `API_KEY_ENCRYPTION_KEY`: a Fernet key. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`; store only in Render secret settings and keep a secure backup.
- `RESEND_API_KEY` and `FROM_EMAIL`: a Resend API key and verified sender address.
- `CHECKOUT_RATE_LIMIT` (default 5 requests/hour per client IP), `CLAIM_RATE_LIMIT` (default 10 requests/minute per client IP), and `PAYMENT_GRACE_HOURS` (default 72).
- `RECOVERY_REQUEST_RATE_LIMIT` and `RECOVERY_CONFIRM_RATE_LIMIT` can override the default per-IP recovery throttles.
- Optional page quotas: `PLAN_STARTER_MONTHLY_LIMIT` (1,000), `PLAN_PROFESSIONAL_MONTHLY_LIMIT` (5,000), `PLAN_BUSINESS_MONTHLY_LIMIT` (20,000).

Use Sandbox API keys and Sandbox Price IDs together for testing. Never put Stripe secrets in GitHub. Configure a webhook endpoint at `/v1/billing/webhook` for subscription update/deletion/pause/resume, invoice payment failed/paid, `charge.refunded`, and `charge.dispute.created`/`updated`/`closed` events before testing subscription lifecycle. Refunds suspend access; partial refunds and disputes require manual review before access can be restored. Configure Resend with a verified sender domain before enabling Checkout. Checkout key email delivery depends on the webhook and will retry on email-provider failure. Stripe Tax remains disabled until the company determines its registration and collection obligations.

Checkout remains disabled until the Resend sender, encryption key, Stripe secrets, and webhook endpoint are configured and tested. No Render deployment or live Stripe test has been performed. Draft legal documents are in `TERMS_DRAFT.md` and `PRIVACY_DRAFT.md`; they are not approved for publication and contain placeholders.

### Bank statements (switched off by default)

Set `BANK_STATEMENTS=on` to show **Bank statements** in the website menu. A customer uploads a
statement PDF; RAMVORA lists every transaction (date, description, money out, money in, balance),
checks opening balance + money in − money out against the closing balance, flags rows that disagree
with the running balance, and lets the customer correct rows before downloading a spreadsheet (CSV),
a QuickBooks Online bank upload (CSV) or a QuickBooks Desktop import (IIF: cheques and deposits, or
card charges and refunds). Free tools only (PDF text, Tesseract for scanned pages). Pages are counted
like invoice pages, and a file with no transactions is not charged.

What is read is saved (`app/statement_store.py`, table `bank_statements`, schema v11): encrypted with
`RESULTS_ENCRYPTION_KEY`, deleted after `RESULTS_RETENTION_DAYS` (90), with the account, or by the
customer. The PDF itself is not kept. Corrections on the review screen are saved automatically.
Statements go in the same folders as invoices. Each folder has a type, chosen when it is made and
changeable later: invoices and statements (every existing folder), invoices only, or statements only,
so customers can keep them together per client or apart. A type change is refused while the folder
holds something the new type would not allow. **Export this folder** downloads every statement in a
folder as one ZIP (a file per statement for Excel, QuickBooks Online or Desktop, plus one combined
spreadsheet for Excel); Invoice history has the same button for invoices (CSV, line items or JSON).
With `BANK_STATEMENTS` off, folders behave exactly as before.

Every transaction gets a **suggested category** (`app/transaction_categories.py`): the invoice tax
categories (Schedule C expense lines) plus bank fees, interest paid, wages, and money that is not an
expense (income, interest earned, refunds, transfers between your own accounts, owner draws and
contributions, loans). Rules only, no AI; unsure ones are marked for the customer to check and nothing
is guessed. A change is remembered for that payee in that folder (a keyed hash of the cleaned-up
description in `supplier_categories`, namespace `t:`) and rows with the same payee follow. The
spreadsheet gets Category and Schedule C line columns; QuickBooks Desktop can book each transaction to
its category's account (`use_categories`, off unless asked; the website ticks it by default), while
transfers, loans, refunds and uncategorised rows keep the money out / money in accounts. The QuickBooks
Online bank upload is unchanged (QuickBooks Online categorises on its review screen).
