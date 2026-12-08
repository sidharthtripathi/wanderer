"""Validated place tools shared by the conversation and map."""

import asyncio
import json
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.memory.instance import get_instance
from app.models.city import City
from app.models.memory_instance import MemoryInstance
from app.models.poi import POI

log = get_logger(__name__)


class Coordinates(BaseModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180, allow_inf_nan=False)


class SearchPlaces(BaseModel):
    query: str = Field(min_length=1, max_length=160)
    vibe: str | None = Field(default=None, max_length=48)
    radius_m: int = Field(default=20_000, ge=100, le=40_000)
    limit: int = Field(default=6, ge=1, le=12)


class RecallPlace(BaseModel):
    poi_id: UUID


@dataclass
class ToolContext:
    db: AsyncSession
    user_id: UUID
    city_id: UUID | None = None
    location: Coordinates | None = None


def definitions() -> list[dict]:
    return [
        {
            "name": "search_pois",
            "description": (
                "Find nearby verified places using the session location. "
                "Use catalogue keywords such as scenic, quiet, lake, walk or drive. "
                "For alternatives use OR between keywords. Add an optional vibe tag."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "vibe": {"type": "string"},
                    "radius_m": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
        {
            "name": "recall_user_instance",
            "description": "Recall the user's specific reaction to a verified place.",
            "parameters": {
                "type": "object",
                "properties": {"poi_id": {"type": "string"}},
                "required": ["poi_id"],
            },
        },
    ]


def nearby_places_query(args: SearchPlaces, ctx: ToolContext) -> Select | None:
    if ctx.location is not None:
        origin = func.ST_SetSRID(func.ST_MakePoint(ctx.location.lng, ctx.location.lat), 4326)
    elif ctx.city_id is not None:
        origin = select(City.centroid).where(City.id == ctx.city_id).scalar_subquery()
    else:
        return None

    distance = func.ST_Distance(POI.location, origin).label("distance_m")
    location_geom = func.ST_AsGeoJSON(POI.location).label("location")
    document = func.to_tsvector(
        "simple",
        func.concat_ws(" ", POI.name, POI.category, func.array_to_string(POI.vibe_tags, " ")),
    )
    terms = func.websearch_to_tsquery("simple", args.query)
    relevance = func.ts_rank(document, terms)
    stmt = (
        select(POI, distance, location_geom, MemoryInstance.sentiment)
        .outerjoin(
            MemoryInstance,
            and_(MemoryInstance.poi_id == POI.id, MemoryInstance.user_id == ctx.user_id),
        )
        .where(
            POI.is_closed.is_(False),
            func.ST_DWithin(POI.location, origin, args.radius_m),
            document.op("@@")(terms),
        )
        .order_by(
            relevance.desc(), func.coalesce(MemoryInstance.sentiment, 0).desc(), distance, POI.id
        )
        .limit(args.limit)
    )
    if args.vibe:
        stmt = stmt.where(POI.vibe_tags.contains([args.vibe.lower().strip()]))
    return stmt


async def search_places(args: SearchPlaces, ctx: ToolContext) -> dict:
    stmt = nearby_places_query(args, ctx)
    if stmt is None:
        return {"error": "location_required", "message": "Share your location or choose a city."}

    rows = (await ctx.db.execute(stmt)).all()
    results = []
    for poi, distance, location, reaction in rows:
        lng, lat = json.loads(location)["coordinates"]
        results.append(
            {
                "id": str(poi.id),
                "name": poi.name,
                "description": poi.description,
                "category": poi.category,
                "vibe_tags": poi.vibe_tags,
                "distance_m": round(distance),
                "lat": lat,
                "lng": lng,
                "reaction": reaction,
                "source": poi.source,
                "source_ref": poi.source_ref,
            }
        )
    return {"results": results}


async def execute(tool_name: str, args: dict, ctx: ToolContext) -> dict:
    try:
        async with asyncio.timeout(get_settings().tool_default_timeout_ms / 1000):
            if tool_name == "search_pois":
                return await search_places(SearchPlaces.model_validate(args), ctx)
            if tool_name == "recall_user_instance":
                place = RecallPlace.model_validate(args)
                instance = await get_instance(ctx.db, ctx.user_id, place.poi_id)
                if instance is None:
                    return {"found": False}
                return {"found": True, "sentiment": instance.sentiment, "note": instance.note}
            return {"error": "unknown_tool"}
    except ValidationError:
        return {"error": "invalid_arguments"}
    except TimeoutError:
        log.warning("tool_timeout", tool=tool_name)
        return {"error": "timeout"}
    except Exception:
        log.exception("tool_failed", tool=tool_name)
        return {"error": "unavailable"}
