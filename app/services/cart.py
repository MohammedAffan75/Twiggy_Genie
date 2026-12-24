from datetime import datetime
from typing import Any

from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.catalog import Dish, Restaurant
from app.models.commerce import Cart, CartItem, Confirmation
from app.models.user import User
from app.services import eta, hours
from app.services.auth_service import get_profile, normalize_diet
from app.services.guardrails import (
    assert_dish_safe_for_user,
    assert_same_city,
    check_max_total,
)

MAX_ITEM_QTY = 20


def _invalidate_confirmations(session: Session, user_id: str) -> None:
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


def _empty_cart_response() -> dict[str, Any]:
    return {
        "cart_id": None,
        "restaurant": None,
        "items": [],
        "total": 0,
        "eta": None,
        "over_profile_budget": False,
        "requires_high_value": False,
    }


def view_cart(session: Session, user: User) -> dict[str, Any]:
    cart = session.exec(select(Cart).where(Cart.user_id == user.id)).first()
    if cart is None:
        return _empty_cart_response()

    items = session.exec(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    if not items:
        return _empty_cart_response()

    rest = session.get(Restaurant, cart.restaurant_id)
    if rest is None:
        return _empty_cart_response()

    profile = get_profile(session, user)
    settings = get_settings()

    dish_ids = [item.dish_id for item in items]
    dishes = session.exec(
        select(Dish).where(Dish.id.in_(dish_ids))  # type: ignore[attr-defined]
    ).all()
    dish_map = {d.id: d for d in dishes}

    rest_ids = sorted({d.restaurant_id for d in dishes})
    rests = session.exec(
        select(Restaurant).where(Restaurant.id.in_(rest_ids))  # type: ignore[attr-defined]
    ).all()
    rest_map = {r.id: r for r in rests}
    primary_rest = rest_map.get(cart.restaurant_id) or (rests[0] if rests else rest)

    out_items: list[dict[str, Any]] = []
    preps_by_rest: dict[str, list[int]] = {}
    total = 0

    for item in items:
        dish = dish_map.get(item.dish_id)
        if dish is None:
            continue
        item_rest = rest_map.get(dish.restaurant_id)
        line_total = dish.price * item.qty
        total += line_total
        preps_by_rest.setdefault(dish.restaurant_id, []).append(dish.prep_minutes)
        out_items.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "qty": item.qty,
                "unit_price": dish.price,
                "line_total": line_total,
                "prep_minutes": dish.prep_minutes,
                "restaurant_id": dish.restaurant_id,
                "restaurant_name": item_rest.name if item_rest else dish.restaurant_id,
            }
        )

    eta_breakdowns = [
        eta.cart_eta_breakdown(
            preps,
            rest_map[rid].lat,
            rest_map[rid].lng,
            profile.lat,
            profile.lng,
        )
        for rid, preps in preps_by_rest.items()
        if rid in rest_map
    ]
    cart_eta = (
        max(eta_breakdowns, key=lambda b: int(b["total_min"]))
        if eta_breakdowns
        else eta.cart_eta_breakdown(
            [], primary_rest.lat, primary_rest.lng, profile.lat, profile.lng
        )
    )
    rest_label = (
        primary_rest.name
        if len(rest_map) <= 1
        else f"{primary_rest.name} + {len(rest_map) - 1} more"
    )
    return {
        "cart_id": cart.id,
        "restaurant": {
            "id": primary_rest.id,
            "name": rest_label,
            "city": primary_rest.city,
            "is_open_now": all(hours.is_open_now(r) for r in rest_map.values()),
            "open_hours": primary_rest.open_hours,
        },
        "items": out_items,
        "total": total,
        "eta": cart_eta,
        "over_profile_budget": total > profile.default_budget,
        "requires_high_value": total > settings.HIGH_VALUE_THRESHOLD,
    }


def add_item(
    session: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    max_total: int | None = None,
    exclude_allergens: list[str] | None = None,
    diet: str | None = None,
) -> dict[str, Any]:
    if quantity < 1 or quantity > MAX_ITEM_QTY:
        raise AppError(
            code="INVALID_QUANTITY",
            message=f"Quantity must be between 1 and {MAX_ITEM_QTY}",
            hint=f"Pass a quantity between 1 and {MAX_ITEM_QTY}.",
            status=422,
        )

    dish = session.get(Dish, dish_id)
    if dish is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Dish {dish_id} not found",
            hint="Use get_menu or search_restaurants to find valid dish IDs.",
            status=404,
        )

    rest = session.get(Restaurant, dish.restaurant_id)
    if rest is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant {dish.restaurant_id} not found",
            hint="Use search_restaurants to find valid restaurants.",
            status=404,
        )

    hours.assert_restaurant_open(rest)
    profile = get_profile(session, user)
    assert_same_city(rest, profile.city)
    req_diet = normalize_diet(diet) if diet is not None else None
    assert_dish_safe_for_user(
        dish,
        profile,
        session=session,
        exclude_allergens=exclude_allergens,
        diet=req_diet,
    )

    now_utc: datetime = eta.now()
    cart = session.exec(select(Cart).where(Cart.user_id == user.id)).first()

    existing_item = (
        session.exec(
            select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
        ).first()
        if cart is not None
        else None
    )

    new_qty = (existing_item.qty if existing_item else 0) + quantity
    if new_qty > MAX_ITEM_QTY:
        raise AppError(
            code="INVALID_QUANTITY",
            message=f"Total quantity for {dish.name} cannot exceed {MAX_ITEM_QTY}",
            hint=f"Reduce quantity so total is at most {MAX_ITEM_QTY}.",
            status=422,
        )

    if max_total is not None:
        other_items = (
            session.exec(
                select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id != dish.id)
            ).all()
            if cart is not None
            else []
        )
        projected = sum(i.unit_price * i.qty for i in other_items) + (dish.price * new_qty)
        check_max_total(projected, max_total, unit_price=dish.price)

    if cart is None:
        cart = Cart(
            user_id=user.id,
            restaurant_id=rest.id,
            created_at=now_utc,
            updated_at=now_utc,
        )
        session.add(cart)
        session.flush()

    if existing_item is None:
        session.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish.id,
                qty=new_qty,
                unit_price=dish.price,
            )
        )
    else:
        existing_item.qty = new_qty
        existing_item.unit_price = dish.price
        session.add(existing_item)

    cart.updated_at = now_utc
    session.add(cart)
    _invalidate_confirmations(session, user.id)
    session.commit()
    return view_cart(session, user)


def update_quantity(
    session: Session,
    user: User,
    dish_id: str,
    quantity: int,
    max_total: int | None = None,
    exclude_allergens: list[str] | None = None,
    diet: str | None = None,
) -> dict[str, Any]:
    if quantity < 0 or quantity > MAX_ITEM_QTY:
        raise AppError(
            code="INVALID_QUANTITY",
            message=f"Quantity must be between 0 and {MAX_ITEM_QTY}",
            hint=f"Pass 0 to remove or 1..{MAX_ITEM_QTY} to update.",
            status=422,
        )

    cart = session.exec(select(Cart).where(Cart.user_id == user.id)).first()
    if cart is None:
        raise AppError(
            code="NOT_FOUND",
            message="Cart is empty",
            hint="Add an item to your cart first.",
            status=404,
        )

    item = session.exec(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    ).first()
    if item is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Dish {dish_id} is not in your cart",
            hint="Call view_cart to see items in your cart.",
            status=404,
        )

    if quantity == 0:
        session.delete(item)
        session.flush()
        remaining = session.exec(select(CartItem).where(CartItem.cart_id == cart.id)).first()
        if remaining is None:
            session.delete(cart)
        else:
            rem_dish = session.get(Dish, remaining.dish_id)
            if rem_dish is not None and cart.restaurant_id != rem_dish.restaurant_id:
                cart.restaurant_id = rem_dish.restaurant_id
                session.add(cart)
    else:
        dish = session.get(Dish, dish_id)
        rest_id = dish.restaurant_id if dish is not None else cart.restaurant_id
        rest = session.get(Restaurant, rest_id)
        if rest is not None:
            hours.assert_restaurant_open(rest)
        if dish is not None:
            profile = get_profile(session, user)
            req_diet = normalize_diet(diet) if diet is not None else None
            assert_dish_safe_for_user(
                dish,
                profile,
                session=session,
                exclude_allergens=exclude_allergens,
                diet=req_diet,
            )
            if max_total is not None:
                other_items = session.exec(
                    select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id != dish_id)
                ).all()
                projected = sum(i.unit_price * i.qty for i in other_items) + (dish.price * quantity)
                check_max_total(projected, max_total, unit_price=dish.price)
        item.qty = quantity
        session.add(item)
        cart.updated_at = eta.now()
        session.add(cart)

    _invalidate_confirmations(session, user.id)
    session.commit()
    return view_cart(session, user)


def remove_item(session: Session, user: User, dish_id: str) -> dict[str, Any]:
    return update_quantity(session, user, dish_id, 0)


def clear_cart(session: Session, user: User) -> dict[str, Any]:
    cart = session.exec(select(Cart).where(Cart.user_id == user.id)).first()
    if cart is not None:
        items = session.exec(select(CartItem).where(CartItem.cart_id == cart.id)).all()
        for item in items:
            session.delete(item)
        session.flush()
        session.delete(cart)
        _invalidate_confirmations(session, user.id)
        session.commit()
    return _empty_cart_response()
