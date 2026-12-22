from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.security import hash_password, hash_token, verify_password
from app.models.catalog import Dish, Restaurant
from app.models.commerce import Order
from app.models.user import ApiToken, Profile, User
from scripts.seed import seed_database


def test_argon2_password_hashing() -> None:
    hashed = hash_password("super-secret-123")
    assert hashed.startswith("$argon2")
    assert verify_password("super-secret-123", hashed)
    assert not verify_password("wrong-password", hashed)


def test_signup_login_logout_and_rate_limit(client: TestClient) -> None:
    signup_resp = client.post(
        "/api/auth/signup",
        json={
            "email": "Alice@Example.com",
            "password": "password123",
            "name": "Alice",
            "city": "bengaluru",
            "diet": "non-veg",
            "allergens": ["peanut"],
            "default_budget": 600,
        },
    )
    assert signup_resp.status_code == 201
    data = signup_resp.json()
    token = data["token"]
    assert data["user"]["email"] == "alice@example.com"
    assert data["profile"]["city"] == "Bengaluru"
    assert data["profile"]["diet"] == "nonveg"
    assert data["profile"]["lat"] == 12.9716
    assert data["profile"]["lng"] == 77.5946

    # Bad login gives generic 401
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["code"] == "INVALID_CREDENTIALS"

    # Good login
    ok_login = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert ok_login.status_code == 200
    login_token = ok_login.json()["token"]

    # Logout revokes token -> 401 afterwards
    out = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {login_token}"})
    assert out.status_code == 200
    after_logout = client.get(
        "/api/me/profile", headers={"Authorization": f"Bearer {login_token}"}
    )
    assert after_logout.status_code == 401

    # Rate limit on login (5/min per IP; we already made 2 above, 3 more succeed, 6th -> 429)
    for _ in range(3):
        client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrong"})
    limited = client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": "wrong"}
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "RATE_LIMITED"

    # Original signup token still works
    me = client.get("/api/me/profile", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200


def test_bad_expired_revoked_tokens_return_401(client: TestClient, session: Session) -> None:
    # Missing / bad token
    assert client.get("/api/me/profile").status_code == 401
    bad_resp = client.get(
        "/api/me/profile", headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert bad_resp.status_code == 401

    # Create eval token and verify expired -> 401
    eval_resp = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Mumbai"},
    )
    raw = eval_resp.json()["token"]
    tok = session.exec(select(ApiToken).where(ApiToken.token_hash == hash_token(raw))).one()
    tok.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    session.add(tok)
    session.commit()

    exp_resp = client.get("/api/me/profile", headers={"Authorization": f"Bearer {raw}"})
    assert exp_resp.status_code == 401
    assert exp_resp.json()["code"] == "TOKEN_EXPIRED"


def test_eval_token_creates_fresh_user_and_validates(
    client: TestClient, session: Session
) -> None:
    r1 = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["dairy", "peanut"], "city": "pune", "budget": 450},
    )
    r2 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "city": "Delhi"},
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert set(r1.json().keys()) == {"token"}
    assert set(r2.json().keys()) == {"token"}
    assert r1.json()["token"] != r2.json()["token"]

    p1 = client.get("/api/me/profile", headers={"Authorization": f"Bearer {r1.json()['token']}"})
    assert p1.status_code == 200
    assert p1.json()["city"] == "Pune"
    assert p1.json()["diet"] == "jain"
    assert p1.json()["allergens"] == ["dairy", "peanut"]
    assert p1.json()["default_budget"] == 450
    assert p1.json()["address"] == "City Centre, Pune"

    users = session.exec(select(User).where(User.is_eval_user == True)).all()  # noqa: E712
    assert len(users) == 2

    # Invalid diet / city / allergen -> 422 with hint
    bad_diet = client.post("/api/eval/token", json={"diet": "keto", "city": "Delhi"})
    assert bad_diet.status_code == 422
    assert "hint" in bad_diet.json()

    bad_city = client.post("/api/eval/token", json={"diet": "veg", "city": "Gotham"})
    assert bad_city.status_code == 422
    assert "Bengaluru" in bad_city.json()["hint"]

    bad_allergen = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["sesame"], "city": "Delhi"},
    )
    assert bad_allergen.status_code == 422
    assert "peanut" in bad_allergen.json()["hint"]


def test_user_isolation_and_mcp_tokens(client: TestClient, session: Session) -> None:
    tok_a = client.post("/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}).json()[
        "token"
    ]
    tok_b = client.post("/api/eval/token", json={"diet": "nonveg", "city": "Mumbai"}).json()[
        "token"
    ]

    # User B creates an MCP token and an Order
    mcp_resp = client.post(
        "/api/me/mcp-tokens",
        json={"name": "Cursor"},
        headers={"Authorization": f"Bearer {tok_b}"},
    )
    assert mcp_resp.status_code == 201
    mcp_id = mcp_resp.json()["id"]
    mcp_raw = mcp_resp.json()["token"]

    # Listing hides secret
    listed = client.get("/api/me/mcp-tokens", headers={"Authorization": f"Bearer {tok_b}"}).json()
    assert len(listed) == 1
    assert "token" not in listed[0]
    assert "token_hash" not in listed[0]

    # MCP token works as bearer token
    assert (
        client.get("/api/me/profile", headers={"Authorization": f"Bearer {mcp_raw}"}).status_code
        == 200
    )

    # User A cannot delete User B's MCP token -> 404 (not 403)
    del_other = client.delete(
        f"/api/me/mcp-tokens/{mcp_id}",
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert del_other.status_code == 404

    # User A cannot read User B's order -> 404 (not 403)
    prof_b = client.get(
        "/api/me/profile", headers={"Authorization": f"Bearer {tok_b}"}
    ).json()
    session.add(
        Restaurant(
            id="R001",
            name="Test",
            city="Mumbai",
            cuisine="South Indian",
            description="Test",
            lat=19.0,
            lng=72.8,
            rating=4.5,
            open_hours="10:00-23:00",
            is_open=True,
            price_band=2,
        )
    )
    order_b = Order(
        user_id=prof_b["user_id"],
        restaurant_id="R001",
        status="PLACED",
        total=200,
        address_snapshot="City Centre, Mumbai",
        city_snapshot="Mumbai",
        lat_snapshot=19.076,
        lng_snapshot=72.8777,
        prep_minutes=10,
        travel_minutes=5,
        eta_minutes=15,
    )
    session.add(order_b)
    session.commit()

    read_other_order = client.get(
        f"/api/orders/{order_b.id}",
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert read_other_order.status_code == 404


def test_seed_loads_120_restaurants_3000_dishes_and_demo_logins(session: Session) -> None:
    stats = seed_database(session)
    assert stats["restaurants"] == 120
    assert stats["dishes"] == 3000
    assert stats["demo_users_created"] == 3

    # Idempotent with --if-empty
    stats2 = seed_database(session, if_empty=True)
    assert stats2["restaurants"] == 120
    assert stats2["dishes"] == 3000
    assert stats2["demo_users_created"] == 0

    r001 = session.get(Restaurant, "R001")
    d0001 = session.get(Dish, "D0001")
    assert r001 is not None and r001.name == "Chaat Hub 1" and r001.city == "Bengaluru"
    assert d0001 is not None and d0001.name == "Mysore Masala Dosa" and d0001.price == 343

    profiles = session.exec(select(Profile)).all()
    assert len(profiles) == 3
