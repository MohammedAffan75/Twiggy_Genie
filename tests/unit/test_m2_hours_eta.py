from datetime import UTC, datetime

from freezegun import freeze_time

from app.core.config import get_settings
from app.models.catalog import Restaurant
from app.services import eta, hours


def _make_rest(open_hours: str = "10:00-23:00", is_open: bool = True) -> Restaurant:
    return Restaurant(
        id="R999",
        name="Test Kitchen",
        city="Bengaluru",
        cuisine="South Indian",
        description="Test",
        lat=12.9716,
        lng=77.5946,
        rating=4.5,
        open_hours=open_hours,
        is_open=is_open,
        price_band=2,
    )


def test_is_open_now_regular_hours_and_boundaries() -> None:
    rest = _make_rest("10:00-23:00", is_open=True)

    # 10:00 IST == 04:30 UTC
    with freeze_time("2026-12-22T04:29:00Z"):
        assert not hours.is_open_now(rest)
        assert hours.next_open_at(rest) == "2026-12-22T10:00:00+05:30"

    with freeze_time("2026-12-22T04:30:00Z"):
        assert hours.is_open_now(rest)
        assert hours.next_open_at(rest) is None

    # 22:59 IST == 17:29 UTC
    with freeze_time("2026-12-22T17:29:00Z"):
        assert hours.is_open_now(rest)

    # 23:00 IST == 17:30 UTC (closed)
    with freeze_time("2026-12-22T17:30:00Z"):
        assert not hours.is_open_now(rest)
        assert hours.next_open_at(rest) == "2026-12-23T10:00:00+05:30"

    # 23:30 IST == 18:00 UTC
    with freeze_time("2026-12-22T18:00:00Z"):
        assert not hours.is_open_now(rest)


def test_is_open_now_midnight_crossing_and_offline() -> None:
    rest = _make_rest("18:00-02:00", is_open=True)

    # 10:00 IST -> closed, opens today 18:00
    with freeze_time("2026-12-22T04:30:00Z"):
        assert not hours.is_open_now(rest)
        assert hours.next_open_at(rest) == "2026-12-22T18:00:00+05:30"

    # 17:59 IST -> closed
    with freeze_time("2026-12-22T12:29:00Z"):
        assert not hours.is_open_now(rest)

    # 18:00 IST -> open
    with freeze_time("2026-12-22T12:30:00Z"):
        assert hours.is_open_now(rest)

    # 23:30 IST -> open
    with freeze_time("2026-12-22T18:00:00Z"):
        assert hours.is_open_now(rest)

    # 01:00 IST -> open (19:30 UTC previous day)
    with freeze_time("2026-12-22T19:30:00Z"):
        assert hours.is_open_now(rest)

    # 02:00 IST -> closed (20:30 UTC)
    with freeze_time("2026-12-22T20:30:00Z"):
        assert not hours.is_open_now(rest)

    # 03:00 IST -> closed (21:30 UTC)
    with freeze_time("2026-12-22T21:30:00Z"):
        assert not hours.is_open_now(rest)

    # Offline restaurant is always closed
    offline = _make_rest("18:00-02:00", is_open=False)
    with freeze_time("2026-12-22T18:00:00Z"):
        assert not hours.is_open_now(offline)
        assert hours.next_open_at(offline) is None


def test_eta_math_and_frozen_now(monkeypatch: object) -> None:
    assert eta.compute_travel_min(0.0) == 0
    # 5 km at 25 km/h = 12 min
    assert eta.compute_travel_min(5.0, speed_kmph=25.0) == 12
    # 5.1 km at 25 km/h = ceil(12.24) = 13 min
    assert eta.compute_travel_min(5.1, speed_kmph=25.0) == 13

    bd = eta.eta_breakdown(10, 12.9716, 77.5946, 12.9716, 77.5946)
    assert bd == {"total_min": 10, "prep_min": 10, "travel_min": 0, "distance_km": 0.0}

    cart_bd = eta.cart_eta_breakdown([10, 22, 15], 12.9716, 77.5946, 12.9716, 77.5946)
    assert cart_bd["prep_min"] == 22
    assert cart_bd["total_min"] == 22

    # FROZEN_NOW honored in dev, ignored in prod
    get_settings.cache_clear()
    mp = monkeypatch  # type: ignore[assignment]
    mp.setenv("ENV", "dev")  # type: ignore[attr-defined]
    mp.setenv("FROZEN_NOW", "2026-12-22T12:00:00+05:30")  # type: ignore[attr-defined]
    get_settings.cache_clear()
    assert eta.now() == datetime(2026, 12, 22, 6, 30, tzinfo=UTC)

    mp.setenv("ENV", "prod")  # type: ignore[attr-defined]
    get_settings.cache_clear()
    assert eta.now().year >= 2026 and eta.now() != datetime(2026, 12, 22, 6, 30, tzinfo=UTC)
    get_settings.cache_clear()
