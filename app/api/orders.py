from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from app.core.db import get_session
from app.core.errors import AppError
from app.core.security import get_current_user
from app.models.commerce import Order
from app.models.user import User

router = APIRouter(tags=["orders"])


@router.get("/api/orders/{order_id}")
def get_order_by_id(
    order_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    order = session.exec(
        select(Order).where(Order.id == order_id, Order.user_id == user.id)
    ).first()
    if order is None:
        raise AppError(
            code="NOT_FOUND",
            message="Order not found",
            hint="Check the order id.",
            status=404,
        )
    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_id": order.restaurant_id,
        "total": order.total,
    }
