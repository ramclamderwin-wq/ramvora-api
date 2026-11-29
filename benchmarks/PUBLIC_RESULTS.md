# Public dataset evaluation (licence-checked, no customer data)

Updated 2026-11-29 after the standalone "smart reader" upgrade (no external AI).

## Before → after (same documents, same scoring)

| Dataset / field | Before | After |
|---|---|---|
| Katana invoices: supplier name | 0/13 | **13/13** |
| Katana invoices: invoice date | 8/13 (rest flagged) | **13/13** (US month-first, ambiguous dates still flagged) |
| Katana invoices: invoice number, subtotal, tax, total | 13/13 | 13/13 |
| Katana invoices: line items matched | 0/45 | **45/45** |
| CORD receipt photos: subtotal / total | 3/11, 3/15 | 3/11, 3/15 (unchanged; tilted, faded photos remain weak and are always flagged) |
| Synthetic benchmark (100 docs): PDFs fully correct / images fully correct | 66/66, 29/34 | 66/66, 29/34 (no regressions) |

What changed (all in this repository, all rule-based):

- `app/layout.py`: reads word **positions** so side-by-side blocks (Seller / Client) are read per
  column, wrapped table descriptions are joined to their row, and tilted photo lines stay together.
- `app/commercial_invoice.py`: finds the quantity × unit price = line total triple anywhere in a row;
  reads space-grouped thousands ("1 355,05") inside table columns.
- `app/extraction.py`: a bare "$" reads as USD and an ambiguous numeric date such as 05/11/2021 reads
  month-first (US). Both are **always flagged for review** and can be changed with the
  `DOLLAR_SIGN_CURRENCY` and `AMBIGUOUS_DATE_ORDER` settings (empty = do not infer).

Katana is synthetic; CORD is real but Indonesian receipts. Neither is a substitute for a labelled set
of real US customer invoices.

---

Same extraction code as the API (in-process). All inputs are **images** (OCR path).


## CORD v2 receipts (real, Indonesia, IDR) (15 documents)

| Field | Correct | Wrong, flagged for review | Wrong, not flagged |
|---|---|---|---|
| subtotal | 3/11 (27%) | 8 | 0 |
| total | 3/15 (20%) | 12 | 0 |

Line items: 28 in labels, 0 returned (receipt rows are not matched individually).
Median time per document: 0.4 s

Misses (first 12):

| Document | Field | Expected | Got |
|---|---|---|---|
| cord_test_000 | subtotal | 60000 | 0.00 |
| cord_test_000 | total | 60000 | None |
| cord_test_001 | total | 91000 | 31000.00 |
| cord_test_002 | subtotal | 28000 | None |
| cord_test_002 | total | 28000 | None |
| cord_test_003 | total | 11000 | None |
| cord_test_004 | subtotal | 194000 | None |
| cord_test_004 | total | 174600 | None |
| cord_test_005 | subtotal | 28182 | None |
| cord_test_007 | subtotal | 100909 | None |
| cord_test_007 | total | 111000 | None |
| cord_test_008 | subtotal | 45455 | None |

## FATURA invoices (synthetic, 50 templates) (12 documents)

- Not scored (no ready-made labels). A total was found on 9/12; flagged for review: 12/12.

## Katana invoices (synthetic, US-style) (13 documents)

| Field | Correct | Wrong, flagged for review | Wrong, not flagged |
|---|---|---|---|
| invoice_number | 13/13 (100%) | 0 | 0 |
| invoice_date | 13/13 (100%) | 0 | 0 |
| supplier | 13/13 (100%) | 0 | 0 |
| subtotal | 13/13 (100%) | 0 | 0 |
| tax | 13/13 (100%) | 0 | 0 |
| total | 13/13 (100%) | 0 | 0 |

Line items: 45 in labels, 45 returned, 45 matched by line total.
Median time per document: 0.9 s

Misses (first 12):

| Document | Field | Expected | Got |
|---|---|---|---|

