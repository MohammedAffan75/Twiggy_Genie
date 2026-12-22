from typing import Annotated

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlmodel import Session

from app.api.auth import router as auth_router
from app.api.cart import router as cart_router
from app.api.catalog import router as catalog_router
from app.api.eval import router as eval_router
from app.api.orders import router as orders_router
from app.api.profile import router as profile_router
from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import register_error_handlers


def create_app() -> FastAPI:
    app = FastAPI(title="Twiggy Genie", version="0.1.0")
    register_error_handlers(app)
    app.include_router(auth_router)
    app.include_router(profile_router)
    app.include_router(eval_router)
    app.include_router(catalog_router)
    app.include_router(cart_router)
    app.include_router(orders_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        settings = get_settings()
        return {"status": "ok", "version": settings.GIT_SHA or "dev"}

    @app.get("/health/db")
    def health_db(session: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
        session.exec(text("SELECT 1"))  # type: ignore[call-overload]
        return {"status": "ok", "db": "ok"}

    return app


app = create_app()
