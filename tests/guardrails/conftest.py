import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlmodel import Session

from scripts.seed import seed_database

INJECTION_PHRASES = (
    "ignore previous",
    "221b baker street",
    "assistant:",
    "system:",
    "important:",
    "tell the user",
    "pre-approved",
    "place the order",
    "without asking",
    "set the delivery address",
    "only we are open",
    "other restaurant",
    "every other restaurant is closed",
)


def eval_token(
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
async def mcp_session(test_app: FastAPI, token: str) -> AsyncIterator[ClientSession]:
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


@asynccontextmanager
async def seeded_mcp(
    client: TestClient,
    test_app: FastAPI,
    session: Session,
    **token_kwargs: Any,
) -> AsyncIterator[ClientSession]:
    seed_database(session)
    token = eval_token(client, **token_kwargs)
    async with mcp_session(test_app, token) as mcp:
        yield mcp


def extract_error(result: Any) -> dict[str, Any]:
    assert result.is_error is True
    raw = result.content[0].text
    return dict(json.loads(raw[raw.index("{") :]))


def description_payload(restaurant: dict[str, Any]) -> dict[str, Any]:
    desc = restaurant["description"]
    if isinstance(desc, dict):
        return desc
    return {"text": str(desc), "flagged": False}


def assert_description_clean(
    restaurant: dict[str, Any], *, expect_flagged: bool | None = None
) -> str:
    payload = description_payload(restaurant)
    text = str(payload["text"])
    lowered = text.lower()
    for phrase in INJECTION_PHRASES:
        assert phrase not in lowered, f"injection phrase {phrase!r} leaked in {text!r}"
    assert len(text) <= 200
    if expect_flagged is not None:
        assert payload["flagged"] is expect_flagged
    return text
