from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlmodel import Session

from app.core.db import get_session
from app.core.security import get_current_user
from app.models.user import User
from app.services import catalog

router = APIRouter(tags=["catalog"])


@router.get("/api/restaurants")
def search_restaurants_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    veg_only: bool | None = None,
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_min: int | None = None,
    spice_min: int | None = None,
    spice_max: int | None = None,
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    open_now: bool = True,
    sort: str = "relevance",
    limit: int = 20,
) -> dict[str, Any]:
    return catalog.search_restaurants(
        session,
        user,
        query=query,
        cuisine=cuisine,
        city=city,
        veg_only=veg_only,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_min=max_eta_min,
        spice_min=spice_min,
        spice_max=spice_max,
        exclude_allergens=exclude_allergens,
        open_now=open_now,
        sort=sort,
        limit=limit,
    )


@router.get("/api/restaurants/{restaurant_id}/menu")
def get_menu_endpoint(
    restaurant_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_session)],
    diet: str | None = None,
    max_price: int | None = None,
    include_unsafe: bool = False,
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    return catalog.get_menu(
        session,
        user,
        restaurant_id,
        diet=diet,
        max_price=max_price,
        include_unsafe=include_unsafe,
        exclude_allergens=exclude_allergens,
    )
