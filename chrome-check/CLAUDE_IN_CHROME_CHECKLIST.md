# Instructions for Claude in Chrome: check the RAMVORA staging website

Please check the RAMVORA staging website by clicking through it like a customer would.
Do not change any settings, code or accounts. Just use the website and report what you see.

**Website:** https://ramvora-api-zxug.onrender.com
**Account:** use the account Derwin is already signed in with. If you are not signed in, stop and ask Derwin to sign in. Do not create accounts or type passwords.

## Rules
- Use only this staging website.
- Only upload the 4 made-up test files Derwin gives you (listed below). If you cannot pick a file yourself, ask Derwin to choose it in the file window.
- Do **not** open, edit, re-categorise or delete Derwin's existing invoices or statements. Work only on the files you upload.
- Do **not** change anything on Plan & billing, Account or Developer API. Do not buy, upgrade or enter card details.
- Do **not** create or copy API keys, and never write keys or passwords in your report.
- If a page shows an error, take a screenshot, write it down and carry on with the next check.

## Test files (all made up)
1. `sample-invoice.pdf`: a normal invoice.
2. `sample-three-invoices.pdf`: three invoices in one file.
3. `sample-bank-statement.pdf`: a bank statement that adds up.
4. `sample-bank-statement-with-mistake.pdf`: a bank statement with one wrong balance on purpose.

Before you start, open https://ramvora-api-zxug.onrender.com/health and write down the `commit` value. It should start with `0750e6d` or later.

---

## A. Public pages (open them in a private or incognito window, or sign out first only if Derwin agrees)
1. Open the home page. It shows the website, not plain text or code.
2. The home page says the **Free plan has 200 pages** a month (not 20).
3. The home page mentions **QuickBooks and AppFolio**.
4. Open https://ramvora-api-zxug.onrender.com/og-image.png. It shows a RAMVORA preview picture.
5. Open the Docs. The example web addresses use **https://ramvora.io**, not "onrender.com".

## B. Upload page (signed in)
6. Go to **Upload invoice**. There is a **"Try a sample invoice"** button with a note that it uses 1 page. Click it. The sample invoice is read and shows a supplier, invoice number, total and line items.
7. The top bar has a **"Send feedback"** button. Hover over it: it is an email link to support@ramvora.io. Do not send an email.
8. Make the browser window narrow (phone size). "Send feedback" disappears from the top bar but is in the left menu above "Sign out". Make the window wide again.

## C. Invoice results
9. Upload **sample-three-invoices.pdf**. It becomes **3 invoices**. In **Invoice history**, they appear in page order: page 1, then page 2, then page 3. All three are at the top of the list, as the newest upload.
10. Open the page 1 invoice and use the **Next** arrow. It goes to page 2, then page 3 (forwards, not backwards).
11. Open the invoice that has amber items (the one from page 3 has mistakes on purpose). Scroll down to the line items. Click an amber **Check** on a line:
    - it turns green ("✓ Checked");
    - **the page does not jump back to the top**.
    Click it again: it goes back to amber, and the page still does not jump.
12. If a field at the top is amber, click **"Mark as checked"**. It turns green and the page does not jump. Click again to undo.
13. **Category test.** On the same invoice, write down the category shown on 2 of the line items. Then change the category in the **"Tax category (suggested)"** box to something different, for example *Supplies*.
    - The **line items keep their own categories** and do NOT all change.
    - Now click **"Apply to all lines"**. Now all the lines change to the new category.
14. Change **"This is:"** from "A bill I received" to "An invoice I sent" and back. The page keeps its place each time.

## D. Bank statements
15. Go to **Bank statements** and upload **sample-bank-statement.pdf**. It shows 7 transactions and a green message: "The totals add up".
16. Some categories have an amber box with **"Please check: … Confirm it."** and a **"✓ Correct"** button at the end of the note. Click **✓ Correct** on one:
    - a message says "Confirmed";
    - the amber box goes away on that row.
17. Reload the page (F5). The row you confirmed is still not amber.
18. Rows whose category says **Uncategorised** must NOT have a ✓ Correct button.
19. Upload **sample-bank-statement-with-mistake.pdf**. One row (11/09/2026, CHECK 1043 PAINT AND HARDWARE) is **highlighted yellow** with an amber **Check** button in the **first column**, next to the date. The top says "· 1 to check".
20. Click that **Check** button:
    - it turns green ("✓ Checked");
    - the yellow highlight goes away;
    - "1 to check" disappears from the top.
21. Reload the page. The row is still green ("✓ Checked").
22. Click **✓ Checked** again. It goes back to amber **Check**, and the row is yellow again.
23. On that same yellow row, change the **Description** to "Test edit" and click somewhere else. The button turns green by itself.
24. Scroll down to the download section. Choose **Excel / spreadsheet** and download. A .CSV file downloads. If you can open it, it shows "Test edit".

## E. Final look around
25. Open **Overview**, **Invoice history**, **Bank statements**, **Plan & billing** and **Developer API** once each. Each page loads with no error message. Only look; do not change anything.
26. If you can see the browser's developer console, note any red errors (one "401" before signing in is normal).

---

## Report back to Derwin
A table with one row per check:

| # | PASS / FAIL / NOT RUN | Notes (what you saw) |
|---|---|---|

Add a screenshot for every FAIL. At the end, list the test files you uploaded, so Derwin can delete them later if they want.
