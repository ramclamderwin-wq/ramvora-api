# Public dataset evaluation (licence-checked, no customer data)

Updated 2026-11-29. Two standalone upgrades (no external AI): the "smart reader" (layout) and
"photo rescue + receipt rules".

## Before → after (same documents, same scoring)

| Dataset / field | Original | After smart reader | After photo rescue (now) |
|---|---|---|---|
| Katana invoices: supplier name | 0/13 | 13/13 | **13/13** |
| Katana invoices: invoice date | 8/13 | 13/13 | **13/13** |
| Katana invoices: number, subtotal, tax, total | 13/13 | 13/13 | **13/13** |
| Katana invoices: line items matched | 0/45 | 45/45 | **45/45** |
| CORD receipt photos: total | 3/15 | 3/15 | **8/15** |
| CORD receipt photos: subtotal | 3/11 | 3/11 | **7/11** |
| Synthetic (100 docs): scans fully correct | 29/34 | 29/34 | **33/34** |
| Synthetic: PDFs fully correct | 66/66 | 66/66 | **66/66** |
| Wrong answers NOT flagged for review (all sets) | 4 (synthetic) | 4 (synthetic) | **0** |

What changed (all rule-based, in this repository):

- `app/layout.py`: reads word **positions**: side-by-side blocks per column, wrapped table rows
  joined, the OCR engine's own line grouping for tilted photos.
- `app/photo.py`: when the first OCR reading of a photo does not add up, re-reads it with cleaned-up
  versions (even out shadows, remove red stamps, enlarge) and keeps the most **self-consistent**
  reading (subtotal + tax = total, cash − change = total, versions agreeing). Clean documents skip it.
  Set `PHOTO_RESCUE=false` to disable.
- `app/extraction.py`: lenient receipt labels ("SUBTTL", "Tota!") as a flagged fallback; item counts
  on a total line are skipped; "Tax?"/"No?" OCR slips accepted; a printed "Currency:" line beats OCR
  symbols; company endings ("sL" → "SL") restored; invoice numbers with 1/I or 0/O confusions flagged.
  A bare "$" → USD and ambiguous dates → month-first, both always flagged.
- `app/commercial_invoice.py`: quantity × price = total found in any column order; space-grouped
  thousands ("1 355,05") inside table columns.

Limits: receipt photos take longer (median 3.5 s vs 0.4 s) because of the extra passes; 7/15 receipt
totals are still wrong (very faint, crumpled or tiny receipts) and all of them are flagged. Katana is
synthetic and CORD is Indonesian; neither replaces a labelled set of real US customer invoices.

---


## CORD v2 receipts (real, Indonesia, IDR) (15 documents)

| Field | Correct | Wrong, flagged for review | Wrong, not flagged |
|---|---|---|---|
| subtotal | 7/11 (64%) | 4 | 0 |
| total | 8/15 (53%) | 7 | 0 |

Line items: 28 in labels, 0 returned (receipt rows are not matched individually).
Median time per document: 3.6 s

Misses (first 12):

| Document | Field | Expected | Got |
|---|---|---|---|
| cord_test_000 | subtotal | 60000 | 0.00 |
| cord_test_001 | total | 91000 | 31000.00 |
| cord_test_004 | subtotal | 194000 | None |
| cord_test_004 | total | 174600 | None |
| cord_test_007 | subtotal | 100909 | None |
| cord_test_007 | total | 111000 | 114000.00 |
| cord_test_009 | total | None | None |
| cord_test_011 | total | 230000 | None |
| cord_test_012 | total | 120000 | 20000.00 |
| cord_test_013 | subtotal | 4663646636 | None |
| cord_test_013 | total | 51300 | 4.00 |

## FATURA invoices (synthetic, 50 templates) (12 documents)

- Not scored (no ready-made labels). A total was found on 10/12; flagged for review: 12/12.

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

