# Instructions for Claude in Chrome: check today's RAMVORA website changes (December 14, 2026)

Please check the live RAMVORA website by clicking through it like a customer would.
Do not change any settings, code or accounts. Just use the website and report what you see.

**Website:** https://ramvora.io
If ramvora.io does not load, use https://ramvora-api-zxug.onrender.com instead (it is the same website) and say so in your report.

## Rules
- Only look at pages. Do **not** create accounts, sign up, or type passwords.
- Do **not** pay for anything and do **not** type card details. If a Stripe payment page opens, only read it, then close it.
- Do **not** change anything on Plan & billing, Account or Developer API.
- Do **not** create, copy or show API keys. Never write keys or passwords in your report.
- Do **not** upload any real customer document. Sections A to G need no uploads at all.
- If a page shows an error, take a screenshot, write it down and carry on with the next check.

Before you start, open **/health** (for example https://ramvora.io/health) and write down the `commit` value. It should start with `60b1ab4` or later.

---

## A. Home page and menu (sign out first, or use a private/incognito window)
1. Open the home page. The main heading says **"Invoices and bank statements, read for you."**
2. The product cards include **RAMVORA Bank Statements** ("Turn bank statements into clean transaction lists.").
3. Open the **Products** menu. It has a **Bank statements** link right after Invoices. Click it: it opens **/bank-statements**.

## B. Bank statements page (/bank-statements)
4. The page explains what you get (a transaction list, money in / money out, a balance check) and has a privacy section.
5. It shows the plans, with a note that **invoice pages and bank statement pages come out of the same allowance**.
6. There is a **For developers** box with a short example that uses `/v1/statements/extract-file`.

## C. Sample page, no account needed (/sample)
7. Open **/sample**. It shows a sample invoice that has been read.
8. Scroll down (or open **/sample#statement**). It shows a **sample bank statement** with the opening balance, money in, money out and closing balance, and a green **"✓ Totals check out."**
9. Click the link to the sample bank statement PDF (**/sample-bank-statement.pdf**). It opens or downloads. You do not need to keep it.
10. In that PDF, the bank name is **"Demo Sample Bank (made-up example)"**. It must not look like a real bank.

## D. Pricing (/pricing)
11. There is **one** pricing table: Free 0 dollars / 200 pages, Starter $19 / 1,000 pages, Professional $49 / 5,000 pages, Business $149 / 20,000 pages.
12. There is a line saying bank statement pages use the same page allowance.
13. Search the page (Ctrl+F) for **"2,000 pages"** and **"$0.05"**. Neither should appear.

## E. Developer docs
14. Open **/docs/bank-statements**. It explains the bank statement endpoint with a `curl` example, an example answer and a table of errors. At the bottom it lists the endpoint **POST /v1/statements/extract-file**.
15. The left docs menu includes **RAMVORA Bank Statements**.
16. Open **/docs/reference** (the API reference). There is a section called **RAMVORA Bank Statements** with **/v1/statements/extract-file** in it. Do not press "Try it out".
17. Open the Price Watch docs (from the docs menu). A banner says it is a **preview / coming soon**.

## F. Terms and Privacy
18. Open **/legal/terms**. It is a full page, not a "coming soon" placeholder. Check that it has:
    - a "Last updated" date of **December 14, 2026**;
    - a section about **refunds** (for example, duplicate or mistaken charges are refunded);
    - **Wyoming** as the governing law;
    - a rule that you must be **18 or older**.
19. Open **/legal/privacy**. It is a full page. Check that it has:
    - a section about **bank statements**;
    - a line that documents are **not used to train AI**;
    - a list of service providers (sub-processors) that includes **Render, Stripe, Resend, Cloudflare and Sentry**;
    - a line saying results from the background API endpoint are kept for **7 days**;
    - a table of how long things are kept (backups at most **90 days**).
20. The email links on both pages (support@…) are clickable. Hover to check; do not send an email.

## G. Choosing a plan at signup (look only)
21. Open **/signup?plan=starter**. The page says **"You chose Starter"** and shows **$19/month**. Do **not** fill in the form.
22. Open **/signup** with no plan. It still loads normally.

## H. Phone size
23. Make the browser window narrow (phone size, about 390 pixels wide) and open the home page, /bank-statements, /sample and /legal/privacy. Nothing is cut off and you do not have to scroll sideways. Make the window wide again.

## I. Only if Derwin is already signed in (optional)
24. If Derwin is already signed in, open **Overview** and **Bank statements** once each. Each page loads with no error. Only look; do not upload or change anything.

---

## Report back to Derwin
Write down the `commit` value from /health, and which website address you used. Then a table with one row per check:

| # | PASS / FAIL / NOT RUN | Notes (what you saw) |
|---|---|---|

Add a screenshot for every FAIL. If you could not do a check (for example, you were not signed in for section I), mark it NOT RUN and say why.
