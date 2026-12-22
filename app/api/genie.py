import json
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.agent.runner import genie_runner
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import get_current_user, rate_limiter
from app.models.user import User

router = APIRouter(tags=["genie"])
_bearer_scheme = HTTPBearer(auto_error=False)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None


def _format_sse(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/api/genie/chat")
async def genie_chat(
    request: Request,
    body: ChatRequest,
    user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> StreamingResponse:
    rate_limiter.check("genie_chat", user.id, limit=20, window_sec=60)
    if credentials is None or not credentials.credentials:
        raise AppError(
            code="UNAUTHORIZED",
            message="Missing bearer token",
            hint="Send Authorization: Bearer <token>.",
            status=401,
        )

    session_id = body.session_id or f"sess_{uuid4().hex[:12]}"
    raw_token = credentials.credentials

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for ev in genie_runner.run_turn(
                session_id=session_id,
                user_id=user.id,
                bearer_token=raw_token,
                user_message=body.message,
                app=request.app,
            ):
                yield _format_sse(str(ev["event"]), dict(ev["data"]))
        except Exception as exc:
            root: BaseException = exc
            while isinstance(root, BaseExceptionGroup) and root.exceptions:
                root = root.exceptions[0]
            settings = get_settings()
            yield _format_sse(
                "error",
                {
                    "code": "LLM_ERROR",
                    "message": (
                        f"{type(root).__name__}: {root} "
                        f"(base_url={settings.LLM_BASE_URL}, model={settings.LLM_MODEL})"
                    ),
                    "hint": "Check LLM_BASE_URL, LLM_MODEL, and LLM_API_KEY configuration.",
                },
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
