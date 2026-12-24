import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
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

request_logger = logging.getLogger("twiggy.http")


def create_app() -> FastAPI:
    settings = get_settings()
    mcp_srv = build_mcp_server()
    mcp_http_app = build_mcp_http_app(mcp_srv)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_srv.session_manager.run():
            yield

    application = FastAPI(title="Twiggy Genie", version="0.1.0", lifespan=lifespan)

    origins = [o.strip() for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @application.middleware("http")
    async def security_and_logging_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(self), camera=()"
        )
        if get_settings().ENV == "prod":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

        # Log method, path, status, and latency only; never headers, cookies, or bearer tokens.
        request_logger.info(
            "%s %s -> %s (%.2f ms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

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

    @application.api_route("/health", methods=["GET", "HEAD"])
    def health() -> dict[str, str]:
        current = get_settings()
        return {"status": "ok", "version": current.GIT_SHA or "dev"}

    @application.get("/health/db")
    def health_db(session: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
        session.exec(text("SELECT 1"))  # type: ignore[call-overload]
        return {"status": "ok", "db": "ok"}

    application.mount("/", mcp_http_app)
    return application


app = create_app()
