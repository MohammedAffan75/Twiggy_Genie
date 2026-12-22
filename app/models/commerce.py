from datetime import datetime

from sqlalchemy import Column, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.user import new_uuid, utc_now


class Cart(SQLModel, table=True):
    __tablename__ = "carts"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    user_id: str = Field(foreign_key="users.id", unique=True, nullable=False, max_length=36)
    restaurant_id: str = Field(foreign_key="restaurants.id", nullable=False, max_length=16)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class CartItem(SQLModel, table=True):
    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("cart_id", "dish_id", name="uq_cart_dish"),)

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    cart_id: str = Field(foreign_key="carts.id", nullable=False, index=True, max_length=36)
    dish_id: str = Field(foreign_key="dishes.id", nullable=False, max_length=16)
    qty: int
    unit_price: int


class Confirmation(SQLModel, table=True):
    __tablename__ = "confirmations"

    id: str = Field(primary_key=True, max_length=64)
    user_id: str = Field(foreign_key="users.id", nullable=False, index=True, max_length=36)
    cart_hash: str = Field(max_length=64)
    total: int
    requires_high_value: bool = Field(default=False)
    expires_at: datetime
    used_at: datetime | None = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)


class Order(SQLModel, table=True):
    __tablename__ = "orders"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    user_id: str = Field(foreign_key="users.id", nullable=False, index=True, max_length=36)
    restaurant_id: str = Field(foreign_key="restaurants.id", nullable=False, max_length=16)
    status: str = Field(default="PLACED", max_length=24)
    total: int
    address_snapshot: str = Field(sa_column=Column(Text, nullable=False))
    city_snapshot: str = Field(max_length=64)
    lat_snapshot: float
    lng_snapshot: float
    prep_minutes: int
    travel_minutes: int
    eta_minutes: int
    placed_at: datetime = Field(default_factory=utc_now, index=True)
    accepted_at: datetime | None = Field(default=None)
    preparing_at: datetime | None = Field(default=None)
    out_for_delivery_at: datetime | None = Field(default=None)
    delivered_at: datetime | None = Field(default=None)
    cancelled_at: datetime | None = Field(default=None)


class OrderItem(SQLModel, table=True):
    __tablename__ = "order_items"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    order_id: str = Field(foreign_key="orders.id", nullable=False, index=True, max_length=36)
    dish_id: str = Field(foreign_key="dishes.id", nullable=False, max_length=16)
    dish_name: str = Field(max_length=255)
    qty: int
    unit_price: int
    line_total: int


class OrderEvent(SQLModel, table=True):
    __tablename__ = "order_events"

    id: str = Field(default_factory=new_uuid, primary_key=True, max_length=36)
    order_id: str = Field(foreign_key="orders.id", nullable=False, index=True, max_length=36)
    from_status: str | None = Field(default=None, max_length=24)
    to_status: str = Field(max_length=24)
    occurred_at: datetime = Field(default_factory=utc_now)
    note: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
