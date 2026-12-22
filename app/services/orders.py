import math
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.catalog import Dish, Restaurant
from app.models.commerce import Cart, CartItem, Order, OrderEvent, OrderItem
from app.models.user import User
from app.services import eta, hours
from app.services.auth_service import get_profile
from app.services.guardrails import assert_dish_safe_for_user
from app.services.simulator import advance_order, transition_order


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _serialize_order(session: Session, order: Order) -> dict[str, Any]:
    rest = session.get(Restaurant, order.restaurant_id)
    items = session.exec(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    events = session.exec(
        select(OrderEvent)
        .where(OrderEvent.order_id == order.id)
        .order_by(OrderEvent.occurred_at)  # type: ignore[arg-type]
    ).all()

    sim_speed = max(0.001, get_settings().SIM_SPEED)
    if order.status in ("DELIVERED", "CANCELLED"):
        eta_remaining_min = 0
    else:
        expected_delivery = _as_utc(order.placed_at) + timedelta(
            minutes=order.eta_minutes / sim_speed
        )
        remaining_sec = (expected_delivery - _as_utc(eta.now())).total_seconds()
        eta_remaining_min = max(0, math.ceil(remaining_sec / 60.0))

    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": rest.name if rest else order.restaurant_id,
        "delivery_address": order.address_snapshot,
        "city": order.city_snapshot,
        "total": order.total,
        "eta": {
            "prep_min": order.prep_minutes,
            "travel_min": order.travel_minutes,
            "total_min": order.eta_minutes,
        },
        "eta_remaining_min": eta_remaining_min,
        "placed_at": _as_utc(order.placed_at).isoformat(),
        "items": [
            {
                "dish_id": it.dish_id,
                "name": it.dish_name,
                "qty": it.qty,
                "unit_price": it.unit_price,
                "line_total": it.line_total,
            }
            for it in items
        ],
        "events": [
            {
                "from_status": ev.from_status,
                "to_status": ev.to_status,
                "occurred_at": _as_utc(ev.occurred_at).isoformat(),
                "note": ev.note,
            }
            for ev in events
        ],
    }


def create_order_from_cart(
    session: Session,
    user: User,
    *,
    max_total: int | None = None,
) -> Order:
    cart = session.exec(select(Cart).where(Cart.user_id == user.id)).first()
    if cart is None:
        raise AppError(
            code="EMPTY_CART",
            message="Your cart is empty",
            hint="Add items to your cart before placing an order.",
            status=400,
        )

    cart_items = session.exec(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    if not cart_items:
        raise AppError(
            code="EMPTY_CART",
            message="Your cart is empty",
            hint="Add items to your cart before placing an order.",
            status=400,
        )

    rest = session.get(Restaurant, cart.restaurant_id)
    if rest is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant {cart.restaurant_id} not found",
            hint="Clear your cart and start over.",
            status=404,
        )

    hours.assert_restaurant_open(rest)
    profile = get_profile(session, user)

    prep_list: list[int] = []
    order_items_to_create: list[OrderItem] = []
    total = 0

    for ci in cart_items:
        dish = session.get(Dish, ci.dish_id)
        if dish is None or dish.restaurant_id != rest.id:
            raise AppError(
                code="DISH_UNAVAILABLE",
                message=f"Dish {ci.dish_id} is no longer available",
                hint="Remove the unavailable item from your cart.",
                status=409,
            )
        assert_dish_safe_for_user(dish, profile)
        line_total = dish.price * ci.qty
        total += line_total
        prep_list.append(dish.prep_minutes)
        order_items_to_create.append(
            OrderItem(
                order_id="",
                dish_id=dish.id,
                dish_name=dish.name,
                qty=ci.qty,
                unit_price=dish.price,
                line_total=line_total,
            )
        )

    if max_total is not None and total > max_total:
        raise AppError(
            code="MAX_TOTAL_EXCEEDED",
            message=f"Order total Rs {total} exceeds limit Rs {max_total}",
            hint="Remove items or reduce quantities.",
            status=422,
        )

    eta_info = eta.cart_eta_breakdown(prep_list, rest.lat, rest.lng, profile.lat, profile.lng)
    placed_at = _as_utc(eta.now())

    order = Order(
        user_id=user.id,
        restaurant_id=rest.id,
        status="PLACED",
        total=total,
        address_snapshot=profile.address,
        city_snapshot=profile.city,
        lat_snapshot=profile.lat,
        lng_snapshot=profile.lng,
        prep_minutes=int(eta_info["prep_min"]),
        travel_minutes=int(eta_info["travel_min"]),
        eta_minutes=int(eta_info["total_min"]),
        placed_at=placed_at,
    )
    session.add(order)
    session.flush()

    for oi in order_items_to_create:
        oi.order_id = order.id
        session.add(oi)

    session.add(
        OrderEvent(
            order_id=order.id,
            from_status=None,
            to_status="PLACED",
            occurred_at=placed_at,
            note="Order placed",
        )
    )

    for ci in cart_items:
        session.delete(ci)
    session.delete(cart)
    session.commit()
    session.refresh(order)
    return order


def get_order(session: Session, user: User, order_id: str) -> dict[str, Any]:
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
    order = advance_order(session, order)
    return _serialize_order(session, order)


def list_orders(session: Session, user: User) -> list[dict[str, Any]]:
    orders = session.exec(
        select(Order)
        .where(Order.user_id == user.id)
        .order_by(Order.placed_at.desc())  # type: ignore[attr-defined]
    ).all()
    return [_serialize_order(session, advance_order(session, o)) for o in orders]


def cancel_order(
    session: Session,
    user: User,
    order_id: str,
    *,
    reason: str | None = None,
) -> dict[str, Any]:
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
    order = advance_order(session, order)
    if order.status not in ("PLACED", "ACCEPTED"):
        raise AppError(
            code="CANNOT_CANCEL",
            message=f"Cannot cancel order in status {order.status}",
            hint="Orders can only be cancelled while PLACED or ACCEPTED.",
            status=409,
        )
    transition_order(
        session,
        order,
        "CANCELLED",
        occurred_at=eta.now(),
        note=reason or "User requested cancellation",
    )
    session.commit()
    session.refresh(order)
    return _serialize_order(session, order)


def track_order(
    session: Session,
    user: User,
    order_id: str | None = None,
) -> dict[str, Any]:
    if order_id is not None:
        return get_order(session, user, order_id)
    latest = session.exec(
        select(Order)
        .where(Order.user_id == user.id)
        .order_by(Order.placed_at.desc())  # type: ignore[attr-defined]
    ).first()
    if latest is None:
        raise AppError(
            code="NOT_FOUND",
            message="No orders found",
            hint="Place an order first before tracking.",
            status=404,
        )
    latest = advance_order(session, latest)
    return _serialize_order(session, latest)
