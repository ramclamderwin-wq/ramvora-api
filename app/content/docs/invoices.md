# RAMVORA Invoices

Turn invoices into structured data: supplier, invoice number, date, currency, subtotal,
tax, discount, shipping, total and line items. Works on text PDFs, scanned PDFs, phone
photos (PNG, JPG, WEBP, TIFF, BMP) and pasted text.

Scopes: `invoices:write` to extract, `invoices:read` to read usage.

# Quick start

```bash
curl -X POST https://ramvora-api-zxug.onrender.com/v1/invoices/extract-file \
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
- RAMVORA never invents values. A bare `$` is read as USD and a date like 05/11/2021 is read
  month-first (US), and both are always flagged for review.

# Line items (beta)

The commercial-invoice endpoints add `seller`, `buyer`, `incoterm` and a `line_items` list
(`description`, `quantity`, `unit_of_measure`, `unit_price`, `line_total`, `sku`,
`hs_code_as_printed`, `country_of_origin`). Each row is checked: quantity x unit price must
equal the line total, or the row is flagged. HS codes are copied only when printed; RAMVORA
does not classify goods. At most 500 line items are returned per document.

# Limits

| Limit | Value |
|---|---|
| Upload size | 15 MB |
| PDF pages | 20 per file |
| Scanned (image) pages per PDF | 5 |
| Pasted text | 200,000 characters |
| Billing unit | 1 page per PDF page, image or text request |

Hard photos (shadows, stamps, small text) get extra reading passes and can take a few
seconds longer.
