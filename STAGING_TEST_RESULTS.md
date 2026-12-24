# Staging test results (2026-11-26)

Environment: Render web service `ramvora-api-zxug` (Starter, 1 GB disk, Oregon),
branch `fix/production-readiness-p0-final`, tests 1–29 on commit `9d9d1e1`, fix re-verified on `3b9ae14`, auto-deploy off,
Blueprint "RAMVORA staging" with auto-sync off. Stripe **test mode only**
(webhook `we_1Ufud0KqMzLsvG4ZhHBKAqEX`, 12 events). Email via Resend test sender.
Synthetic demo invoices only; no real customer data. No secrets are recorded here.

| # | Test | Result |
|---|---|---|
| 1 | `/health` returns `{"status":"ok","service":"ramvora-api"}` | PASS |
| 2 | `/` shows RAMVORA name, v0.5.0, tagline | PASS |
| 3 | Security headers: HSTS, nosniff, X-Frame-Options DENY | PASS (HSTS proves HTTPS is seen behind Render's proxy) |
| 4 | `/docs` and `/dashboard` load | PASS |
| 5 | API call without a key is refused | PASS (401) |
| 6 | Webhook with invalid signature is refused | PASS (400) |
| 7 | Admin API with wrong key is refused | PASS (401) |
| 8 | Admin creates a customer key | PASS |
| 9 | Extraction from pasted text | PASS (all 7 header fields correct, `review_required` true) |
| 10 | Extraction from text PDF (demo-001) | PASS (DBT-2026-0412, USD 3,067.00) |
| 11 | OCR extraction from scanned image (demo-005) | PASS (ECE-5531, USD 1,470.00) |
| 12 | Usage counting in pages | PASS |
| 13 | Monthly limit enforced | PASS (3rd call over a limit of 2 → 429) |
| 14 | Data persists across restarts (disk) | PASS (key and usage survived several redeploys) |
| 15 | Checkout refuses to start without email configured | PASS (503, reason logged server-side only) |
| 16 | Checkout creates a test-mode Stripe session | PASS (`cs_test_…`) |
| 17 | Full signup: test card 4242 → webhook → key created → key emailed | PASS (owner received the email; no pending deliveries) |
| 18 | Customer record after signup | PASS (Starter, active, 1,000 pages, linked to Stripe) |
| 19 | Refund → automatic access hold | PASS (`charge.refunded` → `access_hold_reason=refunded`, status still mirrors Stripe) |
| 20 | Admin clears hold after review; audit log entry | PASS (`access_restored=true`, logged with actor) |
| 21 | Cancellation → access removed | PASS (`customer.subscription.deleted` → `canceled`, inactive) |
| 22 | Encrypted backup on demand | PASS (`ramvora-…sqlite3.gz.enc`, SHA-256 recorded) |
| 23 | All 5 synthetic demo invoices (EN, ES, EUR comma decimals, deliberate errors, scan) | PASS (header fields correct; 0.25–0.5 s for PDFs, 1.9 s for the OCR scan) |
| 24 | Bad inputs: empty file, fake PDF, unsupported type, empty text | PASS (400, 400, 415, 422; clear messages, nothing billed) |
| 25 | Admin routes hidden from public API docs; CORS preflight from unknown origin | PASS (no admin paths in `/openapi.json`; preflight refused, no allow-origin header) |
| 26 | Customer isolation: two keys have separate usage counters | PASS |
| 27 | Key rotation: old key stops working, new key keeps usage | PASS (old key → 401) |
| 28 | Key revocation | PASS (`revoked_at` set, key inactive) |
| 29 | Render events/logs since deploy | PASS (no failures, restarts, disk alerts, errors or tracebacks) |

## Defect found and fixed during verification
- **Arithmetic check skipped when no tax line is printed.** Common on commercial invoices
  (FOB + freight + insurance). Demo-001 showed an unexplained 25.00 (insurance) with no warning.
  Fix: the check now runs whenever subtotal and total exist (missing tax counts as zero) and
  includes insurance in the sum. Regression tests added (fail on the old code, pass on the new).
  **Redeployed to staging with owner approval** (commit `3b9ae14`, deploy live 2026-11-26 06:44 UTC).
  Verified on staging after the redeploy: the no-tax mismatch case is now flagged
  (`subtotal`, `tax`, `total` marked for review), and all 5 demo invoices still return the
  same totals with no false warnings (demo-001: 2,862 + 180 freight + 25 insurance = 3,067).

## Defect found and fixed: client address behind Render's proxies
- **Finding (independent audit, 2026-11-26):** with `TRUSTED_PROXY_HOPS=1`, the app recorded a
  different *edge proxy* address on almost every request (19 admin requests → 16 fingerprints,
  none matching the tester's real addresses). Per-IP protections were therefore ineffective on
  Render: invalid-key throttle, checkout/recovery limits, admin lockout and audit attribution.
- **Fix:** Render has two proxy layers; staging now uses `TRUSTED_PROXY_HOPS=2` and `render.yaml`
  was corrected. **Verified on staging:** fingerprints match the tester's real addresses, and a
  forged `X-Forwarded-For: 1.2.3.4` header is ignored. New unit tests pin the behaviour.
- **Per-key limit:** verified on staging (60 requests/minute; request 61 → 429; rejected uploads not billed).
- **Invalid-key throttle end-to-end:** not demonstrable from the test environment because its
  outgoing traffic rotates across ~25 addresses (each stayed under the limit of 30/minute);
  covered by unit tests plus the address verification above.

## Roadmap work (2026-11-26, later the same day)
| # | Test | Result |
|---|---|---|
| 30 | Beta `POST /v1/commercial-invoice/extract-file` on demo invoices 001/002/004/005 | PASS (schema `commercial_invoice.v1`; demo-001: seller, buyer, FOB Shenzhen, origin China, freight 180, insurance 25, 4 line items with HS codes copied as printed; demo-004: wrong line total, missing buyer and line-sum mismatch flagged, not fixed) |
| 31 | Beta endpoints require a key; listed in `/openapi.json` | PASS (401 without key) |
| 32 | Labelled supplier ("Seller: X") returned without the label | PASS after fix `27cac1f` |
| 33 | Dispute with Stripe test card 4000 0000 0000 0259 | **FAIL → fixed**: `charge.dispute.created` arrived before `checkout.session.completed`, so the hold was dropped. Fix `45a4836` remembers early refund/dispute holds and applies them when the key is created (exactly once). The pre-fix test customer was held manually by an admin (`manual_review`). End-to-end re-test needs one more dispute checkout. |

Known beta gaps on demo invoices: unit of measure is not captured; per-line origin on demo-001 is missed.

## Off-site backups (2026-11-26)
| # | Test | Result |
|---|---|---|
| 34 | Encrypted backup uploads to Cloudflare R2 (bucket `ramvora-backups-staging`, token scoped to that bucket) | PASS (`uploaded_to` set, SHA-256 recorded; no code change needed for R2) |
| 35 | Scheduled backups enabled (`BACKUP_ENABLED=true`, every 24 h) | PASS (`scheduled: true`, `offsite_configured: true`, `encryption_configured: true`) |
| 36 | Restore drill from the off-site copy into an isolated database | PASS (2026-11-26: newest R2 object `ramvora-20261126T202741215839Z` downloaded by the owner; SHA-256 matched the manifest; `python -m app.backup verify` ok; restored into a new scratch file, never over staging; `PRAGMA integrity_check` = ok, schema v2, 11 tables, all 6 customers with correct status/holds/revocation, webhook events, audit log and checkout records present, no raw keys stored). R2 lifecycle rule deletes objects after 400 days; local copies pruned 7 daily / 4 weekly / 12 monthly |

## Company email domain (2026-11-26)
| # | Test | Result |
|---|---|---|
| 37 | Resend sending domain `ramvora.io` (DKIM, SPF MX/TXT on `send`, return-path CNAME `rsend`) | PASS (status `verified`; tracking off) |
| 38 | Test email from `no-reply@ramvora.io` to a forwarded company address | SENT (Resend accepted; delivery to the company inbox to be confirmed by the owner) |
| 39 | Product sender switched to `FROM_EMAIL=RAMVORA <no-reply@ramvora.io>` | DONE (staging redeployed; key emails can now reach any customer address) |

## Stripe lifecycle re-tests (2026-11-26, evening)
| # | Test | Result |
|---|---|---|
| 40 | Dispute re-test after fix `45a4836` (card 0259) | PASS: `charge.dispute.created` again arrived before `checkout.session.completed`; outcome `pending_hold_applied:disputed`; new customer created already held (`access_hold_reason=disputed`, inactive) |
| 41 | Failed renewal (card 0341 set as the subscription's payment method) | SCHEDULED: forcing an immediate renewal via the API produced only a $0 proration invoice (flexible billing mode). The real renewal on 2026-12-26 will fail naturally; a check is scheduled for 2026-12-27 (grace period, past_due status, recovery). Covered by unit tests meanwhile. |

## Standalone smart reader (2026-11-29, commit `a85b2e3`)
| # | Test | Result |
|---|---|---|
| 42 | Deploy `a85b2e3` (layout-aware reader, arithmetic line items, US defaults; no external AI) | PASS: deploy `dep-dc5paj97lnhs73cr53og` live, `/health` ok |
| 43 | Public Katana invoice image (`katana_test_005.jpg`, MIT licence) via `/v1/commercial-invoice/extract-file` | PASS: seller "Kaiser, Hays and Cook" with address, invoice no. 27543706, date 2020-07-20, USD (inferred from "$", flagged), subtotal 44,364.64, tax 4,436.46, total 48,801.10; **5/5 line items** with correct qty, unit price and line total (including space-grouped "39 013,06"); `review_required: true` |

## Multi-product platform (2026-11-29, commit `c9f9e79`, v0.6.0)
Deploys `dep-dc5rdquc6qcc73a52ho0` and `dep-dc5riod6e07s73bs1cmg` (phone layout fix `f13c1f2`; also carry the photo-rescue release `62a3ef3`). Re-run of the
Nov 26 API checks plus the platform checklist, by script, against staging. **35/35 passed.**

| # | Test | Result |
|---|---|---|
| 44 | Nov 26 checks 1-14, 23-26, 30-31 re-run (health, root, headers, pages, 401 without key, webhook signature, admin auth and key creation, text/PDF/scan extraction, usage, monthly limit 429, bad inputs, admin hidden from OpenAPI, isolation, line items) | PASS. demo-001 DBT-2026-0412 USD 3067.00; demo-005 (scan) ECE-5531 USD 1470.00; old and new paths return identical results |
| 45 | Existing customer key from Nov 26 on `/v1/extract-text` and `/v1/invoices/extract-text` | PASS (no change needed on the customer side; scopes `invoices:read`, `invoices:write` derived automatically) |
| 46 | `/v1/usage` response shape unchanged | PASS |
| 47 | Price Watch (coming soon): home grid, Products menu, product page with waitlist; not purchasable on pricing | PASS |
| 48 | Key restricted to `invoices:*` calling `/v1/price-watch/alerts` | PASS: 403 `insufficient_scope`, product `price-watch`, clear message |
| 49 | Usage recorded per product (`/v1/account` usage history) | PASS (`invoices`: 1) |
| 50 | Shared error format on legacy paths (`error` object plus `detail`) | PASS |
| 51 | OpenAPI grouped by product: Account & billing, RAMVORA Invoices, RAMVORA Price Watch (coming soon) | PASS |
| 52 | Backups after the schema v3 upgrade | PASS: settings unchanged; first scheduled backup after the upgrade (2026-11-29 05:34 UTC) succeeded, encrypted and uploaded to R2 |
| 53 | Render logs since deploy | PASS (no errors or tracebacks) |

Not exercised on staging (covered by automated tests instead, to avoid changing Render settings):
switching Price Watch to `hidden`/`beta` (`tests/test_platform.py`), adding a product to a live Stripe
test subscription (no second purchasable product exists yet; covered with a mocked Stripe client).

## Standalone web app (2026-11-30, commits `8da2afd`, `21ac3da`, `218d7bf`)
End-to-end journey on staging with Resend test inboxes (`delivered+...@resend.dev`), Stripe test mode.

| # | Test | Result |
|---|---|---|
| 54 | Sign up; confirmation email sent from no-reply@ramvora.io; sign-in refused until confirmed | PASS |
| 55 | Confirm email (link single-use); session cookie Secure + HttpOnly + SameSite=Lax | PASS |
| 56 | Sign out / sign in; Free plan monthly pages (20 at the time of this test; 200 from 2026-12-13); reset date shown | PASS |
| 57 | Choose a plan: Stripe test Checkout session created for the signed-in account | PASS (session `cs_test_...`) |
| 58 | Upload text PDF and scanned image; results with line items and review flags | PASS (DBT-2026-0412 USD 3,067.00; ECE-5531 USD 1,470.00) |
| 59 | History, search, retention date (90 days) | PASS |
| 60 | Download single result (CSV, JSON); export multiple (CSV, JSON, line-items CSV) | PASS |
| 61 | Usage shown; API key created from the account; web + API usage combined (2 + 1 = 3) | PASS |
| 62 | Reach the limit: 17-page PDF billed 17 pages; 20/20 used; web upload and API both refused with upgrade message; refused upload not saved | PASS |
| 63 | Delete a saved result | PASS |
| 64 | Password reset by email: link works once, old password refused, new password works | PASS |
| 65 | Two accounts: second account gets 404 for the first account's result (read, download, export), delete affects 0, request without CSRF header refused (403) | PASS |
| 66 | Review fixes live: '100 200' totals flagged; /health requires database and OCR engine | PASS |
| 67 | Pay with test card, upgrade/downgrade, declined card, cancel back to Free | Payment PASS (tests 85-87); upgrade/decline/cancel PENDING (test 88) |

### Review addendum (30 Nov 2026, deploy of `bb3485b`)

| # | Test | Result |
| --- | --- | --- |
| 68 | Slow upload does not stall others (reviewer's script): dense 5000x5000 image from account 1, then a normal invoice from account 2 | PASS: account 2 got 200 in 1.8 s; account 1 got 408 in 31.6 s, 0 pages charged (before the fix: both ~110 s) |
| 69 | Same account sends a second file while its first is still running | PASS: 429 in 0.6 s ("Send files one at a time") |
| 70 | Swiss amount `CHF 1'234.50` | PASS: total 1234.50 (was 234.50) |
| 71 | Text starting with an amount line (`Total: USD 1,234.50`) | PASS: supplier left empty and flagged, not set to the amount line |
| 72 | `EUR 1.250` | PASS: read as 1250.00 with a "check the decimal or thousands separator" warning |
| 73 | Cut-off amount `USD 1#234.50` | PASS: total flagged for review with an "amount may be cut off" warning |
| 74 | Script policy: pages send `script-src 'self' 'sha256-...'` (no `'unsafe-inline'`); HSTS `max-age=31536000; includeSubDomains` | PASS (/pricing, /signup, /app, /dashboard) |
| 75 | Web app in Chromium under the new policy: confirm email, sign in, upload, result in history | PASS: 0 policy violations, 0 console errors |

### Review addendum 2 (30 Nov 2026, deploy of `22d95e4`)

| # | Test | Result |
| --- | --- | --- |
| 76 | `/health` shows which build runs | PASS: `version 0.6.0, commit 22d95e49806e, built_at 2026-11-30T03:24:13Z` |
| 77 | Reviewer's dense 5000x5000 image alone (A2) | PASS: 408 after 31.8 s, "No pages were charged", usage 0 (before the fix: 200 after ~30 s, 0 fields, 1 page billed) |
| 78 | Normal scanned invoice (control) | PASS: ECE-5531, USD 1,470.00, `pages_charged` 1, usage +1 |
| 79 | `Total: 50.00-` / `Total: KWD 12,345.678` | PASS: -50.00 / 12345.678 KWD (were 50.00 / 12345.68 with no currency) |
| 80 | Swiss invoice with `MwSt CHF 91.41` | PASS: tax 91.41, subtotal + tax = total, no arithmetic warning (tax was empty) |

### QA report v2 and addendum 3 (1 Dec 2026, deploys of `0b121e1` ... `0e814d7`)

| # | Test | Result |
| --- | --- | --- |
| 81 | Crash under parallel PDF uploads (fix `0b121e1`) | PASS locally: 113 PDFs x 8 workers and 2 rounds of all 181 files, server alive (before: dead at once with 4); reviewer confirmed |
| 82 | Original invoice kept and shown (`67cf996`) | PASS: same bytes back, preview, signed-out 401, gone after delete; reviewer confirmed |
| 83 | Pages revalidate, previews not cached (`30a8840`) | PASS (automated test; staging serves `Cache-Control: no-cache` on pages) |
| 84 | Benchmark spot-check on staging: clean-us-many-line-items, clean-za-code-zebra, currency-nad-1 | PASS: supplier, invoice number, date, currency and total all match the answer keys (were: address as supplier, 739.28 for 11,739.28, USD for NAD) |

### Stripe test payment (1 Dec 2026, build `59c0981`)

| # | Test | Result |
| --- | --- | --- |
| 85 | Owner pays Starter from Plan & billing (Stripe TEST mode) | PASS: checkout `cs_test_...` complete and paid, USD 19.00 "RAMVORA Starter", subscription active, metadata account_id 18 / plan starter / source web |
| 86 | Webhooks reach staging and are processed | PASS: Stripe shows 0 pending webhooks; staging log shows 2 x `POST /v1/billing/webhook` 200 OK at 18:03 UTC |
| 87 | Account shows the paid plan | PASS (owner): Plan & billing shows Starter, 1,000 pages |
| 88 | Upgrade Starter -> Professional from Plan & billing | PASS: same subscription now USD 49 Professional (metadata plan professional); staging log: change-plan 200 at 18:07:56, webhook 200 at 18:07:57. Note: proration is "create_prorations", so the ~USD 30 difference is added to the next invoice, not charged now (owner decision pending) |
| 89 | Upgrade Professional -> Business after the "charge now" change (`38c4b8e`) | PASS: invoice AHT3ROTD-0002 USD 99.97 paid immediately (Business remaining 148.94 - unused Professional 48.97); webhooks 200; plan shows Business. Found: the request arrived twice 0.6 s apart (double-click) - Stripe charged once; now guarded in the page and on the server |
| 90 | Downgrade Business -> Starter ("Switch") | PASS: Stripe subscription schedule - Business until 2027-01-01, then Starter, no proration/refund; current allowance kept. Found: the page showed no change, so the owner clicked twice (harmless: one schedule, no charge). Fixed in `4278e1b`: the page now shows "Plan change scheduled: Starter from Jan 1, 2027", the Starter card says "Starts Jan 1, 2027" and Business offers "Keep this plan"; owner confirmed the note on staging |
| 91 | Cancel to Free (Keep this plan, then Stripe portal "Cancel subscription") | PASS: "Keep this plan" released the scheduled Starter downgrade; the portal cancellation set the subscription to end 2027-01-01 (cancel_at), Business kept until then, no refund or new invoice; webhooks 200. Found: the browser Back button showed an old snapshot of the page (plan "Professional" from before the Business upgrade). Fixed in `fd0cd56` (page reloads when restored from the back/forward cache; regression test). Note: the portal estimate ($178.99) includes a $29.99 Starter -> Professional proration left pending from before upgrades charged immediately; re-check on 2 Jan |
| 92 | Declined card (4000 0000 0000 0002) on a new account | PASS: Stripe declined the $19 Starter payment (generic_decline, $0 received); no subscription and no invoice were created; the account stays on Free. Found: ramvora.io mail rejects "+" addresses (derwin+decline@ bounced, then Resend suppressed it); the confirmation link was taken from Resend's copy. Not a customer-facing issue |
| 93 | Backup retention 90 days (owner decision 2026-12-02) | PASS: server prunes backups older than 90 days (d84e35e, tests); R2 lifecycle rule `expire-old-backups` changed 400 -> 90 days in Cloudflare (verified by reload, Claude in Chrome); nothing deleted |
| 94 | Upload limits 25 MB / 50 pages (owner decision 2026-12-02) | PASS on staging: upload box text; 51-page PDF refused with 'PDF exceeds the 50-page limit.' (413, not charged). 25 MB: tests only |
| 95 | Schedule C line numbers vs the official 2025 form (Claude in Chrome, irs.gov) | 17 of 18 MATCH; Other expenses is line 27b (27a = energy efficient commercial buildings deduction). Fixed: Software & subscriptions now 27b. Meals 50% note confirmed |
| 96 | Monitoring (Better Stack + Sentry) | PASS: uptime monitor on /health every 3 min, Up; Sentry test event e7e970b2 received 22:45 UTC (staging, info); alert 'Email on every new issue (staging)'; both free plans, no card. Request bodies, cookies, headers, IPs, local variables and breadcrumbs are never sent (tests) |
| 97 | Folders (one person, many clients; owner request 2026-12-02) | Local browser check PASS: create from upload picker, upload into folder (incl. a 3-invoice PDF), filter by folder, move to folder, delete folder keeps invoices (moved to Unfiled), phone width no overflow. 12 automated tests. Staging: pending deploy + Claude in Chrome recheck 15 |

**Admin IP allowlist:** not set. The owner's current address is a mobile-carrier IP that changes,
so an allowlist would risk lockouts. Recommended: a fixed office IP or a VPN with a static exit IP
(or keep the 32+ character admin key, lockout and audit log as the protection until then).

## Limits of what staging can show
- Line-item extraction is a **beta** endpoint (tests 30-31, 43). Measured on public/synthetic sets (see `benchmarks/`); accuracy on real US customer invoices is still unmeasured.
- Backup **restore** was not run on staging: it needs shell access to the server (not available
  through the tools used), and no off-site copy exists yet. Restore is covered by automated tests.

## Not yet tested on staging
- Failed renewal / past-due grace (needs a Stripe test clock). Covered by unit tests, including
  `tests/test_webhook_signed.py`, which verifies genuinely signed events with the real Stripe SDK.
- `ADMIN_ALLOWED_IPS` not set yet (admin API is key-protected and rate-limited).
