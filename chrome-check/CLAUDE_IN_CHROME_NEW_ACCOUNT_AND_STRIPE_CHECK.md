# Instructions for Claude in Chrome: new-account, API and Stripe test-mode check

Please test RAMVORA the way a brand-new customer would: sign up, confirm the email, use the app, try the API, upgrade with a **test** card, and cancel. Report what you see.

**Website:** https://ramvora.io
If ramvora.io does not load, use https://ramvora-api-zxug.onrender.com (it is the same website) and say so in your report.

## Safety rules (read first)
- **Never use Derwin's real account** for these tests. Use only the new test account you create in section B. If you are signed in to RAMVORA as Derwin, sign out of RAMVORA first. Stay signed in to Gmail.
- **Stripe: test mode only.** Before typing any card number, look for an orange **"Test mode"** (or "Sandbox") badge on the Stripe page. **If there is no such badge, stop.** Do not type anything, close the page, and report "Stripe is not in test mode". It could be a real charge.
- Only use Stripe's test card **4242 4242 4242 4242**, any future expiry date (for example 12/30), any 3-digit CVC (for example 123) and any ZIP (for example 82001). Never type a real card.
- **API keys:** never write a key in the report, a screenshot caption or anywhere else. Cover it or crop it out of screenshots.
- Upload only the made-up sample files named below. Do not upload real documents.
- Do not change anything on Derwin's own account, Render, Stripe's dashboard or Gmail settings.
- If a page shows an error, take a screenshot, write it down and carry on.

## A. Check which version is live
1. Open **/health** and write down the `commit`.
   - If it starts with **48ec645** or later, do every check.
   - If it starts with **60b1ab4**, the newest fixes are not live yet. Do the checks anyway, but for checks marked **(new)**, write "NOT LIVE YET" instead of FAIL.

## B. A brand-new free account
2. In Gmail, find Derwin's own Gmail address. The test address is that address with **+ramvoratest1** added before the @ (for example name+ramvoratest1@gmail.com). Mail to it arrives in the same inbox. In the report, write only "the +ramvoratest1 address", not the full address.
3. Open **/signup**. The page says Free has 200 pages a month and no card is needed. Sign up with the test address, the name "Test Account" and a new password of at least 10 characters. Keep the password only in the browser; do not write it in the report.
4. The page says to check your inbox. **(new)** It also explains that if the email already has an account, a sign-in link was sent instead.
5. In Gmail, the email **"Confirm your RAMVORA account"** arrives within a few minutes (check Spam too). Note how long it took. Click **Confirm email address**.
6. You land in the RAMVORA app, signed in. The plan shows **Free** with **200 pages**.
7. **(new) Signing up again with the same email.** Sign out of RAMVORA, open /signup again and sign up with the **same** test address and any other password.
   - The page shows the same "check your inbox" message, including the line about a sign-in link.
   - In Gmail, an email **"You already have a RAMVORA account"** arrives, with a **Sign in** button and a link to reset the password.
   - Sign in with the **original** password from step 3. It still works.

## C. First use of the app (test account)
8. Go to **Upload invoice** and upload **sample-invoice.pdf** (or use "Try a sample invoice"). It is read without errors and uses 1 page (199 of 200 left).
9. Open the invoice. Check:
   - **(new)** The supplier reads **"Demo Bright Tools Co., Ltd."**, with no space before the comma.
   - **(new)** There is an **Insurance** line of **25.00**: subtotal 2,862.00 + shipping 180.00 + insurance 25.00 = total 3,067.00.
   - **(new)** Tax and Discount say **"None on invoice"**, not "Not found".
   - **(new)** The top banner says **"The amounts add up. One thing to confirm: the tax category…"**, not "Nothing was flagged".
10. **(new)** Open **Invoice history**. The **Deleted** column shows a **date** about 90 days from today (for example "Mar 14, 2027"), not "in 90 days".
11. **(new)** Click quickly between Overview, Invoice history, Bank statements and Developer API. The old page's content never appears under the new page's heading (you may briefly see "Loading…").
12. Go to **Bank statements** and upload **sample-bank-statement.pdf**. It shows 7 transactions and says the totals add up.

## D. The API, with a key from the test account
13. Open **Developer API**. Before creating a key:
    - **(new)** The counter is labelled **"Requests in the last hour"**, with a note that it counts website uploads and API calls together. It shows a small number from your uploads in section C; write down the number.
    - **(new)** Under Scopes there is a note that **invoices:write also covers bank statements**.
14. Click **Create API key**. Copy the key (do not write it down anywhere else). Note whether it starts with `iia_test_` or `iia_live_`. Only the first 9 characters may appear in the report.
15. **(new)** Open **/docs/reference** in a new tab. At the top right there is an **Authorize** button. Click it, paste the key into the box, click **Authorize**, then **Close**. (If there is no Authorize button, write NOT LIVE YET for steps 15–19 and skip them.)
16. Find **GET /v1/usage**, click **Try it out**, then **Execute**. The answer is **200** and shows the test account's pages used.
17. Find **POST /v1/statements/extract-file**, click **Try it out**, choose **sample-bank-statement.pdf** and click **Execute**. The answer is **200** with `"transaction_count": 7` and `"stored": false`.
18. In the reference, click **Authorize** again and choose **Logout** to remove the key from the page.
19. Back on **Developer API**, click **Disable key** and confirm. Then on /docs/reference, Authorize with the same key again and run GET /v1/usage. It now answers **401**. Logout from Authorize again.

## E. Upgrade with a Stripe test card (test account)
20. Go to **Plan & billing**. The four plans show Free $0 / 200, Starter $19 / 1,000, Professional $49 / 5,000, Business $149 / 20,000.
21. Click **Upgrade** on **Starter**. A Stripe checkout page opens.
    - Look for the **"Test mode"** badge. **No badge: stop here** (see Safety rules).
    - Check the amount is **$19.00 per month** and the product is RAMVORA Starter. Take a screenshot.
22. Pay with **4242 4242 4242 4242**, expiry 12/30, CVC 123, ZIP 82001, and the test address as the email.
23. You come back to RAMVORA. Within a minute (reload if needed), Plan & billing shows **Starter** with **1,000 pages** a month, and the pages already used are still counted.

## F. Cancel (test account)
24. On **Plan & billing**, click **Manage billing** (it opens Stripe's billing page, which should also show test mode) and **cancel** the Starter plan. If RAMVORA offers its own cancel or "Switch to Free" button instead, use that.
25. Back in RAMVORA (reload), the plan is **still Starter until the end of the paid month**, with a note saying when it changes to Free. It must **not** drop to Free immediately.

## G. Tidy up
26. Leave the test account as it is. Do not delete it; Derwin may want to look at it. Sign out of RAMVORA.

---

## Report back to Derwin
- The `/health` commit and which website address you used.
- How long the confirmation email took to arrive, and whether it went to Spam.
- Whether the API key started with `iia_test_` or `iia_live_`. Never include the rest of the key.
- A table with one row per check:

| # | PASS / FAIL / NOT RUN / NOT LIVE YET | Notes (what you saw) |
|---|---|---|

Add a screenshot for every FAIL, plus the Stripe checkout page from step 21 (with the Test mode badge visible).
