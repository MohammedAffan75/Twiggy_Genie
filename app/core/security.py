import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, date, datetime
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import AppError
from app.models.user import ApiToken, User

_ph = PasswordHasher()
_bearer_scheme = HTTPBearer(auto_error=False)
_MIN_TOKEN_EXPIRY = date(2027, 2, 15)


def hash_password(plain: str) -> str:
    return _ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, plain)
    except VerifyMismatchError:
        return False


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def token_expiry_dt() -> datetime:
    raw = get_settings().TOKEN_EXPIRES_AT
    parsed = date.fromisoformat(raw)
    if parsed < _MIN_TOKEN_EXPIRY:
        parsed = _MIN_TOKEN_EXPIRY
    return datetime(parsed.year, parsed.month, parsed.day, 23, 59, 59, tzinfo=UTC)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def resolve_token(raw_token: str, session: Session) -> tuple[ApiToken, User]:
    token_hash = hash_token(raw_token)
    api_token = session.exec(
        select(ApiToken).where(ApiToken.token_hash == token_hash)
    ).first()
    if api_token is None or api_token.revoked_at is not None:
        raise AppError(
            code="UNAUTHORIZED",
            message="Invalid or revoked bearer token",
            hint="Provide a valid Authorization: Bearer <token> header.",
            status=401,
        )

    now = datetime.now(UTC)
    if _as_utc(api_token.expires_at) <= now:
        raise AppError(
            code="TOKEN_EXPIRED",
            message="Bearer token has expired",
            hint="Log in again or request a new token.",
            status=401,
        )

    user = session.get(User, api_token.user_id)
    if user is None:
        raise AppError(
            code="UNAUTHORIZED",
            message="Token user no longer exists",
            hint="Create a new account or eval token.",
            status=401,
        )

    api_token.last_used_at = now
    session.add(api_token)
    session.commit()
    session.refresh(api_token)
    return api_token, user


def get_user_from_bearer(token: str, session: Session) -> User:
    _, user = resolve_token(token, session)
    return user


def get_current_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    session: Annotated[Session, Depends(get_session)],
) -> tuple[ApiToken, User]:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AppError(
            code="UNAUTHORIZED",
            message="Missing bearer token",
            hint="Send Authorization: Bearer <token>.",
            status=401,
        )
    return resolve_token(credentials.credentials, session)


def get_current_user(
    auth: Annotated[tuple[ApiToken, User], Depends(get_current_auth)],
) -> User:
    return auth[1]


class InMemoryRateLimiter:
    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, bucket: str, client_ip: str, limit: int, window_sec: int = 60) -> None:
        now = time.monotonic()
        cutoff = now - window_sec
        q = self._hits[(bucket, client_ip)]
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            raise AppError(
                code="RATE_LIMITED",
                message=f"Too many requests for {bucket}",
                hint=f"Limit is {limit} requests per {window_sec}s. Retry shortly.",
                status=429,
            )
        q.append(now)

    def reset(self) -> None:
        self._hits.clear()


rate_limiter = InMemoryRateLimiter()


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"
