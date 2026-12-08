"""Exercise the pilot with a scripted Gemini SDK and real PostGIS/Redis when available."""

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from google.genai import types
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import sessions
from app.conversation.planner import ConversationPlanner
from app.conversation.tools import Coordinates, SearchPlaces, ToolContext, nearby_places_query
from app.core.auth import AuthContext, require_auth
from app.core.redis import get_redis
from app.db.session import get_session
from app.horizon.planner import DirectionsUnavailableError, Route, get_directions, route_progress
from app.main import create_app
from app.models.session import Session
from app.services.sessions import HISTORY_KEY, LOCK_KEY, STATE_KEY, save_turn

INFRA = Path(__file__).resolve().parents[3] / "infra"
CITY_ID = "2a829230-2975-4d85-8235-86ae838b3926"
TEST_TOKEN = "scripted-model-for-tests"


def tool_call(name: str, args: dict, identifier: str) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=name, args=args, id=identifier))


class ScriptedModel:
    def __init__(self, rounds: list[list[types.Part]]):
        self.aio = SimpleNamespace(models=self)
        self.rounds = rounds
        self.requests: list[dict] = []

    async def generate_content_stream(self, **request):
        self.requests.append({**request, "contents": list(request["contents"])})
        selected = self.rounds.pop(0)

        async def stream() -> AsyncIterator[types.GenerateContentResponse]:
            for part in selected:
                yield types.GenerateContentResponse(
                    candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))],
                )

        return stream()


async def test_planner_relays_all_tools_and_awaits_the_stream(monkeypatch):
    model = ScriptedModel(
        [
            [tool_call("search_pois", {"query": "scenic"}, "1")],
            [tool_call("recall_user_instance", {"poi_id": str(uuid4())}, "2")],
            [types.Part(text="Private reasoning", thought=True), types.Part(text="Try the lake.")],
        ]
    )

    async def execute(name, args, ctx):
        assert ctx.location == Coordinates(lat=28.45, lng=77.03)
        return {"retrieved": name}

    async def empty(*args):
        return ""

    monkeypatch.setattr("app.conversation.planner.execute", execute)
    monkeypatch.setattr("app.conversation.planner.profile_to_prompt_fragment", empty)
    monkeypatch.setattr("app.memory.mood.MoodManager.mood_to_prompt_fragment", empty)
    db = SimpleNamespace(rollback=empty)
    planner = ConversationPlanner(model, db, None)
    response = [
        event
        async for event in planner.plan_turn(
            uuid4(),
            uuid4(),
            "Find a quiet drive",
            "Gurugram",
            [],
            location=Coordinates(lat=28.45, lng=77.03),
        )
    ]

    assert [item["type"] for item in response] == [
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "token",
    ]
    assert response[-1]["delta"] == "Try the lake."
    last_input = model.requests[-1]["contents"]
    assert last_input[-1].parts[0].function_response.id == "2"
    assert last_input[-3].parts[0].function_response.id == "1"


def test_spatial_search_requires_location_and_has_bound_parameters():
    query = SearchPlaces(query="scenic lake", radius_m=1357)
    context = ToolContext(db=None, user_id=uuid4())
    assert nearby_places_query(query, context) is None
    context.location = Coordinates(lat=28.46, lng=77.03)
    compiled = nearby_places_query(query, context).compile()
    assert "ST_DWithin" in str(compiled)
    assert "1357" not in str(compiled)
    assert 1357 in compiled.params.values()


def test_route_progress_and_off_route_detection():
    route = Route(
        destination_id=uuid4(),
        destination_name="Example",
        profile="driving",
        coordinates=[(77.0, 28.0), (77.1, 28.0), (77.2, 28.0)],
        distance_m=19_500,
        duration_s=1200,
    )
    elapsed, offset = route_progress(route, Coordinates(lat=28.0, lng=77.1))
    assert elapsed == pytest.approx(600)
    assert offset == pytest.approx(0)
    elapsed, offset = route_progress(route, Coordinates(lat=28.01, lng=77.1))
    assert elapsed == pytest.approx(600)
    assert offset > 1000


async def test_directions_rejects_no_routes(monkeypatch):
    client_type = httpx.AsyncClient
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"routes": []}))
    monkeypatch.setattr(
        "app.horizon.planner.httpx.AsyncClient",
        lambda **kwargs: client_type(transport=transport, **kwargs),
    )
    coords = Coordinates(lat=28.0, lng=77.1)
    with pytest.raises(DirectionsUnavailableError):
        await get_directions(TEST_TOKEN, coords, coords, uuid4(), "Place", "walking")


@pytest.fixture
async def backing_services():
    dsn = os.environ.get("WANDERER_TEST_DATABASE_URL")
    redis_url = os.environ.get("WANDERER_TEST_REDIS_URL")
    if not dsn or not redis_url:
        pytest.skip("Set WANDERER_TEST_DATABASE_URL and WANDERER_TEST_REDIS_URL for integration.")
    admin = await asyncpg.connect(dsn)
    name = f"wanderer_test_{uuid4().hex}"
    await admin.execute(f'CREATE DATABASE "{name}"')
    # Replace the DB path and preserve connection options.
    db_url = httpx.URL(dsn).copy_with(path=f"/{name}")
    await admin.close()
    rds = Redis.from_url(redis_url)
    engine = create_async_engine(
        str(db_url).replace("postgresql://", "postgresql+asyncpg://", 1),
    )
    try:
        conn = await asyncpg.connect(str(db_url))
        try:
            await conn.execute((INFRA / "docker/postgres/init/01-extensions.sql").read_text())
            for migration in sorted((INFRA / "migrations").glob("*.sql")):
                await conn.execute(migration.read_text())
            await conn.execute((INFRA / "seeds/gurugram.sql").read_text())
            await conn.execute((INFRA / "seeds/gurugram.sql").read_text())
        finally:
            await conn.close()
        await rds.ping()
        yield async_sessionmaker(engine, expire_on_commit=False), rds
    finally:
        await engine.dispose()
        await rds.aclose()
        admin = await asyncpg.connect(dsn)
        await admin.execute(f'DROP DATABASE "{name}"')
        await admin.close()


async def test_pilot_location_search_route_conversation_and_end(backing_services, monkeypatch):
    db, rds = backing_services
    app = create_app()

    async def db_for_request():
        async with db() as session:
            yield session

    async def redis_for_request():
        return rds

    async def auth():
        return AuthContext("pilot-owner", {})

    app.dependency_overrides.update(
        {
            get_session: db_for_request,
            get_redis: redis_for_request,
            require_auth: auth,
        }
    )

    settings = SimpleNamespace(google_api_key=TEST_TOKEN, mapbox_access_token=TEST_TOKEN)
    monkeypatch.setattr(sessions, "get_settings", lambda: settings)

    async def summary(*args):
        return "Explored Gurugram."

    async def profile(*args):
        return {"pace": "relaxed"}

    async def directions(token, origin, destination, destination_id, destination_name, profile):
        return Route(
            destination_id=destination_id,
            destination_name=destination_name,
            profile=profile,
            coordinates=[(origin.lng, origin.lat), (destination.lng, destination.lat)],
            duration_s=1800,
            distance_m=22_000,
        )

    monkeypatch.setattr(sessions, "generate_session_summary", summary)
    monkeypatch.setattr(sessions, "extract_profile_updates", profile)
    monkeypatch.setattr(sessions, "get_directions", directions)
    fake = ScriptedModel(
        [
            [tool_call("search_pois", {"query": "nature", "radius_m": 30_000}, "search")],
            [types.Part(text="Try a stop at Aravalli Biodiversity Park.")],
            [types.Part(text="Let's look for a quieter place.")],
        ]
    )
    monkeypatch.setattr(sessions, "get_client", lambda: fake)

    transport = httpx.ASGITransport(app=app)
    identifier = None
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://wanderer") as client:
            assert (await client.get("/healthz")).json() == {"status": "ok"}
            assert (await client.get("/readyz")).status_code == 200
            assert [city["id"] for city in (await client.get("/v1/cities")).json()] == [CITY_ID]
            assert (await client.post("/v1/sessions", json={"user_lat": 90})).status_code == 422
            start = await client.post("/v1/sessions", json={"user_lat": 28.456, "user_lng": 77.029})
            assert start.status_code == 200
            identifier = start.json()["session_id"]
            path = f"/v1/sessions/{identifier}"
            assert start.json()["city"] == "Gurugram"
            city_places = await client.get(path + "/places", params={"radius_m": 30_000})
            places = city_places.json()["results"]
            assert len(places) == 3
            assert all(place["source_ref"].startswith("https://") for place in places)

            async def stranger():
                return AuthContext("another-user", {})

            app.dependency_overrides[require_auth] = stranger
            assert (await client.get(path + "/places")).status_code == 404
            assert (await client.get(path + "/horizon")).status_code == 404
            app.dependency_overrides[require_auth] = auth

            reaction = await client.put(
                path + f"/places/{places[0]['id']}/reaction", json={"liked": False}
            )
            assert reaction.status_code == 204
            refreshed = await client.get(path + "/places", params={"radius_m": 30_000})
            marks = {place["id"]: place["reaction"] for place in refreshed.json()["results"]}
            assert marks[places[0]["id"]] == -1
            assert all(marks[place["id"]] is None for place in places[1:])

            route = await client.post(path + "/route", json={"poi_id": places[0]["id"]})
            assert route.status_code == 200
            assert route.json()["coordinates"][0] == [77.029, 28.456]
            end_lng, end_lat = route.json()["coordinates"][-1]
            async with db() as store:
                await store.execute(
                    text("""
                        INSERT INTO pois (source, name, category, location)
                        VALUES ('curated', 'Test route highlight', 'landmark',
                                ST_SetSRID(ST_MakePoint(:lng, :lat), 4326))
                    """),
                    {"lng": (end_lng + 77.029) / 2, "lat": (end_lat + 28.456) / 2},
                )
                await store.commit()
            horizon = await client.get(path + "/horizon")
            assert horizon.status_code == 200
            assert [(place["name"], place["eta_s"]) for place in horizon.json()["pois"]] == [
                ("Test route highlight", 900)
            ]
            async with rds.lock(LOCK_KEY.format(sid=identifier), timeout=10):
                blocked = await client.put(path + "/location", json={"lat": 28, "lng": 77})
                assert blocked.status_code == 409
            moved = await client.put(path + "/location", json={"lat": 28.483, "lng": 77.112})
            assert moved.status_code == 204
            nearby = await client.get(path + "/places", params={"radius_m": 1000})
            assert [place["name"] for place in nearby.json()["results"]] == [
                "Aravalli Biodiversity Park"
            ]

            first = await client.post(path + "/messages", json={"text": "Take me somewhere scenic"})
            events = [
                json.loads(line[6:])
                for line in first.text.splitlines()
                if line.startswith("data: ")
            ]
            assert [event["type"] for event in events] == [
                "tool_call",
                "tool_result",
                "token",
                "done",
            ]
            matches = {place["name"]: place for place in events[1]["result"]["results"]}
            assert matches["Aravalli Biodiversity Park"]["lat"] == pytest.approx(28.483213)
            second = await client.post(
                path + "/messages", json={"text": "Something quieter instead"}
            )
            assert second.status_code == 200
            assert fake.requests[-1]["contents"][0].parts[0].text == "Take me somewhere scenic"
            first_end = await client.post(path + "/end")
            assert first_end.json()["summary"] == "Explored Gurugram."
            retried_end = await client.post(path + "/end")
            assert retried_end.json() == first_end.json()
            assert not await save_turn(rds, UUID(identifier), "late", "text")
            assert not await rds.exists(HISTORY_KEY.format(sid=identifier))
            assert (await client.get(path + "/places")).status_code == 404

            async with db() as store:
                ended = await store.scalar(select(Session).where(Session.id == UUID(identifier)))
                assert ended.ended_at is not None
                assert ended.user_lat is None
            assert ended.user_lng is None
    finally:
        if identifier:
            await rds.delete(STATE_KEY.format(sid=identifier), HISTORY_KEY.format(sid=identifier))


async def test_redis_turns_are_atomic_and_close_cannot_resurrect_history():
    import asyncio

    url = os.environ.get("WANDERER_TEST_REDIS_URL")
    if not url:
        pytest.skip("Set WANDERER_TEST_REDIS_URL for the Redis integration test.")
    redis = Redis.from_url(url)
    sid = uuid4()
    state = STATE_KEY.format(sid=sid)
    history = HISTORY_KEY.format(sid=sid)
    try:
        await redis.set(state, "active", ex=60)
        outcomes = await asyncio.gather(
            *(save_turn(redis, sid, f"request {i}", f"answer {i}") for i in range(20))
        )
        assert all(outcomes)
        turns = json.loads(await redis.get(history))
        assert len(turns) == 40
        indexed = zip(turns[::2], turns[1::2], strict=True)
        assert {user["text"]: guide["text"] for user, guide in indexed} == {
            f"request {i}": f"answer {i}" for i in range(20)
        }
        assert await redis.ttl(history) > 0
        await redis.delete(state, history)
        assert not await save_turn(redis, sid, "late request", "late answer")
        assert not await redis.exists(history)
    finally:
        await redis.delete(state, history)
        await redis.aclose()
