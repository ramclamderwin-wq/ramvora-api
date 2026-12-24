# RAMVORA Invoices

Turn invoices into structured data: supplier, invoice number, date, currency, subtotal,
tax, discount, shipping, insurance, total and line items. Works on text PDFs, scanned PDFs, phone
photos (PNG, JPG, HEIC from iPhone, WEBP, TIFF, BMP) and pasted text.

Scopes: `invoices:write` to extract, `invoices:read` to read usage.

# Quick start

```bash
curl -X POST https://ramvora.io/v1/invoices/extract-file \
  -H "Authorization: Bearer $RAMVORA_KEY" \
  -F "file=@invoice.pdf"
```

# Endpoints

| Method | Path | What it does |
|---|---|---|
| POST | `/v1/invoices/extract-text` | Header fields from pasted text (1 page) |
| POST | `/v1/invoices/extract-file` | Header fields from a PDF or image (billed per page) |
| POST | `/v1/invoices/commercial-invoice/extract-text` | **Beta:** seller, buyer, trade terms and line items from text |
| POST | `/v1/invoices/commercial-invoice/extract-file` | **Beta:** the same from a PDF or image |
| GET | `/v1/invoices/usage` | Pages used this billing period |

> The original paths `/v1/extract-text`, `/v1/extract-file`, `/v1/extract-pdf` and
> `/v1/commercial-invoice/...` still work exactly as before. New integrations should use the
> `/v1/invoices/...` paths.

# What you get back

```json
{
  "fields": {
    "supplier_name": "Acme Supplies LLC",
    "invoice_number": "INV-1001",
    "invoice_date": "2026-03-15",
    "currency": "USD",
    "subtotal": "100.00",
    "tax": "8.25",
    "discount": null,
    "shipping": null,
    "insurance": null,
    "total": "108.25"
  },
  "fields_needing_review": [],
  "warnings": [],
  "review_required": true,
  "source": {"type": "pdf", "filename": "invoice.pdf", "ocr_used": false, "pages": 1}
}
```

- Amounts are strings with two decimals, so no precision is lost.
- Dates are ISO `YYYY-MM-DD`.
- `fields_needing_review` lists anything missing, guessed or inconsistent, for example when
  subtotal + tax does not equal total. `warnings` explains why in plain language.
- RAMVORA never invents values. A bare `$` is read as USD; it is flagged for review unless the
  invoice shows a US address (state + ZIP, or "USA") and no other dollar country. A date like
  05/11/2021 is read month-first (US) and always flagged.
- The tax is checked against the rate printed next to it (e.g. "VAT 15%"); a mismatch is flagged.
- Credit notes are labelled `credit_note`; they are flagged only when the total cannot be checked
  or does not add up.

# Several invoices in one PDF

If a PDF holds more than one invoice (for example a stack scanned together), each invoice is
read on its own. A new invoice starts on a page with a different invoice or credit-note
number; pages marked "continued" or "Page 2 of 3", and pages with the same number, stay with
the invoice before them, so multi-page invoices are not split.

Till receipts (fuel stops, shops) photographed or scanned one per page are each read as their
own document, even when no invoice number can be read: once a receipt has shown its total,
the next page starts a new one. If one scanned page takes too long to read, only that page
is marked unreadable (and not charged); the other pages are still returned.

```json
{
  "fields": { "invoice_number": "IN0096554", "total": "31798.39", "...": "..." },
  "multiple_invoices_detected": true,
  "invoice_count": 2,
  "invoices": [
    { "index": 1, "page_start": 1, "page_end": 1, "pages": 1, "status": "ok", "fields": { "...": "..." } },
    { "index": 2, "page_start": 2, "page_end": 2, "pages": 1, "status": "ok", "fields": { "...": "..." } }
  ],
  "review_required": true
}
```

- The top-level fields are those of the first invoice, so existing integrations keep
  working. Read `invoices` to get all of them. Single-invoice files are unchanged (these
  keys are not added).
- If the signals disagree (for example the same invoice number on two pages with different
  totals), the file is not split: `multiple_invoices_detected` is `true`, `invoice_split` is
  `"uncertain"`, and a warning asks a person to check it.
- Billing: each page is counted once, whether or not the file is split. An invoice that
  cannot be read has `"status": "unreadable"` with the page range in `error`, and its pages
  are not charged. Page limits and the reading time limit apply to the whole file.

# Suggested US tax category

Every result includes a `tax_category`: a suggested category from the IRS Schedule C expense
lines, for example `{"category": "car_truck", "name": "Car & truck (fuel, parking, tolls)",
"schedule_c_line": "9", "status": "suggested", "reason": "...", "disclaimer": "..."}`. Line
items carry their own `tax_category` when a line clearly points elsewhere (for example an office
chair on a stationery invoice).

- `status` is `suggested` (the rules agree), `check` (mixed or weak evidence), `uncategorised`
  (nothing clear; never guessed), `remembered` (this account chose it for this supplier before)
  or `customer_set`.
- Categories: Advertising (8), Car & truck (9), Commissions & fees (10), Contract labor (11),
  Equipment (13), Insurance (15), Legal & professional (17), Office expense (18), Rent of
  vehicles & equipment (20a), Rent of building & space (20b), Repairs & maintenance (21),
  Supplies (22), Taxes & licenses (23), Travel (24a), Meals (24b), Utilities (25), Software &
  subscriptions (27b, Other expenses), Inventory / goods for resale (Part III), Uncategorised.
- Rules only: supplier name and line descriptions. No AI and no extra cost per page.
- **Suggested category, not tax advice. Confirm with your tax professional.**

# Folders (website)

On the website you can keep invoices for different people or businesses apart, for example
one folder per client if you do the books for several of them.

- **Upload into a folder:** pick it under "Save to folder" on the Upload page (or choose
  "+ New folder…"). Every file you upload stays in that folder until you change it.
- **See one folder:** click the folder's button at the top of Invoice history. "Unfiled"
  shows invoices that are in no folder.
- **Move invoices:** tick them in Invoice history and choose "Move to folder…", or change
  the folder on an invoice's own page. Invoices that came from the same PDF move together.
- **Rename or delete:** "Manage folders" in Invoice history. Deleting a folder never deletes
  invoices; they move to Unfiled.
- **Exports** have a `folder` column at the end. To export one client, open their folder,
  select the invoices and export.
- **Tax categories:** a category you choose for a supplier is remembered inside that folder
  only, so two clients can book the same supplier differently.
- Folder names are stored encrypted, like your results. Up to 200 folders per account.

The API does not use folders; API results are unchanged.

# Exports (website)

From Invoice history, tick the invoices you want and choose a download:

- **CSV** (one row per invoice) and **Line items CSV** (one row per line), for Excel or Google Sheets.
- **JSON**, the same data the API returns.
- **QuickBooks**: an IIF file for QuickBooks Desktop, or a CSV for QuickBooks Online. Choose
  "bills" (not paid yet) or "paid" (receipts already paid). RAMVORA does not connect to
  QuickBooks; you import the file yourself.
- **AppFolio (beta)**: a bill upload file, one bill per row (payee, property, unit, bill date,
  due date, GL account, amount, reference, description). AppFolio does not publish its bill
  import layout, so this layout is our best guess: compare the columns with the template in
  your AppFolio account before your first import. You type the property once per file, and each
  bill's GL account comes from its tax category (you can rename the accounts).

QuickBooks and AppFolio files include US dollar invoices that have a total and a date; any left
out are listed with the reason.

# Line items (beta)

The commercial-invoice endpoints add `seller`, `buyer`, `incoterm` and a `line_items` list
(`description`, `quantity`, `unit_of_measure`, `unit_price`, `line_total`, `sku`,
`hs_code_as_printed`, `country_of_origin`). Each row is checked: quantity x unit price must
equal the line total, or the row is flagged. HS codes are copied only when printed; RAMVORA
does not classify goods. At most 500 line items are returned per document.

# Large files (read in the background)

A PDF too big to read while you wait (more than 50 pages, more than 15 scanned pages, or more
than 25 MB) can be sent to be read in the background: up to **5,000 pages and 200 MB**.

- **Website:** just upload it the normal way. It moves to the "Large files" list on the Upload
  page with a progress bar, and each invoice appears in your history as soon as it is found.
  You can leave the page; you get an email when the file is finished.
- **API:** send it to `POST /v1/invoices/jobs` (same `file` field as `extract-file`). The answer
  comes at once (`202`) with an `id`; check `GET /v1/invoices/jobs/{id}` for progress and for
  every invoice found so far (`invoices`, same layout as a multi-invoice result).
  `DELETE /v1/invoices/jobs/{id}` stops it. `GET /v1/invoices/jobs` lists your recent files.

```json
{
  "id": "7f0c...", "status": "running", "pages_total": 120, "pages_read": 45,
  "invoices_found": 44, "unreadable": 1, "pages_charged": 44, "estimated_seconds_left": 600,
  "invoices": [
    { "index": 1, "page_start": 1, "page_end": 1, "status": "ok", "fields": { "...": "..." } },
    { "index": 2, "page_start": 2, "page_end": 2, "status": "unreadable",
      "error": "No invoice details could be read on page 2. Not charged." }
  ]
}
```

How it works and what it costs:

- All pages are reserved when the file is accepted, so it never stops halfway for lack of
  pages. If you don't have enough pages left this month, the file is refused before anything
  is read. Pages that can't be read, and pages left after you stop a file, are given back.
- Each page is read on its own, with its own time limit (90 seconds). The file is cut into
  invoices exactly as a normal upload would be; an invoice is saved as soon as the next one
  has clearly started.
- Normal uploads always come first, and several large files take turns, a few pages each.
  Speed depends on the scans: about 7 seconds a scanned page on the current server, so 100
  pages take roughly 12 minutes.
- If the server restarts, the file continues where it stopped.
- The file is stored encrypted while it is being read and deleted when it is finished or
  stopped. On the website, each invoice keeps its own pages as its original (90 days, like
  every saved result). API results are kept 7 days after the file is finished.
- At most 3 large files per account at a time (waiting or being read).

# Limits

| Limit | Value |
|---|---|
| Upload size | 25 MB |
| PDF pages | 50 per file |
| Scanned (image) pages per PDF | 15 (larger files: read in the background) |
| Large files read in the background | 5,000 pages, 200 MB, 3 at a time |
| Pasted text | 200,000 characters |
| Billing unit | 1 page per PDF page, image or text request |

Hard photos (shadows, stamps, small text) get extra reading passes and can take a few
seconds longer. A PDF with several scanned pages gets extra time for each page (20 seconds per
extra page, up to 4 minutes in all). Scanned pages are read at the resolution they were
scanned at, so phone scans (CamScanner and similar) keep their detail.

Receipts: the shop's name is taken from the receipt header, not from the buyer, driver or card
lines; "per gallon" fuel-tax lines are not counted as tax; and the total is checked against the
subtotal plus tax, the item lines and the card payment. A total that cannot be cross-checked,
or a handwritten page, is flagged for review rather than guessed.
