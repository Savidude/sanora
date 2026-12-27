"""API endpoint for the learner's experience points (XP)."""

from fastapi import APIRouter, Depends, HTTPException

from config.auth import get_cognito_sub
from exceptions import XpStoreError
from v1.models.xp import XpTotal
from v1.service.xp.store import XpStore, xp_store

xp_router = APIRouter(prefix="/xp", tags=["xp"])


@xp_router.get("")
async def get_xp(
    user_sub: str = Depends(get_cognito_sub),
    store: XpStore = Depends(xp_store),
) -> XpTotal:
    """Return the caller's total XP and level: 0 XP and level 1 if new."""
    try:
        return XpTotal(total=store.total(user_sub))
    except XpStoreError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
