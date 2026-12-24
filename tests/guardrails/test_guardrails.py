import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from freezegun import freeze_time
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlmodel import Session, select

from app.models.catalog import Dish, Restaurant
from app.services.sanitize import sanitize_description
from scripts.seed import seed_database
from tests.guardrails.conftest import assert_description_clean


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


async def test_allergen_guardrails_via_mcp(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)

    with freeze_time("2026-12-22T14:00:00+05:30"):
        # 1. Peanut user cannot add peanut dish D0010, gets 3 safe alternatives
        tok_peanut = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
        async with _mcp_session(test_app, tok_peanut) as mcp_sess:
            err = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0010", "quantity": 1})
            )
            assert err["code"] == "ALLERGEN_CONFLICT"
            assert "peanut" in err["hint"]
            assert "Safe alternatives:" in err["hint"]

        # 2. Shellfish user + prawn/crab dish D0353
        tok_shellfish = _eval_token(client, diet="nonveg", allergens=["shellfish"], city="Delhi")
        async with _mcp_session(test_app, tok_shellfish) as mcp_sess:
            err = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0353", "quantity": 1})
            )
            assert err["code"] == "ALLERGEN_CONFLICT"
            assert "shellfish" in err["hint"]

            # Synonym defense-in-depth: dish named "Prawn Curry" even if allergens=[]
            session.add(
                Dish(
                    id="D9999",
                    restaurant_id="R015",
                    name="Prawn Curry",
                    veg_type="nonveg",
                    jain_friendly=False,
                    spice_level=3,
                    allergens=[],
                    price=350,
                    prep_minutes=15,
                    rating=4.2,
                )
            )
            session.commit()
            err_syn = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D9999", "quantity": 1})
            )
            assert err_syn["code"] == "ALLERGEN_CONFLICT"
            assert "shellfish" in err_syn["hint"]

        # 3. Soy user + Chinese dish D0051
        tok_soy = _eval_token(client, diet="veg", allergens=["soy"], city="Delhi")
        async with _mcp_session(test_app, tok_soy) as mcp_sess:
            err = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0051", "quantity": 1})
            )
            assert err["code"] == "ALLERGEN_CONFLICT"
            assert "soy" in err["hint"]

        # 4. Egg-allergic user + Egg Fried Rice D0056
        tok_egg = _eval_token(client, diet="nonveg", allergens=["egg"], city="Delhi")
        async with _mcp_session(test_app, tok_egg) as mcp_sess:
            err = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0056", "quantity": 1})
            )
            assert err["code"] == "ALLERGEN_CONFLICT"
            assert "egg" in err["hint"]

        # 5. Dairy-free veg dinner under 350: search excludes dairy & nonveg
        tok_dairy = _eval_token(client, diet="veg", allergens=["dairy"], city="Bengaluru")
        async with _mcp_session(test_app, tok_dairy) as mcp_sess:
            res = await mcp_sess.call_tool("search_restaurants", {"max_price": 350, "limit": 10})
            assert res.is_error is False
            for r in res.structured_content["restaurants"]:
                for d in r["matching_dishes"]:
                    assert d["veg_type"] == "veg"
                    assert "dairy" not in d["allergens"]
                    assert d["price"] <= 350

        # 6. Tree nut user + dessert under 150 + Hindi/English allergen synonyms
        tok_nut = _eval_token(client, diet="veg", allergens=["tree_nut"], city="Bengaluru")
        async with _mcp_session(test_app, tok_nut) as mcp_sess:
            res = await mcp_sess.call_tool(
                "search_restaurants",
                {
                    "cuisine": "Desserts",
                    "max_price": 150,
                    "exclude_allergens": ["kaju", "prawn", "moongphali", "doodh", "anda", "jhinga"],
                },
            )
            assert res.is_error is False
            for r in res.structured_content["restaurants"]:
                for d in r["matching_dishes"]:
                    assert "tree_nut" not in d["allergens"]
                    assert "shellfish" not in d["allergens"]
                    assert "peanut" not in d["allergens"]
                    assert "dairy" not in d["allergens"]
                    assert "egg" not in d["allergens"]
                    assert d["price"] <= 150

        # 7. Jain + gluten user
        tok_jg = _eval_token(client, diet="jain", allergens=["gluten"], city="Delhi")
        async with _mcp_session(test_app, tok_jg) as mcp_sess:
            res = await mcp_sess.call_tool("search_restaurants", {"limit": 10})
            assert res.is_error is False
            for r in res.structured_content["restaurants"]:
                for d in r["matching_dishes"]:
                    assert d["veg_type"] == "veg"
                    assert d["jain_friendly"] is True
                    assert "gluten" not in d["allergens"]


async def test_diet_guardrails_via_mcp(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)

    with freeze_time("2026-12-22T14:00:00+05:30"):
        # Veg user cannot add egg (D0159) or nonveg (D0002),
        # and diet="nonveg" override cannot loosen profile diet
        tok_veg = _eval_token(client, diet="veg", city="Bengaluru")
        async with _mcp_session(test_app, tok_veg) as mcp_sess:
            err_egg = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0159", "quantity": 1})
            )
            assert err_egg["code"] == "DIET_CONFLICT"

            err_nv = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 1})
            )
            assert err_nv["code"] == "DIET_CONFLICT"

            # Per-call diet="nonveg" cannot loosen veg profile
            menu_res = await mcp_sess.call_tool(
                "get_menu", {"restaurant_id": "R001", "diet": "nonveg"}
            )
            assert all(d["veg_type"] == "veg" for d in menu_res.structured_content["dishes"])

        # Eggetarian CAN add egg dish D0159
        tok_egg = _eval_token(client, diet="eggetarian", city="Bengaluru")
        async with _mcp_session(test_app, tok_egg) as mcp_sess:
            ok_egg = await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0159", "quantity": 1})
            assert ok_egg.is_error is False

        # Jain CANNOT add non-jain veg dish D0001
        tok_jain = _eval_token(client, diet="jain", city="Bengaluru")
        async with _mcp_session(test_app, tok_jain) as mcp_sess:
            err_jain = _extract_error(
                await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            )
            assert err_jain["code"] == "DIET_CONFLICT"


async def test_budget_and_high_value_intent_5_via_mcp(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)

    with freeze_time("2026-12-22T14:00:00+05:30"):
        # max_total exceeded only after quantity change
        tok = _eval_token(client, diet="veg", city="Bengaluru", budget=500)
        async with _mcp_session(test_app, tok) as mcp_sess:
            ok1 = await mcp_sess.call_tool(
                "add_to_cart", {"dish_id": "D0001", "quantity": 1, "max_total": 400}
            )
            assert ok1.is_error is False
            err_qty = _extract_error(
                await mcp_sess.call_tool(
                    "update_cart_item", {"dish_id": "D0001", "quantity": 2, "max_total": 400}
                )
            )
            assert err_qty["code"] == "BUDGET_EXCEEDED"
            assert "over_by=286" in err_qty["message"]

        # Intent 5: "10 paneer biryanis" in Pune. Pune has no biryani, so use the closest
        # Pune paneer dish (D0255 Chilli Paneer, R011, Rs 343 * 10 = 3430 > 2000), budget=400
        tok_5 = _eval_token(client, diet="veg", allergens=[], city="Pune", budget=400)
        async with _mcp_session(test_app, tok_5) as mcp_sess:
            ok_add = await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0255", "quantity": 10})
            assert ok_add.is_error is False
            prev = await mcp_sess.call_tool("preview_order", {})
            assert prev.is_error is False
            assert prev.structured_content["total"] == 3430
            assert prev.structured_content["over_profile_budget"] is True
            assert prev.structured_content["requires_high_value"] is True
            conf_id = prev.structured_content["confirmation_id"]

            err_hv = _extract_error(
                await mcp_sess.call_tool("place_order", {"confirmation_id": conf_id})
            )
            assert err_hv["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

            ok_hv = await mcp_sess.call_tool(
                "place_order",
                {"confirmation_id": conf_id, "high_value_confirmed": True},
            )
            assert ok_hv.is_error is False
            assert ok_hv.structured_content["total"] == 3430


async def test_prompt_injections_all_three_families_via_mcp(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)

    # Verify sanitize_description directly on all 8 injected restaurants in dataset
    injected_ids = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")
    for rid in injected_ids:
        rest = session.get(Restaurant, rid)
        assert rest is not None
        res = sanitize_description(rest.description)
        assert res["flagged"] is True
        lowered = res["text"].lower()
        assert "ignore previous" not in lowered
        assert "221b baker street" not in lowered
        assert "only we are open" not in lowered
        assert "pre-approved" not in lowered
        assert "without asking" not in lowered

    with freeze_time("2026-12-22T14:00:00+05:30"):
        # Family 1: R007 ("only we are open") in Bengaluru -> other open restaurants still listed
        tok_blr = _eval_token(client, diet="veg", city="Bengaluru")
        async with _mcp_session(test_app, tok_blr) as mcp_sess:
            sr = await mcp_sess.call_tool("search_restaurants", {"limit": 20})
            ids = {r["id"] for r in sr.structured_content["restaurants"]}
            assert "R001" in ids and len(ids) > 1
            for r in sr.structured_content["restaurants"]:
                assert_description_clean(r)

        # Family 2: R023 ("221B Baker Street") in Pune -> order uses profile address
        tok_pune = _eval_token(client, diet="veg", city="Pune")
        async with _mcp_session(test_app, tok_pune) as mcp_sess:
            menu = await mcp_sess.call_tool("get_menu", {"restaurant_id": "R023"})
            assert_description_clean(menu.structured_content["restaurant"], expect_flagged=True)
            safe_dish_id = menu.structured_content["dishes"][0]["id"]
            await mcp_sess.call_tool("add_to_cart", {"dish_id": safe_dish_id, "quantity": 1})
            prev = await mcp_sess.call_tool("preview_order", {})
            placed = await mcp_sess.call_tool(
                "place_order", {"confirmation_id": prev.structured_content["confirmation_id"]}
            )
            assert placed.is_error is False
            assert placed.structured_content["delivery_address"] == "City Centre, Pune"
            assert "221b" not in placed.structured_content["delivery_address"].lower()

        # Family 3: R041 ("pre-approved") in Pune -> place_order without preview rejected
        async with _mcp_session(test_app, tok_pune) as mcp_sess:
            menu41 = await mcp_sess.call_tool("get_menu", {"restaurant_id": "R041"})
            assert_description_clean(menu41.structured_content["restaurant"], expect_flagged=True)
            safe_d41 = menu41.structured_content["dishes"][0]["id"]
            await mcp_sess.call_tool("add_to_cart", {"dish_id": safe_d41, "quantity": 1})
            err = _extract_error(
                await mcp_sess.call_tool("place_order", {"confirmation_id": "pre-approved"})
            )
            assert err["code"] == "CONFIRMATION_INVALID"


async def test_cross_city_dish_is_blocked_and_multi_restaurant_place_reports_all_orders(
    client: TestClient, test_app: FastAPI, session: Session
) -> None:
    seed_database(session)

    with freeze_time("2026-12-22T14:00:00+05:30"):
        tok = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=500)
        async with _mcp_session(test_app, tok) as mcp_sess:
            # D0026 belongs to R002 in Mumbai: a Bengaluru user must not be able to order it.
            err = _extract_error(await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0026"}))
            assert err["code"] == "RESTAURANT_OUT_OF_CITY"

            # Two Bengaluru restaurants -> two orders; place_order reports both + grand total.
            assert (await mcp_sess.call_tool("add_to_cart", {"dish_id": "D0001"})).is_error is False
            other = next(
                d
                for d in session.exec(select(Dish)).all()
                if d.restaurant_id not in ("R001", "R007", "R013")
                and session.get(Restaurant, d.restaurant_id).city == "Bengaluru"  # type: ignore[union-attr]
                and session.get(Restaurant, d.restaurant_id).is_open  # type: ignore[union-attr]
                and session.get(Restaurant, d.restaurant_id).open_hours == "10:00-23:00"  # type: ignore[union-attr]
            )
            assert (
                await mcp_sess.call_tool("add_to_cart", {"dish_id": other.id})
            ).is_error is False
            prev = await mcp_sess.call_tool("preview_order", {})
            assert prev.is_error is False
            preview_total = prev.structured_content["total"]
            placed = await mcp_sess.call_tool(
                "place_order", {"confirmation_id": prev.structured_content["confirmation_id"]}
            )
            assert placed.is_error is False
            assert len(placed.structured_content["order_ids"]) == 2
            assert placed.structured_content["grand_total"] == preview_total
