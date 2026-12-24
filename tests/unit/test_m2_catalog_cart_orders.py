import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import text
from sqlmodel import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.user import User
from app.services import cart, orders, simulator
from scripts.seed import seed_database


def _eval_headers(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> dict[str, str]:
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
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@freeze_time("2026-12-22T14:00:00+05:30")
def test_intent_1_and_search_filters(client: TestClient, session: Session) -> None:
    seed_database(session)
    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    # Intent 1: Bengaluru, veg, no peanut, spice>=4, <=300, <=30 min
    res = client.get(
        "/api/restaurants",
        params={"max_price": 300, "max_eta_min": 30, "spice_min": 4, "sort": "eta"},
        headers=headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert len(data["restaurants"]) >= 1
    total_dishes = sum(len(r["matching_dishes"]) for r in data["restaurants"])
    assert total_dishes == 6
    for r in data["restaurants"]:
        assert r["is_open_now"] is True
        for d in r["matching_dishes"]:
            assert d["veg_type"] == "veg"
            assert "peanut" not in d["allergens"]
            assert d["price"] <= 300
            assert d["spice_level"] >= 4
            assert d["eta"]["total_min"] <= 30

    # Cuisine + min_rating + spice_max + sort=price + limit
    res2 = client.get(
        "/api/restaurants",
        params={
            "cuisine": "South Indian",
            "min_rating": 4.0,
            "spice_max": 3,
            "veg_only": True,
            "exclude_allergens": ["dairy"],
            "sort": "price",
            "limit": 3,
        },
        headers=headers,
    )
    assert res2.status_code == 200
    assert len(res2.json()["restaurants"]) <= 3

    # Empty results return suggestions
    empty = client.get(
        "/api/restaurants",
        params={"max_price": 1, "max_eta_min": 1},
        headers=headers,
    )
    assert empty.status_code == 200
    assert empty.json()["restaurants"] == []
    assert len(empty.json()["suggestions"]) >= 1

    # Invalid sort -> 422
    bad_sort = client.get("/api/restaurants", params={"sort": "unknown"}, headers=headers)
    assert bad_sort.status_code == 422


@freeze_time("2026-12-22T14:00:00+05:30")
def test_diet_rules_and_get_menu_excluded(client: TestClient, session: Session) -> None:
    seed_database(session)

    # Jain user on R001
    jain_headers = _eval_headers(client, diet="jain", allergens=[], city="Bengaluru")
    menu = client.get("/api/restaurants/R001/menu", headers=jain_headers).json()
    for d in menu["dishes"]:
        assert d["veg_type"] == "veg"
        assert d["jain_friendly"] is True
        assert d["safety"]["allowed"] is True
    assert len(menu["excluded"]) >= 1
    for ex in menu["excluded"]:
        assert ex["safety"]["allowed"] is False

    # include_unsafe=true puts all into dishes
    menu_all = client.get(
        "/api/restaurants/R001/menu",
        params={"include_unsafe": True},
        headers=jain_headers,
    ).json()
    assert menu_all["excluded"] == []
    assert len(menu_all["dishes"]) == 25

    # Eggetarian allows veg and egg, blocks nonveg
    egg_headers = _eval_headers(client, diet="eggetarian", city="Bengaluru")
    egg_search = client.get("/api/restaurants", headers=egg_headers).json()
    for r in egg_search["restaurants"]:
        for d in r["matching_dishes"]:
            assert d["veg_type"] in ("veg", "egg")


def test_cart_guardrails_mismatch_qty_and_closed_at_place(
    client: TestClient, session: Session
) -> None:
    seed_database(session)
    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)

    # Freeze at 22:55 IST (R001 10:00-23:00 is open)
    with freeze_time("2026-12-22T17:25:00Z"):
        # Add D0001 (veg, no peanut, price 343)
        add1 = client.post(
            "/api/cart/items",
            json={"dish_id": "D0001", "quantity": 1},
            headers=headers,
        )
        assert add1.status_code == 200
        assert add1.json()["total"] == 343
        assert add1.json()["over_profile_budget"] is False

        # Re-adding D0001 increments qty and triggers over_profile_budget (686 > 500)
        add2 = client.post(
            "/api/cart/items",
            json={"dish_id": "D0001", "quantity": 1},
            headers=headers,
        )
        assert add2.status_code == 200
        assert add2.json()["items"][0]["qty"] == 2
        assert add2.json()["total"] == 686
        assert add2.json()["over_profile_budget"] is True

        # High value flag (> 2000): qty 6 -> 2058
        upd = client.patch(
            "/api/cart/items/D0001",
            json={"quantity": 6},
            headers=headers,
        )
        assert upd.status_code == 200
        assert upd.json()["requires_high_value"] is True

        # Qty > 20 rejected
        bad_qty = client.patch(
            "/api/cart/items/D0001",
            json={"quantity": 21},
            headers=headers,
        )
        assert bad_qty.status_code == 422

        # Different restaurant -> allowed in same cart, then removable cleanly
        other_rest = client.get("/api/restaurants", headers=headers).json()["restaurants"]
        other_dish_id = next(
            r["matching_dishes"][0]["id"] for r in other_rest if r["id"] != "R001"
        )
        multi_add = client.post(
            "/api/cart/items",
            json={"dish_id": other_dish_id, "quantity": 1},
            headers=headers,
        )
        assert multi_add.status_code == 200
        assert len(multi_add.json()["items"]) == 2
        assert client.delete(f"/api/cart/items/{other_dish_id}", headers=headers).status_code == 200

        # Closed restaurant at add -> RESTAURANT_CLOSED (R013 has is_open=false)
        closed_add = client.post(
            "/api/cart/items",
            json={"dish_id": "D0301", "quantity": 1},
            headers=headers,
        )
        assert closed_add.status_code == 409
        assert closed_add.json()["code"] == "RESTAURANT_CLOSED"

        # max_total exceeded on add
        too_much = client.post(
            "/api/cart/items",
            json={"dish_id": "D0001", "quantity": 1, "max_total": 100},
            headers=headers,
        )
        assert too_much.status_code == 422
        assert too_much.json()["code"] == "BUDGET_EXCEEDED"

    # Advance to 23:05 IST -> R001 is now closed!
    with freeze_time("2026-12-22T17:35:00Z"):
        # Increasing qty after close is also rejected
        upd_closed = client.patch(
            "/api/cart/items/D0001",
            json={"quantity": 2},
            headers=headers,
        )
        assert upd_closed.status_code == 409
        assert upd_closed.json()["code"] == "RESTAURANT_CLOSED"

        prof = client.get("/api/me/profile", headers=headers).json()
        user = session.get(User, prof["user_id"])
        assert user is not None
        with pytest.raises(AppError) as exc_info:
            orders.create_order_from_cart(session, user)
        assert exc_info.value.code == "RESTAURANT_CLOSED"

    # Delete item & clear cart endpoints
    del_item = client.delete("/api/cart/items/D0001", headers=headers)
    assert del_item.status_code == 200
    assert del_item.json()["items"] == []
    assert client.delete("/api/cart", headers=headers).status_code == 200
    assert client.get("/api/restaurants/R999/menu", headers=headers).status_code == 404


def test_order_lifecycle_simulator_cancel_and_isolation(
    client: TestClient, session: Session
) -> None:
    seed_database(session)
    headers_a = _eval_headers(client, diet="veg", city="Bengaluru")
    headers_b = _eval_headers(client, diet="veg", city="Bengaluru")

    with freeze_time("2026-12-22T14:00:00+05:30"):
        client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers_a)
        prof_a = client.get("/api/me/profile", headers=headers_a).json()
        user_a = session.get(User, prof_a["user_id"])
        assert user_a is not None
        order = orders.create_order_from_cart(session, user_a)
        assert order.status == "PLACED"
        oid = order.id

        # Cart was cleared
        assert client.get("/api/cart", headers=headers_a).json()["items"] == []

    # +1 min -> ACCEPTED
    with freeze_time("2026-12-22T14:01:05+05:30"):
        t1 = client.get(f"/api/orders/{oid}", headers=headers_a).json()
        assert t1["status"] == "ACCEPTED"

    # +3 min -> PREPARING (cannot cancel anymore!)
    with freeze_time("2026-12-22T14:03:05+05:30"):
        t2 = client.get("/api/orders/track", headers=headers_a).json()
        assert t2["status"] == "PREPARING"
        cancel_fail = client.post(f"/api/orders/{oid}/cancel", headers=headers_a)
        assert cancel_fail.status_code == 409
        assert cancel_fail.json()["code"] == "CANNOT_CANCEL"

        # Illegal transition check (PREPARING -> PLACED)
        with pytest.raises(AppError) as exc:
            simulator.transition_order(session, order, "PLACED")
        assert exc.value.code == "INVALID_TRANSITION"

    # +40 min -> DELIVERED
    with freeze_time("2026-12-22T14:45:00+05:30"):
        t3 = client.get(f"/api/orders/{oid}", headers=headers_a).json()
        assert t3["status"] == "DELIVERED"
        assert t3["eta_remaining_min"] == 0
        assert [e["to_status"] for e in t3["events"]] == [
            "PLACED",
            "ACCEPTED",
            "PREPARING",
            "OUT_FOR_DELIVERY",
            "DELIVERED",
        ]

    # Cross-user access -> 404
    assert client.get(f"/api/orders/{oid}", headers=headers_b).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers=headers_b).status_code == 404

    # Cancel allowed in PLACED
    with freeze_time("2026-12-22T15:00:00+05:30"):
        client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers_b)
        prof_b = client.get("/api/me/profile", headers=headers_b).json()
        user_b = session.get(User, prof_b["user_id"])
        assert user_b is not None
        order_b = orders.create_order_from_cart(session, user_b)
        c_ok = client.post(
            f"/api/orders/{order_b.id}/cancel",
            json={"reason": "Changed mind"},
            headers=headers_b,
        )
        assert c_ok.status_code == 200
        assert c_ok.json()["status"] == "CANCELLED"
        assert len(client.get("/api/orders", headers=headers_b).json()) == 1
        assert cart.view_cart(session, user_b)["items"] == []


def test_fk_enforced_clear_cart_and_place_order_delete_items_before_cart(
    client: TestClient, session: Session
) -> None:
    seed_database(session)
    session.exec(text("PRAGMA foreign_keys = ON"))  # type: ignore[call-overload]
    headers = _eval_headers(client, diet="veg", city="Bengaluru")

    with freeze_time("2026-12-22T14:00:00+05:30"):
        client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers)
        assert client.delete("/api/cart", headers=headers).status_code == 200

        client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 2}, headers=headers)
        prev = client.post("/api/orders/preview", headers=headers).json()
        placed = client.post(
            "/api/orders",
            json={"confirmation_id": prev["confirmation_id"]},
            headers=headers,
        )
        assert placed.status_code == 201
        assert placed.json()["status"] == "PLACED"


def test_multi_restaurant_cart_splits_into_separate_orders(
    client: TestClient, session: Session
) -> None:
    seed_database(session)
    headers = _eval_headers(client, diet="veg", city="Bengaluru", budget=1000)

    with freeze_time("2026-12-22T14:00:00+05:30"):
        other_rest = client.get("/api/restaurants", headers=headers).json()["restaurants"]
        other_dish_id = next(
            r["matching_dishes"][0]["id"] for r in other_rest if r["id"] != "R001"
        )
        assert (
            client.post(
                "/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/cart/items", json={"dish_id": other_dish_id, "quantity": 1}, headers=headers
            ).status_code
            == 200
        )

        prev = client.post("/api/orders/preview", headers=headers)
        assert prev.status_code == 200
        assert len(prev.json()["items"]) == 2
        assert any("separate orders" in w.lower() for w in prev.json()["warnings"])

        placed = client.post(
            "/api/orders",
            json={"confirmation_id": prev.json()["confirmation_id"]},
            headers=headers,
        )
        assert placed.status_code == 201

        all_orders = client.get("/api/orders", headers=headers).json()
        assert len(all_orders) == 2
        assert {o["restaurant_id"] for o in all_orders} != {"R001"}
        assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_order_events_sse_streams_until_delivered_and_isolates_users(
    client: TestClient, session: Session, monkeypatch: object
) -> None:
    import json

    seed_database(session)
    headers_a = _eval_headers(client, diet="veg", city="Bengaluru")
    headers_b = _eval_headers(client, diet="veg", city="Bengaluru")

    add_resp = client.post(
        "/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers_a
    )
    assert add_resp.status_code == 200
    prev = client.post("/api/orders/preview", headers=headers_a).json()
    placed = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"]},
        headers=headers_a,
    ).json()
    oid = placed["order_id"]

    # Cross-user and unauthenticated checks
    assert client.get(f"/api/orders/{oid}/events").status_code == 401
    assert client.get(f"/api/orders/{oid}/events", headers=headers_b).status_code == 404

    # SIM_SPEED=1800 (30 simulated min/sec): starts at PLACED and reaches DELIVERED in ~1s
    mp = monkeypatch  # type: ignore[assignment]
    mp.setenv("SIM_SPEED", "1800")  # type: ignore[attr-defined]
    get_settings.cache_clear()

    resp = client.get(
        f"/api/orders/{oid}/events",
        params={"poll_interval": 0.05, "max_ticks": 60},
        headers=headers_a,
    )
    get_settings.cache_clear()

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    statuses: list[str] = []
    done_events: list[dict[str, object]] = []
    for block in resp.text.split("\n\n"):
        if not block.strip():
            continue
        ev_name = ""
        data_raw = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_raw += line[5:].strip()
        if not data_raw:
            continue
        payload = json.loads(data_raw)
        if ev_name == "status":
            statuses.append(str(payload["status"]))
        elif ev_name == "done":
            done_events.append(payload)

    assert statuses[0] in ("PLACED", "ACCEPTED")
    assert len(statuses) >= 3
    assert statuses[-1] == "DELIVERED"
    assert len(done_events) == 1
    assert done_events[0]["status"] == "DELIVERED"


def test_get_usual_from_last_5_orders_and_safety_filter(
    client: TestClient, session: Session
) -> None:
    seed_database(session)
    headers = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=800)

    # Initially empty
    empty_usual = client.get("/api/orders/usual", headers=headers)
    assert empty_usual.status_code == 200
    assert empty_usual.json()["has_usual"] is False

    # Place 2 orders for D0001 (Mysore Masala Dosa) at R001
    with freeze_time("2026-12-22T14:00:00+05:30"):
        for _ in range(2):
            client.post(
                "/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers
            )
            prev = client.post("/api/orders/preview", headers=headers).json()
            client.post(
                "/api/orders",
                json={"confirmation_id": prev["confirmation_id"]},
                headers=headers,
            )

        usual = client.get("/api/orders/usual", headers=headers)
        assert usual.status_code == 200
        data = usual.json()
        assert data["has_usual"] is True
        assert data["restaurant"]["id"] == "R001"
        assert data["items"][0]["dish_id"] == "D0001"
        assert data["items"][0]["times_ordered"] == 2

        # If user switches profile diet to jain, non-jain D0001 is no longer suggested
        client.put("/api/me/profile", json={"diet": "jain"}, headers=headers)
        jain_usual = client.get("/api/orders/usual", headers=headers).json()
        assert jain_usual["has_usual"] is False
