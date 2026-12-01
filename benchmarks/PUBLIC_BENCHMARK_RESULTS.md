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
