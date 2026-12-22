from typing import Any

from app.core.errors import AppError
from app.models.catalog import Dish
from app.models.user import Profile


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
    matched_allergens = sorted(a for a in dish.allergens if a.lower() in user_allergens)
    for allergen in matched_allergens:
        reasons.append(f"allergen_conflict: contains {allergen}")

    return {"allowed": len(reasons) == 0, "reasons": reasons}


def assert_dish_safe_for_user(dish: Dish, profile: Profile) -> None:
    safety = evaluate_dish_safety(dish, profile.diet, list(profile.allergens))
    if safety["allowed"]:
        return
    reasons: list[str] = safety["reasons"]
    allergen_reasons = [r for r in reasons if r.startswith("allergen_conflict:")]
    if allergen_reasons:
        raise AppError(
            code="ALLERGEN_CONFLICT",
            message=f"{dish.name} ({dish.id}) contains restricted allergen(s)",
            hint="; ".join(allergen_reasons),
            status=422,
        )
    raise AppError(
        code="DIET_CONFLICT",
        message=f"{dish.name} ({dish.id}) does not match your {profile.diet} diet",
        hint="; ".join(reasons),
        status=422,
    )
