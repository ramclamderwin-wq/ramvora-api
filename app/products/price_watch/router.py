"""RAMVORA Price Watch (coming soon): stub router.

Every route goes through ``product_access``. While the registry status is
``coming_soon`` it answers 501 Not Implemented in the shared error format (after
the key and scope checks, so a key without ``price-watch:read`` gets a clear 403).
"""
from fastapi import APIRouter, Depends

from app.platform import ApiError, product_access

PRODUCT_ID = "price-watch"
router = APIRouter()
_read = product_access(PRODUCT_ID, "price-watch:read")


@router.get("/alerts", summary="List price-change alerts (coming soon)")
def list_alerts(key_record: dict = Depends(_read)) -> dict:
    raise ApiError(501, "not_implemented", "Price Watch alerts are not built yet.", PRODUCT_ID)


@router.get("/items", summary="Tracked items and their latest prices (coming soon)")
def list_items(key_record: dict = Depends(_read)) -> dict:
    raise ApiError(501, "not_implemented", "Price Watch item tracking is not built yet.", PRODUCT_ID)
