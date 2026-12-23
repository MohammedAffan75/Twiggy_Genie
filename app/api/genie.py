import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from openai import APIConnectionError, APIStatusError, AuthenticationError, RateLimitError
from pydantic import BaseModel, Field

from app.agent.runner import genie_runner
from app.core.errors import AppError
from app.core.security import get_current_user, rate_limiter
from app.models.user import User

router = APIRouter(tags=["genie"])
logger = logging.getLogger("twiggy.genie")
_bearer_scheme = HTTPBearer(auto_error=False)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None


def _format_sse(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _friendly_llm_error(exc: BaseException) -> dict[str, object]:
    """Map upstream exceptions to calm, user-friendly SSE error payloads."""
    if isinstance(exc, RateLimitError) or (
        isinstance(exc, APIStatusError) and exc.status_code == 429
    ):
        return {
            "code": "RATE_LIMITED",
            "message": (
                "Genie is getting a lot of orders right now. "
                "Your message and cart are safe — please tap Retry in a few seconds."
            ),
            "retryable": True,
            "hint": "Wait a moment and retry, or browse restaurants directly in Explore.",
        }
    if isinstance(exc, AuthenticationError) or (
        isinstance(exc, APIStatusError) and exc.status_code in (401, 403)
    ):
        return {
            "code": "SERVICE_UNAVAILABLE",
            "message": (
                "Our AI assistant is temporarily unavailable. "
                "You can still browse menus and order directly from the Explore tab."
            ),
            "retryable": False,
            "hint": "Check LLM credentials on the server.",
        }
    if isinstance(exc, APIConnectionError):
        return {
            "code": "NETWORK_ERROR",
            "message": (
                "We had trouble reaching our AI assistant. "
                "Your cart hasn't changed — please try again."
            ),
            "retryable": True,
            "hint": "Check your connection and tap Retry.",
        }
    if isinstance(exc, APIStatusError) and exc.status_code == 404:
        return {
            "code": "SERVICE_UNAVAILABLE",
            "message": (
                "Our AI assistant is temporarily out for maintenance. "
                "Please browse menus and order from Explore in the meantime."
            ),
            "retryable": False,
            "hint": "Verify the configured LLM model endpoint.",
        }
    return {
        "code": "ASSISTANT_ERROR",
        "message": (
            "Something unexpected happened while preparing your reply. "
            "Your cart is untouched — please try sending that again."
        ),
        "retryable": True,
        "hint": "Tap Retry or try rephrasing your request.",
    }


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
            logger.warning("Genie chat error type=%s", type(root).__name__)
            yield _format_sse("error", _friendly_llm_error(root))

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
