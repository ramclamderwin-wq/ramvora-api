"""RAMVORA product registry (single source of truth for every product).

Everything product-specific on the site, dashboard, docs, scopes, metering and
billing is read from ``products.yaml`` through this module. Adding a product is
one YAML entry plus one ``app/products/<module>/router.py`` (see
docs/ADDING_A_PRODUCT.md).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

STATUSES = ("live", "beta", "coming_soon", "hidden")
REGISTRY_PATH = Path(__file__).with_name("products.yaml")
_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_SCOPE_RE = re.compile(r"^[a-z][a-z0-9-]*:(read|write)$")


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    price_usd_month: float
    monthly_quota: int
    stripe_price_env: str | None = None   # None = free plan (no Stripe price)
    quota_env: str | None = None

    @property
    def is_free(self) -> bool:
        return not self.stripe_price_env

    @property
    def stripe_price_id(self) -> str | None:
        return (os.getenv(self.stripe_price_env) or None) if self.stripe_price_env else None

    @property
    def quota(self) -> int:
        if self.quota_env and os.getenv(self.quota_env):
            return int(os.environ[self.quota_env])
        return self.monthly_quota


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    tagline: str
    summary: str
    declared_status: str
    module: str | None
    api_prefix: str
    docs_slug: str
    icon: str
    scopes: tuple[str, ...]
    usage_unit: str
    features: tuple[str, ...] = ()
    example_request: str | None = None
    example_response: str | None = None
    free_quota_per_month: int | None = None
    plans: tuple[Plan, ...] = field(default_factory=tuple)
    playground: dict[str, str] | None = None

    @property
    def status(self) -> str:
        """Declared status, unless PRODUCT_STATUS_OVERRIDES says otherwise (staging tests)."""
        return _status_overrides().get(self.id, self.declared_status)

    @property
    def visible(self) -> bool:
        return self.status != "hidden"

    @property
    def api_enabled(self) -> bool:
        return self.status in ("live", "beta")

    @property
    def purchasable(self) -> bool:
        return self.api_enabled and bool(self.plans)

    def plan(self, plan_id: str) -> Plan | None:
        return next((p for p in self.plans if p.id == plan_id), None)

    @property
    def paid_plans(self) -> tuple[Plan, ...]:
        return tuple(p for p in self.plans if not p.is_free)

    @property
    def free_plan(self) -> Plan | None:
        return next((p for p in self.plans if p.is_free), None)

    def public_dict(self) -> dict[str, Any]:
        """What the website and dashboard may show (no env var names)."""
        return {
            "id": self.id, "name": self.name, "tagline": self.tagline, "summary": self.summary,
            "status": self.status, "api_prefix": self.api_prefix, "docs_slug": self.docs_slug,
            "icon": self.icon, "scopes": list(self.scopes), "usage_unit": self.usage_unit,
            "features": list(self.features), "free_quota_per_month": self.free_quota_per_month,
            "purchasable": self.purchasable, "playground": self.playground if self.api_enabled else None,
            "plans": [{"id": p.id, "name": p.name, "price_usd_month": p.price_usd_month,
                       "monthly_quota": p.quota, "free": p.is_free} for p in self.plans] if self.api_enabled else [],
        }


def _status_overrides() -> dict[str, str]:
    raw = os.getenv("PRODUCT_STATUS_OVERRIDES", "")
    out: dict[str, str] = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        name, _, status = part.partition("=")
        if status.strip() in STATUSES:
            out[name.strip()] = status.strip()
    return out


def _parse(entry: dict[str, Any]) -> Product:
    pid = str(entry["id"])
    if not _ID_RE.match(pid):
        raise ValueError(f"Invalid product id {pid!r}")
    status = entry.get("status", "hidden")
    if status not in STATUSES:
        raise ValueError(f"{pid}: status must be one of {STATUSES}")
    scopes = tuple(entry.get("scopes") or ())
    for scope in scopes:
        if not _SCOPE_RE.match(scope) or not scope.startswith(pid + ":"):
            raise ValueError(f"{pid}: scope {scope!r} must look like '{pid}:read' or '{pid}:write'")
    prefix = str(entry["api_prefix"])
    if not prefix.startswith("/v1/") or prefix.endswith("/"):
        raise ValueError(f"{pid}: api_prefix must start with /v1/ and not end with /")
    plans = tuple(Plan(**plan) for plan in entry.get("plans") or ())
    return Product(
        id=pid, name=entry["name"], tagline=entry["tagline"], summary=entry.get("summary", ""),
        declared_status=status, module=entry.get("module"), api_prefix=prefix,
        docs_slug=entry.get("docs_slug", pid), icon=entry.get("icon", "box"), scopes=scopes,
        usage_unit=entry.get("usage_unit", "requests"), features=tuple(entry.get("features") or ()),
        example_request=entry.get("example_request"), example_response=entry.get("example_response"),
        free_quota_per_month=entry.get("free_quota_per_month"), plans=plans,
        playground=entry.get("playground"),
    )


@lru_cache(maxsize=1)
def _load() -> tuple[Product, ...]:
    entries = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or []
    products = tuple(_parse(e) for e in entries)
    ids = [p.id for p in products]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate product ids in products.yaml")
    prefixes = [p.api_prefix for p in products]
    if len(prefixes) != len(set(prefixes)):
        raise ValueError("Duplicate api_prefix in products.yaml")
    return products


def all_products() -> tuple[Product, ...]:
    """Every product including hidden ones (for routing and metering)."""
    return _load()


def visible_products() -> list[Product]:
    return [p for p in _load() if p.visible]


def get_product(product_id: str) -> Product | None:
    return next((p for p in _load() if p.id == product_id), None)


def default_product() -> Product:
    """The original product: legacy paths, legacy keys and legacy usage rows belong to it."""
    return _load()[0]


def all_scopes() -> set[str]:
    return {s for p in _load() for s in p.scopes}


# Paths outside a product prefix that belong to the first product (old paths, and bank statements).
_LEGACY_PREFIXES = ("/v1/extract-", "/v1/commercial-invoice/",
                    "/v1/statements/")   # bank statements share the Invoices plan (2026-12-14)


def product_for_path(path: str) -> Product | None:
    for product in _load():
        if path == product.api_prefix or path.startswith(product.api_prefix + "/"):
            return product
    if path.startswith(_LEGACY_PREFIXES):
        return default_product()
    return None


def price_lookup() -> dict[str, tuple[Product, Plan]]:
    """Configured Stripe price ID -> (product, plan), across every product."""
    out: dict[str, tuple[Product, Plan]] = {}
    for product in _load():
        for plan in product.plans:
            if plan.stripe_price_id:
                out[plan.stripe_price_id] = (product, plan)
    return out
