from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from app.api.auth import ProfileOut, to_profile_out
from app.core.db import get_session
from app.core.security import get_current_user
from app.models.user import User
from app.services import auth_service

router = APIRouter(tags=["profile"])


class UpdateProfileRequest(BaseModel):
    name: str | None = None
    address: str | None = None
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = None


@router.get("/api/me/profile", response_model=ProfileOut)
def get_me_profile(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> ProfileOut:
    profile = auth_service.get_profile(session, user)
    return to_profile_out(profile)


@router.put("/api/me/profile", response_model=ProfileOut)
def update_me_profile(
    body: UpdateProfileRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> ProfileOut:
    profile = auth_service.update_profile(
        session,
        user,
        name=body.name,
        address=body.address,
        city=body.city,
        lat=body.lat,
        lng=body.lng,
        diet=body.diet,
        allergens=body.allergens,
        default_budget=body.default_budget,
    )
    return to_profile_out(profile)
