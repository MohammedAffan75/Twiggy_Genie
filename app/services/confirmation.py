import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import hash_token
from app.models.catalog import Dish, Restaurant
from app.models.commerce import Cart, CartItem, Confirmation
from app.models.user import User
from app.services import eta, hours, orders
from app.services.auth_service import get_profile
from app.services.guardrails import assert_dish_safe_for_user, check_max_total

_CONFIRM_HINT = "call preview_order, show it to the user and get an explicit yes"


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _canonical_cart_state(
    session: Session, user: User
) -> tuple[Restaurant, list[tuple[CartItem, Dish]], str, int, list[int]]:
    cart = session.exec(select(Cart).where(Cart.user_id == user.id)).first()
    if cart is None:
        raise AppError(
            code="EMPTY_CART",
            message="Your cart is empty",
            hint="Add items to your cart before previewing or placing an order.",
            status=400,
        )

    cart_items = session.exec(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    if not cart_items:
        raise AppError(
            code="EMPTY_CART",
            message="Your cart is empty",
            hint="Add items to your cart before previewing or placing an order.",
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

    pairs: list[tuple[CartItem, Dish]] = []
    prep_list: list[int] = []
    total = 0
    for ci in sorted(cart_items, key=lambda item: item.dish_id):
        dish = session.get(Dish, ci.dish_id)
        if dish is None or dish.restaurant_id != rest.id:
            raise AppError(
                code="DISH_UNAVAILABLE",
                message=f"Dish {ci.dish_id} is no longer available",
                hint="Remove the unavailable item from your cart.",
                status=409,
            )
        assert_dish_safe_for_user(dish, profile, session=session)
        total += dish.price * ci.qty
        prep_list.append(dish.prep_minutes)
        pairs.append((ci, dish))

    canonical = f"{rest.id}:" + "|".join(
        f"{ci.dish_id}:{ci.qty}:{dish.price}" for ci, dish in pairs
    )
    cart_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return rest, pairs, cart_hash, total, prep_list


def invalidate_user_confirmations(session: Session, user_id: str) -> None:
    now_utc = eta.now()
    outstanding = session.exec(
        select(Confirmation).where(
            Confirmation.user_id == user_id,
            Confirmation.used_at == None,  # noqa: E711
        )
    ).all()
    for conf in outstanding:
        conf.used_at = now_utc
        session.add(conf)


def preview_order(
    session: Session,
    user: User,
    *,
    max_total: int | None = None,
) -> dict[str, Any]:
    rest, pairs, cart_hash, total, prep_list = _canonical_cart_state(session, user)
    check_max_total(total, max_total)
    profile = get_profile(session, user)
    settings = get_settings()

    now_utc = _as_utc(eta.now())
    expires_at = now_utc + timedelta(minutes=settings.CONFIRMATION_TTL_MIN)
    raw_id = f"conf_{secrets.token_urlsafe(24)}"
    requires_high_value = total > settings.HIGH_VALUE_THRESHOLD
    over_profile_budget = total > profile.default_budget

    invalidate_user_confirmations(session, user.id)
    session.add(
        Confirmation(
            id=hash_token(raw_id),
            user_id=user.id,
            cart_hash=cart_hash,
            total=total,
            requires_high_value=requires_high_value,
            expires_at=expires_at,
            created_at=now_utc,
        )
    )
    session.commit()

    warnings: list[str] = []
    if over_profile_budget:
        warnings.append(
            f"Total Rs {total} exceeds your profile budget of Rs {profile.default_budget}."
        )
    if requires_high_value:
        warnings.append(
            f"Total Rs {total} is above Rs {settings.HIGH_VALUE_THRESHOLD} "
            "and requires a second confirmation."
        )

    eta_info = eta.cart_eta_breakdown(prep_list, rest.lat, rest.lng, profile.lat, profile.lng)

    return {
        "confirmation_id": raw_id,
        "expires_at": expires_at.isoformat(),
        "restaurant": {
            "id": rest.id,
            "name": rest.name,
            "city": rest.city,
        },
        "items": [
            {
                "dish_id": dish.id,
                "name": dish.name,
                "qty": ci.qty,
                "unit_price": dish.price,
                "line_total": dish.price * ci.qty,
                "veg_type": dish.veg_type,
                "allergens": list(dish.allergens),
            }
            for ci, dish in pairs
        ],
        "total": total,
        "eta": eta_info,
        "delivery_address": profile.address,
        "over_profile_budget": over_profile_budget,
        "requires_high_value": requires_high_value,
        "warnings": warnings,
    }


def place_order(
    session: Session,
    user: User,
    confirmation_id: str,
    *,
    high_value_confirmed: bool = False,
    max_total: int | None = None,
) -> dict[str, Any]:
    if not confirmation_id or not confirmation_id.strip():
        raise AppError(
            code="CONFIRMATION_INVALID",
            message="Missing confirmation_id",
            hint=_CONFIRM_HINT,
            status=400,
        )

    conf = session.exec(
        select(Confirmation).where(
            Confirmation.id == hash_token(confirmation_id.strip()),
            Confirmation.user_id == user.id,
        )
    ).first()

    now_utc = _as_utc(eta.now())
    if conf is None or conf.used_at is not None or _as_utc(conf.expires_at) <= now_utc:
        raise AppError(
            code="CONFIRMATION_INVALID",
            message="Confirmation id is invalid, expired, or already used",
            hint=_CONFIRM_HINT,
            status=400,
        )

    _, _, current_hash, current_total, _ = _canonical_cart_state(session, user)
    check_max_total(current_total, max_total)
    if current_hash != conf.cart_hash or current_total != conf.total:
        raise AppError(
            code="CONFIRMATION_INVALID",
            message="Cart changed since preview_order was called",
            hint=_CONFIRM_HINT,
            status=400,
        )

    settings = get_settings()
    if conf.requires_high_value and high_value_confirmed is not True:
        raise AppError(
            code="HIGH_VALUE_CONFIRMATION_REQUIRED",
            message=(
                f"Order total Rs {current_total} is above "
                f"Rs {settings.HIGH_VALUE_THRESHOLD}"
            ),
            hint="total is above Rs 2,000; ask the user to confirm the amount again",
            status=400,
        )

    conf.used_at = now_utc
    session.add(conf)
    order = orders.create_order_from_cart(session, user)
    return orders.get_order(session, user, order.id)
