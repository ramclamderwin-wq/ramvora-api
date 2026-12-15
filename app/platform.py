"""Shared platform services used by every RAMVORA product.

- ``product_access(product_id, scope)``: one dependency that every product route
  uses. Order: hidden product -> 404; key check -> 401/402/403; scope -> 403;
  coming-soon product -> 501. Returns the key record.
- One error format for every product:
  ``{"error": {"code", "message", "product"}, "detail": message}``.
  ``detail`` is kept because existing clients read it (it was the only field before).
- ``quota_for`` / metering helpers: usage is always recorded with a product id.
- ``mount_products``: includes each product's router at its registry ``api_prefix``
  with an OpenAPI tag named after the product, so the API reference groups itself.
"""
from __future__ import annotations

import importlib
import logging
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.products import all_products, get_product, product_for_path
from app.security import customer_products, key_scopes

logger = logging.getLogger("invoice_api")

_CODES = {
    400: "bad_request", 401: "unauthorized", 402: "payment_required", 403: "forbidden",
    404: "not_found", 405: "method_not_allowed", 408: "timeout", 409: "conflict",
    413: "payload_too_large", 415: "unsupported_media_type", 422: "invalid_request",
    429: "rate_limited", 500: "internal_error", 501: "not_implemented", 502: "upstream_error",
    503: "unavailable",
}


class ApiError(HTTPException):
    """HTTPException with a machine-readable code (and optional product)."""

    def __init__(self, status_code: int, code: str, message: str, product: str | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(status_code=status_code, detail=message, headers=headers)
        self.code = code
        self.product = product


def error_body(status: int, message: Any, *, code: str | None = None, product: str | None = None,
               path: str = "") -> dict[str, Any]:
    if product is None:
        found = product_for_path(path)
        product = found.id if found else None
    text = message if isinstance(message, str) else "The request is not valid."
    if code is None:
        code = _CODES.get(status, "error")
        if status == 429 and isinstance(message, str) and "usage limit" in message.lower():
            code = "quota_exceeded"
        elif status == 403 and isinstance(message, str) and "billing review" in message.lower():
            code = "access_on_hold"
    return {"error": {"code": code, "message": text, "product": product}, "detail": message}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        body = error_body(exc.status_code, exc.detail, code=getattr(exc, "code", None),
                          product=getattr(exc, "product", None), path=request.url.path)
        return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        # ``detail`` keeps FastAPI's usual list of field errors for existing clients.
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        message = f"Invalid value for '{where}': {first.get('msg', 'invalid')}" if where else "The request is not valid."
        body = error_body(422, message, code="invalid_request", path=request.url.path)
        body["detail"] = jsonable(exc.errors())
        return JSONResponse(body, status_code=422)


def jsonable(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from fastapi.encoders import jsonable_encoder
    return jsonable_encoder(errors)


# --------------------------------------------------------------------------- access

def product_access(product_id: str, scope: str):
    """FastAPI dependency factory: the single gate for every product route."""
    product = get_product(product_id)
    if product is None or scope not in product.scopes:
        raise ValueError(f"Scope {scope!r} is not declared for product {product_id!r} in products.yaml")

    def dependency(request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        current = get_product(product_id)
        if current is None or not current.visible:
            raise ApiError(404, "not_found", "Not found.", product_id)
        from app.main import require_api_key  # shared key checks (holds, grace, revocation)
        record = require_api_key(request, authorization)
        if scope not in key_scopes(record):
            raise ApiError(
                403, "insufficient_scope",
                f"This API key does not have the '{scope}' scope needed for {current.name}. "
                "Add the product from your dashboard, or use a key that includes it.",
                product_id,
            )
        if not current.api_enabled:
            raise ApiError(501, "not_implemented",
                           f"{current.name} is coming soon and is not available yet.", product_id)
        return record

    dependency.__name__ = f"access_{product_id.replace('-', '_')}_{scope.split(':')[1]}"
    return dependency


def quota_for(record: dict[str, Any], product_id: str) -> int:
    """Monthly allowance for this product on this account (0 if the customer lacks it)."""
    owned = customer_products(record).get(product_id)
    if not owned:
        return 0
    from app.security import bonus_pages
    # Plus any free extra pages the owner gave for this month (they lapse at the next reset).
    return int(owned["monthly_limit"]) + bonus_pages(int(record["id"]), product_id)


# --------------------------------------------------------------------------- mounting

def mount_products(app: FastAPI) -> list[str]:
    """Include every product router from the registry. Returns mounted product ids."""
    mounted = []
    for product in all_products():
        if not product.module:
            continue
        module = importlib.import_module(f"app.products.{product.module}.router")
        tag = product.name + (" (beta)" if product.status == "beta" else
                              " (coming soon)" if product.status == "coming_soon" else "")
        in_schema = product.visible
        app.include_router(module.router, prefix=product.api_prefix, tags=[tag], include_in_schema=in_schema)
        legacy = getattr(module, "legacy_router", None)
        if legacy is not None:
            app.include_router(legacy, tags=[tag], include_in_schema=in_schema)
        mounted.append(product.id)
    return mounted
