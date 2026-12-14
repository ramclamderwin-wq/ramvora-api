# RAMVORA: what was done on December 14, 2026 (for audit)

Prepared for Derwin (Divine Group Holdings LLC). This lists every change made today, why, how each one was checked, what is live, and what is still open. No keys, passwords or customer names are in this report.

## Summary

| Item | Status |
|---|---|
| **Live on ramvora.io** | commit **60b1ab4**, deployed today with your approval and checked live |
| **Pushed but NOT live yet** | commits **15eaa47** (checklist only) and **b8c8fdc** (two small fixes from the Claude in Chrome check). Waiting for your yes to deploy. |
| **Pull request #12** | still **unmerged**. Nothing was merged into main. |
| **Automated tests** | **828 passed, 0 failed** (full suite, run locally on b8c8fdc) |
| **GitHub test runs (CI)** | passed for 4463c49, 937e751, 199750e, 60b1ab4 and 15eaa47; b8c8fdc not reported yet when this was written |
| **Prices and plan limits** | **unchanged**: Free $0 / 200 pages, Starter $19 / 1,000, Professional $49 / 5,000, Business $149 / 20,000 |
| **Not touched** | live Stripe, real prices, payouts, DNS, Cloudflare, Resend settings, R2 backup settings, production secrets, Render environment variables, customer data |

## Commits made today (branch fix/production-readiness-p0-final)

| Commit | Time (UTC) | What it contains | Live? |
|---|---|---|---|
| 4463c49 | 17:34 | Public sample page, plan shown at signup, one sign-in path, docs "Get an API key" steps, coming-soon products marked preview | Yes |
| 937e751 | 17:47 | Bank statements on the public site, real Terms and Privacy pages, sample bank statement | Yes |
| 199750e | 17:52 | Bank statements API endpoint, documented | Yes |
| 60b1ab4 | 17:56 | Legal pages checked against the handoff drafts and the real system; request logs no longer keep search words | Yes |
| 15eaa47 | 18:03 | Claude in Chrome checklist (PDF and text). No website code. | No (does not change the website) |
| b8c8fdc | 18:09 | Green "Totals check out" line; clearer shared-allowance wording on pricing | **No: waiting for your yes** |

In total, 18 files changed: 1,302 lines added, 30 removed.

---

## 1. The readiness list (7 items)

### Item 1: bank statements across the site
**What changed**
- Home page heading is now "Invoices and bank statements, read for you." with a **RAMVORA Bank Statements** product card.
- Products menu: Bank statements link added after Invoices.
- New page **/bank-statements**: what you get, the balance checks, a privacy section, the plans, and a "For developers" box.
- Pricing page: note that invoice pages and bank statement pages come out of the same allowance.
- New docs page **/docs/bank-statements**, added to the docs menu.
- Everything about statements is hidden automatically if the bank statement reader is switched off (BANK_STATEMENTS setting).

**How it was checked**
- Automated tests check each page both with statements on and with them off.
- The live site was checked after deploy.
- Claude in Chrome checks 1–6, 11–12 and 14–15 all PASSED.

### Item 1b: the bank statement API endpoint (your extra request)
You found no bank-statement endpoint among the 28 in the API reference. There is one now.

**What changed**
- New endpoint **POST /v1/statements/extract-file**. It uses the existing invoice API keys, so no new keys are needed.
- It accepts PDF only:
  - a file that is not a PDF gets error 415;
  - an empty file gets error 400;
  - the normal size limit applies.
- Pages are reserved from the same monthly allowance as invoices. If no transactions are found, the pages are given back and the answer is error 422 no_transactions.
- Nothing is stored: the file is read in memory, the answer is sent back, and the answer says `stored: false`.
- Statements are never sent to AI.
- Documented with a curl example, an example answer, field notes and a table of errors.
- It appears in the API reference under "RAMVORA Bank Statements". The live API reference now lists 26 paths.

**How it was checked**
- 11 automated tests, including one that checks the example in the docs matches what the reader really returns. That test caught a mistake in my first example ("office_supplies" should have been "office_expense"), and I fixed it.
- Live: calling the endpoint without a key returns 401, as it should.
- **Not yet tested live with a real key.** That needs your key and a made-up file.

### Item 2: real Terms and Privacy pages
**What changed**
- **/legal/terms** and **/legal/privacy** are now full pages instead of placeholders.
- They combine my first drafts with the clauses from your handoff drafts (December 14 PDF).

**Terms include:**
- age 18 or older;
- rules for using the API;
- refunds: where the law requires it; if we shut down, the unused part; duplicate or mistaken charges in full. Customers ask within 30 days of the charge;
- no building a competing service;
- intellectual property and feedback;
- download your data before deleting it;
- Wyoming law, with a small-claims carve-out;
- 30 days' notice of changes.

**Privacy includes:**
- a bank statements section;
- API documents are read in memory, except the background endpoint, where the file is deleted after reading and results are kept 7 days;
- what the logs hold (time, path, status, IP address; no search words);
- a table of how long each kind of data is kept (backups are made daily and kept at most 90 days);
- security, your rights, hosting in Oregon (USA), and no children under 18;
- documents are not used to train AI.

**Filled in from the real system, not typed by hand:**
- **Plans:** from the same plan table the website and checkout use.
- **Support email:** from the system settings.
- **Outside service providers:** Render, Stripe, Resend and Cloudflare are always listed. Sentry is listed because it is switched on. Anthropic would be listed only if the AI reader were switched on (it is off).

**How it was checked**
- Automated tests check the required clauses.
- Live check after deploy.
- Claude in Chrome checks 18–20 PASSED.

### Item 3: no-account demo with a sample statement
**What changed**
- **/sample** shows a made-up invoice and a made-up bank statement next to what RAMVORA really read from them. It needs no account.
- The sample statement was made by the real reader, not typed in by hand.
- It shows the balance sum and "✓ Totals check out."
- The PDF downloads at /sample-bank-statement.pdf. The bank name is "Demo Sample Bank (made-up example)", so it cannot be mistaken for a real bank.

**How it was checked**
- Automated tests.
- Claude in Chrome checks 7, 9 and 10 PASSED.
- Check 8 FAILED only because the line was grey instead of green. That is fixed in b8c8fdc, which is not live yet (see section 4).

### Item 4: one account flow
**What changed**
- The footer links to Sign in instead of the old API-key-only dashboard.
- The old page now points account customers to sign in. Old API keys still work there.
- The docs explain how to get a key: sign in, open Developer API, create a key.

**How it was checked:** automated tests, and the live pages load correctly.

### Item 5: plan shown at signup
**What changed:** /signup?plan=starter says "You chose Starter: $19/month (1,000 pages a month, USD, cancel any time)" and explains the two steps to payment.

**How it was checked:** automated tests; Claude in Chrome checks 21 and 22 PASSED.

**Still to check:** that the Stripe payment page shows $19.00. The Stripe test account has no prices set up, so I could not check this from here.

### Item 6: Price Watch marked as preview
**What changed:** the Price Watch docs show a "Preview: not available yet… coming soon" banner.

**How it was checked:** automated tests; Claude in Chrome check 17 PASSED.

### Item 7: one pricing table
**What changed:** every price on the website, in the Terms and at checkout comes from one plan table. The old "2,000 pages" and "$0.05" versions are not in the code or on the live site.

**How it was checked:** an automated test compares all places; Claude in Chrome checks 11 and 13 PASSED.

---

## 2. Privacy and logging audit (from your handoff PDF)
You asked me to check that what the legal pages promise matches what the system really does. Results:

| Promise | What I found | Action |
|---|---|---|
| API documents are not stored | True for the normal endpoints. **Not true** for the background endpoint (/v1/invoices/jobs): it keeps the file encrypted while reading, then deletes it, and keeps results encrypted for 7 days. | Terms and Privacy now say this accurately. |
| Web uploads are encrypted and kept 90 days | True: encrypted, deleted after 90 days. | No change needed. |
| No AI training | True. The AI reader is off. Statements are never sent to AI. | No change needed. |
| Logs hold no document contents | True: the live Render logs from the last 7 days held no document contents and no errors. **But** they held IP addresses and search words typed in the web app (?q=…). | The website now drops search words from its logs (tested). Privacy now mentions IP addresses. |
| Error monitoring | **Correction:** I first told you Sentry was off. It is **on**. | Sentry is listed as a service provider. |

## 3. Deploy to ramvora.io
- Deployed 60b1ab4 after you approved that exact deploy.
- **Live checks afterwards** (/health showed 60b1ab4dcf5b):
  - all new pages return 200;
  - the home page mentions statements, and the sample shows "Totals check out";
  - Terms show the refunds section and Wyoming law;
  - Privacy shows the background-endpoint line, the no-AI line and Sentry;
  - signup shows "You chose Starter";
  - the Price Watch preview banner is there;
  - there is no "2,000 pages" anywhere;
  - the API reference has the statements endpoint;
  - a call without a key returns 401.

## 4. Claude in Chrome check and the fixes after it
- I made a 24-step checklist (chrome-check/CLAUDE_IN_CHROME_LIVE_CHECK_2026-12-14.pdf). Before sending it, I checked every item against the live site.
- **Result from Claude in Chrome:** 21 PASS, 1 FAIL, 1 NOT RUN, 1 note. (Its summary line said "2 NOT RUN", but only one check was marked NOT RUN.)

| Finding | Fix (commit b8c8fdc, not live yet) | How it was checked |
|---|---|---|
| Check 8: "✓ Totals check out" was grey | It is now green, or amber if a statement ever doesn't add up | New test; a test copy of the site showed colour rgb(19,122,75) (green); checked in a screenshot |
| Note: pricing said "Each product has its own allowance" next to "statements share the invoice allowance" | While statements are on, it now says "Invoices and bank statements share one page allowance: one statement page counts as one invoice page." The developer docs say the same. | New test covers statements on and off |
| Check 23: phone size NOT RUN (its window would not shrink) | No fix needed | I ran it on a test copy at 390 px wide: home, /bank-statements, /sample, /legal/privacy and /pricing have no sideways scrolling and no page errors |
| Note: your upload box was set to folder "test 3", BZD, "Invoices I sent" | Not a bug: the app remembers your last choices | Check these before your next real upload |

---

## 5. Still open: needs you, or a lawyer

1. **Deploy b8c8fdc** (green line and allowance wording): waiting for your yes.
2. **Stripe checkout amount:** open Starter checkout and confirm it shows **$19.00/month**. Do not pay.
3. **Live API test of the statements endpoint:** needs your API key and a made-up statement PDF. The key must not be shared in chat.
4. **Registered business address:** not in the system, so the legal pages do not show one. You need to give it.
5. **Court county in Wyoming:** to be chosen.
6. **Outage credit:** left out of the Terms. Your decision whether to offer one.
7. **Lawyer review:** liability limits, refunds, governing law, arbitration (none added), and US state privacy laws (CCPA) and GDPR if you serve EU customers.
8. **"Last updated" date** on the legal pages is December 14, 2026. Change it if the lawyer edits them.
9. **AI reader (still off):** before switching it on, check Anthropic's data-retention terms, then add the key as a Render secret.
10. **Merging PR #12:** only when you separately approve it.

## 6. Where to look in the code

| Area | Files |
|---|---|
| Public pages, legal pages, sample | app/site.py |
| Legal text | app/content/legal/terms.md, app/content/legal/privacy.md |
| Statements docs | app/content/docs/bank-statements.md, app/content/docs/platform.md |
| Statements API | app/products/statements_api.py (plus small changes in app/main.py and app/products/__init__.py) |
| Log filter (drops search words) | app/main.py |
| Sample files | app/static/sample-bank-statement.pdf / .png, app/static/sample-invoice.png |
| Tests | tests/test_readiness_site.py (15), tests/test_statements_api.py (11), tests/test_launch_fixes.py |
