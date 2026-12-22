import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.main import app

EXPECTED_MCP_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


@pytest.mark.xfail(strict=True, reason="Phase 1 (M1): /api/eval/token not yet implemented")
def test_eval_token_contract(client: TestClient) -> None:
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data.get("token"), str)
    assert len(data["token"]) > 0


@pytest.mark.xfail(strict=True, reason="Phase 4 (M3): /mcp Streamable HTTP server not yet mounted")
async def test_mcp_tools_contract() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        token_resp = await http_client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        )
        assert token_resp.status_code == 200
        token = token_resp.json()["token"]

        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as mcp_http_client:
            async with streamable_http_client(
                "http://testserver/mcp",
                http_client=mcp_http_client,
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as mcp_session:
                    await mcp_session.initialize()
                    tools_result = await mcp_session.list_tools()
                    tool_names = {tool.name for tool in tools_result.tools}
                    assert tool_names == EXPECTED_MCP_TOOLS
