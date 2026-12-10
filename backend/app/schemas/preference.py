from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.schemas.color import ColorList
from app.schemas.outfit import Occasion
from app.utils.garment_vocabulary import MAX_WASH_INTERVAL, WASH_CATEGORIES
from app.utils.preference_defaults import (
    DEFAULT_LAYERING_PREFERENCE,
    DEFAULT_OCCASION,
    DEFAULT_PREFER_UNDERUSED_ITEMS,
    DEFAULT_TEMPERATURE_SENSITIVITY,
    DEFAULT_TEMPERATURE_UNIT,
    DEFAULT_VARIETY_LEVEL,
)
from app.utils.scales import (
    AVOID_REPEAT_DAYS_MAX,
    AVOID_REPEAT_DAYS_MIN,
    COLD_THRESHOLD_MAX,
    COLD_THRESHOLD_MIN,
    DEFAULT_AVOID_REPEAT_DAYS,
    DEFAULT_COLD_THRESHOLD,
    DEFAULT_HOT_THRESHOLD,
    DEFAULT_STYLE_SCORE,
    HOT_THRESHOLD_MAX,
    HOT_THRESHOLD_MIN,
    STYLE_SCORE_MAX,
    STYLE_SCORE_MIN,
)
from app.utils.shop_countries import SHOP_COUNTRIES

ShopCountry = Literal[tuple(SHOP_COUNTRIES)]  # type: ignore[valid-type]


class AIEndpointBase(BaseModel):
    id: str | None = Field(default=None, max_length=64, description="Stable id assigned on save")
    name: str = Field(description="Display name for this endpoint")
    url: str = Field(description="Base URL for the AI API (e.g., http://localhost:11434/v1)")
    # A blank model means the endpoint does not serve that kind of request: a server that only
    # hosts a vision model is then skipped for outfit text, and vice versa.
    vision_model: str | None = Field(
        default="moondream", description="Model for image analysis; blank to skip"
    )
    text_model: str | None = Field(
        default="phi3:mini", description="Model for text generation; blank to skip"
    )
    enabled: bool = Field(default=True, description="Whether this endpoint is active")

    @field_validator("vision_model", "text_model", mode="before")
    @classmethod
    def _blank_model_is_none(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value


class AIEndpoint(AIEndpointBase):
    api_key: str | None = Field(
        default=None,
        max_length=4096,
        description="Write-only. Omit or null to keep the stored key, empty to remove it.",
    )


class AIEndpointPublic(AIEndpointBase):
    has_api_key: bool = Field(default=False, description="Whether a key is stored")
    uses_server_key: bool = Field(
        default=False,
        description="Saved before endpoints had keys of their own, so the server key is sent",
    )


class StyleProfile(BaseModel):
    casual: int = Field(
        default=DEFAULT_STYLE_SCORE,
        ge=STYLE_SCORE_MIN,
        le=STYLE_SCORE_MAX,
        description="Casual style preference 0-100",
    )
    formal: int = Field(
        default=DEFAULT_STYLE_SCORE,
        ge=STYLE_SCORE_MIN,
        le=STYLE_SCORE_MAX,
        description="Formal style preference 0-100",
    )
    sporty: int = Field(
        default=DEFAULT_STYLE_SCORE,
        ge=STYLE_SCORE_MIN,
        le=STYLE_SCORE_MAX,
        description="Sporty style preference 0-100",
    )
    minimalist: int = Field(
        default=DEFAULT_STYLE_SCORE,
        ge=STYLE_SCORE_MIN,
        le=STYLE_SCORE_MAX,
        description="Minimalist style preference 0-100",
    )
    bold: int = Field(
        default=DEFAULT_STYLE_SCORE,
        ge=STYLE_SCORE_MIN,
        le=STYLE_SCORE_MAX,
        description="Bold/statement style preference 0-100",
    )


class PreferenceBase(BaseModel):
    # Color preferences
    color_favorites: list[str] = Field(default_factory=list, description="Favorite colors")
    color_avoid: list[str] = Field(default_factory=list, description="Colors to avoid")

    # Style preferences
    style_profile: StyleProfile = Field(default_factory=StyleProfile)

    # Occasion settings
    default_occasion: str = Field(
        default=DEFAULT_OCCASION, description="Default occasion for recommendations"
    )

    # Temperature/comfort
    temperature_unit: str = Field(
        default=DEFAULT_TEMPERATURE_UNIT,
        pattern="^(celsius|fahrenheit)$",
        description="Preferred temperature display unit",
    )
    temperature_sensitivity: str = Field(
        default=DEFAULT_TEMPERATURE_SENSITIVITY,
        pattern="^(low|normal|high)$",
        description="Temperature sensitivity level",
    )
    cold_threshold: int = Field(
        default=DEFAULT_COLD_THRESHOLD,
        ge=COLD_THRESHOLD_MIN,
        le=COLD_THRESHOLD_MAX,
        description="Temperature (C) considered cold",
    )
    hot_threshold: int = Field(
        default=DEFAULT_HOT_THRESHOLD,
        ge=HOT_THRESHOLD_MIN,
        le=HOT_THRESHOLD_MAX,
        description="Temperature (C) considered hot",
    )
    layering_preference: str = Field(
        default=DEFAULT_LAYERING_PREFERENCE,
        pattern="^(minimal|moderate|heavy)$",
        description="Layering preference",
    )

    # Recommendation settings
    avoid_repeat_days: int = Field(
        default=DEFAULT_AVOID_REPEAT_DAYS,
        ge=AVOID_REPEAT_DAYS_MIN,
        le=AVOID_REPEAT_DAYS_MAX,
        description="Days before repeating items",
    )
    prefer_underused_items: bool = Field(
        default=DEFAULT_PREFER_UNDERUSED_ITEMS, description="Prioritize less worn items"
    )
    variety_level: str = Field(
        default=DEFAULT_VARIETY_LEVEL,
        pattern="^(low|moderate|high)$",
        description="Outfit variety preference",
    )

    # AI Settings
    ai_endpoints: list[AIEndpoint] = Field(
        default_factory=list,
        description="AI endpoints in priority order (first available is used)",
    )


class PreferenceCreate(PreferenceBase):
    pass


class PreferenceUpdate(BaseModel):
    color_favorites: ColorList | None = None
    color_avoid: ColorList | None = None
    style_profile: StyleProfile | None = None
    default_occasion: Occasion | None = None
    temperature_unit: str | None = Field(default=None, pattern="^(celsius|fahrenheit)$")
    temperature_sensitivity: str | None = Field(default=None, pattern="^(low|normal|high)$")
    cold_threshold: int | None = Field(default=None, ge=COLD_THRESHOLD_MIN, le=COLD_THRESHOLD_MAX)
    hot_threshold: int | None = Field(default=None, ge=HOT_THRESHOLD_MIN, le=HOT_THRESHOLD_MAX)
    # True clears the person's own cold and hot temperatures, so their location's apply again.
    use_location_temperatures: bool | None = None
    layering_preference: str | None = Field(default=None, pattern="^(minimal|moderate|heavy)$")
    avoid_repeat_days: int | None = Field(
        default=None, ge=AVOID_REPEAT_DAYS_MIN, le=AVOID_REPEAT_DAYS_MAX
    )
    prefer_underused_items: bool | None = None
    variety_level: str | None = Field(default=None, pattern="^(low|moderate|high)$")
    ai_endpoints: list[AIEndpoint] | None = None
    # null clears it (the server's default country is used again).
    shop_country: ShopCountry | None = None


class PreferenceResponse(PreferenceBase):
    # Where cold_threshold and hot_threshold come from: the person's own values, their location's
    # last year of weather, or the built-in defaults (no location, or the lookup failed).
    temperature_source: Literal["own", "location", "default"] = "default"
    ai_endpoints: list[AIEndpointPublic] = Field(default_factory=list)
    shop_country: str | None = None
    excluded_item_ids: list[UUID] = Field(
        default_factory=list, description="Items that must never be suggested in outfits"
    )

    class Config:
        from_attributes = True


WashTypeName = Annotated[str, StringConstraints(min_length=1, max_length=50)]
WashWears = Annotated[int, Field(ge=1, le=MAX_WASH_INTERVAL)]


class WashIntervalsUpdate(BaseModel):
    """The person's own wears before a wash, by category and by type; it replaces the stored
    set. A type's number wins over its category's."""

    categories: dict[str, WashWears] = Field(default_factory=dict, max_length=len(WASH_CATEGORIES))
    types: dict[WashTypeName, WashWears] = Field(default_factory=dict, max_length=200)

    @field_validator("categories")
    @classmethod
    def _known_categories(cls, value: dict[str, int]) -> dict[str, int]:
        unknown = sorted(set(value) - set(WASH_CATEGORIES))
        if unknown:
            raise ValueError(f"Unknown categories: {', '.join(unknown)}")
        return value


class WashType(BaseModel):
    type: str
    # The built-in number; the category's own number, when set, stands in for it.
    default: int
    own: int | None = None
    items: int


class WashCategory(BaseModel):
    # None groups the types outside the built-in vocabulary, which are set one by one.
    category: str | None
    own: int | None = None
    items: int
    types: list[WashType]


class WashSettings(BaseModel):
    """The categories and types in the person's wardrobe, with defaults and their own numbers."""

    categories: list[WashCategory]
