from sqlalchemy import JSON, Column, Text
from sqlmodel import Field, SQLModel


class Restaurant(SQLModel, table=True):
    __tablename__ = "restaurants"

    id: str = Field(primary_key=True, max_length=16)
    name: str = Field(max_length=255)
    city: str = Field(index=True, max_length=64)
    cuisine: str = Field(index=True, max_length=64)
    description: str = Field(sa_column=Column(Text, nullable=False))
    lat: float
    lng: float
    rating: float
    open_hours: str = Field(max_length=32)
    is_open: bool
    price_band: int


class Dish(SQLModel, table=True):
    __tablename__ = "dishes"

    id: str = Field(primary_key=True, max_length=16)
    restaurant_id: str = Field(
        foreign_key="restaurants.id", nullable=False, index=True, max_length=16
    )
    name: str = Field(max_length=255)
    veg_type: str = Field(max_length=16)
    jain_friendly: bool
    spice_level: int
    allergens: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    price: int
    prep_minutes: int
    rating: float
