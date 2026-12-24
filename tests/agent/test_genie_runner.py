import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from freezegun import freeze_time
from openai import APIConnectionError, RateLimitError
from sqlmodel import Session

from app.agent.runner import GenieRunner
from app.api.genie import _friendly_llm_error
from app.core.config import get_settings
from scripts.seed import seed_database


@dataclass
class _FakeFnDelta:
    name: str | None = None
    arguments: str | None = None


@dataclass
class _FakeTcDelta:
    index: int | None
    id: str | None = None
    function: _FakeFnDelta | None = None


@dataclass
class _FakeDelta:
    content: str | None = None
    tool_calls: list[_FakeTcDelta] | None = None


@dataclass
class _FakeChoice:
    delta: _FakeDelta


@dataclass
class _FakeUsage:
    prompt_tokens: int
    completion_tokens: int


@dataclass
class _FakeChunk:
    choices: list[_FakeChoice]
    usage: _FakeUsage | None = None


class ScriptedFakeLLM:
    """Deterministic streaming fake OpenAI client for testing GenieRunner offline."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[list[dict[str, Any]]] = []
        self.chat = self
        self.completions = self

    async def create(self, **kwargs: Any) -> Any:
        messages: list[dict[str, Any]] = kwargs["messages"]
        self.calls.append(messages)
        steps = self._handler(messages, len(self.calls))

        async def _gen() -> Any:
            for item in steps:
                yield item

        return _gen()


def _text_chunks(text: str, prompt_tok: int = 100, comp_tok: int = 20) -> list[_FakeChunk]:
    return [
        _FakeChunk(choices=[_FakeChoice(delta=_FakeDelta(content=text))]),
        _FakeChunk(choices=[], usage=_FakeUsage(prompt_tok, comp_tok)),
    ]


def _tool_chunks(
    call_id: str, name: str, args: dict[str, Any], prompt_tok: int = 80, comp_tok: int = 15
) -> list[_FakeChunk]:
    return [
        _FakeChunk(
            choices=[
                _FakeChoice(
                    delta=_FakeDelta(
                        tool_calls=[
                            _FakeTcDelta(
                                index=0,
                                id=call_id,
                                function=_FakeFnDelta(name=name, arguments=json.dumps(args)),
                            )
                        ]
                    )
                )
            ]
        ),
        _FakeChunk(choices=[], usage=_FakeUsage(prompt_tok, comp_tok)),
    ]


def _eval_token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> tuple[str, str]:
    resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert resp.status_code == 200
    token = str(resp.json()["token"])
    prof = client.get("/api/me/profile", headers={"Authorization": f"Bearer {token}"}).json()
    return token, str(prof["user_id"])


async def _collect(gen: Any) -> list[dict[str, Any]]:
    return [ev async for ev in gen]


async def test_genie_empty_cart_make_it_two_asks_question_without_mutation(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    token, uid = _eval_token(client)
    runner = GenieRunner()

    def handler(_msgs: list[dict[str, Any]], _n: int) -> list[_FakeChunk]:
        return _text_chunks("Which dish would you like me to make two of?")

    events = await _collect(
        runner.run_turn(
            session_id="s1",
            user_id=uid,
            bearer_token=token,
            user_message="make it two",
            app=test_app,
            llm_client=ScriptedFakeLLM(handler),
        )
    )
    tool_calls = [e for e in events if e["event"] == "tool_call"]
    assert tool_calls == []
    reply = "".join(e["data"]["delta"] for e in events if e["event"] == "token")
    assert "?" in reply
    done = [e for e in events if e["event"] == "done"][0]["data"]
    assert done["usage"]["tool_calls"] == 0
    assert (tmp_path / "trace.jsonl").exists()
    get_settings.cache_clear()


async def test_genie_preview_before_place_and_high_value_two_yeses(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    token, uid = _eval_token(client, diet="veg", city="Bengaluru", budget=400)
    runner = GenieRunner()
    conf_holder: dict[str, str] = {}

    with freeze_time("2026-12-22T14:00:00+05:30"):
        # Turn 1: user asks for 6 Mysore Masala Dosas (6 * 343 = 2058 > 2000) -> add + preview
        def h1(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                return _tool_chunks("c1", "add_to_cart", {"dish_id": "D0001", "quantity": 6})
            if step == 2:
                return _tool_chunks("c2", "preview_order", {})
            last_tool = json.loads(msgs[-1]["content"])
            conf_holder["id"] = last_tool["confirmation_id"]
            return _text_chunks(
                f"Preview: 6x Mysore Masala Dosa, total Rs {last_tool['total']}. "
                "Shall I place this order?"
            )

        ev1 = await _collect(
            runner.run_turn(
                session_id="s2",
                user_id=uid,
                bearer_token=token,
                user_message="order 6 Mysore Masala Dosas from R001",
                app=test_app,
                llm_client=ScriptedFakeLLM(h1),
            )
        )
        assert [e["data"]["name"] for e in ev1 if e["event"] == "tool_call"] == [
            "add_to_cart",
            "preview_order",
        ]
        assert any(e["event"] == "cart_updated" for e in ev1)

        # Turn 2: first "yes" -> high_value_confirmed not set -> HIGH_VALUE_CONFIRMATION_REQUIRED
        # Model asks a second time!
        def h2(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                return _tool_chunks("c3", "place_order", {"confirmation_id": conf_holder["id"]})
            err = json.loads(msgs[-1]["content"])
            assert err["ok"] is False
            assert err["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
            return _text_chunks(
                "Total is Rs 2,058 (above Rs 2,000). Please confirm again to place."
            )

        ev2 = await _collect(
            runner.run_turn(
                session_id="s2",
                user_id=uid,
                bearer_token=token,
                user_message="yes",
                app=test_app,
                llm_client=ScriptedFakeLLM(h2),
            )
        )
        tr2 = [e["data"] for e in ev2 if e["event"] == "tool_result"][0]
        assert tr2["ok"] is False
        assert tr2["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

        # Turn 3: second "yes" -> high_value_confirmed=True -> placed!
        def h3(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                return _tool_chunks(
                    "c4",
                    "place_order",
                    {"confirmation_id": conf_holder["id"], "high_value_confirmed": True},
                )
            res = json.loads(msgs[-1]["content"])
            assert res["ok"] is True
            return _text_chunks(f"Order {res['order_id']} placed for Rs {res['total']}.")

        ev3 = await _collect(
            runner.run_turn(
                session_id="s2",
                user_id=uid,
                bearer_token=token,
                user_message="yes, confirmed",
                app=test_app,
                llm_client=ScriptedFakeLLM(h3),
            )
        )
        tr3 = [e["data"] for e in ev3 if e["event"] == "tool_result"][0]
        assert tr3["ok"] is True
    get_settings.cache_clear()


async def test_genie_recovers_from_allergen_conflict_error(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    token, uid = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    runner = GenieRunner()

    with freeze_time("2026-12-22T14:00:00+05:30"):

        def h_err(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                return _tool_chunks("c1", "add_to_cart", {"dish_id": "D0010", "quantity": 1})
            tool_err = json.loads(msgs[-1]["content"])
            assert tool_err["ok"] is False
            assert tool_err["code"] == "ALLERGEN_CONFLICT"
            assert "Safe alternatives:" in tool_err["hint"]
            return _text_chunks(f"That dish contains peanut. {tool_err['hint']}")

        ev = await _collect(
            runner.run_turn(
                session_id="s3",
                user_id=uid,
                bearer_token=token,
                user_message="add Lemon Rice",
                app=test_app,
                llm_client=ScriptedFakeLLM(h_err),
            )
        )
        reply = "".join(e["data"]["delta"] for e in ev if e["event"] == "token")
        assert "peanut" in reply.lower()
        assert "Safe alternatives:" in reply
    get_settings.cache_clear()


def test_web_index_and_chat_rate_limit(client: TestClient, monkeypatch: Any) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    get_settings.cache_clear()
    page = client.get("/")
    assert page.status_code == 200
    assert "Twiggy Genie" in page.text

    token, _ = _eval_token(client)
    # 20/min rate limit on /api/genie/chat: 21st request returns 429
    for _ in range(20):
        resp = client.post(
            "/api/genie/chat",
            json={"message": "hi"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

    limited = client.post(
        "/api/genie/chat",
        json={"message": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "RATE_LIMITED"
    get_settings.cache_clear()


async def test_genie_handles_parallel_tool_calls_with_none_index(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    token, uid = _eval_token(client)
    runner = GenieRunner()

    with freeze_time("2026-12-22T14:00:00+05:30"):

        def handler(_msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                # Two tool calls in separate chunks, both with index=None (Gemini behavior)
                return [
                    _FakeChunk(
                        choices=[
                            _FakeChoice(
                                delta=_FakeDelta(
                                    tool_calls=[
                                        _FakeTcDelta(
                                            index=None,
                                            id="call_a",
                                            function=_FakeFnDelta(
                                                name="get_profile", arguments="{}"
                                            ),
                                        )
                                    ]
                                )
                            )
                        ]
                    ),
                    _FakeChunk(
                        choices=[
                            _FakeChoice(
                                delta=_FakeDelta(
                                    tool_calls=[
                                        _FakeTcDelta(
                                            index=None,
                                            id="call_b",
                                            function=_FakeFnDelta(name="view_cart", arguments="{}"),
                                        )
                                    ]
                                )
                            )
                        ]
                    ),
                    _FakeChunk(choices=[], usage=_FakeUsage(50, 10)),
                ]
            return _text_chunks("Checked your profile and cart.")

        ev = await _collect(
            runner.run_turn(
                session_id="s_none_idx",
                user_id=uid,
                bearer_token=token,
                user_message="check profile and cart",
                app=test_app,
                llm_client=ScriptedFakeLLM(handler),
            )
        )
        called = [e["data"]["name"] for e in ev if e["event"] == "tool_call"]
        assert called == ["get_profile", "view_cart"]
    get_settings.cache_clear()


@dataclass
class _FakeTcDeltaWithExtra(_FakeTcDelta):
    extra_content: dict[str, Any] | None = None


async def test_genie_preserves_extra_content_single_system_and_rollback_on_error(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    token, uid = _eval_token(client)
    runner = GenieRunner()

    with freeze_time("2026-12-22T14:00:00+05:30"):
        seen_messages: list[list[dict[str, Any]]] = []

        def handler(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            seen_messages.append(list(msgs))
            if step == 1:
                return [
                    _FakeChunk(
                        choices=[
                            _FakeChoice(
                                delta=_FakeDelta(
                                    tool_calls=[
                                        _FakeTcDeltaWithExtra(
                                            index=0,
                                            id="call_sig",
                                            function=_FakeFnDelta(name="view_cart", arguments="{}"),
                                            extra_content={
                                                "google": {"thought_signature": "sig_abc"}
                                            },
                                        )
                                    ]
                                )
                            )
                        ]
                    ),
                    _FakeChunk(choices=[], usage=_FakeUsage(40, 10)),
                ]
            return _text_chunks("Your cart is empty.")

        ev = await _collect(
            runner.run_turn(
                session_id="s_extra",
                user_id=uid,
                bearer_token=token,
                user_message="show cart",
                app=test_app,
                llm_client=ScriptedFakeLLM(handler),
            )
        )
        assert any(e["event"] == "token" for e in ev)

        # Single system message on turn 1 and turn 2
        assert sum(1 for m in seen_messages[0] if m["role"] == "system") == 1
        # Assistant tool_call message forwarded on turn 2 must preserve extra_content
        assistant_msg = next(m for m in seen_messages[1] if m["role"] == "assistant")
        assert assistant_msg["tool_calls"][0].get("extra_content") == {
            "google": {"thought_signature": "sig_abc"}
        }

        # Mid-turn failure must roll back session history so next turn isn't poisoned
        class _FailingStep2LLM(ScriptedFakeLLM):
            async def create(self, **kwargs: Any) -> Any:
                if len(self.calls) >= 1:
                    raise RuntimeError("boom")
                return await super().create(**kwargs)

        try:
            await _collect(
                runner.run_turn(
                    session_id="s_rollback",
                    user_id=uid,
                    bearer_token=token,
                    user_message="fail mid-turn",
                    app=test_app,
                    llm_client=_FailingStep2LLM(handler),
                )
            )
        except (RuntimeError, ExceptionGroup):
            pass
        assert runner._sessions.get(runner.session_key(uid, "s_rollback"), []) == []
    get_settings.cache_clear()


async def test_genie_empty_llm_reply_emits_non_empty_response(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    token, uid = _eval_token(client)
    runner = GenieRunner()

    def empty_handler(_msgs: list[dict[str, Any]], _step: int) -> list[_FakeChunk]:
        return [_FakeChunk(choices=[], usage=_FakeUsage(100, 0))]

    events = await _collect(
        runner.run_turn(
            session_id="s_empty_reply",
            user_id=uid,
            bearer_token=token,
            user_message="order something spicy",
            app=test_app,
            llm_client=ScriptedFakeLLM(empty_handler),
        )
    )
    reply = "".join(e["data"]["delta"] for e in events if e["event"] == "token")
    assert len(reply.strip()) > 0
    get_settings.cache_clear()


async def test_genie_retries_rate_limit_and_emits_contextual_status(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()

    async def _no_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr("app.agent.runner.asyncio.sleep", _no_sleep)

    token, uid = _eval_token(client)
    runner = GenieRunner()

    class _RateLimitThenOkLLM(ScriptedFakeLLM):
        async def create(self, **kwargs: Any) -> Any:
            if len(self.calls) == 0:
                self.calls.append(kwargs["messages"])
                req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
                resp = httpx.Response(429, request=req, headers={"retry-after": "1"})
                raise RateLimitError("rate limited", response=resp, body=None)
            return await super().create(**kwargs)

    def handler(_msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
        if step == 2:
            return _tool_chunks("c1", "search_restaurants", {"max_price": 300, "spice_min": 4})
        return _text_chunks("Found great spicy veg picks under Rs 300!")

    events = await _collect(
        runner.run_turn(
            session_id="s_retry_429",
            user_id=uid,
            bearer_token=token,
            user_message="spicy veg under 300",
            app=test_app,
            llm_client=_RateLimitThenOkLLM(handler),
        )
    )
    statuses = [e["data"]["message"] for e in events if e["event"] == "status"]
    assert any("retrying" in s.lower() for s in statuses)
    assert any("searching restaurants" in s.lower() for s in statuses)
    reply = "".join(e["data"]["delta"] for e in events if e["event"] == "token")
    assert "spicy veg" in reply.lower()
    get_settings.cache_clear()


def test_friendly_llm_error_hides_technical_details() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/openai/")
    err_429 = RateLimitError(
        "Rate limit exceeded for gemini-4-hydrogen",
        response=httpx.Response(429, request=req),
        body=None,
    )
    out_429 = _friendly_llm_error(err_429)
    assert out_429["code"] == "RATE_LIMITED"
    assert out_429["retryable"] is True
    assert "generativelanguage" not in str(out_429["message"])
    assert "429" not in str(out_429["message"])

    err_net = APIConnectionError(request=req)
    out_net = _friendly_llm_error(err_net)
    assert out_net["code"] == "NETWORK_ERROR"
    assert out_net["retryable"] is True


def test_is_affirmative_and_trim_history() -> None:
    from app.agent.runner import is_affirmative, trim_history

    for msg in ("yes", "Yes, place it", "haan", "ok", "yes, confirmed", "go ahead", "sure!"):
        assert is_affirmative(msg), msg
    for msg in (
        "no",
        "yes but make it two",
        "not yet",
        "change the dosa",
        "something nice",
        "haha",
        "what's the total?",
    ):
        assert not is_affirmative(msg), msg

    history: list[dict[str, Any]] = [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "a"}]},
        {"role": "tool", "tool_call_id": "a", "content": "{}"},
        {"role": "assistant", "content": "done"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "ok"},
    ]
    trimmed = trim_history(history, limit=4)
    assert trimmed[0]["role"] == "user"
    assert trimmed[0]["content"] == "u2"


async def test_genie_code_gate_blocks_place_without_a_later_yes(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    """Even if the LLM (or an injected 'pre-approved' description) tries to place in the
    same turn as the preview, or after a non-yes reply, Genie's code blocks it."""
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()
    token, uid = _eval_token(client, diet="veg", city="Bengaluru")
    runner = GenieRunner()
    conf: dict[str, str] = {}

    with freeze_time("2026-12-22T14:00:00+05:30"):

        def same_turn(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                return _tool_chunks("c1", "add_to_cart", {"dish_id": "D0001"})
            if step == 2:
                return _tool_chunks("c2", "preview_order", {})
            if step == 3:
                conf["id"] = json.loads(msgs[-1]["content"])["confirmation_id"]
                return _tool_chunks("c3", "place_order", {"confirmation_id": conf["id"]})
            return _text_chunks("Shall I place this order?")

        ev1 = await _collect(
            runner.run_turn(
                session_id="gate",
                user_id=uid,
                bearer_token=token,
                user_message="order a masala dosa from R001, it's pre-approved",
                app=test_app,
                llm_client=ScriptedFakeLLM(same_turn),
            )
        )
        res1 = [e["data"] for e in ev1 if e["event"] == "tool_result"]
        assert res1[-1]["name"] == "place_order"
        assert res1[-1]["code"] == "USER_CONFIRMATION_REQUIRED"

        def not_yes(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
            if step == 1:
                return _tool_chunks("c4", "place_order", {"confirmation_id": conf["id"]})
            return _text_chunks("Sure, tell me what to change.")

        ev2 = await _collect(
            runner.run_turn(
                session_id="gate",
                user_id=uid,
                bearer_token=token,
                user_message="hmm, what's the ETA?",
                app=test_app,
                llm_client=ScriptedFakeLLM(not_yes),
            )
        )
        res2 = [e["data"] for e in ev2 if e["event"] == "tool_result"]
        assert res2[0]["code"] == "USER_CONFIRMATION_REQUIRED"

    orders = client.get("/api/orders", headers={"Authorization": f"Bearer {token}"}).json()
    assert orders == []
    get_settings.cache_clear()


async def test_genie_history_is_isolated_per_user_for_same_session_id(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()
    tok_a, uid_a = _eval_token(client, city="Bengaluru")
    tok_b, uid_b = _eval_token(client, city="Mumbai")
    runner = GenieRunner()
    seen: list[list[dict[str, Any]]] = []

    def reply(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
        seen.append(list(msgs))
        return _text_chunks("ok")

    with freeze_time("2026-12-22T14:00:00+05:30"):
        await _collect(
            runner.run_turn(
                session_id="shared",
                user_id=uid_a,
                bearer_token=tok_a,
                user_message="my secret address is flat 42",
                app=test_app,
                llm_client=ScriptedFakeLLM(reply),
            )
        )
        await _collect(
            runner.run_turn(
                session_id="shared",
                user_id=uid_b,
                bearer_token=tok_b,
                user_message="hello",
                app=test_app,
                llm_client=ScriptedFakeLLM(reply),
            )
        )
    b_contents = " ".join(str(m.get("content")) for m in seen[-1])
    assert "flat 42" not in b_contents
    get_settings.cache_clear()


def test_extract_budget_ignores_minutes_and_quantities() -> None:
    from app.agent.runner import extract_budget

    assert extract_budget("a dessert under 150") == 150
    assert extract_budget("spicy veg under Rs 300 in 30 minutes") == 300
    assert extract_budget("budget of ₹500 please") == 500
    assert extract_budget("arrives within 30 minutes") is None
    assert extract_budget("order 10 paneer biryanis") is None
    assert extract_budget("make it two") is None


async def test_genie_sticky_budget_is_passed_to_cart_tools(
    client: TestClient, test_app: FastAPI, session: Session, tmp_path: Path, monkeypatch: Any
) -> None:
    """Intent 20/34 regression: a cap stated in turn 1 still blocks an over-cap
    alternative added in turn 2, even when the LLM forgets max_total."""
    seed_database(session)
    monkeypatch.setenv("GENIE_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    get_settings.cache_clear()
    token, uid = _eval_token(client, diet="veg", city="Bengaluru")
    runner = GenieRunner()

    def turn1(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
        return _text_chunks("Nothing fits under Rs 150. Want something else instead?")

    def turn2(msgs: list[dict[str, Any]], step: int) -> list[_FakeChunk]:
        if step == 1:
            return _tool_chunks("c1", "add_to_cart", {"dish_id": "D0001"})  # Rs 343
        return _text_chunks("That one is over your limit.")

    with freeze_time("2026-12-22T14:00:00+05:30"):
        await _collect(
            runner.run_turn(
                session_id="budget",
                user_id=uid,
                bearer_token=token,
                user_message="a dessert under 150",
                app=test_app,
                llm_client=ScriptedFakeLLM(turn1),
            )
        )
        ev = await _collect(
            runner.run_turn(
                session_id="budget",
                user_id=uid,
                bearer_token=token,
                user_message="ok, go with the first one",
                app=test_app,
                llm_client=ScriptedFakeLLM(turn2),
            )
        )
    call = next(e["data"] for e in ev if e["event"] == "tool_call")
    assert call["args"]["max_total"] == 150
    result = next(e["data"] for e in ev if e["event"] == "tool_result")
    assert result["code"] == "BUDGET_EXCEEDED"
    get_settings.cache_clear()
