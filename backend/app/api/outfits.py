import logging
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, status
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    computed_field,
    field_validator,
)
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.pagination import PaginationParams
from app.config import get_settings
from app.database import DbSession
from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import (
    FamilyOutfitRating,
    Outfit,
    OutfitItem,
    OutfitSource,
    OutfitStatus,
    TimeOfDay,
    UserFeedback,
)
from app.models.user import User
from app.schemas.outfit import (
    MAX_AUTHORING_TEXT_LENGTH,
    AcceptRequest,
    DismissRequest,
    FeedbackRequest,
    Occasion,
    OutfitAttributeFields,
    stored_occasion_or_default,
)
from app.schemas.text import Vibe
from app.services.ai_service import AIDisabledError
from app.services.external_outfit_service import ExternalOutfitService
from app.services.item_service import ItemService
from app.services.learning_service import LearningService
from app.services.outfit_check_service import OutfitCheck, OutfitCheckService
from app.services.outfit_model import check_hand_built, outfit_issues_of
from app.services.outfit_service import OutfitListFilters, OutfitService, OutfitSort, parse_enum_csv
from app.services.recommendation_service import (
    AIRecommendationError,
    InsufficientWardrobeError,
    RecommendationService,
    warmer_layer_can_come_off,
)
from app.services.studio_service import (
    ItemOwnershipError,
    OutfitNotTemplateError,
    OutfitWornImmutableError,
    StudioService,
    load_full_outfit,
)
from app.services.suggestion_cache import clear_suggestions
from app.services.weather_service import WeatherData
from app.utils.acting import acted_by
from app.utils.auth import get_current_user
from app.utils.clothing import covered_regions
from app.utils.errors import CodedHTTPException, http_error
from app.utils.rate_limit import rate_limit_by_user
from app.utils.scales import RATING_MAX, RATING_MIN
from app.utils.signed_urls import sign_optional
from app.utils.timezone import WornDateInFutureError, get_user_today

logger = logging.getLogger(__name__)

_RATING_RANGE = f"{RATING_MIN}-{RATING_MAX}"
MAX_SEARCH_OCCASIONS = 50


router = APIRouter(prefix="/outfits", tags=["Outfits"])


class WeatherOverrideRequest(BaseModel):
    temperature: float = Field(description="Temperature in Celsius")
    feels_like: float | None = Field(None, description="Feels like temperature")
    condition: str = Field(default="unknown", description="Weather condition")
    precipitation_chance: int = Field(default=0, ge=0, le=100)
    humidity: int = Field(default=50, ge=0, le=100)

    def to_weather(self) -> WeatherData:
        return WeatherData(
            temperature=self.temperature,
            feels_like=self.temperature if self.feels_like is None else self.feels_like,
            humidity=self.humidity,
            precipitation_chance=self.precipitation_chance,
            precipitation_mm=0,
            wind_speed=0,
            condition=self.condition,
            condition_code=0,
            is_day=True,
            uv_index=0,
            timestamp=datetime.utcnow(),
        )


def _default_occasion(user: User) -> str:
    return stored_occasion_or_default(
        user.preferences.default_occasion if user.preferences else None
    )


class SuggestRequest(BaseModel):
    occasion: Occasion | None = None
    time_of_day: TimeOfDay | None = None
    weather_override: WeatherOverrideRequest | None = None
    exclude_items: list[UUID] = Field(default_factory=list, description="Items to exclude")
    include_items: list[UUID] = Field(default_factory=list, description="Items to include")
    vibe: Vibe | None = Field(default=None, description="One sentence on the mood wanted")
    save: bool = Field(
        default=True,
        description="False returns the suggestion without keeping it as an outfit (Studio)",
    )
    target_date: date | None = Field(
        default=None,
        description="The day to dress for, today to six days ahead; uses that day's forecast",
    )


class OutfitItemResponse(BaseModel):
    id: UUID
    type: str
    subtype: str | None = None
    name: str | None = None
    primary_color: str | None = None
    colors: list[str] = []
    image_path: str | None = None
    thumbnail_path: str | None = None
    layer_type: str | None = None
    position: int

    @computed_field
    @property
    def image_url(self) -> str | None:
        return sign_optional(self.image_path)

    @computed_field
    @property
    def thumbnail_url(self) -> str | None:
        return sign_optional(self.thumbnail_path)


class OutfitExtraItemResponse(BaseModel):
    id: UUID
    type: str
    subtype: str | None = None
    name: str | None = None
    primary_color: str | None = None
    colors: list[str] = []
    image_path: str | None = None
    thumbnail_path: str | None = None

    @computed_field
    @property
    def image_url(self) -> str | None:
        return sign_optional(self.image_path)

    @computed_field
    @property
    def thumbnail_url(self) -> str | None:
        return sign_optional(self.thumbnail_path)


class WoreInsteadItem(BaseModel):
    id: UUID
    type: str
    name: str | None = None
    thumbnail_path: str | None = None

    @computed_field
    @property
    def thumbnail_url(self) -> str | None:
        return sign_optional(self.thumbnail_path)


class FeedbackSummary(BaseModel):
    rating: int | None = None
    comment: str | None = None
    worn_at: date | None = None
    actually_worn: bool | None = None
    wore_instead_items: list[WoreInsteadItem] | None = None
    # Who gave it on the owner's behalf (Switch person); None when the owner did.
    given_by_id: UUID | None = None


class FamilyRatingRequest(BaseModel):
    rating: int = Field(ge=RATING_MIN, le=RATING_MAX, description=f"Rating {_RATING_RANGE}")
    comment: str | None = Field(None, max_length=500)


class FamilyRatingResponse(BaseModel):
    id: UUID
    user_id: UUID
    user_display_name: str
    user_avatar_url: str | None = None
    rating: int
    comment: str | None = None
    # Who really gave it, when they had switched to user_id; None when user_id did.
    given_by_id: UUID | None = None
    created_at: datetime


class OutfitWarning(BaseModel):
    """One outfit-rules problem: a code (SUIT_PIECE_ALONE, OUTSIDE_OCCASION, FORMALITY_SPREAD,
    SEASON_MIX, NO_FOOTWEAR) and the raw values the UI translates (type, formality, occasion...)."""

    code: str
    params: dict[str, str] = {}


class OutfitResponse(BaseModel):
    id: UUID
    occasion: str
    vibe: str | None = None
    scheduled_for: date | None = None
    status: str
    # Who answered on the owner's behalf (Switch person); None when the owner did.
    answered_by_id: UUID | None = None
    name: str | None = None
    replaces_outfit_id: UUID | None = None
    cloned_from_outfit_id: UUID | None = None
    source: str
    reasoning: str | None = None
    style_notes: str | None = None
    season: str | None = None
    formality: str | None = None
    palette: list[str] | None = None
    notes: str | None = None
    highlights: list[str] | None = None
    weather: dict | None = None
    items: list[OutfitItemResponse]
    if_cooler: OutfitExtraItemResponse | None = None
    if_warmer: OutfitExtraItemResponse | None = None
    feedback: FeedbackSummary | None = None
    family_ratings: list[FamilyRatingResponse] | None = None
    family_rating_average: float | None = None
    family_rating_count: int | None = None
    is_starter_suggestion: bool = False
    wear_count: int | None = None
    last_worn_at: date | None = None
    # suggestion, saved, worn or replacement; None on rows from before it was recorded.
    kind: str | None = None
    # The day a saved look is put on in the Week view.
    planned_for: date | None = None
    # The matching set (outfit group) this look belongs to.
    group_id: UUID | None = None
    # What the outfit rules say about a hand-built or authored outfit; it is saved regardless.
    # `warnings` is plain English (kept for older clients); `warning_codes` is for the UI.
    warnings: list[str] = []
    warning_codes: list[OutfitWarning] = []
    created_at: datetime


class WornSavedLook(BaseModel):
    worn_on: date
    outfit: OutfitResponse


class OutfitListResponse(BaseModel):
    outfits: list[OutfitResponse]
    total: int
    page: int
    page_size: int
    has_more: bool
    # Saved looks worn in the date range through "Wear today", for the calendar; only with dates.
    worn_saved_looks: list[WornSavedLook] = []


class OutfitWearEntry(BaseModel):
    id: UUID
    worn_on: date
    # Set on a wear recorded as a worn copy of the look (before outfit_wears); its page has it.
    copy_outfit_id: UUID | None = None
    rating: int | None = None
    logged_by_id: UUID | None = None


class OutfitWearsResponse(BaseModel):
    wears: list[OutfitWearEntry]


class BulkOutfitFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    occasion: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    source: str | None = None
    is_lookbook: bool | None = None
    is_replacement: bool | None = None
    has_source_item: bool | None = None
    worn: bool | None = None
    not_worn: bool | None = None
    item_type: str | None = None
    search: str | None = None
    occasions: Annotated[list[str] | None, Field(max_length=MAX_SEARCH_OCCASIONS)] = None
    cloned_from_outfit_id: UUID | None = None
    item_id: UUID | None = None
    is_pairing: bool | None = None

    @field_validator("status", "source")
    @classmethod
    def _every_value_is_known(cls, value: str | None, info: ValidationInfo) -> str | None:
        enum_type = OutfitStatus if info.field_name == "status" else OutfitSource
        if value is not None:
            _, unknown = parse_enum_csv(value, enum_type)
            if unknown:
                raise ValueError(f"Unknown {info.field_name}: {', '.join(unknown)}")
        return value


class BulkDeleteOutfitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Explicit selection
    outfit_ids: list[UUID] | None = None

    # Select all with exceptions
    select_all: bool = False
    excluded_ids: list[UUID] | None = None
    filters: BulkOutfitFilters | None = None

    # Cursor into a select_all walk; see BulkSelectionRequest in schemas/item.py
    # for why a capped select_all is resumed rather than rejected.
    after_id: UUID | None = None

    def model_post_init(self, __context):
        if not self.select_all and not self.outfit_ids:
            raise ValueError("Either outfit_ids or select_all=True must be provided")
        if self.select_all and self.outfit_ids:
            raise ValueError("Cannot use both outfit_ids and select_all")


class BulkDeleteOutfitsResponse(BaseModel):
    deleted: int
    failed: int
    errors: list[str] = Field(default_factory=list)
    next_cursor: UUID | None = None
    has_more: bool = False


class FeedbackResponse(BaseModel):
    id: UUID
    outfit_id: UUID
    accepted: bool | None = None
    rating: int | None = None
    comfort_rating: int | None = None
    style_rating: int | None = None
    comment: str | None = None
    worn_at: date | None = None
    worn_with_modifications: bool = False
    modification_notes: str | None = None
    actually_worn: bool | None = None
    wore_instead_items: list[UUID] | None = None
    given_by_id: UUID | None = None
    created_at: datetime


def feedback_to_response(feedback: UserFeedback) -> FeedbackResponse:
    return FeedbackResponse(
        id=feedback.id,
        outfit_id=feedback.outfit_id,
        accepted=feedback.accepted,
        rating=feedback.rating,
        comfort_rating=feedback.comfort_rating,
        style_rating=feedback.style_rating,
        comment=feedback.comment,
        worn_at=feedback.worn_at,
        worn_with_modifications=feedback.worn_with_modifications,
        modification_notes=feedback.modification_notes,
        actually_worn=feedback.actually_worn,
        wore_instead_items=[UUID(item_id) for item_id in (feedback.wore_instead_items or [])],
        given_by_id=feedback.given_by_id,
        created_at=feedback.created_at,
    )


async def fetch_wore_instead_items_map(
    db: AsyncSession, outfits: list[Outfit], user_id: UUID | None = None
) -> dict[str, list[WoreInsteadItem]]:
    all_item_ids: set[UUID] = set()
    outfit_to_item_ids: dict[str, list[str]] = {}

    for outfit in outfits:
        if outfit.feedback and outfit.feedback.wore_instead_items:
            item_ids: list[str] = []
            for item_data in outfit.feedback.wore_instead_items:
                try:
                    if isinstance(item_data, dict):
                        item_id = item_data.get("item_id", "")
                    else:
                        item_id = str(item_data)
                    if item_id:
                        item_ids.append(item_id)
                        all_item_ids.add(UUID(item_id))
                except (ValueError, TypeError, KeyError):
                    continue
            outfit_to_item_ids[str(outfit.id)] = item_ids

    if not all_item_ids:
        return {}

    query = select(ClothingItem).where(ClothingItem.id.in_(all_item_ids))
    if user_id is not None:
        query = query.where(ClothingItem.user_id == user_id)
    result = await db.execute(query)
    items_by_id = {str(item.id): item for item in result.scalars().all()}

    wore_instead_map: dict[str, list[WoreInsteadItem]] = {}
    for outfit_id, item_ids in outfit_to_item_ids.items():
        wore_items = []
        for item_id in item_ids:
            if item_id in items_by_id:
                item = items_by_id[item_id]
                wore_items.append(
                    WoreInsteadItem(
                        id=item.id,
                        type=item.type,
                        name=item.name,
                        thumbnail_path=item.thumbnail_path,
                    )
                )
        if wore_items:
            wore_instead_map[outfit_id] = wore_items

    return wore_instead_map


def _extra_item_response(item: ClothingItem | None) -> OutfitExtraItemResponse | None:
    if item is None:
        return None
    return OutfitExtraItemResponse(
        id=item.id,
        type=item.type,
        subtype=item.subtype,
        name=item.name,
        primary_color=item.primary_color,
        colors=item.colors or [],
        image_path=item.image_path,
        thumbnail_path=item.thumbnail_path,
    )


def _extra_is_available(item: ClothingItem) -> bool:
    return item.status == ItemStatus.ready and not item.is_archived


# Stand-ins for the wardrobe's pieces: the response has no candidate pool to ask which regions
# the wardrobe can dress, so an outfit is held to covering the upper and lower body, and the
# feet when it has shoes now.
_REGION_STAND_INS = {"upper": "t-shirt", "lower": "jeans", "feet": "sneakers"}


def _completeness_type_map(outfit: Outfit) -> dict[UUID, str]:
    type_map = {
        outfit_item.item_id: (outfit_item.item.type or "").lower() for outfit_item in outfit.items
    }
    worn = covered_regions(list(type_map), type_map)
    for region, item_type in _REGION_STAND_INS.items():
        if region != "feet" or "feet" in worn:
            type_map[uuid4()] = item_type
    return type_map


def outfit_to_response(
    outfit: Outfit,
    wore_instead_items_map: dict[str, list[WoreInsteadItem]] | None = None,
    is_starter_suggestion: bool = False,
) -> OutfitResponse:
    items = []
    for outfit_item in sorted(outfit.items, key=lambda x: x.position):
        item = outfit_item.item
        items.append(
            OutfitItemResponse(
                id=item.id,
                type=item.type,
                subtype=item.subtype,
                name=item.name,
                primary_color=item.primary_color,
                colors=item.colors or [],
                image_path=item.image_path,
                thumbnail_path=item.thumbnail_path,
                layer_type=outfit_item.layer_type,
                position=outfit_item.position,
            )
        )

    # The outfit's items can change after the AI named its extras (studio edits), so an extra
    # that no longer fits is hidden rather than shown wrongly.
    # Likewise an extra archived or not ready since, and a warmer layer the outfit now needs.
    outfit_item_ids = [outfit_item.item_id for outfit_item in outfit.items]
    if_cooler = outfit.if_cooler_item
    if if_cooler is not None and (
        if_cooler.id in outfit_item_ids or not _extra_is_available(if_cooler)
    ):
        if_cooler = None
    if_warmer = outfit.if_warmer_item
    if if_warmer is not None:
        type_map = _completeness_type_map(outfit)
        if not _extra_is_available(if_warmer) or not warmer_layer_can_come_off(
            if_warmer.id, outfit_item_ids, type_map
        ):
            if_warmer = None

    feedback_summary = None
    if outfit.feedback:
        wore_instead = None
        if wore_instead_items_map and str(outfit.id) in wore_instead_items_map:
            wore_instead = wore_instead_items_map[str(outfit.id)]
        feedback_summary = FeedbackSummary(
            rating=outfit.feedback.rating,
            comment=outfit.feedback.comment,
            worn_at=outfit.feedback.worn_at,
            actually_worn=outfit.feedback.actually_worn,
            wore_instead_items=wore_instead,
            given_by_id=outfit.feedback.given_by_id,
        )

    highlights = None
    if outfit.ai_raw_response and isinstance(outfit.ai_raw_response, dict):
        raw_highlights = outfit.ai_raw_response.get("highlights")
        if raw_highlights and isinstance(raw_highlights, list):
            highlights = raw_highlights

    family_ratings_list = None
    family_rating_average = None
    family_rating_count = None
    if hasattr(outfit, "family_ratings") and outfit.family_ratings:
        family_ratings_list = [
            FamilyRatingResponse(
                id=r.id,
                user_id=r.user_id,
                user_display_name=(r.user.display_name or r.user.email) if r.user else "Unknown",
                user_avatar_url=r.user.avatar_url if r.user else None,
                rating=r.rating,
                comment=r.comment,
                given_by_id=r.given_by_id,
                created_at=r.created_at,
            )
            for r in outfit.family_ratings
        ]
        family_rating_count = len(outfit.family_ratings)
        if family_rating_count > 0:
            family_rating_average = (
                sum(r.rating for r in outfit.family_ratings) / family_rating_count
            )

    return OutfitResponse(
        id=outfit.id,
        occasion=outfit.occasion,
        vibe=outfit.vibe,
        scheduled_for=outfit.scheduled_for,
        status=outfit.status.value,
        answered_by_id=outfit.answered_by_id,
        name=outfit.name,
        replaces_outfit_id=outfit.replaces_outfit_id,
        cloned_from_outfit_id=outfit.cloned_from_outfit_id,
        source=outfit.source.value,
        kind=outfit.kind,
        planned_for=outfit.planned_for,
        group_id=outfit.group_id,
        reasoning=outfit.reasoning,
        style_notes=outfit.style_notes,
        season=outfit.season,
        formality=outfit.formality,
        palette=outfit.palette,
        notes=outfit.notes,
        highlights=highlights,
        weather=outfit.weather_data,
        items=items,
        if_cooler=_extra_item_response(if_cooler),
        if_warmer=_extra_item_response(if_warmer),
        feedback=feedback_summary,
        family_ratings=family_ratings_list,
        family_rating_average=family_rating_average,
        family_rating_count=family_rating_count,
        is_starter_suggestion=is_starter_suggestion,
        created_at=outfit.created_at,
    )


async def _with_warnings(db, outfit: Outfit) -> OutfitResponse:
    """The response with what the outfit rules say about it, as English and as codes."""
    issues = await outfit_issues_of(db, outfit)
    return outfit_to_response(outfit).model_copy(
        update={
            "warnings": [issue.sentence for issue in issues],
            "warning_codes": [OutfitWarning(code=i.code, params=i.params) for i in issues],
        }
    )


# How far ahead Suggest dresses for: the Week view's seven days.
PLAN_DAYS = 7


def _plan_day(user: User, day: date | None) -> date | None:
    """A day in the Week view (today to six days ahead), or None for today."""
    if day is None:
        return None
    offset = (day - get_user_today(user)).days
    if not 0 <= offset < PLAN_DAYS:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "PLAN_DATE_OUT_OF_RANGE",
            "Pick a day from today to six days ahead",
        )
    return day


@router.post("/suggest", response_model=OutfitResponse)
async def suggest_outfit(
    request: SuggestRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    await rate_limit_by_user(str(current_user.id), "suggest", max_requests=10, window_seconds=60)
    weather_override = request.weather_override.to_weather() if request.weather_override else None

    service = RecommendationService(db)

    occasion = request.occasion or _default_occasion(current_user)
    target_date = _plan_day(current_user, request.target_date)

    try:
        outfit = await service.generate_recommendation(
            user=current_user,
            occasion=occasion,
            weather_override=weather_override,
            exclude_items=request.exclude_items,
            include_items=request.include_items,
            time_of_day=request.time_of_day,
            vibe=request.vibe,
            scheduled_date=target_date,
        )
    except InsufficientWardrobeError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INSUFFICIENT_WARDROBE") from e
    except AIDisabledError:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "AI_SUGGESTIONS_DISABLED",
            "Internal AI is disabled; outfit suggestions are deferred to an external agent.",
        ) from None
    except AIRecommendationError as e:
        logger.error(f"AI recommendation error: {e}")
        raise http_error(status.HTTP_503_SERVICE_UNAVAILABLE, e, "AI_SERVICE_UNAVAILABLE") from e
    except ValueError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INVALID_INPUT") from e

    item_service = ItemService(db)
    total_items = await item_service.get_ready_item_count(current_user.id)
    is_starter = total_items <= 5

    wore_instead_map = await fetch_wore_instead_items_map(db, [outfit], user_id=current_user.id)
    response = outfit_to_response(outfit, wore_instead_map, is_starter_suggestion=is_starter)
    if not request.save:
        await db.delete(outfit)
        await db.commit()
    return response


@router.post("/suggest-options", response_model=list[OutfitResponse])
async def suggest_outfit_options(
    request: SuggestRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[OutfitResponse]:
    await rate_limit_by_user(str(current_user.id), "suggest", max_requests=10, window_seconds=60)
    weather_override = request.weather_override.to_weather() if request.weather_override else None

    service = RecommendationService(db)

    occasion = request.occasion or _default_occasion(current_user)
    target_date = _plan_day(current_user, request.target_date)

    try:
        outfits = await service.generate_recommendations(
            user=current_user,
            occasion=occasion,
            weather_override=weather_override,
            exclude_items=request.exclude_items,
            include_items=request.include_items,
            time_of_day=request.time_of_day,
            vibe=request.vibe,
            count=3,
            scheduled_date=target_date,
        )
    except InsufficientWardrobeError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INSUFFICIENT_WARDROBE") from e
    except AIDisabledError:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "AI_SUGGESTIONS_DISABLED",
            "Internal AI is disabled; outfit suggestions are deferred to an external agent.",
        ) from None
    except AIRecommendationError as e:
        logger.error(f"AI recommendation error: {e}")
        raise http_error(status.HTTP_503_SERVICE_UNAVAILABLE, e, "AI_SERVICE_UNAVAILABLE") from e
    except ValueError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INVALID_INPUT") from e

    item_service = ItemService(db)
    total_items = await item_service.get_ready_item_count(current_user.id)
    is_starter = total_items <= 5

    wore_instead_map = await fetch_wore_instead_items_map(db, outfits, user_id=current_user.id)
    return [
        outfit_to_response(outfit, wore_instead_map, is_starter_suggestion=is_starter)
        for outfit in outfits
    ]


class SuggestionCreateRequest(OutfitAttributeFields):
    model_config = ConfigDict(extra="forbid")

    items: list[UUID] = Field(min_length=1, max_length=20)
    occasion: Occasion
    name: Annotated[str | None, Field(max_length=100)] = None
    scheduled_for: date | None = Field(
        default=None, description="Defaults to the user's current date"
    )
    reasoning: Annotated[str | None, Field(max_length=MAX_AUTHORING_TEXT_LENGTH)] = None
    style_notes: Annotated[str | None, Field(max_length=MAX_AUTHORING_TEXT_LENGTH)] = None
    vibe: Vibe | None = None


@router.post("/suggestions", response_model=OutfitResponse, status_code=status.HTTP_201_CREATED)
async def create_external_suggestion(
    request: SuggestionCreateRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    """Persist an externally-authored suggestion; available regardless of the AI flags."""
    await rate_limit_by_user(
        str(current_user.id), "external_suggestion", max_requests=20, window_seconds=60
    )

    service = ExternalOutfitService(db)
    try:
        outfit = await service.create_suggestion(
            user=current_user,
            item_ids=request.items,
            occasion=request.occasion,
            name=request.name,
            scheduled_for=request.scheduled_for,
            reasoning=request.reasoning,
            style_notes=request.style_notes,
            season=request.season,
            formality=request.formality,
            palette=request.palette,
            notes=request.notes,
            vibe=request.vibe,
        )
    except ItemOwnershipError:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "OUTFIT_ITEM_OWNERSHIP",
            "One or more items do not belong to you",
        ) from None

    await db.commit()
    # No learning pass here, unlike the studio path: that one synthesizes accepted feedback, while
    # an authored suggestion lands pending and unrated, so process_feedback would return early.
    # Learning fires when the user actually accepts or rates it.
    await clear_suggestions(current_user.id, request.occasion)

    full = await service.get_full_outfit(outfit.id)
    return await _with_warnings(db, full)


@router.get("", response_model=OutfitListResponse)
async def list_outfits(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    pagination: Annotated[PaginationParams, Depends()],
    status_filter: str | None = Query(None, alias="status"),
    occasion: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    family_member_id: UUID | None = Query(None, description="View a family member's outfits"),
    source: str | None = Query(None, description="Comma-separated source enum filter"),
    is_lookbook: bool | None = Query(None, description="true for templates only"),
    is_replacement: bool | None = Query(None),
    has_source_item: bool | None = Query(None),
    worn: bool | None = Query(None, description="true for outfits with a wear date"),
    not_worn: bool | None = Query(
        None, description="true for outfits never worn, counting wears made from a template"
    ),
    item_type: str | None = Query(None),
    source_type: str | None = Query(
        None, description="Legacy alias for item_type used by /pairings"
    ),
    search: str | None = Query(None, max_length=50),
    occasions: str | None = Query(
        None, max_length=500, description="Comma-separated occasion keys the search also matches"
    ),
    cloned_from_outfit_id: UUID | None = Query(
        None, description="Filter to wear instances of a specific template"
    ),
    item_id: UUID | None = Query(None, description="Outfits that contain this item"),
    is_pairing: bool | None = Query(None, description="true for pairings only, false to omit them"),
    sort_by: OutfitSort | None = Query(
        None, description="Wear-based order; the default is newest first"
    ),
) -> OutfitListResponse:
    service = OutfitService(db)

    target_user_id = current_user.id
    if family_member_id:
        target_user_id = await service.verify_family_access(current_user, family_member_id)

    filters = OutfitListFilters(
        user_id=target_user_id,
        status=status_filter,
        occasion=occasion,
        date_from=date_from,
        date_to=date_to,
        source=source,
        is_lookbook=is_lookbook,
        is_replacement=is_replacement,
        has_source_item=has_source_item,
        worn=worn,
        not_worn=not_worn,
        sort_by=sort_by,
        item_type=item_type or source_type,
        family_member_view=family_member_id is not None,
        search=search,
        occasions=[key.strip() for key in occasions.split(",") if key.strip()]
        if occasions
        else None,
        cloned_from_outfit_id=cloned_from_outfit_id,
        item_id=item_id,
        is_pairing=is_pairing,
    )

    outfits, total = await service.list_with_filters(filters, pagination.page, pagination.page_size)

    wore_instead_map = await fetch_wore_instead_items_map(db, outfits, user_id=current_user.id)

    wear_stats = await service.get_wear_stats(o.id for o in outfits)

    outfit_responses = [
        outfit_to_response(o, wore_instead_map).model_copy(
            update={
                "wear_count": wear_stats[o.id].count,
                "last_worn_at": wear_stats[o.id].last_worn_at,
            }
        )
        for o in outfits
    ]

    worn_saved_looks = []
    if (date_from or date_to) and not status_filter:
        worn_saved_looks = [
            WornSavedLook(worn_on=worn_on, outfit=outfit_to_response(look))
            for worn_on, look in await service.worn_saved_looks(target_user_id, date_from, date_to)
            if not occasion or look.occasion == occasion
        ]

    return OutfitListResponse(
        outfits=outfit_responses,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        has_more=pagination.has_more(total),
        worn_saved_looks=worn_saved_looks,
    )


@router.post("/bulk/delete", response_model=BulkDeleteOutfitsResponse)
async def bulk_delete_outfits(
    request: BulkDeleteOutfitsRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> BulkDeleteOutfitsResponse:
    service = OutfitService(db)
    deleted = 0
    failed = 0
    errors: list[str] = []
    limit = get_settings().max_bulk_action_count
    next_cursor: UUID | None = None
    has_more = False

    if request.select_all:
        list_filters = OutfitListFilters(
            user_id=current_user.id,
            **(request.filters or BulkOutfitFilters()).model_dump(),
        )
        outfit_ids = await service.get_ids_by_filter(
            list_filters,
            excluded_ids=list(request.excluded_ids) if request.excluded_ids else None,
            after_id=request.after_id,
            limit=limit + 1,
        )
        has_more = len(outfit_ids) > limit
        outfit_ids = outfit_ids[:limit]
        next_cursor = outfit_ids[-1] if has_more and outfit_ids else None
        logger.info(f"Bulk delete select_all: {len(outfit_ids)} outfits, has_more={has_more}")
    else:
        outfit_ids = request.outfit_ids or []
        if len(outfit_ids) > limit:
            raise CodedHTTPException(
                status.HTTP_400_BAD_REQUEST,
                "BULK_ACTION_LIMIT_EXCEEDED",
                f"Maximum {limit} outfits per bulk action",
                {"limit": limit},
            )

    for outfit_id in outfit_ids:
        try:
            result = await db.execute(
                select(Outfit).where(
                    and_(Outfit.id == outfit_id, Outfit.user_id == current_user.id)
                )
            )
            outfit = result.scalar_one_or_none()
            if not outfit:
                errors.append(f"Outfit {outfit_id} not found or not owned by user")
                failed += 1
                continue

            await db.delete(outfit)
            deleted += 1
        except Exception as e:
            logger.error(f"Failed to delete outfit {outfit_id}: {e}")
            errors.append(f"Failed to delete outfit {outfit_id}")
            failed += 1

    await db.commit()

    return BulkDeleteOutfitsResponse(
        deleted=deleted,
        failed=failed,
        errors=errors,
        next_cursor=next_cursor,
        has_more=has_more,
    )


class WeekOutfit(BaseModel):
    # suggestion (to answer), planned or worn
    part: str
    outfit: OutfitResponse


class WeekDay(BaseModel):
    day: date
    scheduled_occasions: list[str]
    outfits: list[WeekOutfit]


class WeekResponse(BaseModel):
    days: list[WeekDay]


@router.get("/week", response_model=WeekResponse)
async def get_week(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WeekResponse:
    """Seven days from the person's today: each day's outfits and its scheduled occasions."""
    days = await OutfitService(db).week(current_user.id, get_user_today(current_user), PLAN_DAYS)
    return WeekResponse(
        days=[
            WeekDay(
                day=day["date"],
                scheduled_occasions=day["scheduled_occasions"],
                outfits=[
                    WeekOutfit(part=part, outfit=outfit_to_response(outfit))
                    for part, outfit in day["outfits"]
                ],
            )
            for day in days
        ]
    )


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: date


async def _own_saved_look(db, user: User, outfit_id: UUID) -> Outfit:
    outfit = await db.scalar(
        select(Outfit).where(Outfit.id == outfit_id, Outfit.user_id == user.id)
    )
    if outfit is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")
    if outfit.scheduled_for is not None:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "OUTFIT_NOT_TEMPLATE",
            "Only a saved look can be put on a day",
        )
    return outfit


@router.post("/{outfit_id}/plan", response_model=OutfitResponse)
async def plan_saved_look(
    outfit_id: UUID,
    request: PlanRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    """Put a saved look on a day of the Week view; planning it again moves it."""
    outfit = await _own_saved_look(db, current_user, outfit_id)
    outfit.planned_for = _plan_day(current_user, request.day)
    await db.commit()
    return outfit_to_response(await load_full_outfit(db, outfit_id))


@router.delete("/{outfit_id}/plan", response_model=OutfitResponse)
async def unplan_saved_look(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    outfit = await _own_saved_look(db, current_user, outfit_id)
    outfit.planned_for = None
    await db.commit()
    return outfit_to_response(await load_full_outfit(db, outfit_id))


@router.get("/{outfit_id}", response_model=OutfitResponse)
async def get_outfit(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    query = (
        select(Outfit)
        .where(and_(Outfit.id == outfit_id, Outfit.user_id == current_user.id))
        .options(
            selectinload(Outfit.items).selectinload(OutfitItem.item),
            selectinload(Outfit.feedback),
            selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
        )
    )

    result = await db.execute(query)
    outfit = result.scalar_one_or_none()

    if not outfit:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")

    return outfit_to_response(
        outfit, await fetch_wore_instead_items_map(db, [outfit], user_id=current_user.id)
    )


@router.post("/{outfit_id}/accept", response_model=OutfitResponse)
async def accept_outfit(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    body: AcceptRequest | None = None,
) -> OutfitResponse:
    outfit = await OutfitService(db).answer(
        current_user, outfit_id, (body or AcceptRequest()).feedback()
    )
    return outfit_to_response(
        outfit, await fetch_wore_instead_items_map(db, [outfit], user_id=current_user.id)
    )


@router.post("/{outfit_id}/reject", response_model=OutfitResponse)
async def reject_outfit(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    body: DismissRequest | None = None,
) -> OutfitResponse:
    outfit = await OutfitService(db).answer(
        current_user, outfit_id, (body or DismissRequest()).feedback()
    )
    await clear_suggestions(current_user.id, outfit.occasion)
    return outfit_to_response(
        outfit, await fetch_wore_instead_items_map(db, [outfit], user_id=current_user.id)
    )


@router.post("/{outfit_id}/skip", response_model=OutfitResponse)
async def skip_outfit(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    service = OutfitService(db)
    outfit = await service.set_status(outfit_id, current_user.id, OutfitStatus.skipped)
    await clear_suggestions(current_user.id, outfit.occasion)
    return outfit_to_response(
        outfit, await fetch_wore_instead_items_map(db, [outfit], user_id=current_user.id)
    )


@router.delete("/{outfit_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_outfit(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    query = select(Outfit).where(and_(Outfit.id == outfit_id, Outfit.user_id == current_user.id))

    result = await db.execute(query)
    outfit = result.scalar_one_or_none()

    if not outfit:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")

    await db.delete(outfit)
    await db.commit()


@router.post("/{outfit_id}/feedback", response_model=FeedbackResponse)
async def submit_feedback(
    outfit_id: UUID,
    request: FeedbackRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> FeedbackResponse:
    query = (
        select(Outfit)
        .where(and_(Outfit.id == outfit_id, Outfit.user_id == current_user.id))
        .options(
            selectinload(Outfit.feedback), selectinload(Outfit.items).selectinload(OutfitItem.item)
        )
        .with_for_update(of=Outfit)
    )

    result = await db.execute(query)
    outfit = result.scalar_one_or_none()

    if not outfit:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")

    try:
        feedback, replacement = await OutfitService(db).apply_feedback(
            current_user, outfit, request
        )
    except ItemOwnershipError:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "OUTFIT_ITEM_OWNERSHIP",
            "One or more items do not belong to you",
        ) from None
    except WornDateInFutureError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "WORN_DATE_IN_FUTURE") from None

    await db.commit()
    await db.refresh(feedback)

    await _run_learning_safely(db, outfit_id, current_user.id)
    if replacement is not None:
        await _run_learning_safely(db, replacement.id, current_user.id)

    return feedback_to_response(feedback)


@router.get("/{outfit_id}/feedback", response_model=FeedbackResponse)
async def get_feedback(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> FeedbackResponse:
    query = (
        select(Outfit)
        .where(and_(Outfit.id == outfit_id, Outfit.user_id == current_user.id))
        .options(selectinload(Outfit.feedback))
    )

    result = await db.execute(query)
    outfit = result.scalar_one_or_none()

    if not outfit:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")

    if not outfit.feedback:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "FEEDBACK_NOT_FOUND", "No feedback found for this outfit"
        )

    return feedback_to_response(outfit.feedback)


@router.post("/{outfit_id}/family-rating", response_model=FamilyRatingResponse)
async def submit_family_rating(
    outfit_id: UUID,
    request: FamilyRatingRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> FamilyRatingResponse:
    result = await db.execute(select(Outfit).where(Outfit.id == outfit_id))
    outfit = result.scalar_one_or_none()

    if not outfit:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")

    if outfit.scheduled_for is None:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST, "OUTFIT_IS_TEMPLATE", "Cannot rate a lookbook template"
        )

    if outfit.user_id == current_user.id:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST, "CANNOT_RATE_OWN_OUTFIT", "Cannot rate your own outfit"
        )

    if not current_user.family_id or not outfit.user_id:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "NOT_IN_FAMILY",
            "You must be in the same family to rate outfits",
        )

    owner_result = await db.execute(
        select(User).where(User.id == outfit.user_id, User.is_active == True)  # noqa: E712
    )
    owner = owner_result.scalar_one_or_none()
    if not owner or owner.family_id != current_user.family_id:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "NOT_IN_FAMILY",
            "You must be in the same family to rate outfits",
        )

    existing = await db.execute(
        select(FamilyOutfitRating).where(
            and_(
                FamilyOutfitRating.outfit_id == outfit_id,
                FamilyOutfitRating.user_id == current_user.id,
            )
        )
    )
    rating = existing.scalar_one_or_none()

    if rating:
        rating.rating = request.rating
        rating.comment = request.comment
    else:
        rating = FamilyOutfitRating(
            outfit_id=outfit_id,
            user_id=current_user.id,
            rating=request.rating,
            comment=request.comment,
        )
        db.add(rating)
    rating.given_by_id = acted_by(db)

    await db.flush()
    await db.refresh(rating)

    return FamilyRatingResponse(
        id=rating.id,
        user_id=rating.user_id,
        user_display_name=current_user.display_name or current_user.email,
        user_avatar_url=current_user.avatar_url,
        rating=rating.rating,
        comment=rating.comment,
        given_by_id=rating.given_by_id,
        created_at=rating.created_at,
    )


@router.get("/{outfit_id}/family-ratings", response_model=list[FamilyRatingResponse])
async def get_family_ratings(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[FamilyRatingResponse]:
    result = await db.execute(select(Outfit).where(Outfit.id == outfit_id))
    outfit = result.scalar_one_or_none()

    if not outfit:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")

    if outfit.user_id != current_user.id:
        if not current_user.family_id:
            raise CodedHTTPException(status.HTTP_403_FORBIDDEN, "ACCESS_DENIED", "Access denied")
        owner_result = await db.execute(
            select(User).where(User.id == outfit.user_id, User.is_active == True)  # noqa: E712
        )
        owner = owner_result.scalar_one_or_none()
        if not owner or owner.family_id != current_user.family_id:
            raise CodedHTTPException(status.HTTP_403_FORBIDDEN, "ACCESS_DENIED", "Access denied")

    ratings_result = await db.execute(
        select(FamilyOutfitRating)
        .where(FamilyOutfitRating.outfit_id == outfit_id)
        .options(selectinload(FamilyOutfitRating.user))
        .order_by(FamilyOutfitRating.created_at.desc())
    )
    ratings = list(ratings_result.scalars().all())

    return [
        FamilyRatingResponse(
            id=r.id,
            user_id=r.user_id,
            user_display_name=r.user.display_name or r.user.email,
            user_avatar_url=r.user.avatar_url,
            rating=r.rating,
            comment=r.comment,
            given_by_id=r.given_by_id,
            created_at=r.created_at,
        )
        for r in ratings
    ]


def _check_studio_kill_switch() -> None:
    if get_settings().studio_disabled:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "STUDIO_UNAVAILABLE",
            "Studio is temporarily unavailable. AI features still work.",
        )


class StudioCreateRequest(OutfitAttributeFields):
    model_config = ConfigDict(extra="forbid")

    items: list[UUID] = Field(min_length=1, max_length=20)
    occasion: Occasion
    name: Annotated[str | None, Field(max_length=100)] = None
    scheduled_for: date | None = None
    mark_worn: bool = False
    source_item_id: UUID | None = None


class WoreInsteadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[UUID] = Field(min_length=1, max_length=20)
    rating: Annotated[int | None, Field(ge=RATING_MIN, le=RATING_MAX)] = None
    comment: Annotated[str | None, Field(max_length=1000)] = None
    scheduled_for: date | None = None


class CloneToLookbookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)


class WearTodayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_for: date | None = None


class PatchOutfitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str | None, Field(max_length=100)] = None
    items: Annotated[list[UUID] | None, Field(min_length=1, max_length=20)] = None
    # An empty string clears the notes; leaving the field out keeps them.
    notes: Annotated[str | None, Field(max_length=MAX_AUTHORING_TEXT_LENGTH)] = None


async def _run_learning_safely(db: AsyncSession, outfit_id: UUID, user_id: UUID) -> None:
    try:
        await LearningService(db).process_feedback(outfit_id, user_id)
    except Exception as e:
        logger.exception("learning process_feedback failed for outfit %s: %s", outfit_id, e)


@router.post("/studio", response_model=OutfitResponse, status_code=status.HTTP_201_CREATED)
async def create_studio_outfit(
    request: StudioCreateRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    _check_studio_kill_switch()
    await rate_limit_by_user(
        str(current_user.id), "studio_create", max_requests=20, window_seconds=60
    )

    service = StudioService(db)
    try:
        outfit = await service.create_from_scratch(
            user=current_user,
            item_ids=request.items,
            occasion=request.occasion,
            name=request.name,
            scheduled_for=request.scheduled_for,
            mark_worn=request.mark_worn,
            source_item_id=request.source_item_id,
            season=request.season,
            formality=request.formality,
            palette=request.palette,
            notes=request.notes,
        )
    except ItemOwnershipError:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "OUTFIT_ITEM_OWNERSHIP",
            "One or more items do not belong to you",
        ) from None
    except WornDateInFutureError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "WORN_DATE_IN_FUTURE") from None

    await db.commit()
    await _run_learning_safely(db, outfit.id, current_user.id)
    await clear_suggestions(current_user.id, outfit.occasion)

    full = await service.get_full_outfit(outfit.id)
    return await _with_warnings(db, full)


class OutfitCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[UUID] = Field(min_length=1, max_length=20)
    destination: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)
    ]
    occasion: Occasion


class OutfitCheckItem(BaseModel):
    id: UUID
    type: str
    name: str | None = None
    primary_color: str | None = None
    image_url: str | None = None
    thumbnail_url: str | None = None

    @classmethod
    def of(cls, item: ClothingItem | None) -> "OutfitCheckItem | None":
        if item is None:
            return None
        return cls(
            id=item.id,
            type=item.type,
            name=item.name,
            primary_color=item.primary_color,
            image_url=sign_optional(item.image_path),
            thumbnail_url=sign_optional(item.thumbnail_path, item.image_path),
        )


class OutfitCheckSuggestion(BaseModel):
    action: Literal["replace", "add", "remove", "styling_tip"]
    title: str
    description: str
    reason: str
    target_item_id: UUID | None = None
    replacement_item: OutfitCheckItem | None = None


class OutfitCheckResponse(BaseModel):
    rating: int = Field(ge=1, le=10)
    verdict: str
    opinion: str
    strengths: list[str]
    improvements: list[str]
    suggestions: list[OutfitCheckSuggestion]

    @classmethod
    def of(cls, check: OutfitCheck) -> "OutfitCheckResponse":
        return cls(
            rating=check.rating,
            verdict=check.verdict,
            opinion=check.opinion,
            strengths=check.strengths,
            improvements=check.improvements,
            suggestions=[
                OutfitCheckSuggestion(
                    action=s.action,
                    title=s.title,
                    description=s.description,
                    reason=s.reason,
                    target_item_id=s.target.id if s.target else None,
                    replacement_item=OutfitCheckItem.of(s.replacement),
                )
                for s in check.suggestions
            ],
        )


class RulesCheckRequest(BaseModel):
    items: list[UUID] = Field(min_length=1, max_length=20)
    occasion: Occasion


class RulesCheckResponse(BaseModel):
    warnings: list[OutfitWarning]


@router.post("/rules-check", response_model=RulesCheckResponse)
async def rules_check(
    request: RulesCheckRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> RulesCheckResponse:
    """The outfit rules on an outfit before it is saved (Studio shows them as warnings).
    Items that are not the person's own, or deleted, are left out."""
    rows = (
        await db.scalars(
            select(ClothingItem).where(
                ClothingItem.id.in_(request.items), ClothingItem.user_id == current_user.id
            )
        )
    ).all()
    by_id = {item.id: item for item in rows}
    items = [by_id[i] for i in request.items if i in by_id]
    if not items:
        return RulesCheckResponse(warnings=[])
    check = await check_hand_built(db, current_user.id, items, request.occasion)
    return RulesCheckResponse(
        warnings=[OutfitWarning(code=i.code, params=i.params) for i in check.issues]
    )


@router.post("/check", response_model=OutfitCheckResponse)
async def check_outfit(
    request: OutfitCheckRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitCheckResponse:
    """Have the AI stylist review a studio outfit for where the user is going."""
    _check_studio_kill_switch()
    await rate_limit_by_user(
        str(current_user.id), "outfit_check", max_requests=10, window_seconds=60
    )
    try:
        check = await OutfitCheckService(db).check(
            current_user, request.items, request.destination, request.occasion
        )
    except AIDisabledError:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "AI_STYLIST_DISABLED",
            "Internal AI is disabled, so outfits cannot be checked.",
        ) from None
    except ItemOwnershipError:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "OUTFIT_ITEM_OWNERSHIP",
            "One or more items do not belong to you",
        ) from None
    except RuntimeError as e:
        # OutfitCheckError and the AI client's coded errors carry their own code.
        logger.warning("outfit check failed: %s", e)
        raise http_error(status.HTTP_503_SERVICE_UNAVAILABLE, e, "AI_SERVICE_UNAVAILABLE") from e
    return OutfitCheckResponse.of(check)


@router.post("/{outfit_id}/wore-instead", response_model=OutfitResponse)
async def create_wore_instead_outfit(
    outfit_id: UUID,
    request: WoreInsteadRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    _check_studio_kill_switch()
    await rate_limit_by_user(
        str(current_user.id), "wore_instead", max_requests=10, window_seconds=60
    )

    service = StudioService(db)
    try:
        replacement = await service.create_wore_instead(
            user=current_user,
            original_outfit_id=outfit_id,
            item_ids=request.items,
            rating=request.rating,
            comment=request.comment,
            scheduled_for=request.scheduled_for,
        )
    except LookupError:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found"
        ) from None
    except ItemOwnershipError:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "OUTFIT_ITEM_OWNERSHIP",
            "One or more items do not belong to you",
        ) from None
    except WornDateInFutureError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "WORN_DATE_IN_FUTURE") from None

    await db.commit()
    await _run_learning_safely(db, replacement.id, current_user.id)
    await clear_suggestions(current_user.id, replacement.occasion)

    full = await service.get_full_outfit(replacement.id)
    return outfit_to_response(full)


@router.post("/{outfit_id}/clone-to-lookbook", response_model=OutfitResponse)
async def clone_outfit_to_lookbook(
    outfit_id: UUID,
    request: CloneToLookbookRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    _check_studio_kill_switch()
    await rate_limit_by_user(
        str(current_user.id), "clone_to_lookbook", max_requests=20, window_seconds=60
    )

    service = StudioService(db)
    try:
        clone = await service.clone_to_lookbook(
            user=current_user,
            source_outfit_id=outfit_id,
            name=request.name,
        )
    except LookupError:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found"
        ) from None

    await db.commit()
    await _run_learning_safely(db, clone.id, current_user.id)

    full = await service.get_full_outfit(clone.id)
    return outfit_to_response(full)


@router.post("/{outfit_id}/wear-today", response_model=OutfitResponse)
async def wear_outfit_today(
    outfit_id: UUID,
    request: WearTodayRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    _check_studio_kill_switch()
    await rate_limit_by_user(str(current_user.id), "wear_today", max_requests=10, window_seconds=60)

    service = StudioService(db)
    try:
        wear = await service.wear_today(
            user=current_user,
            template_id=outfit_id,
            scheduled_for=request.scheduled_for,
        )
    except LookupError:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found"
        ) from None
    except OutfitNotTemplateError:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "OUTFIT_NOT_TEMPLATE",
            "wear-today requires a lookbook template",
        ) from None
    except WornDateInFutureError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "WORN_DATE_IN_FUTURE") from None

    await db.commit()
    await _run_learning_safely(db, wear.id, current_user.id)
    await clear_suggestions(current_user.id, wear.occasion)

    full = await service.get_full_outfit(wear.id)
    return outfit_to_response(full)


@router.get("/{outfit_id}/wears", response_model=OutfitWearsResponse)
async def list_outfit_wears(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitWearsResponse:
    owned = await db.scalar(
        select(Outfit.id).where(Outfit.id == outfit_id, Outfit.user_id == current_user.id)
    )
    if owned is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")
    wears = await OutfitService(db).list_wears(outfit_id)
    return OutfitWearsResponse(wears=[OutfitWearEntry(**w) for w in wears])


@router.delete("/{outfit_id}/wears/{wear_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_outfit_wear(
    outfit_id: UUID,
    wear_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    try:
        await StudioService(db).remove_wear(current_user, outfit_id, wear_id)
    except LookupError:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OUTFIT_WEAR_NOT_FOUND", "Wear not found"
        ) from None
    await db.commit()


@router.patch("/{outfit_id}", response_model=OutfitResponse)
async def patch_outfit_endpoint(
    outfit_id: UUID,
    request: PatchOutfitRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> OutfitResponse:
    _check_studio_kill_switch()
    await rate_limit_by_user(
        str(current_user.id), "patch_outfit", max_requests=30, window_seconds=60
    )

    if request.name is None and request.items is None and request.notes is None:
        raise CodedHTTPException(status.HTTP_400_BAD_REQUEST, "PATCH_EMPTY", "No fields provided")

    service = StudioService(db)
    try:
        updated = await service.patch_outfit(
            user=current_user,
            outfit_id=outfit_id,
            name=request.name,
            items=request.items,
            notes=request.notes,
        )
    except LookupError:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found"
        ) from None
    except ItemOwnershipError:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "OUTFIT_ITEM_OWNERSHIP",
            "One or more items do not belong to you",
        ) from None
    except OutfitWornImmutableError:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "OUTFIT_WORN_IMMUTABLE",
            "Cannot modify items on a worn outfit. Create a new lookbook entry instead.",
        ) from None

    await db.commit()

    full = await service.get_full_outfit(updated.id)
    return await _with_warnings(db, full)


@router.delete("/{outfit_id}/family-rating", status_code=status.HTTP_204_NO_CONTENT)
async def delete_family_rating(
    outfit_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    result = await db.execute(
        select(FamilyOutfitRating).where(
            and_(
                FamilyOutfitRating.outfit_id == outfit_id,
                FamilyOutfitRating.user_id == current_user.id,
            )
        )
    )
    rating = result.scalar_one_or_none()

    if not rating:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "RATING_NOT_FOUND", "Rating not found")

    await db.delete(rating)
    await db.flush()
