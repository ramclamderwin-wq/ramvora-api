# Public benchmark results (Invoice Extraction Benchmark v1)

Source: github.com/DrewKraken/invoice-extraction-benchmark @ 835afa0, 181 synthetic documents (CC BY 4.0, published by
a competing vendor). **Synthetic: not a measure of accuracy on real customer invoices.**

Scoring follows the independent QA report v2: numbers equal at 2 decimals, text case/space-insensitive, supplier
on its first 8 characters, dates exact. Documents are split once by a hash of their id: fixes were developed on
**dev** only; **held-out** was never used to tune and shows whether the fixes generalise.

Re-run: `python scripts/score_public_benchmark.py <benchmark>/corpus/v1 <cache dir> <out.json>`

| Field | dev before | dev after | held-out before | held-out after |
|---|---|---|---|---|
| total | 74.2% | 86.5% | 81.1% | 90.0% |
| subtotal | 73.0% | 80.9% | 81.1% | 84.4% |
| tax | 68.5% | 76.4% | 76.7% | 85.6% |
| invoice_number | 71.6% | 79.5% | 73.0% | 78.7% |
| invoice_date | 13.5% | 86.5% | 22.8% | 90.2% |
| currency | 30.3% | 94.4% | 26.1% | 94.6% |
| supplier_name | 6.7% | 93.3% | 3.3% | 94.6% |

`review_required`: true on 181/181 before (always), 115/181 after; every wrong total is flagged (21/21), and only 1 result with a wrong key field is unflagged (a blurred photo's supplier).

Before = commit 22d95e4 (the build the QA report tested). Remaining misses are mostly severely degraded photos and handwriting.

Independent re-score by the QA tester (addendum 4, own scorer, build 9acbb1f): total 89%, currency 92%, date 89%, supplier 90%, invoice number 80%; the gain held on the held-out half.

## Multi-invoice files (QA addendum 9, 1 Dec 2026)

The benchmark lists only the first invoice of `hard-multiple-invoices-2` and `-3`, so before
this change those two files scored as correct although 1 of 2 and 1 of 3 invoices came back.
The scorer now splits files the way the API does and also checks every invoice against
`benchmarks/multi_invoice_expected.json` (values for invoices 2 and 3 read by hand from each
page's own text).

| | Before | After |
|---|---|---|
| Invoices returned from the two multi-invoice files | 2 of 5 (no warning on the 3-invoice file) | **5 of 5**, every field correct |
| Main table (181 documents, first invoice per file) | total 88.3%, subtotal 82.7%, tax 82.7%, number 79.1%, date 89.0%, currency 94.5%, supplier 93.9% | **identical** |
| Files flagged for review | 116/181 | 117/181 (the 3-invoice file is now flagged) |
| Multi-page invoices (10 files), totals | 10/10 | 10/10 (none split) |
| FATURA reviewer instances (200 images), total | 94% | 94% (images are never split) |

## Launch checklist item 4: known accuracy gaps (2 Dec 2026, commits 8fced63, 0cbd418)

Rules written from invoice logic and tuned on the dev half only; held-out reported separately.

| Change | Result |
|---|---|
| 4a Tax checked against the printed rate ("VAT 15%") | hard-wrong-vat-amount (held-out) and hard-lines-vs-subtotal (dev) now flagged. Skips partial VAT ("on fees"), withholding, VAT-inclusive prices and several rates. Known false alarm: one FATURA image whose rate was misread (3.13% read as 9.13%) |
| 4b Dual-currency subtotal converted at the printed exchange rate | 3 of 4 dual-currency files now consistent; currency-dual-usd-zar-3 (held-out; VAT in the other currency) still flagged, not tuned |
| 4c Photos whose header is missing get the shadow-flattening pass | photo-shadow-moderate fully read. OCR re-run, same extraction code: held-out invoice number 78.7 -> 79.8%, date 91.3 -> 93.5%, other fields unchanged (one held-out photo lost its currency). FATURA (reviewer's 200, fresh OCR): total 94 -> 96%, subtotal 87 -> 89%, tax 74 -> 83%, date 87 -> 95%, supplier empty 112 -> 98. Speed unchanged on a 15-image sample |
| 4d Fewer false flags ('$' with a US address and no other dollar country; clear credit notes) | Clean documents flagged: dev 54 -> 29 of 84, held-out 55 -> 37 of 89; should-flag documents missed: dev 1 -> 0, held-out 2 -> 1 (the 3-invoice bundle, which the API flags as a bundle) |

Main table after item 4 (fresh OCR, 181 documents): total 88.8%, subtotal 83.2%, tax 82.7%, invoice number
80.2%, date 91.7%, currency 94.5%, supplier 94.5%.
