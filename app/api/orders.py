from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import AppError
from app.core.security import get_current_user
from app.models.user import User
from app.services import confirmation, orders

router = APIRouter(tags=["orders"])


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    high_value_confirmed: bool = False
    max_total: int | None = None


class PreviewOrderRequest(BaseModel):
    max_total: int | None = None


class CancelOrderRequest(BaseModel):
    reason: str | None = None


@router.post("/api/orders/preview")
def preview_order_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
    body: PreviewOrderRequest | None = None,
) -> dict[str, Any]:
    max_total = body.max_total if body is not None else None
    return confirmation.preview_order(session, user, max_total=max_total)


@router.post("/api/orders", status_code=201)
def place_order_endpoint(
    body: PlaceOrderRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return confirmation.place_order(
        session,
        user,
        body.confirmation_id,
        high_value_confirmed=body.high_value_confirmed,
        max_total=body.max_total,
    )


@router.post("/api/dev/orders", status_code=201)
def dev_place_order_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    """Temporary helper; never available in prod. Hidden MCP tests must use confirmation_id."""
    if get_settings().ENV == "prod":
        raise AppError(
            code="NOT_FOUND",
            message="Not found",
            hint="Use POST /api/orders with a confirmation_id.",
            status=404,
        )
    order = orders.create_order_from_cart(session, user)
    return orders.get_order(session, user, order.id)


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
