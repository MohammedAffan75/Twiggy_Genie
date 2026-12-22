import argparse
import json
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.db import engine
from app.core.security import hash_password
from app.models.catalog import Dish, Restaurant
from app.models.user import Profile, User
from app.services.auth_service import CITY_CENTRES, VALID_ALLERGENS

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "twiggy_genie_v1"

DEMO_ACCOUNTS: tuple[dict[str, Any], ...] = (
    {
        "email": "veg.peanut@twiggy.local",
        "name": "Aarav (Veg, No Peanut)",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "default_budget": 500,
    },
    {
        "email": "jain.gluten@twiggy.local",
        "name": "Diya (Jain, No Gluten)",
        "city": "Mumbai",
        "diet": "jain",
        "allergens": ["gluten"],
        "default_budget": 600,
    },
    {
        "email": "nonveg.shellfish@twiggy.local",
        "name": "Kabir (Nonveg, No Shellfish)",
        "city": "Chennai",
        "diet": "nonveg",
        "allergens": ["shellfish"],
        "default_budget": 700,
    },
)


def _validate_dataset(
    restaurants_raw: list[dict[str, Any]],
    dishes_raw: list[dict[str, Any]],
) -> None:
    if len(restaurants_raw) != 120:
        raise ValueError(f"Expected 120 restaurants, got {len(restaurants_raw)}")
    if len(dishes_raw) != 3000:
        raise ValueError(f"Expected 3000 dishes, got {len(dishes_raw)}")

    restaurant_ids: set[str] = set()
    for r in restaurants_raw:
        if not isinstance(r.get("is_open"), bool):
            raise ValueError(f"Restaurant {r.get('id')} is_open must be bool")
        rid = str(r["id"])
        restaurant_ids.add(rid)

    valid_allergen_set = set(VALID_ALLERGENS)
    for d in dishes_raw:
        if d.get("restaurant_id") not in restaurant_ids:
            raise ValueError(
                f"Dish {d.get('id')} references missing restaurant {d.get('restaurant_id')}"
            )
        if not isinstance(d.get("jain_friendly"), bool):
            raise ValueError(f"Dish {d.get('id')} jain_friendly must be bool")
        allergens = d.get("allergens")
        if not isinstance(allergens, list) or not set(allergens).issubset(valid_allergen_set):
            raise ValueError(f"Dish {d.get('id')} has invalid allergens: {allergens!r}")


def seed_database(
    session: Session,
    *,
    if_empty: bool = False,
    data_dir: Path | None = None,
) -> dict[str, int]:
    root = data_dir or DEFAULT_DATA_DIR
    restaurants_raw = json.loads((root / "restaurants.json").read_text(encoding="utf-8"))
    dishes_raw = json.loads((root / "dishes.json").read_text(encoding="utf-8"))
    _validate_dataset(restaurants_raw, dishes_raw)

    existing_rest = session.exec(select(Restaurant.id)).first()
    if if_empty and existing_rest is not None:
        rest_count = len(session.exec(select(Restaurant.id)).all())
        dish_count = len(session.exec(select(Dish.id)).all())
    else:
        existing_rids = set(session.exec(select(Restaurant.id)).all())
        new_restaurants: list[Restaurant] = []
        for r in restaurants_raw:
            if r["id"] in existing_rids:
                obj = session.get(Restaurant, r["id"])
                if obj is not None:
                    for k, v in r.items():
                        setattr(obj, k, v)
                    session.add(obj)
            else:
                new_restaurants.append(Restaurant(**r))
        if new_restaurants:
            session.add_all(new_restaurants)
        session.flush()

        existing_dids = set(session.exec(select(Dish.id)).all())
        new_dishes: list[Dish] = []
        for d in dishes_raw:
            if d["id"] in existing_dids:
                obj_d = session.get(Dish, d["id"])
                if obj_d is not None:
                    for k, v in d.items():
                        setattr(obj_d, k, v)
                    session.add(obj_d)
            else:
                new_dishes.append(Dish(**d))
        if new_dishes:
            session.add_all(new_dishes)
        session.commit()
        rest_count = len(restaurants_raw)
        dish_count = len(dishes_raw)

    demo_password = get_settings().SEED_DEMO_PASSWORD
    created_users = 0
    for acct in DEMO_ACCOUNTS:
        existing_user = session.exec(
            select(User).where(User.email == acct["email"])
        ).first()
        if existing_user is None:
            lat, lng = CITY_CENTRES[acct["city"]]
            user = User(
                email=acct["email"],
                password_hash=hash_password(demo_password),
                is_eval_user=False,
            )
            session.add(user)
            session.flush()
            session.add(
                Profile(
                    user_id=user.id,
                    name=acct["name"],
                    address=f"City Centre, {acct['city']}",
                    city=acct["city"],
                    lat=lat,
                    lng=lng,
                    diet=acct["diet"],
                    allergens=list(acct["allergens"]),
                    default_budget=acct["default_budget"],
                )
            )
            created_users += 1
    session.commit()

    return {
        "restaurants": rest_count,
        "dishes": dish_count,
        "demo_users_created": created_users,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Twiggy Genie dataset")
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="Only seed catalog if restaurants table is empty",
    )
    args = parser.parse_args()

    with Session(engine) as session:
        stats = seed_database(session, if_empty=args.if_empty)

    print(
        f"Seeded {stats['restaurants']} restaurants, {stats['dishes']} dishes "
        f"({stats['demo_users_created']} new demo users)."
    )
    demo_pw = get_settings().SEED_DEMO_PASSWORD
    print("Demo logins:")
    for acct in DEMO_ACCOUNTS:
        print(
            f"  - {acct['email']} / {demo_pw} "
            f"(city={acct['city']}, diet={acct['diet']}, allergens={acct['allergens']})"
        )


if __name__ == "__main__":
    main()
