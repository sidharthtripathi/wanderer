"""Cities with an available curated catalogue."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.models.city import City

router = APIRouter(prefix="/v1/cities", tags=["cities"])


@router.get("")
async def get_cities(db: Annotated[AsyncSession, Depends(get_session)]) -> list[dict]:
    cities = (
        await db.scalars(select(City).where(City.is_seed.is_(True)).order_by(City.name))
    ).all()
    return [{"id": str(city.id), "name": city.name, "country": city.country} for city in cities]
