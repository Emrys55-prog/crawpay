"""Routes called by merchants' own servers. Phase 6 adds STK Push beside these."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.security import require_merchant
from app.services.clients.authentication import Merchant

router = APIRouter(prefix="/merchant", tags=["merchant API"])


@router.get("/me")
def me(merchant: Merchant = Depends(require_merchant)) -> dict:
    """Lets a developer check a key before taking payments."""
    return {"success": True, "data": {"name": merchant.name, "environment": merchant.environment}}
