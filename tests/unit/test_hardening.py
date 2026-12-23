import logging
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core import db
from app.core.config import get_settings
from app.core.db import get_session
from app.main import create_app
from scripts.seed import seed_database


def test_health_does_not_touch_db(monkeypatch: Any) -> None:
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("DB must not be touched by /health")

    monkeypatch.setattr(db.engine, "connect", _boom)
    app = create_app()
    app.dependency_overrides[get_session] = _boom
    with TestClient(app) as client:
        r_get = client.get("/health")
        assert r_get.status_code == 200
        assert r_get.json()["status"] == "ok"
        assert client.head("/health").status_code == 200


def test_prod_hardening_dev_routes_headers_cors_and_clean_logs(
    monkeypatch: Any, caplog: Any, session: Session
) -> None:
    seed_database(session)
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://twiggy-genie-7gia.onrender.com")
    get_settings.cache_clear()

    def _override_session() -> Any:
        yield session

    app = create_app()
    app.dependency_overrides[get_session] = _override_session

    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="twiggy.http"):
        tok = client.post(
            "/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}
        ).json()["token"]

        # Dev-only route disabled in prod
        dev_resp = client.post(
            "/api/dev/orders", headers={"Authorization": f"Bearer {tok}"}
        )
        assert dev_resp.status_code == 404

        # Security headers + HSTS in prod + allowed CORS origin
        cors_ok = client.get(
            "/health",
            headers={
                "Origin": "https://twiggy-genie-7gia.onrender.com",
                "Authorization": f"Bearer {tok}",
            },
        )
        assert cors_ok.status_code == 200
        assert cors_ok.headers["x-content-type-options"] == "nosniff"
        assert cors_ok.headers["x-frame-options"] == "DENY"
        assert "strict-transport-security" in cors_ok.headers
        assert (
            cors_ok.headers.get("access-control-allow-origin")
            == "https://twiggy-genie-7gia.onrender.com"
        )

        # Disallowed origin gets no allow-origin header
        cors_bad = client.get("/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in cors_bad.headers

        # Request logs must never contain the bearer token
        log_text = "\n".join(rec.getMessage() for rec in caplog.records)
        assert tok not in log_text
        assert "Bearer" not in log_text

    get_settings.cache_clear()
