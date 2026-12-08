from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.db.session import get_session

router = APIRouter(tags=["health"])
log = get_logger(__name__)


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(
    db: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> dict[str, str | bool]:
    try:
        await db.execute(text("SELECT 1"))
        if not await redis.ping():
            raise RuntimeError("Redis ping failed")
    except Exception as exc:
        log.exception("readiness_failed")
        raise HTTPException(503, "Session storage unavailable.") from exc
    return {"status": "ready", "guide_configured": bool(get_settings().google_api_key)}
