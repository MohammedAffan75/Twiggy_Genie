from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlmodel import Session

from app.api.auth import router as auth_router
from app.api.cart import router as cart_router
from app.api.catalog import router as catalog_router
from app.api.eval import router as eval_router
from app.api.genie import router as genie_router
from app.api.orders import router as orders_router
from app.api.profile import router as profile_router
from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import register_error_handlers
from app.mcp_server.server import build_mcp_http_app, build_mcp_server


def create_app() -> FastAPI:
    mcp_srv = build_mcp_server()
    mcp_http_app = build_mcp_http_app(mcp_srv)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_srv.session_manager.run():
            yield

    application = FastAPI(title="Twiggy Genie", version="0.1.0", lifespan=lifespan)
    register_error_handlers(application)
    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(eval_router)
    application.include_router(catalog_router)
    application.include_router(cart_router)
    application.include_router(orders_router)
    application.include_router(genie_router)

    web_dir = Path(__file__).resolve().parent / "web"

    @application.get("/", include_in_schema=False)
    def index_page() -> FileResponse:
        return FileResponse(web_dir / "index.html")

    application.mount("/static", StaticFiles(directory=web_dir), name="static")

    @application.get("/health")
    def health() -> dict[str, str]:
        settings = get_settings()
        return {"status": "ok", "version": settings.GIT_SHA or "dev"}

    @application.get("/health/db")
    def health_db(session: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
        session.exec(text("SELECT 1"))  # type: ignore[call-overload]
        return {"status": "ok", "db": "ok"}

    application.mount("/", mcp_http_app)
    return application


app = create_app()
