# Launch readiness checklist (owner list, 2026-12-02)

Agreed with the owner on 2 Dec 2026: work through these one by one before selling to the public.
Update the status column as each item is finished (with evidence). Order = order to work on them.

| # | Blocker | Why it matters | Who | Status |
|---|---|---|---|---|
| 1 | **Production site** | Everything runs on staging. Customers need a real address, a production server and a clean database. | Owner approves; Claude Code sets up | **Paused 2026-12-02: no new spending until truly ready to launch.** Owner decisions so far: address **www.ramvora.com** (owner already owns ramvora.com on Cloudflare; emails still come from ramvora.io unless changed); merge PR #12 and run production from main (merge held until production is set up); Stripe test mode until item 2; server size still to choose. |
| 2 | **Stripe live mode** | Real money needs Stripe live mode: business verification, bank account, live prices, live webhook. | Owner (Stripe dashboard); Claude Code wires keys | Not started |
| 3 | **Accuracy on real invoices** | All numbers so far come from test/benchmark invoices. Real invoices are messier. | Owner collects 3-5 pilot users' invoices; Claude Code measures and fixes | Not started |
| 4 | **Known accuracy gaps** | Wrong VAT amount not flagged (QA package Q18); two-currency subtotal (Q07); supplier from shadowed photo (Q10); over-flagging of clean invoices. | Claude Code | **Done 2026-12-02** (staging, commit 0cbd418): wrong-VAT flagged, dual-currency subtotal, shadowed photo, false flags 54 -> 29 of 84 (dev). Details: benchmarks/PUBLIC_BENCHMARK_RESULTS.md. Awaiting re-check 13 |
| 5 | **Legal review** | Privacy policy, terms, DPA and "not tax advice" wording are drafts. | Owner + lawyer | Not started |
| 6 | **Monitoring** | Nobody is alerted if the site goes down or errors spike. Free Better Stack + Sentry. | Claude Code, owner OK | **Done 2026-12-02** (staging): Better Stack uptime check every 3 min, email alert (free plan); Sentry error reports with privacy scrubbing, test event received, email on every new issue (free Developer plan after trial; no card). Production will need its own monitors |
| 7 | **Bigger server** | 0.5 CPU is fine for a handful of users, slow for many scanned uploads at once. Render Standard ~$25/mo. | Owner OK (cost) | Not started |

Owner rule (2026-12-02): no new paid services until truly ready to launch; do the free items first (3, 4, 5, 6 free tier) and run the pilot on staging.

Recommended path: (1) pilot with 3-5 friendly businesses, free or discounted, while items 4-6 are done;
(2) production + Stripe live + accuracy fixes from pilot invoices; (3) start selling.
Related docs: COST_ESTIMATES.md, STAGING_TEST_RESULTS.md, BACKUP_RUNBOOK.md, PRIVACY_DRAFT.md.
