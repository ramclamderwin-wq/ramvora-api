# Getting started

RAMVORA is a set of APIs that read business documents. **One account, one API key system
and one bill** work across every product. This page applies to all products; each product
has its own page for its endpoints.

**What the API covers:** invoices and receipts ([RAMVORA Invoices](/docs/invoices)) and bank statements
([RAMVORA Bank Statements](/docs/bank-statements)). The same key and the same monthly pages cover both.

Base URL: `https://ramvora.io`

# Get an API key

1. [Create a free account](/signup) (no card needed) and confirm your email.
2. In your account, open **Developer API** and create a key. Copy it straight away: it is shown once.
3. Want to see the output first? Look at the [sample invoice and bank statement, and their results](/sample).

One account covers the website and the API, with one shared monthly allowance.

# Authentication

Send your API key in the `Authorization` header on every request:

```bash
curl https://ramvora.io/v1/account \
  -H "Authorization: Bearer $RAMVORA_KEY"
```

Keys start with `iia_live_`, or with `iia_test_` while RAMVORA's billing runs in Stripe test
mode (as it does before launch). Both kinds work the same way, and a key keeps working
when billing switches to live. Requests without a valid key get `401 unauthorized`.

# API keys and scopes

Each key carries **scopes** that say which products it may use, for example
`invoices:read` and `invoices:write`. Bank statements are part of RAMVORA Invoices:
`invoices:write` also lets a key call `POST /v1/statements/extract-file`.

- A key automatically includes the scopes of every product on your account. Add a product
  and your existing key can use it straight away; there is nothing to reissue.
- An administrator can issue a **restricted key** with only some scopes (for example a key
  for one integration that may only read invoices).
- Calling a product your key has no scope for returns `403 insufficient_scope`.

| Action | Endpoint |
|---|---|
| See your products, scopes and usage | `GET /v1/account` |
| Replace your key (old key stops working) | `POST /v1/keys/rotate` |
| Revoke your key | `POST /v1/keys/revoke` |
| Lost key on an older API-only account (no website sign-in): email a code, then confirm | `POST /v1/billing/recovery/request`, `POST /v1/billing/recovery/confirm` |

We store only a hash of each key, so we can never show a lost key again. Lost a key? Sign in, open
**Developer API** and create a new one.

# Errors

Every product returns errors in the same shape:

```json
{
  "error": {
    "code": "insufficient_scope",
    "message": "This API key does not have the 'price-watch:read' scope ...",
    "product": "price-watch"
  },
  "detail": "This API key does not have the 'price-watch:read' scope ..."
}
```

Read `error.code` in your code and show `error.message` to people. `detail` repeats the
message for older integrations (for validation errors it lists each invalid field).

| HTTP | `error.code` | Meaning |
|---|---|---|
| 400 | `bad_request` | The file or input is invalid or unreadable |
| 401 | `unauthorized` | Missing, invalid, revoked or inactive key |
| 402 | `payment_required` | Payment overdue past the grace period |
| 403 | `insufficient_scope` | Your key has no scope for this product |
| 403 | `access_on_hold` | Account paused pending a billing review |
| 404 | `not_found` | No such endpoint or product |
| 409 | `conflict` | The change conflicts with your account (for example, product already added) |
| 413 | `payload_too_large` | File, page count or image size over the limit |
| 415 | `unsupported_media_type` | File type not accepted |
| 422 | `invalid_request` | A field is missing or invalid |
| 429 | `rate_limited` | Too many requests per minute: slow down and retry |
| 429 | `quota_exceeded` | Monthly page allowance used up (shared by invoices, receipts and bank statements) |
| 501 | `not_implemented` | The product is coming soon |
| 503 | `unavailable` | Temporarily unavailable: retry later |

Every response has an `X-Request-ID` header. Quote it when you contact support.

# Rate limits and quotas

- **Rate limit:** 60 requests per minute per key, across all products. Over the limit you
  get `429 rate_limited`; wait a few seconds and retry.
- **Monthly allowance:** invoices, receipts and bank statements share one page allowance,
  used by both the website and the API. Each PDF page counts once; an image counts as one page.
  Free accounts reset on the 1st of each month (00:00 UTC); paid plans reset each month on
  your billing date (the website's Account page shows the exact date). Unused pages do not
  roll over and there are no surprise overage charges: requests are refused with
  `429 quota_exceeded` until the next reset or an upgrade.
- Failed or rejected uploads are not counted.

# Billing

One Stripe customer and one monthly subscription per account. Every plan covers invoices,
receipts and bank statements from one page allowance; there is nothing extra to add. Choose or
change your plan on the [pricing](/pricing) page or under Billing in your account. Manage cards, invoices and cancellation in
the Stripe billing portal (`POST /v1/billing/portal`). If a renewal fails, access continues
for 72 hours while payment is retried.

# Your data

Documents sent to the API are processed in memory and **not stored** after the response. Invoices uploaded in the web app are kept encrypted with their result for 90 days so the customer can view them again.
Customer documents are never used to train models and never sold. Every result is marked
`review_required`: check it against the original before relying on it.

# Interactive reference

The full, always-current list of endpoints, grouped by product, is in the
[interactive API reference](/docs/reference).
