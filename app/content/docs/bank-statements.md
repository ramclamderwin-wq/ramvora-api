# RAMVORA Bank Statements

Send a bank or credit card statement PDF, in the RAMVORA web app or through the API, and get every transaction back as a clean, checked list.

Bank statements use your RAMVORA account, the same API key and the same monthly pages as [RAMVORA Invoices](/docs/invoices). Each statement page counts as one page.

# How to read a statement

1. [Create a free account](/signup) (no card needed) and sign in.
2. Open **Bank statements** and upload the statement PDF. The PDF your bank emails or lets you download works best; scanned statements are read too, less reliably.
3. Check the highlighted rows, fix anything that is wrong, and download the file you need.

Want to see the result first? Look at the [sample statement and its result](/sample#statement).

# Read a statement with the API

`POST /v1/statements/extract-file` with the PDF as multipart form field `file`. Your key needs the `invoices:write` scope, which every account key has.

```bash
curl -X POST https://ramvora.io/v1/statements/extract-file \
  -H "Authorization: Bearer $RAMVORA_KEY" \
  -F "file=@statement.pdf"
```

Response (shortened, from the [sample statement](/sample-bank-statement.pdf)):

```json
{
  "document_type": "bank_statement",
  "currency": "USD",
  "opening_balance": "2400.00",
  "closing_balance": "4473.25",
  "total_money_in": "4501.25",
  "total_money_out": "2428.00",
  "transaction_count": 7,
  "flagged_count": 0,
  "check": {"balance_matches": true, "difference": "0.00"},
  "review_required": false,
  "transactions": [
    {
      "date": "2026-11-02",
      "description": "POS PURCHASE OFFICE SUPPLY CO",
      "money_out": "245.60",
      "money_in": null,
      "balance": "2154.40",
      "needs_review": false,
      "notes": [],
      "category": "office_expense"
    }
  ],
  "source": {"type": "pdf", "filename": "statement.pdf", "pages": 1, "pages_charged": 1, "stored": false}
}
```

- Amounts are strings with two decimals, so no precision is lost. Dates are `YYYY-MM-DD`.
- `needs_review: true` on a row means it did not match the running balance or its direction was unclear; `notes` says why.
- `review_required: true` means at least one row needs checking, or the totals do not reach the closing balance.
- `category` is a suggestion (see the categories in the web app); check it before you book it.
- **Nothing is stored**: the file and the result are processed in memory, like every API upload.

| Error | When |
|---|---|
| `415 unsupported_file` | The file is not a PDF |
| `413 file_too_large` / `413 too_many_pages` | Over the upload or page limit; no pages charged |
| `422 no_transactions` | No transactions found (not a statement, or a layout not supported yet); no pages charged |
| `429 quota_exceeded` | Your monthly pages are used up |
| `503 busy` | Retry after about 15 seconds; no pages charged |

The web app reads longer statements in the background; the API reads up to the same page limits as invoice files. For very long statements, split the PDF.

# What you get

| Column | What it holds |
|---|---|
| Date | The transaction date as printed on the statement |
| Description | The transaction text, including lines that continue below it |
| Money out | Withdrawals, payments and charges |
| Money in | Deposits and credits |
| Balance | The running balance, where the statement shows one |
| Category | A suggested category you can confirm or change |

# How RAMVORA checks the numbers

- **Row by row:** each transaction is checked against the running balance. A row that does not match is highlighted in yellow.
- **Whole statement:** the opening balance plus all money in, minus all money out, must equal the closing balance. If it does not, the statement is marked for review.
- **Nothing is invented.** If RAMVORA is not sure whether an amount is money in or money out, it says so instead of guessing.

Mark a row as checked with **Check** once you have looked at it, and confirm a suggested category with **✓ Correct**.

# Downloads (web app)

| Download | Use it for |
|---|---|
| Spreadsheet (CSV) | Excel, Google Sheets or any accounting tool that imports CSV |
| QuickBooks Online (CSV) | Bank upload in QuickBooks Online |
| QuickBooks Desktop (IIF) | File > Utilities > Import > IIF Files in QuickBooks Desktop |

You can also export every statement in a folder at once as a ZIP.

# Pages and plans

Bank statements are included in every plan. Each statement page counts as one page from the same monthly allowance as invoices. See [pricing](/pricing).

# Privacy

Bank statements are sensitive, so they are handled carefully:

- RAMVORA never asks for your bank log-in and never connects to your bank.
- Statements are read on RAMVORA's own servers and are **never sent to an AI service**.
- Through the API, statements are not stored at all.
- In the web app, results are saved encrypted, visible only to your account, and deleted after 90 days or whenever you delete them.
- Statements are never used for training and never sold.

Full details are in the [Privacy Policy](/legal/privacy).
