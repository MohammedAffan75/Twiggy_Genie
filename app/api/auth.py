from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.core.db import get_session
from app.core.security import (
    get_client_ip,
    get_current_auth,
    get_current_user,
    rate_limiter,
)
from app.models.user import ApiToken, Profile, User
from app.services import auth_service

router = APIRouter(tags=["auth"])


class SignupRequest(BaseModel):
    email: str
    password: str
    name: str = "Guest"
    city: str = "Bengaluru"
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = 500


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: str
    email: str
    is_eval_user: bool


class ProfileOut(BaseModel):
    id: str
    user_id: str
    name: str
    address: str
    city: str
    lat: float
    lng: float
    diet: str
    allergens: list[str]
    default_budget: int


class AuthResponse(BaseModel):
    token: str
    user: UserOut
    profile: ProfileOut


class CreateMcpTokenRequest(BaseModel):
    name: str = "MCP Client"


class McpTokenCreatedOut(BaseModel):
    id: str
    name: str
    token: str
    expires_at: datetime
    created_at: datetime


class McpTokenListOut(BaseModel):
    id: str
    name: str
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


def _to_user_out(user: User) -> UserOut:
    return UserOut(id=user.id, email=user.email, is_eval_user=user.is_eval_user)


def to_profile_out(profile: Profile) -> ProfileOut:
    return ProfileOut(
        id=profile.id,
        user_id=profile.user_id,
        name=profile.name,
        address=profile.address,
        city=profile.city,
        lat=profile.lat,
        lng=profile.lng,
        diet=profile.diet,
        allergens=list(profile.allergens),
        default_budget=profile.default_budget,
    )


@router.post("/api/auth/signup", status_code=201, response_model=AuthResponse)
def signup(
    body: SignupRequest,
    session: Annotated[Session, Depends(get_session)],
) -> AuthResponse:
    token, user, profile = auth_service.signup_user(
        session,
        email=body.email,
        password=body.password,
        name=body.name,
        city=body.city,
        address=body.address,
        lat=body.lat,
        lng=body.lng,
        diet=body.diet,
        allergens=body.allergens,
        default_budget=body.default_budget,
    )
    return AuthResponse(
        token=token,
        user=_to_user_out(user),
        profile=to_profile_out(profile),
    )


@router.post("/api/auth/login", response_model=AuthResponse)
def login(
    request: Request,
    body: LoginRequest,
    session: Annotated[Session, Depends(get_session)],
) -> AuthResponse:
    rate_limiter.check("login", get_client_ip(request), limit=5, window_sec=60)
    token, user, profile = auth_service.login_user(
        session,
        email=body.email,
        password=body.password,
    )
    return AuthResponse(
        token=token,
        user=_to_user_out(user),
        profile=to_profile_out(profile),
    )


@router.post("/api/auth/logout")
def logout(
    auth: Annotated[tuple[ApiToken, User], Depends(get_current_auth)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    api_token, _ = auth
    auth_service.logout_token(session, api_token)
    return {"status": "logged_out"}


@router.post("/api/me/mcp-tokens", status_code=201, response_model=McpTokenCreatedOut)
def create_mcp_token(
    body: CreateMcpTokenRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> McpTokenCreatedOut:
    raw_token, api_token = auth_service.create_mcp_token(session, user, name=body.name)
    return McpTokenCreatedOut(
        id=api_token.id,
        name=api_token.name,
        token=raw_token,
        expires_at=api_token.expires_at,
        created_at=api_token.created_at,
    )


@router.get("/api/me/mcp-tokens", response_model=list[McpTokenListOut])
def list_mcp_tokens(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> list[McpTokenListOut]:
    tokens = auth_service.list_mcp_tokens(session, user)
    return [
        McpTokenListOut(
            id=t.id,
            name=t.name,
            expires_at=t.expires_at,
            revoked_at=t.revoked_at,
            last_used_at=t.last_used_at,
            created_at=t.created_at,
        )
        for t in tokens
    ]


@router.delete("/api/me/mcp-tokens/{token_id}")
def delete_mcp_token(
    token_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    auth_service.revoke_mcp_token(session, user, token_id)
    return {"status": "revoked"}
