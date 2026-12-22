from collections.abc import Generator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.core.db import get_session
from app.core.security import rate_limiter
from app.main import create_app
from app.mcp_server.server import set_mcp_session_override


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


@pytest.fixture()
def session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db_session:
        yield db_session


@pytest.fixture()
def test_app(session: Session) -> Generator[FastAPI, None, None]:
    def _override_session() -> Generator[Session, None, None]:
        yield session

    application = create_app()
    application.dependency_overrides[get_session] = _override_session
    set_mcp_session_override(_override_session)
    yield application
    set_mcp_session_override(None)
    application.dependency_overrides.clear()


@pytest.fixture()
def client(test_app: FastAPI) -> Generator[TestClient, None, None]:
    with TestClient(test_app) as test_client:
        yield test_client
