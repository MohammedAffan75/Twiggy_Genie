import math
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings


def now() -> datetime:
    """Return current UTC datetime, honouring FROZEN_NOW outside prod."""
    settings = get_settings()
    frozen = settings.effective_frozen_now
    if frozen:
        dt = datetime.fromisoformat(frozen)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    return datetime.now(UTC)


def now_ist() -> datetime:
    return now().astimezone(ZoneInfo(get_settings().TIMEZONE))


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * radius_km * math.asin(math.sqrt(a))


def compute_travel_min(distance_km: float, speed_kmph: float | None = None) -> int:
    if distance_km <= 0:
        return 0
    speed = speed_kmph if speed_kmph is not None else get_settings().ETA_SPEED_KMPH
    return math.ceil((distance_km / speed) * 60.0)


def eta_breakdown(
    prep_min: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
) -> dict[str, int | float]:
    settings = get_settings()
    dist = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    travel = compute_travel_min(dist, settings.ETA_SPEED_KMPH)
    total = prep_min + travel + settings.ETA_HANDOVER_MIN
    return {
        "total_min": total,
        "prep_min": prep_min,
        "travel_min": travel,
        "distance_km": round(dist, 2),
    }


def cart_eta_breakdown(
    prep_minutes_list: list[int],
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
) -> dict[str, int | float]:
    max_prep = max(prep_minutes_list) if prep_minutes_list else 0
    return eta_breakdown(max_prep, rest_lat, rest_lng, user_lat, user_lng)
