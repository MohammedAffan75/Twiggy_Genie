from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.core.db import get_session
from app.core.security import get_client_ip, rate_limiter
from app.services import auth_service

router = APIRouter(tags=["eval"])


class EvalTokenRequest(BaseModel):
    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: int = 500


class EvalTokenResponse(BaseModel):
    token: str


@router.post("/api/eval/token", response_model=EvalTokenResponse)
def issue_eval_token(
    request: Request,
    body: EvalTokenRequest,
    session: Annotated[Session, Depends(get_session)],
) -> EvalTokenResponse:
    rate_limiter.check("eval_token", get_client_ip(request), limit=60, window_sec=60)
    token = auth_service.create_eval_user_token(
        session,
        diet=body.diet,
        allergens=body.allergens,
        city=body.city,
        budget=body.budget,
    )
    return EvalTokenResponse(token=token)
