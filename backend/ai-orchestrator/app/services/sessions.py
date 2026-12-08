"""Session lifecycle and temporary conversation history."""

from datetime import UTC, datetime
from uuid import UUID

import orjson
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.conversation.tools import Coordinates
from app.models.session import Session
from app.models.user import User

HISTORY_KEY = "session:{sid}:history"
STATE_KEY = "session:{sid}:state"
ROUTE_KEY = "session:{sid}:route"
LOCK_KEY = "session:{sid}:lock"
MAX_HISTORY_TURNS = 20
HISTORY_TTL = 24 * 60 * 60
# Keep the existing JSON format while appending and checking session state atomically.
APPEND_TURN = """
if redis.call('GET', KEYS[1]) ~= 'active' then return 0 end
local history = cjson.decode(redis.call('GET', KEYS[2]) or '[]')
history[#history + 1] = cjson.decode(ARGV[1])
history[#history + 1] = cjson.decode(ARGV[2])
while #history > tonumber(ARGV[3]) do table.remove(history, 1) end
redis.call('SET', KEYS[2], cjson.encode(history), 'EX', ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[4])
return 1
"""


async def create_session(
    db: AsyncSession,
    redis: Redis,
    *,
    user_id: UUID,
    mode: str,
    city_id: UUID | None,
    location: Coordinates | None,
) -> Session:
    session = Session(
        user_id=user_id,
        city_id=city_id,
        mode=mode,
        user_lat=location.lat if location is not None else None,
        user_lng=location.lng if location is not None else None,
    )
    db.add(session)
    await db.flush()
    await redis.set(STATE_KEY.format(sid=session.id), "active", ex=HISTORY_TTL)
    await db.commit()
    return session


async def get_owned_session(
    db: AsyncSession, session_id: UUID, firebase_uid: str, *, include_ended: bool = False
) -> tuple[Session, User] | None:
    query = (
        select(Session, User)
        .join(User, Session.user_id == User.id)
        .where(Session.id == session_id, User.firebase_uid == firebase_uid)
    )
    if not include_ended:
        query = query.where(Session.ended_at.is_(None))
    result = await db.execute(query)
    row = result.one_or_none()
    if row is None:
        return None
    return row[0], row[1]


async def end_session_record(
    db: AsyncSession, redis: Redis, session_id: UUID, summary: str
) -> None:
    await db.execute(
        update(Session)
        .where(Session.id == session_id, Session.ended_at.is_(None))
        .values(ended_at=datetime.now(UTC), summary=summary, user_lat=None, user_lng=None)
    )
    await db.commit()
    await redis.delete(
        STATE_KEY.format(sid=session_id),
        HISTORY_KEY.format(sid=session_id),
        ROUTE_KEY.format(sid=session_id),
        f"session:{session_id}:mood",
    )


async def get_conversation_history(redis: Redis, session_id: UUID) -> list[dict]:
    raw = await redis.get(HISTORY_KEY.format(sid=session_id))
    return orjson.loads(raw) if raw else []


async def save_turn(redis: Redis, session_id: UUID, user_text: str, agent_text: str) -> bool:
    result = await redis.eval(
        APPEND_TURN,
        2,
        STATE_KEY.format(sid=session_id),
        HISTORY_KEY.format(sid=session_id),
        orjson.dumps({"role": "user", "text": user_text}),
        orjson.dumps({"role": "agent", "text": agent_text}),
        MAX_HISTORY_TURNS * 2,
        HISTORY_TTL,
    )
    return bool(result)
