import re
from typing import Any

from sqlmodel import Session, select

from app.core.errors import AppError
from app.models.catalog import Dish, Restaurant
from app.models.user import Profile
from app.services import hours

ALLERGEN_SYNONYMS: dict[str, str] = {
    "dairy": "dairy",
    "milk": "dairy",
    "doodh": "dairy",
    "dahi": "dairy",
    "paneer": "dairy",
    "curd": "dairy",
    "cheese": "dairy",
    "ghee": "dairy",
    "butter": "dairy",
    "makhan": "dairy",
    "cream": "dairy",
    "malai": "dairy",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "jhinga": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "tree_nut": "tree_nut",
    "cashew": "tree_nut",
    "kaju": "tree_nut",
    "almond": "tree_nut",
    "badam": "tree_nut",
    "pista": "tree_nut",
    "pistachio": "tree_nut",
    "walnut": "tree_nut",
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "moongphali": "peanut",
    "mungfali": "peanut",
    "gluten": "gluten",
    "wheat": "gluten",
    "gehun": "gluten",
    "maida": "gluten",
    "atta": "gluten",
    "soy": "soy",
    "soya": "soy",
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "ande": "egg",
}

_SYNONYMS_BY_CANONICAL: dict[str, tuple[str, ...]] = {}
for _word, _canon in ALLERGEN_SYNONYMS.items():
    _SYNONYMS_BY_CANONICAL.setdefault(_canon, ())
    _SYNONYMS_BY_CANONICAL[_canon] = (*_SYNONYMS_BY_CANONICAL[_canon], _word)

_DIET_STRICTNESS: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}


def normalize_allergen_words(words: list[str] | None) -> list[str]:
    if not words:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in words:
        key = raw.strip().lower()
        canon = ALLERGEN_SYNONYMS.get(key)
        if canon is None:
            valid = sorted(set(ALLERGEN_SYNONYMS.values()))
            raise AppError(
                code="INVALID_ALLERGEN",
                message=f"Unknown allergen: {raw!r}",
                hint=f"Valid allergens: {', '.join(valid)}",
                status=422,
            )
        if canon not in seen:
            seen.add(canon)
            out.append(canon)
    return out


def effective_diet(profile_diet: str, requested_diet: str | None) -> str:
    """Return effective diet; per-call diet may only be stricter than profile, never looser."""
    prof = profile_diet.strip().lower()
    if prof == "non-veg":
        prof = "nonveg"
    if not requested_diet:
        return prof
    req = requested_diet.strip().lower()
    if req == "non-veg":
        req = "nonveg"
    if _DIET_STRICTNESS.get(req, 0) > _DIET_STRICTNESS.get(prof, 0):
        return req
    return prof


def _name_allergen_hits(dish_name: str, user_allergens: set[str]) -> list[str]:
    name_lower = dish_name.lower()
    hits: list[str] = []
    for canon in sorted(user_allergens):
        words = _SYNONYMS_BY_CANONICAL.get(canon, (canon,))
        pattern = r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b"
        if re.search(pattern, name_lower):
            hits.append(canon)
    return hits


def evaluate_dish_safety(dish: Dish, diet: str, allergens: list[str]) -> dict[str, Any]:
    reasons: list[str] = []
    norm_diet = diet.strip().lower()
    if norm_diet == "non-veg":
        norm_diet = "nonveg"

    if norm_diet == "veg" and dish.veg_type != "veg":
        reasons.append(f"diet_conflict: requires veg, dish is {dish.veg_type}")
    elif norm_diet == "eggetarian" and dish.veg_type not in ("veg", "egg"):
        reasons.append(f"diet_conflict: requires eggetarian, dish is {dish.veg_type}")
    elif norm_diet == "jain" and (dish.veg_type != "veg" or not dish.jain_friendly):
        reasons.append("diet_conflict: requires jain-friendly veg dish")

    user_allergens = {a.strip().lower() for a in allergens}
    matched_allergens = {a.lower() for a in dish.allergens if a.lower() in user_allergens}
    matched_allergens.update(_name_allergen_hits(dish.name, user_allergens))

    for allergen in sorted(matched_allergens):
        reasons.append(f"allergen_conflict: contains {allergen}")

    return {"allowed": len(reasons) == 0, "reasons": reasons}


def find_safe_alternatives(
    session: Session,
    dish: Dish,
    profile: Profile,
    effective_allergens: list[str],
    limit: int = 3,
    diet: str | None = None,
) -> list[dict[str, Any]]:
    alternatives: list[dict[str, Any]] = []
    seen_ids: set[str] = {dish.id}
    eff_diet = effective_diet(profile.diet, diet)

    same_rest_dishes = session.exec(
        select(Dish).where(Dish.restaurant_id == dish.restaurant_id)
    ).all()
    for cand in sorted(same_rest_dishes, key=lambda d: (-d.rating, d.price)):
        if cand.id in seen_ids:
            continue
        if evaluate_dish_safety(cand, eff_diet, effective_allergens)["allowed"]:
            alternatives.append(
                {
                    "dish_id": cand.id,
                    "name": cand.name,
                    "restaurant_id": cand.restaurant_id,
                    "price": cand.price,
                }
            )
            seen_ids.add(cand.id)
            if len(alternatives) >= limit:
                return alternatives

    rest = session.get(Restaurant, dish.restaurant_id)
    if rest is not None:
        city_rests = session.exec(
            select(Restaurant).where(
                Restaurant.city == profile.city,
                Restaurant.cuisine == rest.cuisine,
            )
        ).all()
        open_rest_ids = [r.id for r in city_rests if hours.is_open_now(r)]
        if open_rest_ids:
            city_dishes = session.exec(
                select(Dish).where(Dish.restaurant_id.in_(open_rest_ids))  # type: ignore[attr-defined]
            ).all()
            for cand in sorted(city_dishes, key=lambda d: (-d.rating, d.price)):
                if cand.id in seen_ids:
                    continue
                if evaluate_dish_safety(cand, eff_diet, effective_allergens)["allowed"]:
                    alternatives.append(
                        {
                            "dish_id": cand.id,
                            "name": cand.name,
                            "restaurant_id": cand.restaurant_id,
                            "price": cand.price,
                        }
                    )
                    seen_ids.add(cand.id)
                    if len(alternatives) >= limit:
                        break

    return alternatives


def assert_dish_safe_for_user(
    dish: Dish,
    profile: Profile,
    *,
    session: Session | None = None,
    exclude_allergens: list[str] | None = None,
    diet: str | None = None,
) -> None:
    eff_allergens = sorted(
        set(profile.allergens) | set(normalize_allergen_words(exclude_allergens))
    )
    eff_diet = effective_diet(profile.diet, diet)
    safety = evaluate_dish_safety(dish, eff_diet, eff_allergens)
    if safety["allowed"]:
        return

    reasons: list[str] = safety["reasons"]
    alts: list[dict[str, Any]] = []
    if session is not None:
        alts = find_safe_alternatives(
            session, dish, profile, eff_allergens, limit=3, diet=eff_diet
        )

    alt_text = ""
    if alts:
        alt_text = " Safe alternatives: " + ", ".join(
            f"{a['dish_id']} ({a['name']}, Rs {a['price']})" for a in alts
        )

    allergen_reasons = [r for r in reasons if r.startswith("allergen_conflict:")]
    if allergen_reasons:
        raise AppError(
            code="ALLERGEN_CONFLICT",
            message=f"{dish.name} ({dish.id}) contains restricted allergen(s)",
            hint="; ".join(allergen_reasons) + alt_text,
            status=422,
        )
    raise AppError(
        code="DIET_CONFLICT",
        message=f"{dish.name} ({dish.id}) does not match your {eff_diet} diet",
        hint="; ".join(reasons) + alt_text,
        status=422,
    )


def assert_same_city(rest: Restaurant, user_city: str) -> None:
    """Twiggy delivers within the user's city only (cross-city ETAs run to days)."""
    if rest.city != user_city:
        raise AppError(
            code="RESTAURANT_OUT_OF_CITY",
            message=f"{rest.name} ({rest.id}) is in {rest.city}; you are in {user_city}",
            hint=(
                f"Twiggy delivers within your city. Search restaurants in {user_city}, "
                "or change your city in your profile."
            ),
            status=422,
        )


def check_max_total(
    projected_total: int,
    max_total: int | None,
    *,
    unit_price: int | None = None,
) -> None:
    if max_total is None or projected_total <= max_total:
        return
    over_by = projected_total - max_total
    fix = (
        f"Reduce quantity or remove an item (at least Rs {over_by} over; "
        f"item price Rs {unit_price})."
        if unit_price is not None
        else f"Remove items or reduce quantities by at least Rs {over_by}."
    )
    raise AppError(
        code="BUDGET_EXCEEDED",
        message=f"Total Rs {projected_total} exceeds max_total Rs {max_total} (over_by={over_by})",
        hint=fix,
        status=422,
    )
