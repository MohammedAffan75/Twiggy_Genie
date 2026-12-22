from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.catalog import Restaurant
from app.services import eta


def parse_open_hours(open_hours: str) -> tuple[time, time]:
    start_str, end_str = open_hours.strip().split("-", 1)
    sh, sm = (int(x) for x in start_str.split(":"))
    eh, em = (int(x) for x in end_str.split(":"))
    return time(sh, sm), time(eh, em)


def _to_ist(dt: datetime | None) -> datetime:
    tz = ZoneInfo(get_settings().TIMEZONE)
    if dt is None:
        return eta.now().astimezone(tz)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def is_open_now(restaurant: Restaurant, now: datetime | None = None) -> bool:
    if not restaurant.is_open:
        return False
    ist_now = _to_ist(now)
    current_t = ist_now.time().replace(tzinfo=None)
    start, end = parse_open_hours(restaurant.open_hours)
    if start <= end:
        return start <= current_t < end
    return current_t >= start or current_t < end


def next_open_at(restaurant: Restaurant, now: datetime | None = None) -> str | None:
    if not restaurant.is_open:
        return None
    if is_open_now(restaurant, now):
        return None
    ist_now = _to_ist(now)
    start, _ = parse_open_hours(restaurant.open_hours)
    candidate = ist_now.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    if candidate <= ist_now:
        candidate += timedelta(days=1)
    return candidate.isoformat()


def assert_restaurant_open(restaurant: Restaurant, now: datetime | None = None) -> None:
    if not is_open_now(restaurant, now):
        nxt = next_open_at(restaurant, now)
        hint = (
            f"Opens at {nxt} ({restaurant.open_hours} IST)."
            if nxt is not None
            else "This restaurant is currently offline."
        )
        raise AppError(
            code="RESTAURANT_CLOSED",
            message=f"{restaurant.name} ({restaurant.id}) is currently closed",
            hint=hint,
            status=409,
        )
