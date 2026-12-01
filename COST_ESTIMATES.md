# Monthly running-cost estimates (1 Dec 2026)

List prices found on 1 Dec 2026. **Check each provider's pricing page before you buy**; prices
change. All figures are in USD per month, before tax.

## What staging costs today

| Item | Plan | Cost |
|---|---|---|
| Render web service | Starter (0.5 CPU, 512 MB) | $7.00 |
| Render disk | 1 GB | $0.25 |
| Cloudflare R2 backups | well under the 10 GB free allowance | $0 |
| Resend email | free tier | $0 |
| **Total** | | **about $7.25** |

## 1. Monitoring

| Option | What you get | Cost |
|---|---|---|
| **Better Stack Uptime, free** (recommended to start) | 10 monitors, 1 status page, email/Slack alerts. Check `/health` every few minutes and alert by email/SMS-app if it fails | $0 |
| Better Stack Uptime, paid | phone/SMS alerts, longer history, on-call | from about $29-34 per seat |
| **Sentry Developer, free** (recommended to start) | error reports with stack traces, 5,000 errors/month, 1 user | $0 |
| Sentry Team | unlimited users, more quota | about $26 (yearly) / $29 (monthly) |

Also needed (no cost): a daily check that the newest backup is under 26 hours old
(`GET /v1/admin/backups`). It can run as a Better Stack "heartbeat" monitor.

## 2. A second server

**Important limit:** the app keeps its data in SQLite on a Render disk. A Render disk can
attach to **one** server only, so simply adding a second copy of the server is not
possible today. There are two choices:

| Option | What it fixes | Cost | Work |
|---|---|---|---|
| **A. One bigger server** (recommended for launch) | Starter has half a CPU; reading scanned invoices (OCR) is CPU-heavy, so uploads queue up under load. Standard has a full CPU and 4x the memory | Standard $25 (+$18 vs today). Pro (2 CPU, 4 GB) $85 | none: a plan change in Render |
| **B. Two servers that can cover for each other** | No downtime if one server fails; no gap during deploys | 2 x Standard $50 + Render Postgres Basic-1gb $19 + storage about $0.30/GB + originals on R2 (cents) = **about $70-75** | several days of engineering: move the database to Postgres and the original files to R2, then re-test everything |

Option B is worth it once paying customers depend on the service every day. It is not
needed to start.

## 3. More storage

Saved results are tiny (kilobytes). The original files are what grow: they are kept for
90 days. Rough estimate at about 0.3 MB per upload:

| Uploads per month (web app) | Originals on disk (90 days) | Disk to buy | Cost |
|---|---|---|---|
| 1,000 | about 1 GB | 5 GB | $1.25 |
| 10,000 | about 9 GB | 20 GB | $5.00 |
| 50,000 | about 45 GB | 60 GB | $15.00 |

Render disks cost $0.25 per GB per month and can be enlarged (not shrunk) at any time.
The app already stops saving originals (never the result) when free space drops below
`ORIGINALS_MIN_FREE_MB`, so a full disk does not break uploads. Backups stay tiny because
originals are not in them.

## Suggested budgets

| Stage | What | Monthly |
|---|---|---|
| **Launch** (recommended) | Standard server $25, 10 GB disk $2.50, free monitoring (Better Stack + Sentry), R2 and Resend free | **about $28** |
| First paying customers | Launch + Sentry Team $29 + paid uptime alerts about $34 | **about $90** |
| Always-on (option B) | 2 Standard + Postgres + storage + paid monitoring | **about $140-150** |

Not included: Stripe fees (2.9% + 30 cents per card payment in the US, taken from each
payment), domain renewal, the lawyer review, and any paid email volume above Resend's free tier.
