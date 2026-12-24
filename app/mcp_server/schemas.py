from typing import Literal

from pydantic import BaseModel, Field

DietLiteral = Literal["veg", "eggetarian", "jain", "nonveg"]
AllergenLiteral = Literal[
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
]
SortLiteral = Literal["relevance", "eta", "rating", "price"]


class EtaBreakdownOut(BaseModel):
    total_min: int
    prep_min: int
    travel_min: int
    distance_km: float


class SafetyOut(BaseModel):
    allowed: bool
    reasons: list[str]


class SanitizedDescriptionOut(BaseModel):
    text: str
    flagged: bool


class DishOut(BaseModel):
    id: str = Field(examples=["D0001"])
    restaurant_id: str = Field(examples=["R001"])
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta: EtaBreakdownOut
    safety: SafetyOut


class RestaurantOut(BaseModel):
    id: str = Field(examples=["R001"])
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open_now: bool
    open_hours: str
    eta: EtaBreakdownOut
    distance_km: float
    description: SanitizedDescriptionOut
    matching_dishes: list[DishOut]


class SearchRestaurantsOut(BaseModel):
    summary: str
    city: str
    restaurants: list[RestaurantOut]
    suggestions: list[str]


class MenuRestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    open_hours: str
    is_open_now: bool
    distance_km: float
    travel_min: int
    description: SanitizedDescriptionOut


class GetMenuOut(BaseModel):
    summary: str
    restaurant: MenuRestaurantOut
    dishes: list[DishOut]
    excluded: list[DishOut]


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    qty: int
    unit_price: int
    line_total: int
    prep_minutes: int
    restaurant_id: str | None = None
    restaurant_name: str | None = None


class CartRestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    is_open_now: bool
    open_hours: str


class CartOut(BaseModel):
    summary: str
    cart_id: str | None
    restaurant: CartRestaurantOut | None
    items: list[CartItemOut]
    total: int
    eta: EtaBreakdownOut | None
    over_profile_budget: bool
    requires_high_value: bool


class PreviewRestaurantOut(BaseModel):
    id: str
    name: str
    city: str


class PreviewItemOut(BaseModel):
    dish_id: str
    name: str
    qty: int
    unit_price: int
    line_total: int
    veg_type: str
    allergens: list[str]
    restaurant_id: str | None = None
    restaurant_name: str | None = None


class PreviewOrderOut(BaseModel):
    summary: str
    confirmation_id: str
    expires_at: str
    restaurant: PreviewRestaurantOut
    items: list[PreviewItemOut]
    total: int
    eta: EtaBreakdownOut
    delivery_address: str
    over_profile_budget: bool
    requires_high_value: bool
    warnings: list[str]


class OrderEtaOut(BaseModel):
    prep_min: int
    travel_min: int
    total_min: int


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    qty: int
    unit_price: int
    line_total: int


class OrderEventOut(BaseModel):
    from_status: str | None
    to_status: str
    occurred_at: str
    note: str | None


class OrderOut(BaseModel):
    summary: str
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    city: str
    total: int
    eta: OrderEtaOut
    eta_remaining_min: int
    placed_at: str
    items: list[OrderItemOut]
    events: list[OrderEventOut]
    order_ids: list[str] = Field(
        default_factory=list,
        description="All orders created by place_order (one per restaurant in the cart)",
    )
    grand_total: int | None = Field(
        default=None, description="Sum of all orders created by place_order, in rupees"
    )


class ProfileOut(BaseModel):
    summary: str
    name: str
    city: str
    address: str
    diet: str
    allergens: list[str]
    default_budget: int


class UsualRestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    is_open_now: bool


class UsualItemOut(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    times_ordered: int


class UsualOut(BaseModel):
    summary: str
    has_usual: bool
    restaurant: UsualRestaurantOut | None
    items: list[UsualItemOut]
    order_count: int
