# RAMVORA Bank Statements

Upload a bank or credit card statement PDF in the RAMVORA web app and get every transaction back as a clean, checked list, ready for Excel or QuickBooks.

> **Web app only for now.** Bank statements are read in the RAMVORA web app. There is **no API endpoint for bank statements yet**, so please don't build against one. The API reads invoices: see [RAMVORA Invoices](/docs/invoices).

# How to read a statement

1. [Create a free account](/signup) (no card needed) and sign in.
2. Open **Bank statements** and upload the statement PDF. The PDF your bank emails or lets you download works best; scanned statements are read too, less reliably.
3. Check the highlighted rows, fix anything that is wrong, and download the file you need.

Want to see the result first? Look at the [sample statement and its result](/sample#statement).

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

# Downloads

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
- Results are saved encrypted, visible only to your account, and deleted after 90 days or whenever you delete them.
- Statements are never used for training and never sold.

Full details are in the [Privacy Policy](/legal/privacy).
