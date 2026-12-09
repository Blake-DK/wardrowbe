"""The Wardrobe gaps page: missing staples, gaps in the owner's wardrobe, and a shopping list."""

import logging
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from arq import create_pool
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from app.config import get_settings
from app.database import DbSession
from app.models.item import ClothingItem
from app.models.preference import UserPreference
from app.models.user import User
from app.models.wardrobe_want import ShopSearchStatus, WantStatus, WardrobeWant
from app.services.ai_service import AIDisabledError, get_ai_service, require_internal_ai
from app.services.image_service import ImageService
from app.services.preference_service import PreferenceService
from app.services.shop_search import product_files
from app.services.wardrobe_gaps import (
    STAPLES,
    active_items,
    dressed_for_occasions,
    find_gaps,
    guess_staples_set,
    item_fits_staple,
    staples_for,
    tick_off_bought,
)
from app.services.wardrobe_review import review_wardrobe, summarise
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException
from app.utils.person import person_lines
from app.utils.rate_limit import rate_limit_by_user
from app.utils.signed_urls import sign_optional
from app.workers.queues import TAGGING_QUEUE
from app.workers.settings import get_redis_settings
from app.workers.shop_search import SHOP_SEARCH_BUDGET_SECONDS, shop_search_job_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/wardrobe-gaps", tags=["Wardrobe gaps"])

WRITES_PER_MINUTE = 60
MAX_WANTS = 300
IDEAS_PER_HOUR = 20
SHOP_SEARCHES_PER_HOUR = 30
# A search still "searching" after this never finished (the worker stopped): it shows as
# failed and can be started again.
SEARCH_STALE_AFTER = timedelta(seconds=SHOP_SEARCH_BUDGET_SECONDS + 300)

StaplesSet = Literal["menswear", "womenswear", "mixed"]
WantState = Literal["wanted", "bought", "owned", "dismissed"]


class GapItem(BaseModel):
    id: UUID
    name: str | None = None
    type: str
    primary_color: str | None = None
    thumbnail_url: str | None = None
    wear_count: int = 0


class StapleRow(BaseModel):
    key: str
    item: GapItem | None = None
    want_id: UUID | None = None
    want_status: WantState | None = None


class GapRow(BaseModel):
    key: str
    params: dict[str, str | int] = {}
    items: list[GapItem] = []


class ProductRow(BaseModel):
    name: str
    shop: str
    url: str
    price: str | None = None
    reason: str | None = None
    thumbnail_url: str | None = None
    image_url: str | None = None


class WantRow(BaseModel):
    id: UUID
    staple_key: str | None = None
    title: str
    type: str | None = None
    color: str | None = None
    notes: str | None = None
    status: WantState
    bought_at: datetime | None = None
    created_at: datetime
    search_status: Literal["searching", "found", "failed"] | None = None
    search_results: list[ProductRow] = []
    product: ProductRow | None = None


class IdeaRow(BaseModel):
    title: str
    type: str | None = None
    color: str | None = None
    reason: str | None = None


class IdeasResponse(BaseModel):
    ideas: list[IdeaRow]


class ChooseProductRequest(BaseModel):
    index: int = Field(ge=0)


class GapsResponse(BaseModel):
    staples_set: StaplesSet
    staples_set_guessed: bool
    staples: list[StapleRow]
    gaps: list[GapRow]
    wants: list[WantRow]


class StaplesSetRequest(BaseModel):
    # None goes back to guessing from the wardrobe.
    staples_set: StaplesSet | None = None


class WantCreate(BaseModel):
    staple_key: str | None = Field(default=None, max_length=50)
    title: str | None = Field(default=None, max_length=120)
    type: str | None = Field(default=None, max_length=50)
    color: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=1000)
    status: WantState = "wanted"

    @model_validator(mode="after")
    def _staple_or_title(self) -> "WantCreate":
        if self.staple_key is not None and self.staple_key not in STAPLES:
            raise ValueError("unknown staple")
        if self.staple_key is None and not (self.title or "").strip():
            raise ValueError("a title or a staple is needed")
        return self


class WantUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)
    status: WantState | None = None


def _gap_item(item: ClothingItem) -> GapItem:
    return GapItem(
        id=item.id,
        name=item.name,
        type=item.type,
        primary_color=item.primary_color,
        thumbnail_url=sign_optional(item.thumbnail_path),
        wear_count=item.wear_count or 0,
    )


def _product_row(product: dict) -> ProductRow:
    return ProductRow(
        name=product.get("name") or "",
        shop=product.get("shop") or "",
        url=product.get("url") or "",
        price=product.get("price"),
        reason=product.get("reason"),
        thumbnail_url=sign_optional(product.get("thumbnail_path")),
        image_url=sign_optional(product.get("medium_path"), product.get("image_path")),
    )


def _search_is_running(want: WardrobeWant) -> bool:
    started = want.search_started_at
    return (
        want.search_status == ShopSearchStatus.searching
        and started is not None
        and datetime.now(UTC) - started < SEARCH_STALE_AFTER
    )


def _want_row(want: WardrobeWant) -> WantRow:
    search_status = want.search_status
    if search_status == ShopSearchStatus.searching and not _search_is_running(want):
        search_status = ShopSearchStatus.failed
    return WantRow(
        id=want.id,
        staple_key=want.staple_key,
        title=want.title,
        type=want.type,
        color=want.color,
        notes=want.notes,
        status=want.status,
        bought_at=want.bought_at,
        created_at=want.created_at,
        search_status=search_status,
        search_results=[_product_row(p) for p in want.search_results or []],
        product=_product_row(want.product) if want.product else None,
    )


def _drop_results(want: WardrobeWant) -> None:
    """Forget the products found for the want, and delete their stored photos."""
    image_service = ImageService()
    for product in want.search_results or []:
        image_service.delete_images(product_files(product))
    want.search_results = None
    want.search_status = None
    want.search_started_at = None


def _staples_set(items: list[ClothingItem], preferences: UserPreference | None, user: User) -> str:
    chosen = preferences.staples_set if preferences else None
    return chosen or guess_staples_set(items, user.gender)


async def _wants(db: DbSession, user_id: UUID) -> list[WardrobeWant]:
    result = await db.execute(
        select(WardrobeWant)
        .where(WardrobeWant.user_id == user_id)
        .order_by(WardrobeWant.created_at.desc())
    )
    return list(result.scalars().all())


async def _owned_want(db: DbSession, want_id: UUID, user: User) -> WardrobeWant:
    want = await db.get(WardrobeWant, want_id)
    if want is None or want.user_id != user.id:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "WANT_NOT_FOUND", "Not found")
    return want


def _set_status(want: WardrobeWant, new_status: str) -> None:
    if new_status == WantStatus.bought and want.status != WantStatus.bought:
        want.bought_at = datetime.now(UTC)
    elif new_status != WantStatus.bought:
        want.bought_at = None
    want.status = new_status


@router.get("", response_model=GapsResponse)
async def get_gaps(
    db: DbSession, current_user: Annotated[User, Depends(get_current_user)]
) -> GapsResponse:
    items = await active_items(db, current_user.id)
    preferences = await PreferenceService(db).get_preferences(current_user.id)
    staples_set = _staples_set(items, preferences, current_user)

    wants = await _wants(db, current_user.id)
    if tick_off_bought(wants, items):
        await db.commit()
    by_staple = {w.staple_key: w for w in wants if w.staple_key}

    staples = []
    for staple in staples_for(staples_set):
        match = next((i for i in items if item_fits_staple(i, staple)), None)
        want = by_staple.get(staple["key"])
        staples.append(
            StapleRow(
                key=staple["key"],
                item=_gap_item(match) if match else None,
                want_id=want.id if want else None,
                want_status=want.status if want else None,
            )
        )

    by_id = {i.id: i for i in items}
    occasions = await dressed_for_occasions(
        db, current_user.id, preferences.default_occasion if preferences else None
    )
    gaps = [
        GapRow(key=gap.key, params=gap.params, items=[_gap_item(by_id[i]) for i in gap.item_ids])
        for gap in find_gaps(items, occasions)
    ]
    return GapsResponse(
        staples_set=staples_set,
        staples_set_guessed=not (preferences and preferences.staples_set),
        staples=staples,
        gaps=gaps,
        wants=[_want_row(w) for w in wants],
    )


@router.post("/staples-set", status_code=status.HTTP_204_NO_CONTENT)
async def set_staples_set(
    body: StaplesSetRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    preferences = await PreferenceService(db).get_or_create_preferences(current_user.id)
    preferences.staples_set = body.staples_set
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/wants", response_model=WantRow, status_code=status.HTTP_201_CREATED)
async def add_want(
    body: WantCreate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = None
    if body.staple_key is not None:
        # A staple has one row, so choosing again for it changes that row.
        want = await db.scalar(
            select(WardrobeWant).where(
                WardrobeWant.user_id == current_user.id,
                WardrobeWant.staple_key == body.staple_key,
            )
        )
    if want is None:
        mine = WardrobeWant.user_id == current_user.id
        count = await db.scalar(select(func.count()).select_from(WardrobeWant).where(mine))
        if (count or 0) >= MAX_WANTS:
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                "WANT_LIMIT_REACHED",
                "The shopping list is full",
                params={"limit": MAX_WANTS},
            )
        want = WardrobeWant(
            user_id=current_user.id,
            staple_key=body.staple_key,
            title=(body.title or "").strip() or body.staple_key,
            type=body.type,
            color=body.color,
            notes=body.notes,
        )
        db.add(want)
    _set_status(want, body.status)
    await db.commit()
    await db.refresh(want)
    return _want_row(want)


@router.patch("/wants/{want_id}", response_model=WantRow)
async def update_want(
    want_id: UUID,
    body: WantUpdate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = await _owned_want(db, want_id, current_user)
    if body.title is not None:
        want.title = body.title.strip() or want.title
    if "notes" in body.model_fields_set:
        want.notes = body.notes
    if body.status is not None:
        _set_status(want, body.status)
    await db.commit()
    await db.refresh(want)
    return _want_row(want)


@router.delete("/wants/{want_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_want(
    want_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = await _owned_want(db, want_id, current_user)
    _drop_results(want)
    ImageService().delete_images(product_files(want.product))
    await db.delete(want)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/ideas", response_model=IdeasResponse)
async def get_ideas(
    db: DbSession, current_user: Annotated[User, Depends(get_current_user)]
) -> IdeasResponse:
    """A few AI ideas for what would round out the wardrobe. Nothing is stored or added."""
    try:
        require_internal_ai("text")
    except AIDisabledError as e:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "AI_TEXT_DISABLED", "AI text is disabled"
        ) from e
    await rate_limit_by_user(
        current_user.id, "wardrobe-ideas", max_requests=IDEAS_PER_HOUR, window_seconds=3600
    )
    items = await active_items(db, current_user.id)
    preferences = await PreferenceService(db).get_preferences(current_user.id)
    occasions = await dressed_for_occasions(
        db, current_user.id, preferences.default_occasion if preferences else None
    )
    wants = await _wants(db, current_user.id)
    gaps = find_gaps(items, occasions)
    summary = summarise(
        items,
        _staples_set(items, preferences, current_user),
        gaps,
        wants,
        person_lines(current_user),
    )
    try:
        ideas = await review_wardrobe(get_ai_service(), summary, wants)
    except Exception as e:
        logger.warning(f"Wardrobe ideas failed for user {current_user.id}: {e}")
        raise CodedHTTPException(
            status.HTTP_502_BAD_GATEWAY, "WARDROBE_IDEAS_FAILED", "Could not get ideas"
        ) from None
    return IdeasResponse(ideas=[IdeaRow(**asdict(idea)) for idea in ideas])


@router.post("/wants/{want_id}/find", response_model=WantRow, status_code=status.HTTP_202_ACCEPTED)
async def find_products_for_want(
    want_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    """Start a search of the shops for this want. The results wait for the owner to choose."""
    await rate_limit_by_user(
        current_user.id,
        "shop-search",
        max_requests=SHOP_SEARCHES_PER_HOUR,
        window_seconds=3600,
    )
    if not get_settings().photo_search_active:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "SHOP_SEARCH_DISABLED", "Shop search is turned off"
        )
    want = await _owned_want(db, want_id, current_user)
    if want.status != WantStatus.wanted:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "WANT_NOT_ON_LIST", "This is not on the shopping list"
        )
    if _search_is_running(want):
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "SHOP_SEARCH_RUNNING", "A search for this is running"
        )
    _drop_results(want)
    started_at = datetime.now(UTC)
    want.search_status = ShopSearchStatus.searching
    want.search_started_at = started_at
    await db.commit()

    try:
        redis = await create_pool(get_redis_settings())
        try:
            await redis.enqueue_job(
                "find_want_products",
                str(want.id),
                started_at.isoformat(),
                _job_id=shop_search_job_id(want.id, started_at),
                _queue_name=TAGGING_QUEUE,
            )
        finally:
            await redis.aclose()
    except Exception as e:
        logger.warning(f"Could not queue a shop search for want {want.id}: {e}")
        want.search_status = ShopSearchStatus.failed
        await db.commit()
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SHOP_SEARCH_QUEUE_FAILED",
            "The search could not be started. Try again in a moment.",
        ) from None
    await db.refresh(want)
    return _want_row(want)


@router.post("/wants/{want_id}/choose", response_model=WantRow)
async def choose_product(
    want_id: UUID,
    body: ChooseProductRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    """Keep one of the products found on the want; the others are forgotten."""
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = await _owned_want(db, want_id, current_user)
    results = list(want.search_results or [])
    if body.index >= len(results):
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "PRODUCT_NOT_FOUND", "That product is no longer there"
        )
    chosen = results.pop(body.index)
    image_service = ImageService()
    image_service.delete_images(product_files(want.product))
    want.search_results = results
    _drop_results(want)
    want.product = chosen
    await db.commit()
    await db.refresh(want)
    return _want_row(want)


@router.delete("/wants/{want_id}/results", response_model=WantRow)
async def clear_results(
    want_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    """None of these: forget the products found (or stop waiting for a running search)."""
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = await _owned_want(db, want_id, current_user)
    _drop_results(want)
    await db.commit()
    await db.refresh(want)
    return _want_row(want)
