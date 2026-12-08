"""Authenticated sessions, location updates, and streamed conversation."""

import asyncio
import json
from typing import Annotated, Literal
from uuid import UUID

import redis.asyncio as redis
from fastapi import APIRouter, Depends, HTTPException
from geoalchemy2 import Geography
from pydantic import BaseModel, Field, model_validator
from redis.exceptions import LockError
from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.gemini import get_client
from app.conversation.planner import ConversationPlanner
from app.conversation.streaming import stream_sse
from app.conversation.tools import Coordinates, SearchPlaces, ToolContext, search_places
from app.core.auth import CurrentUser
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.db.session import get_session
from app.horizon.planner import (
    DirectionsUnavailableError,
    Profile,
    Route,
    get_directions,
    route_progress,
)
from app.memory.instance import upsert_instance
from app.memory.profile import get_profile, update_profile
from app.memory.summarizer import extract_profile_updates, generate_session_summary
from app.models.city import City
from app.models.poi import POI
from app.models.session import Session
from app.models.user import User
from app.services.sessions import (
    HISTORY_TTL,
    LOCK_KEY,
    ROUTE_KEY,
    create_session,
    end_session_record,
    get_conversation_history,
    get_owned_session,
    save_turn,
)

log = get_logger(__name__)
router = APIRouter(prefix="/v1/sessions", tags=["sessions"])
Database = Annotated[AsyncSession, Depends(get_session)]
Redis = Annotated[redis.Redis, Depends(get_redis)]
TURN_TIMEOUT = 60


class CreateSessionRequest(BaseModel):
    mode: Literal["text", "voice"] = "text"
    city_id: UUID | None = None
    user_lat: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    user_lng: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_location_pair(self) -> "CreateSessionRequest":
        if (self.user_lat is None) != (self.user_lng is None):
            raise ValueError("Latitude and longitude must be supplied together.")
        return self

    def coordinates(self) -> Coordinates | None:
        if self.user_lat is None or self.user_lng is None:
            return None
        return Coordinates(lat=self.user_lat, lng=self.user_lng)


class CreateSessionResponse(BaseModel):
    session_id: UUID
    city: str | None = None


class SendMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000, pattern=r"\S")


class RouteRequest(BaseModel):
    poi_id: UUID
    profile: Profile = "driving"


class PlaceReaction(BaseModel):
    liked: bool
    note: str | None = Field(default=None, max_length=280)


class EndSessionResponse(BaseModel):
    session_id: UUID
    summary: str
    earned_points: int = 0


async def owned_session(
    db: AsyncSession, session_id: UUID, auth: CurrentUser, *, include_ended: bool = False
) -> tuple[Session, User]:
    pair = await get_owned_session(db, session_id, auth.firebase_uid, include_ended=include_ended)
    if pair is None:
        raise HTTPException(404, "Session not found or already ended.")
    return pair


def session_coordinates(session: Session) -> Coordinates | None:
    if session.user_lat is None or session.user_lng is None:
        return None
    return Coordinates(lat=session.user_lat, lng=session.user_lng)


@router.post("", response_model=CreateSessionResponse)
async def create_session_endpoint(
    body: CreateSessionRequest, auth: CurrentUser, db: Database, rds: Redis
) -> CreateSessionResponse:
    if body.mode == "voice":
        raise HTTPException(501, "Voice sessions are not yet available.")
    location = body.coordinates()
    city = await db.get(City, body.city_id) if body.city_id else None
    if body.city_id and city is None:
        raise HTTPException(404, "City not found.")
    if city is None and location is not None:
        origin = func.ST_SetSRID(func.ST_MakePoint(location.lng, location.lat), 4326)
        city = await db.scalar(
            select(City)
            .where(func.ST_DWithin(City.centroid, origin, 40_000))
            .order_by(func.ST_Distance(City.centroid, origin))
            .limit(1)
        )
    await db.execute(
        pg_insert(User)
        .values(firebase_uid=auth.firebase_uid)
        .on_conflict_do_nothing(index_elements=[User.firebase_uid])
    )
    user_id = await db.scalar(select(User.id).where(User.firebase_uid == auth.firebase_uid))
    session = await create_session(
        db,
        rds,
        user_id=user_id,
        mode=body.mode,
        city_id=city.id if city else None,
        location=location,
    )
    return CreateSessionResponse(session_id=session.id, city=city.name if city else None)


@router.put("/{session_id}/location", status_code=204)
async def update_location(
    session_id: UUID, body: Coordinates, auth: CurrentUser, db: Database, rds: Redis
) -> None:
    try:
        async with rds.lock(
            LOCK_KEY.format(sid=session_id), timeout=TURN_TIMEOUT + 15, blocking=False
        ):
            session, _ = await owned_session(db, session_id, auth)
            session.user_lat, session.user_lng = body.lat, body.lng
            await db.commit()
    except LockError as exc:
        raise HTTPException(409, "The guide is finishing a request. Try again.") from exc


@router.get("/{session_id}/places")
async def get_places(
    session_id: UUID,
    auth: CurrentUser,
    db: Database,
    query: str = "scenic",
    vibe: str | None = None,
    radius_m: int = 25_000,
):
    session, user = await owned_session(db, session_id, auth)
    try:
        search = SearchPlaces(query=query, vibe=vibe, radius_m=radius_m)
    except ValueError as exc:
        raise HTTPException(422, "Invalid place query.") from exc
    return await search_places(
        search,
        ToolContext(
            db=db, user_id=user.id, city_id=session.city_id, location=session_coordinates(session)
        ),
    )


@router.put("/{session_id}/places/{poi_id}/reaction", status_code=204)
async def react_to_place(
    session_id: UUID,
    poi_id: UUID,
    body: PlaceReaction,
    auth: CurrentUser,
    db: Database,
) -> None:
    _, user = await owned_session(db, session_id, auth)
    if await db.get(POI, poi_id) is None:
        raise HTTPException(404, "Place not found.")
    await upsert_instance(db, user.id, poi_id, 1 if body.liked else -1, body.note)


@router.post("/{session_id}/messages")
async def send_message(
    session_id: UUID, body: SendMessageRequest, auth: CurrentUser, db: Database, rds: Redis
):
    await owned_session(db, session_id, auth)
    await db.rollback()
    if not get_settings().google_api_key:
        raise HTTPException(503, "The guide is unavailable. You can still browse nearby places.")

    async def turn():
        try:
            async with rds.lock(
                LOCK_KEY.format(sid=session_id),
                timeout=TURN_TIMEOUT + 15,
                blocking=False,
                thread_local=False,
            ):
                session, user = await owned_session(db, session_id, auth)
                user_id, city_id, language = user.id, session.city_id, user.language
                location = session_coordinates(session)
                city = await db.get(City, city_id) if city_id else None
                city_name = city.name if city else None
                await db.rollback()
                history = await get_conversation_history(rds, session_id)
                planner = ConversationPlanner(get_client(), db, rds)
                full_response: list[str] = []
                failed = False
                async with asyncio.timeout(TURN_TIMEOUT):
                    async for event in planner.plan_turn(
                        session_id,
                        user_id,
                        body.text,
                        city_name,
                        history,
                        city_id,
                        location,
                        language,
                    ):
                        if event["type"] == "token":
                            full_response.append(event["delta"])
                        elif event["type"] == "error":
                            failed = True
                        yield event
                answer = "".join(full_response)
                if not failed and answer.strip():
                    if not await save_turn(rds, session_id, body.text, answer):
                        yield {"type": "error", "message": "This session has expired."}
                elif not failed:
                    yield {"type": "error", "message": "The guide returned an empty response."}
        except LockError:
            yield {"type": "error", "message": "The guide is finishing a request. Try again."}
        except HTTPException as exc:
            yield {"type": "error", "message": exc.detail}
        except TimeoutError:
            yield {"type": "error", "message": "The guide took too long to respond."}
        except Exception:
            log.exception("send_message_failed", session_id=str(session_id))
            yield {"type": "error", "message": "The guide couldn't finish that turn."}

    return stream_sse(turn())


@router.post("/{session_id}/end", response_model=EndSessionResponse)
async def end_session(
    session_id: UUID,
    auth: CurrentUser,
    db: Database,
    rds: Redis,
) -> EndSessionResponse:
    try:
        async with rds.lock(
            LOCK_KEY.format(sid=session_id), timeout=TURN_TIMEOUT + 15, blocking=False
        ):
            session, user = await owned_session(db, session_id, auth, include_ended=True)
            if session.ended_at is not None:
                return EndSessionResponse(
                    session_id=session_id, summary=session.summary or "Session completed."
                )
            user_id = user.id
            profile = await get_profile(db, user_id)
            await db.rollback()
            history = await get_conversation_history(rds, session_id)
            summary = "Session completed."
            if history and get_settings().google_api_key:
                try:
                    async with asyncio.timeout(20):
                        client = get_client()
                        summary = await generate_session_summary(client, history)
                        updates = await extract_profile_updates(client, history, profile)
                        if updates:
                            await update_profile(db, user_id, updates)
                except TimeoutError:
                    log.warning("session_summary_timeout", session_id=str(session_id))
            await end_session_record(db, rds, session_id, summary)
    except LockError as exc:
        raise HTTPException(409, "The guide is finishing a request. Try again.") from exc
    return EndSessionResponse(session_id=session_id, summary=summary)


@router.post("/{session_id}/route", response_model=Route)
async def select_route(
    session_id: UUID,
    body: RouteRequest,
    auth: CurrentUser,
    db: Database,
    rds: Redis,
) -> Route:
    session, _ = await owned_session(db, session_id, auth)
    location = session_coordinates(session)
    if location is None:
        raise HTTPException(422, "Share your location to get a route.")
    destination = (
        await db.execute(
            select(POI.name, func.ST_AsGeoJSON(POI.location)).where(
                POI.id == body.poi_id, POI.is_closed.is_(False)
            )
        )
    ).one_or_none()
    if destination is None:
        raise HTTPException(404, "Place not found.")
    name, geometry = destination
    lng, lat = json.loads(geometry)["coordinates"]
    await db.rollback()
    token = get_settings().mapbox_access_token
    if not token:
        raise HTTPException(503, "Directions are unavailable.")
    try:
        route = await get_directions(
            token, location, Coordinates(lat=lat, lng=lng), body.poi_id, name, body.profile
        )
    except DirectionsUnavailableError as exc:
        raise HTTPException(502, str(exc)) from exc
    try:
        async with rds.lock(LOCK_KEY.format(sid=session_id), timeout=15, blocking=False):
            await owned_session(db, session_id, auth)
            await rds.set(ROUTE_KEY.format(sid=session_id), route.model_dump_json(), ex=HISTORY_TTL)
    except LockError as exc:
        raise HTTPException(409, "The guide is finishing a request. Try again.") from exc
    return route


@router.get("/{session_id}/horizon")
async def get_horizon(session_id: UUID, auth: CurrentUser, db: Database, rds: Redis) -> dict:
    session, _ = await owned_session(db, session_id, auth)
    raw_route = await rds.get(ROUTE_KEY.format(sid=session_id))
    location = session_coordinates(session)
    if not raw_route or location is None:
        return {"session_id": session_id, "pois": []}

    route = Route.model_validate_json(raw_route)
    elapsed, offset = route_progress(route, location)
    if offset > 250:
        return {"session_id": session_id, "pois": [], "off_route": True}

    geometry = json.dumps({"type": "LineString", "coordinates": route.coordinates})
    corridor = cast(func.ST_GeomFromGeoJSON(geometry), Geography)
    origin = func.ST_SetSRID(func.ST_MakePoint(location.lng, location.lat), 4326)
    rows = (
        await db.execute(
            select(POI, func.ST_AsGeoJSON(POI.location))
            .where(
                POI.is_closed.is_(False),
                POI.id != route.destination_id,
                func.ST_DWithin(POI.location, corridor, 350),
                func.ST_DWithin(POI.location, origin, 30_000),
            )
            .order_by(func.ST_Distance(POI.location, origin))
            .limit(60)
        )
    ).all()
    ahead = []
    for poi, position in rows:
        lng, lat = json.loads(position)["coordinates"]
        at_place, deviation = route_progress(route, Coordinates(lat=lat, lng=lng))
        eta = at_place - elapsed
        if 60 <= eta <= 3600 and deviation <= 350:
            ahead.append(
                {
                    "id": str(poi.id),
                    "name": poi.name,
                    "description": poi.description,
                    "lat": lat,
                    "lng": lng,
                    "eta_s": round(eta),
                    "source_ref": poi.source_ref,
                }
            )
    ahead.sort(key=lambda place: place["eta_s"])
    return {"session_id": session_id, "pois": ahead[:10], "off_route": False}
