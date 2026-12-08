"""Stream a bounded conversation turn grounded in Wanderer's place catalogue."""

from collections.abc import AsyncGenerator
from uuid import UUID

from google import genai
from google.genai import types
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.gemini import planner_model
from app.conversation.tools import Coordinates, ToolContext, definitions, execute
from app.core.logging import get_logger
from app.memory.mood import MoodManager
from app.memory.profile import profile_to_prompt_fragment
from app.persona.base_prompt import build_persona_prompt
from app.persona.regional_flavor import get_flavor_pack

log = get_logger(__name__)

MAX_TOOL_ROUNDS = 3


class ConversationPlanner:
    def __init__(
        self,
        gemini_client: genai.Client,
        db_session: AsyncSession,
        redis_client: Redis,
    ):
        self.client = gemini_client
        self.db = db_session
        self.redis = redis_client
        self.mood_mgr = MoodManager()

    async def plan_turn(
        self,
        session_id: UUID,
        user_id: UUID,
        user_message: str,
        city_name: str | None,
        conversation_history: list[dict],
        city_id: UUID | None = None,
        location: Coordinates | None = None,
        user_language: str = "en",
    ) -> AsyncGenerator[dict, None]:
        city = city_name or "this area"
        prompt_parts = [
            build_persona_prompt(city, user_language, get_flavor_pack(city)),
            await profile_to_prompt_fragment(self.db, user_id),
            await self.mood_mgr.mood_to_prompt_fragment(self.redis, str(session_id)),
        ]
        await self.db.rollback()
        contents = [
            types.Content(
                role="model" if turn["role"] == "agent" else "user",
                parts=[types.Part.from_text(text=turn["text"])],
            )
            for turn in conversation_history
        ]
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=user_message)]))
        tools = [types.Tool(function_declarations=definitions())]
        ctx = ToolContext(db=self.db, user_id=user_id, city_id=city_id, location=location)

        try:
            for attempt in range(MAX_TOOL_ROUNDS + 1):
                config = types.GenerateContentConfig(
                    system_instruction="\n".join(part for part in prompt_parts if part),
                    tools=tools if attempt < MAX_TOOL_ROUNDS else None,
                    max_output_tokens=1024,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                )
                stream = await self.client.aio.models.generate_content_stream(
                    model=planner_model(), contents=contents, config=config
                )
                model_parts: list[types.Part] = []
                calls: list[types.FunctionCall] = []
                async for chunk in stream:
                    if not chunk.candidates:
                        continue
                    candidate = chunk.candidates[0]
                    if candidate.content is None:
                        continue
                    for part in candidate.content.parts or []:
                        model_parts.append(part)
                        if part.function_call:
                            calls.append(part.function_call)
                        elif part.text and not part.thought:
                            yield {"type": "token", "delta": part.text}
                if not calls:
                    return
                if attempt == MAX_TOOL_ROUNDS:
                    break

                contents.append(types.Content(role="model", parts=model_parts))
                responses = []
                for call in calls[:6]:
                    name = call.name or ""
                    args = call.args or {}
                    yield {"type": "tool_call", "name": name, "args": args}
                    result = await execute(name, args, ctx)
                    yield {
                        "type": "tool_result",
                        "name": name,
                        "status": "error" if "error" in result else "ok",
                        "result": result,
                    }
                    responses.append(
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=call.id, name=name, response=result
                            )
                        )
                    )
                await self.db.rollback()
                if len(calls) > len(responses):
                    break
                contents.append(types.Content(role="user", parts=responses))
        except Exception:
            log.exception("planner_turn_failed")
        yield {"type": "error", "message": "I couldn't finish that suggestion. Please try again."}
