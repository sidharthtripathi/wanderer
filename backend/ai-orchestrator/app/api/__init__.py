from fastapi import APIRouter

from app.api import cities, health, sessions

router = APIRouter()
router.include_router(health.router)
router.include_router(sessions.router)
router.include_router(cities.router)
