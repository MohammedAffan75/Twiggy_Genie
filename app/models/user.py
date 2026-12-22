from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, Column, Text
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> str:
    return str(uuid4())


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    email: str = Field(unique=True, index=True, max_length=255)
    password_hash: str = Field(max_length=255)
    is_eval_user: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utc_now)


class Profile(SQLModel, table=True):
    __tablename__ = "profiles"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    user_id: str = Field(foreign_key="users.id", unique=True, nullable=False, max_length=36)
    name: str = Field(default="Guest", max_length=120)
    address: str = Field(sa_column=Column(Text, nullable=False))
    city: str = Field(max_length=64)
    lat: float
    lng: float
    diet: str = Field(default="veg", max_length=16)
    allergens: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    default_budget: int = Field(default=500)
    updated_at: datetime = Field(default_factory=utc_now)


class ApiToken(SQLModel, table=True):
    __tablename__ = "api_tokens"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    token_hash: str = Field(unique=True, index=True, max_length=64)
    user_id: str = Field(foreign_key="users.id", nullable=False, index=True, max_length=36)
    name: str = Field(default="", max_length=120)
    kind: str = Field(max_length=16)  # session | mcp | eval
    expires_at: datetime
    revoked_at: datetime | None = Field(default=None)
    last_used_at: datetime | None = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)
