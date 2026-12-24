from fastapi.testclient import TestClient


def test_health_returns_ok(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version" in data


def test_health_db_returns_ok(client: TestClient) -> None:
    resp = client.get("/health/db")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "ok"}


def test_permissions_policy_allows_microphone_for_own_origin(client: TestClient) -> None:
    # Voice input (Web Speech API) needs the mic on our own origin; "microphone=()" blocks it.
    policy = client.get("/health").headers["permissions-policy"]
    assert "microphone=(self)" in policy
    assert "camera=()" in policy
