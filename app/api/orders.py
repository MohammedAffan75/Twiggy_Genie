from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from app.core.db import get_session
from app.core.security import get_current_user
from app.models.user import User
from app.services import orders

router = APIRouter(tags=["orders"])


class CancelOrderRequest(BaseModel):
    reason: str | None = None


@router.get("/api/orders")
def list_orders_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> list[dict[str, Any]]:
    return orders.list_orders(session, user)


@router.get("/api/orders/track")
def track_latest_order_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
    order_id: str | None = None,
) -> dict[str, Any]:
    return orders.track_order(session, user, order_id=order_id)


@router.get("/api/orders/{order_id}")
def get_order_by_id(
    order_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return orders.get_order(session, user, order_id)


@router.post("/api/orders/{order_id}/cancel")
def cancel_order_endpoint(
    order_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
    body: CancelOrderRequest | None = None,
) -> dict[str, Any]:
    return orders.cancel_order(
        session,
        user,
        order_id,
        reason=body.reason if body else None,
    )
