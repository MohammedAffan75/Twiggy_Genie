import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, RateLimitError

from app.core.config import get_settings

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "genie_v1.md"
MAX_TOOL_CALLS_PER_TURN = 10
LLM_MAX_RETRIES = 4
LLM_RETRY_BASE_SEC = 1.5
_CARD_TOOLS = {"search_restaurants", "get_menu", "preview_order", "place_order", "track_order"}
_CART_MUTATING_TOOLS = {
    "add_to_cart",
    "update_cart_item",
    "remove_from_cart",
    "clear_cart",
    "place_order",
}
MAX_HISTORY_MESSAGES = 24

_AFFIRMATIVE_RE = re.compile(
    r"^\s*(yes|yeah|yep|yup|ya|haan|han|ha|ji|ji haan|haan ji|ok|okay|sure|confirm(ed)?|"
    r"go ahead|place it|place (the )?order|do it|proceed|theek hai|thik hai|done)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(no|nope|nahi|nahin|don'?t|do not|not|wait|cancel|change|instead|but|remove|swap)\b",
    re.IGNORECASE,
)


_BUDGET_RE = re.compile(
    r"\b(?:under|below|less than|within|upto|up to|max(?:imum)?|budget(?: of| is)?|"
    r"not more than|tak|ke andar)\s*(?:rs\.?|inr|\u20b9)?\s*(\d{2,5})"
    r"(?!\s*(?:min|mins|minute|minutes|km|kms))\b",
    re.IGNORECASE,
)
_BUDGET_TOOLS = {"add_to_cart", "update_cart_item", "preview_order", "place_order"}


def extract_budget(message: str) -> int | None:
    """Price cap the user stated in this message ("under 300", "budget Rs 500"), if any."""
    match = _BUDGET_RE.search(message)
    if not match:
        return None
    value = int(match.group(1))
    return value if value >= 50 else None


def is_affirmative(message: str) -> bool:
    """True only for a short, explicit yes to the last preview (code-level gate, not the LLM)."""
    text = message.strip()
    if not text or len(text) > 60:
        return False
    return bool(_AFFIRMATIVE_RE.search(text)) and not _NEGATION_RE.search(text)


def trim_history(
    history: list[dict[str, Any]], limit: int = MAX_HISTORY_MESSAGES
) -> list[dict[str, Any]]:
    """Keep the last `limit` messages, starting at a user message.

    A slice that starts with a tool message (or an assistant tool_call without its
    results) is rejected by OpenAI-compatible APIs, so drop until the first user turn.
    """
    trimmed = history[-limit:]
    while trimmed and trimmed[0].get("role") != "user":
        trimmed = trimmed[1:]
    return trimmed


def _tool_status_message(name: str, args: dict[str, Any]) -> str:
    if name == "search_restaurants":
        bits: list[str] = []
        if args.get("cuisine"):
            bits.append(str(args["cuisine"]))
        elif args.get("query"):
            bits.append(f"“{args['query']}”")
        if args.get("max_price"):
            bits.append(f"under ₹{args['max_price']}")
        if args.get("spice_min"):
            bits.append("spicy picks")
        elif args.get("spice_max") is not None:
            bits.append("mild picks")
        detail = f" ({', '.join(bits)})" if bits else ""
        return f"Searching restaurants & sorting dishes{detail}..."
    if name == "get_menu":
        return "Browsing the menu & checking allergen safety..."
    if name == "add_to_cart":
        return "Checking safety & adding to your cart..."
    if name == "update_cart_item":
        return "Updating item quantity in your cart..."
    if name == "remove_from_cart":
        return "Removing item from your cart..."
    if name == "clear_cart":
        return "Clearing your cart..."
    if name == "view_cart":
        return "Reviewing your cart & ETA..."
    if name == "preview_order":
        return "Calculating total, ETA & preparing your preview..."
    if name == "place_order":
        return "Placing your order securely..."
    if name == "track_order":
        return "Checking live order status..."
    if name == "cancel_order":
        return "Updating your order cancellation..."
    if name == "get_profile":
        return "Checking your dietary preferences..."
    return "Working on your request..."


def _retry_delay_sec(exc: BaseException, attempt: int) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                parsed = float(raw)
                if 0 < parsed <= 15.0:
                    return parsed
            except (TypeError, ValueError):
                pass
    return float(min(10.0, LLM_RETRY_BASE_SEC * (2**attempt)))


def _is_retryable_llm_error(exc: BaseException) -> bool:
    if isinstance(exc, (RateLimitError, APIConnectionError)):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code in (429, 500, 502, 503, 504)
    return False


def load_system_prompt(profile: dict[str, Any]) -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    profile_ctx = (
        f"- City: {profile.get('city', 'Bengaluru')}\n"
        f"- Diet: {profile.get('diet', 'veg')}\n"
        f"- Allergens: {profile.get('allergens', [])}\n"
        f"- Default budget: Rs {profile.get('default_budget', 500)}"
    )
    return template.replace("{profile_context}", profile_ctx)


def _simplify_schema_prop(prop: dict[str, Any]) -> dict[str, Any]:
    cleaned = {k: v for k, v in prop.items() if k not in ("examples", "title")}
    any_of = cleaned.get("anyOf")
    if isinstance(any_of, list):
        non_null = [
            item for item in any_of if isinstance(item, dict) and item.get("type") != "null"
        ]
        if len(non_null) == 1:
            merged = {k: v for k, v in cleaned.items() if k != "anyOf"}
            merged.update({k: v for k, v in non_null[0].items() if k not in ("examples", "title")})
            cleaned = merged
    return cleaned


def mcp_tools_to_openai_tools(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for tool in mcp_tools:
        raw_params = dict(
            getattr(tool, "input_schema", None) or {"type": "object", "properties": {}}
        )
        props = raw_params.get("properties")
        if isinstance(props, dict):
            raw_params["properties"] = {
                k: _simplify_schema_prop(v) if isinstance(v, dict) else v for k, v in props.items()
            }
        raw_params.pop("title", None)
        converted.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": raw_params,
                },
            }
        )
    return converted


def _parse_tool_result(result: Any) -> tuple[bool, str, str, dict[str, Any]]:
    if getattr(result, "is_error", False):
        raw_text = ""
        if getattr(result, "content", None):
            raw_text = getattr(result.content[0], "text", "") or ""
        try:
            err = json.loads(raw_text[raw_text.index("{") :]) if "{" in raw_text else {}
        except (ValueError, json.JSONDecodeError):
            err = {}
        code = str(err.get("code", "TOOL_ERROR"))
        message = str(err.get("message", raw_text or "Tool call failed"))
        hint = str(err.get("hint", ""))
        payload = {"ok": False, "code": code, "message": message, "hint": hint}
        return False, code, message, payload

    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        summary = str(structured.get("summary", "OK"))
        payload = {"ok": True, **structured}
        return True, "OK", summary, payload

    raw_text = ""
    if getattr(result, "content", None):
        raw_text = getattr(result.content[0], "text", "") or ""
    return True, "OK", raw_text or "OK", {"ok": True, "text": raw_text}


class GenieRunner:
    def __init__(self) -> None:
        # Keyed by "<user_id>:<session_id>" so one user can never read another's history.
        self._sessions: dict[str, list[dict[str, Any]]] = {}
        # Last preview per conversation: confirmation id, high-value flag, turn number,
        # and how many explicit "yes" messages the user has sent since that preview.
        self._pending: dict[str, dict[str, Any]] = {}
        self._turns: dict[str, int] = {}
        # Price cap from the user's words ("under 150"); injected as max_total into cart and
        # order tools for the rest of the conversation, so alternatives can't break it.
        self._budget: dict[str, int] = {}

    @staticmethod
    def session_key(user_id: str, session_id: str) -> str:
        return f"{user_id}:{session_id}"

    def clear_session(self, session_id: str, user_id: str = "") -> None:
        key = self.session_key(user_id, session_id)
        self._sessions.pop(key, None)
        self._pending.pop(key, None)
        self._turns.pop(key, None)
        self._budget.pop(key, None)

    def _gate_place_order(
        self, key: str, turn_no: int, args: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Code-level confirmation gate for Genie (M4): returns an error payload to block.

        place_order may run only when (1) preview_order produced this confirmation id in an
        EARLIER turn, and (2) the user's message since then is an explicit yes. For totals
        above the high-value threshold, high_value_confirmed is honoured only after a
        second, separate yes. The MCP server enforces the id itself; this stops the LLM
        from previewing and placing in one turn (e.g. a "pre-approved" injection).
        """
        pending = self._pending.get(key)
        block = {
            "ok": False,
            "code": "USER_CONFIRMATION_REQUIRED",
            "message": "The user has not confirmed this preview yet.",
            "hint": (
                "Show the preview_order summary and ask 'Shall I place this order?'. "
                "Wait for the user's explicit yes in their next message."
            ),
        }
        if (
            pending is None
            or pending["turn"] >= turn_no
            or pending["yes_count"] < 1
            or str(args.get("confirmation_id", "")) != pending["confirmation_id"]
        ):
            return block
        if args.get("high_value_confirmed") and pending["yes_count"] < 2:
            args["high_value_confirmed"] = False
        return None

    @asynccontextmanager
    async def _open_mcp(
        self,
        *,
        bearer_token: str,
        app: FastAPI | None = None,
        mcp_url: str = "http://testserver/mcp",
    ) -> AsyncIterator[ClientSession]:
        headers = {"Authorization": f"Bearer {bearer_token}"}
        if app is not None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver", headers=headers
            ) as http_client:
                async with streamable_http_client(
                    mcp_url,
                    http_client=http_client,  # type: ignore[arg-type]
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as mcp_sess:
                        await mcp_sess.initialize()
                        yield mcp_sess
        else:
            async with httpx.AsyncClient(headers=headers) as http_client:
                async with streamable_http_client(
                    mcp_url,
                    http_client=http_client,  # type: ignore[arg-type]
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as mcp_sess:
                        await mcp_sess.initialize()
                        yield mcp_sess

    def _write_trace(self, trace: dict[str, Any]) -> None:
        settings = get_settings()
        path = Path(settings.GENIE_TRACE_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(trace, ensure_ascii=False) + "\n")

    async def run_turn(
        self,
        *,
        session_id: str,
        user_id: str,
        bearer_token: str,
        user_message: str,
        app: FastAPI | None = None,
        llm_client: Any = None,
    ) -> AsyncIterator[dict[str, Any]]:
        settings = get_settings()
        t0 = time.perf_counter()

        if llm_client is None:
            if not settings.LLM_API_KEY:
                yield {
                    "event": "error",
                    "data": {
                        "code": "SERVICE_UNAVAILABLE",
                        "message": (
                            "Genie is offline right now. You can still browse menus "
                            "and order from the Explore tab."
                        ),
                        "retryable": False,
                        "hint": "Server: set LLM_API_KEY in the environment.",
                    },
                }
                return
            llm_client = AsyncOpenAI(
                base_url=settings.LLM_BASE_URL,
                api_key=settings.LLM_API_KEY,
            )

        key = self.session_key(user_id, session_id)
        turn_no = self._turns.get(key, 0) + 1
        self._turns[key] = turn_no
        pending = self._pending.get(key)
        if pending is not None:
            pending["yes_count"] = pending["yes_count"] + 1 if is_affirmative(user_message) else 0
        stated_budget = extract_budget(user_message)
        if stated_budget is not None:
            self._budget[key] = stated_budget

        prior_history = self._sessions.get(key, [])
        turn_history = trim_history([*prior_history, {"role": "user", "content": user_message}])

        tool_traces: list[dict[str, Any]] = []
        prompt_tokens = 0
        completion_tokens = 0
        final_reply_parts: list[str] = []

        async with self._open_mcp(bearer_token=bearer_token, app=app) as mcp_sess:
            yield {
                "event": "status",
                "data": {"message": "Understanding your request & dietary preferences..."},
            }
            tools_res = await mcp_sess.list_tools()
            openai_tools = mcp_tools_to_openai_tools(list(tools_res.tools))

            prof_res = await mcp_sess.call_tool("get_profile", {})
            _, _, _, prof_payload = _parse_tool_result(prof_res)

            cart_res = await mcp_sess.call_tool("view_cart", {})
            _, _, _, cart_payload = _parse_tool_result(cart_res)

            system_prompt = load_system_prompt(prof_payload)
            cart_ctx = "Current cart state (freshly read via view_cart): " + json.dumps(
                {
                    "restaurant": cart_payload.get("restaurant"),
                    "items": cart_payload.get("items", []),
                    "total": cart_payload.get("total", 0),
                },
                ensure_ascii=False,
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": f"{system_prompt}\n\n{cart_ctx}"},
                *turn_history,
            ]

            tool_calls_used = 0
            while True:
                if tool_calls_used == 0:
                    yield {
                        "event": "status",
                        "data": {"message": "Finding the best safe options for you..."},
                    }
                else:
                    yield {
                        "event": "status",
                        "data": {"message": "Putting together your recommendation..."},
                    }

                stream: Any = None
                for attempt in range(LLM_MAX_RETRIES + 1):
                    try:
                        stream = await llm_client.chat.completions.create(
                            model=settings.LLM_MODEL,
                            messages=messages,
                            tools=openai_tools,
                            temperature=0,
                            max_tokens=settings.LLM_MAX_TOKENS,
                            stream=True,
                            stream_options={"include_usage": True},
                        )
                        break
                    except Exception as exc:
                        if not _is_retryable_llm_error(exc) or attempt >= LLM_MAX_RETRIES:
                            raise
                        delay = _retry_delay_sec(exc, attempt)
                        yield {
                            "event": "status",
                            "data": {
                                "message": (
                                    "Our kitchen assistant is busy right now — "
                                    f"retrying smoothly ({attempt + 1}/{LLM_MAX_RETRIES})..."
                                ),
                                "retrying": True,
                            },
                        }
                        await asyncio.sleep(delay)

                assistant_text_chunks: list[str] = []
                tool_calls_acc: dict[int, dict[str, Any]] = {}

                async for chunk in stream:
                    usage = getattr(chunk, "usage", None)
                    if usage is not None:
                        prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
                        completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)

                    choices = getattr(chunk, "choices", None) or []
                    if not choices:
                        continue
                    delta = getattr(choices[0], "delta", None)
                    if delta is None:
                        continue

                    content_delta = getattr(delta, "content", None)
                    if content_delta:
                        assistant_text_chunks.append(content_delta)
                        yield {"event": "token", "data": {"delta": content_delta}}

                    tc_deltas = getattr(delta, "tool_calls", None) or []
                    for tc in tc_deltas:
                        raw_idx = getattr(tc, "index", None)
                        tc_id = getattr(tc, "id", None)
                        fn = getattr(tc, "function", None)
                        fn_name = getattr(fn, "name", None) if fn is not None else None

                        if raw_idx is not None:
                            idx = int(raw_idx)
                        elif tc_id and any(v["id"] == tc_id for v in tool_calls_acc.values()):
                            idx = next(k for k, v in tool_calls_acc.items() if v["id"] == tc_id)
                        elif fn_name:
                            idx = max(tool_calls_acc.keys(), default=-1) + 1
                        else:
                            idx = max(tool_calls_acc.keys(), default=0)

                        entry = tool_calls_acc.setdefault(
                            idx,
                            {
                                "id": f"call_{idx}",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        if tc_id:
                            entry["id"] = tc_id
                        extra = getattr(tc, "extra_content", None) or (
                            getattr(tc, "model_extra", None) or {}
                        ).get("extra_content")
                        if extra is not None and "extra_content" not in entry:
                            entry["extra_content"] = extra
                        if fn is not None:
                            if fn_name:
                                entry["function"]["name"] += fn_name
                            if getattr(fn, "arguments", None):
                                entry["function"]["arguments"] += fn.arguments

                assistant_text = "".join(assistant_text_chunks)
                ordered_tcs = [tool_calls_acc[k] for k in sorted(tool_calls_acc)]

                if not ordered_tcs:
                    if not assistant_text.strip() and not final_reply_parts:
                        fallback = (
                            "I could not complete that response right now. "
                            "Please rephrase or try your request again."
                        )
                        assistant_text = fallback
                        yield {"event": "token", "data": {"delta": fallback}}
                    if assistant_text:
                        final_reply_parts.append(assistant_text)
                        turn_history.append({"role": "assistant", "content": assistant_text})
                    break

                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "tool_calls": ordered_tcs,
                }
                if assistant_text:
                    assistant_msg["content"] = assistant_text
                else:
                    assistant_msg["content"] = None

                messages.append(assistant_msg)
                turn_history.append(assistant_msg)

                for tc_item in ordered_tcs:
                    if tool_calls_used >= MAX_TOOL_CALLS_PER_TURN:
                        limit_err = {
                            "ok": False,
                            "code": "TOOL_CALL_LIMIT",
                            "message": f"Reached max {MAX_TOOL_CALLS_PER_TURN} tool calls per turn",
                            "hint": "Summarize current progress and ask the user how to proceed.",
                        }
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_item["id"],
                                "content": json.dumps(limit_err),
                            }
                        )
                        continue

                    tool_calls_used += 1
                    fn_name = tc_item["function"]["name"]
                    raw_args = tc_item["function"]["arguments"] or "{}"
                    try:
                        parsed_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}

                    yield {
                        "event": "status",
                        "data": {"message": _tool_status_message(fn_name, parsed_args)},
                    }
                    yield {"event": "tool_call", "data": {"name": fn_name, "args": parsed_args}}
                    sticky_budget = self._budget.get(key)
                    if (
                        sticky_budget is not None
                        and fn_name in _BUDGET_TOOLS
                        and parsed_args.get("max_total") is None
                    ):
                        parsed_args["max_total"] = sticky_budget
                    blocked = (
                        self._gate_place_order(key, turn_no, parsed_args)
                        if fn_name == "place_order"
                        else None
                    )
                    if blocked is not None:
                        ok, code, summary, payload = (
                            False,
                            str(blocked["code"]),
                            str(blocked["message"]),
                            blocked,
                        )
                    else:
                        mcp_res = await mcp_sess.call_tool(fn_name, parsed_args)
                        ok, code, summary, payload = _parse_tool_result(mcp_res)
                    if ok and fn_name == "preview_order":
                        self._pending[key] = {
                            "confirmation_id": str(payload.get("confirmation_id", "")),
                            "requires_high_value": bool(payload.get("requires_high_value")),
                            "turn": turn_no,
                            "yes_count": 0,
                        }
                    elif ok and fn_name in _CART_MUTATING_TOOLS:
                        self._pending.pop(key, None)
                    tr_data: dict[str, Any] = {
                        "name": fn_name,
                        "ok": ok,
                        "code": code,
                        "summary": summary,
                    }
                    if ok and fn_name in _CARD_TOOLS:
                        tr_data["data"] = payload
                    yield {
                        "event": "tool_result",
                        "data": tr_data,
                    }
                    tool_traces.append(
                        {"name": fn_name, "args": parsed_args, "ok": ok, "code": code}
                    )

                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tc_item["id"],
                        "content": json.dumps(payload, ensure_ascii=False),
                    }
                    messages.append(tool_msg)
                    turn_history.append(tool_msg)

                    if fn_name in _CART_MUTATING_TOOLS and ok:
                        fresh_cart = await mcp_sess.call_tool("view_cart", {})
                        _, _, _, fresh_cart_payload = _parse_tool_result(fresh_cart)
                        yield {"event": "cart_updated", "data": {"cart": fresh_cart_payload}}

        self._sessions[key] = trim_history(turn_history)

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        cost_usd = round(
            (prompt_tokens / 1_000_000.0) * settings.LLM_PRICE_IN_PER_M
            + (completion_tokens / 1_000_000.0) * settings.LLM_PRICE_OUT_PER_M,
            6,
        )
        usage_info = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
            "tool_calls": len(tool_traces),
        }

        self._write_trace(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "session_id": session_id,
                "user_id": user_id,
                "user_msg": user_message,
                "tool_calls": tool_traces,
                "reply": "".join(final_reply_parts),
                **usage_info,
            }
        )

        yield {"event": "done", "data": {"session_id": session_id, "usage": usage_info}}


genie_runner = GenieRunner()
