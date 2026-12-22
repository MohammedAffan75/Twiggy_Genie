from datetime import UTC, datetime, timedelta

from sqlmodel import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.commerce import Order, OrderEvent
from app.services import eta

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "PLACED": {"ACCEPTED", "CANCELLED"},
    "ACCEPTED": {"PREPARING", "CANCELLED"},
    "PREPARING": {"OUT_FOR_DELIVERY"},
    "OUT_FOR_DELIVERY": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}

_STATUS_TIMESTAMP_FIELD: dict[str, str] = {
    "ACCEPTED": "accepted_at",
    "PREPARING": "preparing_at",
    "OUT_FOR_DELIVERY": "out_for_delivery_at",
    "DELIVERED": "delivered_at",
    "CANCELLED": "cancelled_at",
}


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def transition_order(
    session: Session,
    order: Order,
    to_status: str,
    *,
    occurred_at: datetime | None = None,
    note: str | None = None,
) -> Order:
    allowed = ALLOWED_TRANSITIONS.get(order.status, set())
    if to_status not in allowed:
        raise AppError(
            code="INVALID_TRANSITION",
            message=f"Illegal order transition from {order.status} to {to_status}",
            hint=f"Allowed next states from {order.status}: {sorted(allowed) or 'none'}.",
            status=409,
        )

    ts = _as_utc(occurred_at or eta.now())
    from_status = order.status
    order.status = to_status
    ts_field = _STATUS_TIMESTAMP_FIELD.get(to_status)
    if ts_field is not None:
        setattr(order, ts_field, ts)

    session.add(order)
    session.add(
        OrderEvent(
            order_id=order.id,
            from_status=from_status,
            to_status=to_status,
            occurred_at=ts,
            note=note,
        )
    )
    return order


def _schedule_for_order(order: Order) -> list[tuple[str, float]]:
    out_min = float(max(4, order.eta_minutes - 10))
    deliv_min = float(max(5, order.eta_minutes))
    return [
        ("ACCEPTED", 1.0),
        ("PREPARING", 3.0),
        ("OUT_FOR_DELIVERY", out_min),
        ("DELIVERED", deliv_min),
    ]


def advance_order(
    session: Session,
    order: Order,
    current_time: datetime | None = None,
) -> Order:
    if order.status in ("DELIVERED", "CANCELLED"):
        return order

    sim_speed = max(0.001, get_settings().SIM_SPEED)
    now_utc = _as_utc(current_time or eta.now())
    placed_utc = _as_utc(order.placed_at)
    elapsed_min = ((now_utc - placed_utc).total_seconds() / 60.0) * sim_speed

    schedule = _schedule_for_order(order)
    stage_order = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    current_idx = stage_order.index(order.status)

    changed = False
    for target_status, threshold_min in schedule:
        target_idx = stage_order.index(target_status)
        if target_idx <= current_idx:
            continue
        if elapsed_min >= threshold_min:
            event_time = placed_utc + timedelta(minutes=threshold_min / sim_speed)
            transition_order(
                session,
                order,
                target_status,
                occurred_at=event_time,
                note="Simulated lifecycle transition",
            )
            current_idx = target_idx
            changed = True
        else:
            break

    if changed:
        session.commit()
        session.refresh(order)
    return order
