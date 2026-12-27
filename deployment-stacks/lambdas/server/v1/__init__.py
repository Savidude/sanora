"""
Version 1 of the messaging API
"""

from fastapi import APIRouter

from .api.daily import chat_router, selection_router
from .api.xp import xp_router

v1_router = APIRouter(prefix="/v1", tags=["v1"])
v1_router.include_router(chat_router)
v1_router.include_router(selection_router)
v1_router.include_router(xp_router)
