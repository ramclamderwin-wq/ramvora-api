# RAMVORA staging checks: changes up to 2026-12-14

Site: https://ramvora-api-zxug.onrender.com (staging only)
Expected version: `/health` shows `"commit":"0750e6db79c4"` or newer.

## Rules for whoever runs these checks
- Use the **staging site only**. Do not deploy, merge PR #12, or touch production.
- Do **not** change Render environment variables, DNS, Cloudflare, Resend or the R2 backup settings.
- Stripe **test mode only**. Never live mode, real prices or payouts.
- Use a **new test account** and **made-up documents** only (for example `/sample-invoice.pdf`, the repo's `demo/` folder, `tests/statement_samples.py`). Do not upload real customer files.
- Never print or paste API keys, passwords or other secrets in reports.
- Report each check as **PASS**, **FAIL** (with what you saw), or **NOT RUN** (with the reason).

## 0. Basics
1. `GET /health` returns `status: ok` and the expected commit.
2. Opening `/` in a browser shows the website (HTML), not JSON.
3. `GET /` with header `Accept: application/json` still returns JSON (existing integrations rely on it). `GET /?format=json` also returns JSON.
4. No errors in the browser console on the home page, signup and `/app` (one 401 before signing in is normal).

## 1. Sign-up and free plan
5. Home page and signup page say the Free plan has **200 pages** a month (not 20).
6. Sign up with a new test email, verify, and sign in. The header shows "200 of 200 pages left".

## 2. Link previews and docs
7. Home page HTML has `og:title`, `og:description`, `og:image` and `twitter:card` = `summary_large_image`.
8. `GET /og-image.png` returns a 1200×630 PNG.
9. Docs (platform and invoices) show base URL `https://ramvora.io`, with no `onrender.com` in examples.
10. If QuickBooks export is on, the home hero mentions "Export to QuickBooks and AppFolio or CSV".

## 3. Upload page
11. Upload page has a **"Try a sample invoice"** button. Clicking it reads the sample and uses 1 page.
12. The header has a **"Send feedback"** link (mailto support@ramvora.io). On a phone-width screen (under 560px) it is hidden in the header but shown in the side menu above "Sign out".

## 4. Invoice results
13. Open an invoice with a line that needs checking. Click **Check** on the line: it turns green ("✓ Checked") and **the page stays where it was** (it must not jump to the top). Click again to undo.
14. Same for a flagged field ("Mark as checked"), editing a field, changing "This is: bill / invoice I sent", and saving line items: the page keeps its scroll position.
15. **Category fix:** change the invoice's category in the "Category (suggested)" menu. The **line items keep their own categories**. They change only after clicking **"Apply to all lines"**.
16. Upload a multi-invoice PDF (several invoices in one file). In Invoice history and with the **Next** arrow, invoices go in **page order** (page 1, 2, 3 …), and the newest upload is at the top of the list.

## 5. Invoice reading accuracy (made-up test text only)
17. Run `python -m pytest -q tests/test_scanned_tax_invoices.py` locally. All pass. This covers lines with an unreadable price ("2 | Bulb ea yyy) 4,44") and a tax mark read as 7 ("117.327" → 117.32 T).

## 6. Bank statements
18. Read a made-up statement on **Bank statements**. It is saved and opens.
19. **Row Check button:** a highlighted (yellow) row has an amber **Check** button in the **first column**, next to the date. Click it: it turns green, the row loses its highlight, and "X to check" at the top goes down by 1. Reload the page: it is still green. Click again to undo: it is amber again.
20. Editing a value on a highlighted row turns its button green.
21. **"✓ Correct" on categories:** a row with an amber "Please check: … Confirm it." note has a **✓ Correct** button. Click it: the amber goes away and a message says it was confirmed. Rows with the same payee are confirmed too. Reload: it stays confirmed.
22. A row whose category is "Uncategorised" has **no** ✓ Correct button (a category must be chosen from the menu).
23. Downloads (Excel CSV, QuickBooks Online, QuickBooks Desktop IIF) still work after these clicks, and the files contain the values shown.

## 7. AI backup reader (must be OFF)
24. The staging environment has **no** `ANTHROPIC_API_KEY` and no `RAMVORA_AI_ENABLED=true` yet. Only check that these are absent. Do not add them and do not print any values.
25. Upload a made-up invoice whose lines do not add up. It is read normally, with no "AI reader" warning and no `ai_reader` in `extraction_metadata`.
26. Run `python -m pytest -q tests/test_ai_reader.py` locally. All pass (it uses a pretend Claude, so there is no cost and no network).

## 8. Nothing that worked before is broken
27. An existing API key can still call the invoice API (`POST` an invoice with the key). The response has the same fields as before.
28. Invoice history search, folders (create, move, delete folder keeps invoices), exports (CSV, QuickBooks, AppFolio) and the original-file preview still work.
29. Plan & billing page loads. Stripe checkout opens in **test mode** only. Do not complete a live payment.
30. The full test suite passes locally: `timeout 900 python -m pytest -q` (expected: 796 passed or more).
31. GitHub checks for the latest commit on PR #12 are green. **Do not merge PR #12.**

## Report back
A short table: check number, PASS / FAIL / NOT RUN, and one line of notes. Add screenshots for any FAIL.
