from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from app.core.db import get_session
from app.core.security import get_current_user
from app.models.user import User
from app.services import cart

router = APIRouter(tags=["cart"])


class AddCartItemRequest(BaseModel):
    dish_id: str
    quantity: int = 1
    max_total: int | None = None
    exclude_allergens: list[str] | None = None
    diet: str | None = None


class UpdateCartQtyRequest(BaseModel):
    quantity: int
    max_total: int | None = None
    exclude_allergens: list[str] | None = None
    diet: str | None = None


@router.get("/api/cart")
def view_cart_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return cart.view_cart(session, user)


@router.post("/api/cart/items")
def add_cart_item_endpoint(
    body: AddCartItemRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return cart.add_item(
        session,
        user,
        dish_id=body.dish_id,
        quantity=body.quantity,
        max_total=body.max_total,
        exclude_allergens=body.exclude_allergens,
        diet=body.diet,
    )


@router.patch("/api/cart/items/{dish_id}")
def update_cart_item_endpoint(
    dish_id: str,
    body: UpdateCartQtyRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return cart.update_quantity(
        session,
        user,
        dish_id,
        body.quantity,
        max_total=body.max_total,
        exclude_allergens=body.exclude_allergens,
        diet=body.diet,
    )


@router.delete("/api/cart/items/{dish_id}")
def remove_cart_item_endpoint(
    dish_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return cart.remove_item(session, user, dish_id)


@router.delete("/api/cart")
def clear_cart_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return cart.clear_cart(session, user)
