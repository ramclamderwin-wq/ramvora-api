# Adding a product to RAMVORA

RAMVORA is a platform; each API is a **product** defined in one registry:
`app/products/products.yaml`. The website (home grid, Products menu, product page,
pricing, docs navigation), the dashboard (switcher, usage, billing, "Add product"), API
scopes, usage metering, OpenAPI grouping and Stripe plan mapping are all generated from it.

## Checklist

1. **Registry entry.** Add an entry to `app/products/products.yaml` with `status: hidden`.
   Copy an existing entry. Required: `id` (lowercase, dashes), `name`, `tagline`, `summary`,
   `api_prefix` (`/v1/<id>`), `docs_slug`, `icon` (one of `receipt`, `trending-up`, `folder`,
   `book`, `box`), `scopes` (`<id>:read` / `<id>:write`), `usage_unit`. Optional: `features`,
   `example_request`, `example_response`, `playground`, `plans`.
2. **Code.** Create `app/products/<module>/` with `__init__.py`, `router.py` and tests, and set
   `module: <module>` in the entry. In `router.py`:
   ```python
   from fastapi import APIRouter, Depends
   from app.platform import product_access

   PRODUCT_ID = "<id>"
   router = APIRouter()                      # paths are relative to api_prefix
   _write = product_access(PRODUCT_ID, "<id>:write")

   @router.post("/do-something", summary="Short description")
   def do_something(key_record: dict = Depends(_write)) -> dict:
       from app import main as core
       core._record_request(key_record, PRODUCT_ID)            # rate limit + per-product events
       core._reserve_page_usage(key_record, 1, PRODUCT_ID)     # bill 1 unit against this product
       return {...}
   ```
   `product_access` does the hidden (404), key (401/402/403), scope (403) and coming-soon
   (501) checks. Raise `app.platform.ApiError(status, code, message, PRODUCT_ID)` for errors;
   any `HTTPException` is converted to the shared error format automatically. Document
   pipelines (PDF text, OCR, photo rescue, upload limits) are shared: call
   `core._extract_upload(file, key_record, extractor, PRODUCT_ID)`. Upload routes must end in
   `/extract-file` to get the upload size limit.
3. **Docs.** Write `app/content/docs/<docs_slug>.md` (it ships in the container). The endpoint
   list at the bottom of the page is generated from the code automatically.
4. **Stripe (test mode).** Create the product and monthly price in the Stripe **test-mode**
   dashboard. Add a plan to the entry with `stripe_price_env: STRIPE_PRICE_<ID>_<PLAN>`, then add
   that variable in Render (Environment, `sync: false` in `render.yaml`) with the test price ID.
   Price IDs never go in code.
5. **Launch.** Set `status: beta`, deploy to staging and test (the product appears in the
   dashboard and on pricing with a Beta badge), then set `status: live`.

**Nothing else needs editing**: header, pricing, dashboard, docs navigation, usage and billing
read the registry. If something does need editing, treat it as a bug in the platform.

## Statuses

| Status | Website | Dashboard | API |
|---|---|---|---|
| `hidden` | Not shown anywhere | Not shown | 404 |
| `coming_soon` | Badge + waitlist form, not purchasable | Not shown | 501 after key/scope checks |
| `beta` | Beta badge, purchasable if it has plans | Shown (add or request access) | Enabled |
| `live` | Listed, purchasable | Shown | Enabled |

Staging can try a status without a code change: set
`PRODUCT_STATUS_OVERRIDES=price-watch=beta` in Render (comma-separate several). Pages and API
access follow it immediately; the interactive API reference updates on the next restart.

## How the shared pieces work

- **One account, one key system.** A key with no explicit scopes (all customer keys) gets
  every scope of the products its account has, so adding a product needs no new key.
  Administrators can issue restricted keys (`POST /v1/admin/api-keys` with `"scopes": [...]`).
- **Usage** rows carry `product_id`; each product has its own monthly allowance
  (`/v1/account` shows usage per product per month).
- **Billing.** One Stripe subscription per customer, one item per product. New accounts start
  with the first product in the registry (the sign-up product). Other products are added from
  the dashboard (`POST /v1/billing/add-product`); access starts when Stripe confirms through the
  `customer.subscription.updated` webhook, which also ends products removed from the
  subscription.
- **Errors**: `{"error": {"code", "message", "product"}, "detail": "<message>"}` everywhere
  (`detail` is kept for integrations written before the platform).
- **Legacy paths** of the first product (`/v1/extract-*`, `/v1/commercial-invoice/*`) stay as
  deprecated aliases. Never remove a path customers may use.
