"""A stand-in for a marketplace partner's REST API.

The pipeline needs a real HTTP endpoint to extract from. This one behaves like a
typical partner API (paging, an `updated_since` filter, nested documents) and
serves the sample file, so the project works offline and without third-party
keys. Point REST_API_URL at a real service to replace it, and set
ENABLE_PARTNER_DEMO=false to switch it off.
"""

import json
from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Query

from config.settings import SAMPLE_DIR

router = APIRouter(prefix="/partner-demo", tags=["Partner demo source"])


@lru_cache
def _orders() -> list[dict]:
    return json.loads((SAMPLE_DIR / "marketplace_api_orders.json").read_text(encoding="utf-8"))


@router.get("/orders", summary="Marketplace orders, paged")
def list_partner_orders(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=1000)] = 200,
    updated_since: Annotated[datetime | None, Query(description="Only orders changed at or after this time")] = None,
) -> dict:
    orders = _orders()
    if updated_since:
        moment = updated_since.replace(tzinfo=None).isoformat()
        orders = [order for order in orders if order["updated_at"] >= moment]
    start = (page - 1) * page_size
    return {
        "page": page,
        "page_size": page_size,
        "total": len(orders),
        "total_pages": max(1, -(-len(orders) // page_size)),
        "data": orders[start : start + page_size],
    }
