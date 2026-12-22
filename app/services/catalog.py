from typing import Any

from sqlmodel import Session, select

from app.core.errors import AppError
from app.models.catalog import Dish, Restaurant
from app.models.user import User
from app.services import eta, hours
from app.services.auth_service import get_profile, normalize_city, normalize_diet
from app.services.guardrails import (
    effective_diet,
    evaluate_dish_safety,
    normalize_allergen_words,
)
from app.services.sanitize import sanitize_description

VALID_SORTS = {"relevance", "eta", "rating", "price"}


def _dish_to_dict(
    dish: Dish,
    rest: Restaurant,
    user_lat: float,
    user_lng: float,
    safety: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": dish.id,
        "restaurant_id": dish.restaurant_id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": list(dish.allergens),
        "price": dish.price,
        "prep_minutes": dish.prep_minutes,
        "rating": dish.rating,
        "eta": eta.eta_breakdown(dish.prep_minutes, rest.lat, rest.lng, user_lat, user_lng),
        "safety": safety,
    }


def _build_suggestions(
    *,
    query: str | None,
    cuisine: str | None,
    max_price: int | None,
    min_rating: float | None,
    max_eta_min: int | None,
    spice_min: int | None,
    spice_max: int | None,
    open_now: bool,
) -> list[str]:
    suggestions: list[str] = []
    if max_eta_min is not None:
        suggestions.append(f"Increase or remove max_eta_min (currently {max_eta_min} min).")
    if max_price is not None:
        suggestions.append(f"Increase or remove max_price (currently Rs {max_price}).")
    if spice_min is not None or spice_max is not None:
        suggestions.append("Widen spice_min/spice_max range.")
    if min_rating is not None:
        suggestions.append(f"Lower min_rating (currently {min_rating}).")
    if cuisine is not None or query is not None:
        suggestions.append("Broaden your search query or remove the cuisine filter.")
    if open_now:
        suggestions.append("Set open_now=false to see currently closed restaurants.")
    if not suggestions:
        suggestions.append("Try searching in another cuisine or relaxing dietary constraints.")
    return suggestions


def search_restaurants(
    session: Session,
    user: User,
    *,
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
    exclude_allergens: list[str] | None = None,
    open_now: bool = True,
    sort: str = "relevance",
    limit: int = 20,
) -> dict[str, Any]:
    if sort not in VALID_SORTS:
        raise AppError(
            code="INVALID_SORT",
            message=f"Unsupported sort: {sort!r}",
            hint=f"Valid sort values: {', '.join(sorted(VALID_SORTS))}",
            status=422,
        )

    profile = get_profile(session, user)
    target_city = normalize_city(city) if city is not None else profile.city
    req_diet = normalize_diet(diet) if diet is not None else None
    eff_diet = effective_diet(profile.diet, req_diet)
    eff_allergens = sorted(
        set(profile.allergens) | set(normalize_allergen_words(exclude_allergens))
    )
    clamped_limit = min(max(1, limit), 20)
    q_lower = query.strip().lower() if query and query.strip() else None
    cuisine_lower = cuisine.strip().lower() if cuisine and cuisine.strip() else None

    restaurants = session.exec(
        select(Restaurant).where(Restaurant.city == target_city)
    ).all()
    rest_ids = [r.id for r in restaurants]
    if not rest_ids:
        return {
            "city": target_city,
            "restaurants": [],
            "suggestions": _build_suggestions(
                query=query,
                cuisine=cuisine,
                max_price=max_price,
                min_rating=min_rating,
                max_eta_min=max_eta_min,
                spice_min=spice_min,
                spice_max=spice_max,
                open_now=open_now,
            ),
        }

    all_dishes = session.exec(
        select(Dish).where(Dish.restaurant_id.in_(rest_ids))  # type: ignore[attr-defined]
    ).all()
    dishes_by_rest: dict[str, list[Dish]] = {}
    for d in all_dishes:
        dishes_by_rest.setdefault(d.restaurant_id, []).append(d)

    current_time = eta.now()
    results: list[dict[str, Any]] = []

    for r in restaurants:
        is_open = hours.is_open_now(r, current_time)
        if open_now and not is_open:
            continue
        if cuisine_lower is not None and r.cuisine.lower() != cuisine_lower:
            continue
        if min_rating is not None and r.rating < min_rating:
            continue

        rest_matches_query = (
            q_lower is None
            or q_lower in r.name.lower()
            or q_lower in r.cuisine.lower()
        )

        matching_dishes: list[dict[str, Any]] = []
        for d in dishes_by_rest.get(r.id, []):
            safety = evaluate_dish_safety(d, eff_diet, eff_allergens)
            if not safety["allowed"]:
                continue
            if veg_only and d.veg_type != "veg":
                continue
            if max_price is not None and d.price > max_price:
                continue
            if spice_min is not None and d.spice_level < spice_min:
                continue
            if spice_max is not None and d.spice_level > spice_max:
                continue
            if not rest_matches_query and q_lower is not None and q_lower not in d.name.lower():
                continue

            dish_dict = _dish_to_dict(d, r, profile.lat, profile.lng, safety)
            if max_eta_min is not None and dish_dict["eta"]["total_min"] > max_eta_min:
                continue
            matching_dishes.append(dish_dict)

        if not matching_dishes:
            continue

        matching_dishes.sort(
            key=lambda item: (-item["rating"], item["eta"]["total_min"], item["price"])
        )
        best_dish = min(matching_dishes, key=lambda item: item["eta"]["total_min"])
        min_price_dish = min(item["price"] for item in matching_dishes)
        dist_km = best_dish["eta"]["distance_km"]

        results.append(
            {
                "id": r.id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "rating": r.rating,
                "price_band": r.price_band,
                "is_open_now": is_open,
                "open_hours": r.open_hours,
                "eta": best_dish["eta"],
                "distance_km": dist_km,
                "description": sanitize_description(r.description),
                "matching_dishes": matching_dishes[:5],
                "_min_price": min_price_dish,
            }
        )

    if sort == "eta":
        results.sort(key=lambda item: (item["eta"]["total_min"], -item["rating"]))
    elif sort == "rating":
        results.sort(key=lambda item: (-item["rating"], item["eta"]["total_min"]))
    elif sort == "price":
        results.sort(key=lambda item: (item["_min_price"], item["eta"]["total_min"]))
    else:
        results.sort(key=lambda item: (-item["rating"], item["eta"]["total_min"]))

    trimmed = results[:clamped_limit]
    for item in trimmed:
        item.pop("_min_price", None)

    if not trimmed:
        return {
            "city": target_city,
            "restaurants": [],
            "suggestions": _build_suggestions(
                query=query,
                cuisine=cuisine,
                max_price=max_price,
                min_rating=min_rating,
                max_eta_min=max_eta_min,
                spice_min=spice_min,
                spice_max=spice_max,
                open_now=open_now,
            ),
        }

    return {"city": target_city, "restaurants": trimmed, "suggestions": []}


def get_menu(
    session: Session,
    user: User,
    restaurant_id: str,
    *,
    diet: str | None = None,
    max_price: int | None = None,
    include_unsafe: bool = False,
    exclude_allergens: list[str] | None = None,
) -> dict[str, Any]:
    rest = session.get(Restaurant, restaurant_id)
    if rest is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant {restaurant_id} not found",
            hint="Use search_restaurants to find valid restaurant IDs.",
            status=404,
        )

    profile = get_profile(session, user)
    req_diet = normalize_diet(diet) if diet is not None else None
    eff_diet = effective_diet(profile.diet, req_diet)
    eff_allergens = sorted(
        set(profile.allergens) | set(normalize_allergen_words(exclude_allergens))
    )
    dishes = session.exec(select(Dish).where(Dish.restaurant_id == rest.id)).all()

    allowed_dishes: list[dict[str, Any]] = []
    excluded_dishes: list[dict[str, Any]] = []
    for d in dishes:
        if max_price is not None and d.price > max_price:
            continue
        safety = evaluate_dish_safety(d, eff_diet, eff_allergens)
        dish_dict = _dish_to_dict(d, rest, profile.lat, profile.lng, safety)
        if safety["allowed"] or include_unsafe:
            allowed_dishes.append(dish_dict)
        else:
            excluded_dishes.append(dish_dict)

    dist_km = round(eta.haversine_km(rest.lat, rest.lng, profile.lat, profile.lng), 2)
    travel_min = eta.compute_travel_min(dist_km)

    return {
        "restaurant": {
            "id": rest.id,
            "name": rest.name,
            "city": rest.city,
            "cuisine": rest.cuisine,
            "rating": rest.rating,
            "price_band": rest.price_band,
            "open_hours": rest.open_hours,
            "is_open_now": hours.is_open_now(rest),
            "distance_km": dist_km,
            "travel_min": travel_min,
            "description": sanitize_description(rest.description),
        },
        "dishes": allowed_dishes,
        "excluded": [] if include_unsafe else excluded_dishes,
    }
