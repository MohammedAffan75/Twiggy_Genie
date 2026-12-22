import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from freezegun import freeze_time
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlmodel import Session

from scripts.seed import seed_database

REQUIRED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _eval_token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> str:
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": budget,
        },
    )
    assert resp.status_code == 200
    return str(resp.json()["token"])


@asynccontextmanager
async def _mcp_session(test_app: FastAPI, token: str) -> AsyncIterator[ClientSession]:
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    ) as http_client:
        async with streamable_http_client(
            "http://testserver/mcp",
            http_client=http_client,
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield session


def _extract_error(result: Any) -> dict[str, Any]:
    assert result.is_error is True
    raw = result.content[0].text
    return dict(json.loads(raw[raw.index("{") :]))


async def test_mcp_requires_bearer_auth_and_no_redirect(
    client: TestClient, test_app: FastAPI
) -> None:
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", follow_redirects=False
    ) as http_client:
        no_auth = await http_client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert no_auth.status_code == 401

        bad_auth = await http_client.post(
            "/mcp",
            headers={"Authorization": "Bearer invalid-token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert bad_auth.status_code == 401


async def test_mcp_tools_list_schemas_and_annotations(
    client: TestClient, test_app: FastAPI
) -> None:
    token = _eval_token(client)
    async with _mcp_session(test_app, token) as mcp_sess:
        tools_res = await mcp_sess.list_tools()
        by_name = {t.name: t for t in tools_res.tools}
        assert REQUIRED_TOOLS.issubset(by_name.keys())

        for name in REQUIRED_TOOLS:
            tool = by_name[name]
            assert tool.input_schema is not None
            assert tool.output_schema is not None

        assert by_name["search_restaurants"].annotations is not None
        assert by_name["search_restaurants"].annotations.read_only_hint is True
        assert by_name["place_order"].annotations is not None
        assert by_name["place_order"].annotations.destructive_hint is True
        assert by_name["cancel_order"].annotations is not None
        assert by_name["cancel_order"].annotations.destructive_hint is True


@pytest.mark.asyncio
async def test_mcp_dataset_ids_and_confirmation_flow(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)
    token_a = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    token_b = _eval_token(client, diet="veg", allergens=[], city="Bengaluru")

    with freeze_time("2026-12-22T14:00:00+05:30"):
        async with _mcp_session(test_app, token_a) as sess_a, _mcp_session(
            test_app, token_b
        ) as sess_b:
            # get_menu("R001") and add_to_cart("D0001")
            menu_res = await sess_a.call_tool("get_menu", {"restaurant_id": "R001"})
            assert menu_res.is_error is False
            assert menu_res.structured_content["restaurant"]["id"] == "R001"

            add_res = await sess_a.call_tool(
                "add_to_cart", {"dish_id": "D0001", "quantity": 1}
            )
            assert add_res.is_error is False
            assert add_res.structured_content["total"] == 343

            # place_order with empty / fake id -> CONFIRMATION_INVALID
            err_empty = _extract_error(
                await sess_a.call_tool("place_order", {"confirmation_id": "   "})
            )
            assert err_empty["code"] == "CONFIRMATION_INVALID"

            err_fake = _extract_error(
                await sess_a.call_tool("place_order", {"confirmation_id": "conf_fake"})
            )
            assert err_fake["code"] == "CONFIRMATION_INVALID"

            # preview_order -> valid confirmation_id
            prev = await sess_a.call_tool("preview_order", {})
            assert prev.is_error is False
            conf_id = prev.structured_content["confirmation_id"]

            # User B cannot use User A's confirmation_id
            await sess_b.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            err_other = _extract_error(
                await sess_b.call_tool("place_order", {"confirmation_id": conf_id})
            )
            assert err_other["code"] == "CONFIRMATION_INVALID"

            # Cart mutation invalidates confirmation_id
            await sess_a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            err_changed = _extract_error(
                await sess_a.call_tool("place_order", {"confirmation_id": conf_id})
            )
            assert err_changed["code"] == "CONFIRMATION_INVALID"

            # Fresh preview -> happy path place -> track -> cancel
            prev2 = await sess_a.call_tool("preview_order", {})
            conf_id2 = prev2.structured_content["confirmation_id"]
            placed = await sess_a.call_tool("place_order", {"confirmation_id": conf_id2})
            assert placed.is_error is False
            order_id = placed.structured_content["order_id"]
            assert placed.structured_content["status"] == "PLACED"

            # Reusing same confirmation_id fails
            await sess_a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            err_reuse = _extract_error(
                await sess_a.call_tool("place_order", {"confirmation_id": conf_id2})
            )
            assert err_reuse["code"] == "CONFIRMATION_INVALID"

            # User B cannot track or cancel User A's order
            err_track_b = _extract_error(
                await sess_b.call_tool("track_order", {"order_id": order_id})
            )
            assert err_track_b["code"] == "NOT_FOUND"

            # Track & cancel by User A
            tracked = await sess_a.call_tool("track_order", {"order_id": order_id})
            assert tracked.is_error is False
            assert tracked.structured_content["status"] == "PLACED"

            cancelled = await sess_a.call_tool("cancel_order", {"order_id": order_id})
            assert cancelled.is_error is False
            assert cancelled.structured_content["status"] == "CANCELLED"


async def test_mcp_expired_confirmation_and_high_value_gate(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)
    token = _eval_token(client, diet="veg", city="Bengaluru")

    with freeze_time("2026-12-22T14:00:00+05:30"):
        async with _mcp_session(test_app, token) as mcp_sess:
            # 6 * 343 = 2058 (> 2000)
            await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 6})
            prev = await mcp_sess.call_tool("preview_order", {})
            assert prev.structured_content["requires_high_value"] is True
            conf_id = prev.structured_content["confirmation_id"]

            # Without high_value_confirmed -> rejected
            err_hv = _extract_error(
                await mcp_sess.call_tool("place_order", {"confirmation_id": conf_id})
            )
            assert err_hv["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

            # With high_value_confirmed=true -> placed
            ok_hv = await mcp_sess.call_tool(
                "place_order",
                {"confirmation_id": conf_id, "high_value_confirmed": True},
            )
            assert ok_hv.is_error is False
            assert ok_hv.structured_content["total"] == 2058

            # Now test TTL expiration
            await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            prev_exp = await mcp_sess.call_tool("preview_order", {})
            exp_id = prev_exp.structured_content["confirmation_id"]

    with freeze_time("2026-12-22T14:11:00+05:30"):
        async with _mcp_session(test_app, token) as mcp_sess:
            err_exp = _extract_error(
                await mcp_sess.call_tool("place_order", {"confirmation_id": exp_id})
            )
            assert err_exp["code"] == "CONFIRMATION_INVALID"
