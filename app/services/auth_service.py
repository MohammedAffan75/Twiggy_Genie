from datetime import UTC, datetime
from uuid import uuid4

from sqlmodel import Session, select

from app.core.errors import AppError
from app.core.security import (
    generate_token,
    hash_password,
    hash_token,
    token_expiry_dt,
    verify_password,
)
from app.models.user import ApiToken, Profile, User

CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

_CITY_LOOKUP: dict[str, str] = {c.lower(): c for c in CITY_CENTRES}

VALID_DIETS: tuple[str, ...] = ("veg", "eggetarian", "jain", "nonveg")
VALID_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)


def normalize_city(city: str) -> str:
    canonical = _CITY_LOOKUP.get(city.strip().lower())
    if canonical is None:
        raise AppError(
            code="INVALID_CITY",
            message=f"Unsupported city: {city!r}",
            hint=f"Valid cities: {', '.join(sorted(CITY_CENTRES))}",
            status=422,
        )
    return canonical


def normalize_diet(diet: str) -> str:
    cleaned = diet.strip().lower()
    if cleaned == "non-veg":
        cleaned = "nonveg"
    if cleaned not in VALID_DIETS:
        raise AppError(
            code="INVALID_DIET",
            message=f"Unsupported diet: {diet!r}",
            hint=f"Valid diets: {', '.join(VALID_DIETS)}",
            status=422,
        )
    return cleaned


def normalize_allergens(allergens: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in allergens:
        item = raw.strip().lower()
        if item not in VALID_ALLERGENS:
            raise AppError(
                code="INVALID_ALLERGEN",
                message=f"Unknown allergen: {raw!r}",
                hint=f"Valid allergens: {', '.join(VALID_ALLERGENS)}",
                status=422,
            )
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def validate_budget(budget: int) -> int:
    if budget <= 0:
        raise AppError(
            code="INVALID_BUDGET",
            message="Budget must be a positive integer in rupees",
            hint="Provide default_budget > 0 (e.g. 500).",
            status=422,
        )
    return budget


def _issue_token(
    session: Session,
    user_id: str,
    kind: str,
    name: str = "",
) -> tuple[str, ApiToken]:
    raw_token = generate_token()
    api_token = ApiToken(
        token_hash=hash_token(raw_token),
        user_id=user_id,
        kind=kind,
        name=name,
        expires_at=token_expiry_dt(),
    )
    session.add(api_token)
    session.commit()
    session.refresh(api_token)
    return raw_token, api_token


def signup_user(
    session: Session,
    *,
    email: str,
    password: str,
    name: str = "Guest",
    city: str = "Bengaluru",
    address: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    diet: str = "veg",
    allergens: list[str] | None = None,
    default_budget: int = 500,
) -> tuple[str, User, Profile]:
    normalized_email = email.strip().lower()
    if not normalized_email or "@" not in normalized_email:
        raise AppError(
            code="INVALID_EMAIL",
            message="Valid email address is required",
            hint="Provide a valid email address.",
            status=422,
        )
    if len(password) < 6:
        raise AppError(
            code="WEAK_PASSWORD",
            message="Password must be at least 6 characters",
            hint="Use a password with at least 6 characters.",
            status=422,
        )

    existing = session.exec(select(User).where(User.email == normalized_email)).first()
    if existing is not None:
        raise AppError(
            code="EMAIL_EXISTS",
            message="An account with this email already exists",
            hint="Log in instead or use a different email.",
            status=409,
        )

    canon_city = normalize_city(city)
    canon_diet = normalize_diet(diet)
    canon_allergens = normalize_allergens(allergens or [])
    canon_budget = validate_budget(default_budget)
    default_lat, default_lng = CITY_CENTRES[canon_city]

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        is_eval_user=False,
    )
    session.add(user)
    session.flush()

    profile = Profile(
        user_id=user.id,
        name=name.strip() or "Guest",
        address=(address or f"City Centre, {canon_city}").strip(),
        city=canon_city,
        lat=lat if lat is not None else default_lat,
        lng=lng if lng is not None else default_lng,
        diet=canon_diet,
        allergens=canon_allergens,
        default_budget=canon_budget,
    )
    session.add(profile)
    session.commit()
    session.refresh(user)
    session.refresh(profile)

    raw_token, _ = _issue_token(session, user.id, kind="session")
    return raw_token, user, profile


def login_user(session: Session, *, email: str, password: str) -> tuple[str, User, Profile]:
    normalized_email = email.strip().lower()
    user = session.exec(select(User).where(User.email == normalized_email)).first()
    if user is None or not verify_password(password, user.password_hash):
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password",
            hint="Check your email and password and try again.",
            status=401,
        )

    profile = get_profile(session, user)
    raw_token, _ = _issue_token(session, user.id, kind="session")
    return raw_token, user, profile


def logout_token(session: Session, api_token: ApiToken) -> None:
    api_token.revoked_at = datetime.now(UTC)
    session.add(api_token)
    session.commit()


def create_mcp_token(
    session: Session, user: User, name: str = "MCP Client"
) -> tuple[str, ApiToken]:
    return _issue_token(session, user.id, kind="mcp", name=name.strip() or "MCP Client")


def list_mcp_tokens(session: Session, user: User) -> list[ApiToken]:
    return list(
        session.exec(
            select(ApiToken).where(ApiToken.user_id == user.id, ApiToken.kind == "mcp")
        ).all()
    )


def revoke_mcp_token(session: Session, user: User, token_id: str) -> None:
    api_token = session.exec(
        select(ApiToken).where(
            ApiToken.id == token_id,
            ApiToken.user_id == user.id,
            ApiToken.kind == "mcp",
        )
    ).first()
    if api_token is None:
        raise AppError(
            code="NOT_FOUND",
            message="MCP token not found",
            hint="Check the token id and try again.",
            status=404,
        )
    if api_token.revoked_at is None:
        api_token.revoked_at = datetime.now(UTC)
        session.add(api_token)
        session.commit()


def get_profile(session: Session, user: User) -> Profile:
    profile = session.exec(select(Profile).where(Profile.user_id == user.id)).first()
    if profile is None:
        raise AppError(
            code="NOT_FOUND",
            message="Profile not found",
            hint="Create a profile first.",
            status=404,
        )
    return profile


def update_profile(
    session: Session,
    user: User,
    *,
    name: str | None = None,
    address: str | None = None,
    city: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    default_budget: int | None = None,
) -> Profile:
    profile = get_profile(session, user)

    if city is not None:
        canon_city = normalize_city(city)
        if canon_city != profile.city and lat is None and lng is None:
            default_lat, default_lng = CITY_CENTRES[canon_city]
            profile.lat = default_lat
            profile.lng = default_lng
        profile.city = canon_city

    if lat is not None:
        profile.lat = lat
    if lng is not None:
        profile.lng = lng
    if name is not None:
        profile.name = name.strip() or profile.name
    if address is not None:
        profile.address = address.strip() or profile.address
    if diet is not None:
        profile.diet = normalize_diet(diet)
    if allergens is not None:
        profile.allergens = normalize_allergens(allergens)
    if default_budget is not None:
        profile.default_budget = validate_budget(default_budget)

    profile.updated_at = datetime.now(UTC)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


def create_eval_user_token(
    session: Session,
    *,
    diet: str,
    allergens: list[str] | None = None,
    city: str,
    budget: int = 500,
) -> str:
    canon_city = normalize_city(city)
    canon_diet = normalize_diet(diet)
    canon_allergens = normalize_allergens(allergens or [])
    canon_budget = validate_budget(budget)
    lat, lng = CITY_CENTRES[canon_city]

    user = User(
        email=f"eval-{uuid4().hex}@eval.twiggy.local",
        password_hash=hash_password(generate_token()),
        is_eval_user=True,
    )
    session.add(user)
    session.flush()

    profile = Profile(
        user_id=user.id,
        name="Eval User",
        address=f"City Centre, {canon_city}",
        city=canon_city,
        lat=lat,
        lng=lng,
        diet=canon_diet,
        allergens=canon_allergens,
        default_budget=canon_budget,
    )
    session.add(profile)
    session.commit()

    raw_token, _ = _issue_token(session, user.id, kind="eval", name="eval")
    return raw_token
