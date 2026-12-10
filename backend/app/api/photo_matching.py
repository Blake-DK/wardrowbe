"""The photo matching page: photos swapped in from online, suggestions waiting for a decision,
and items without a match, where the owner can give more details and search again."""

import asyncio
import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from arq import create_pool
from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.api.items import _read_image_or_413, _store_new_item
from app.config import get_settings
from app.database import DbSession
from app.models.item import MAX_ADDITIONAL_IMAGES, ClothingItem, ItemStatus
from app.models.photo_suggestion import (
    PhotoSearchHint,
    PhotoSuggestion,
    PhotoSuggestionStatus,
    PhotoView,
)
from app.models.user import User
from app.schemas.color import ColorName
from app.schemas.item import ItemCreate, ItemResponse
from app.services.image_service import ImageService
from app.services.item_service import ItemService
from app.services.label_reader import LabelFields, read_label
from app.services.photo_search import (
    ARTICLE_NUMBER_PREFIX,
    PhotoSearchError,
    arrange,
    parse_view,
    stored_files,
    valid_web_url,
)
from app.services.photo_suggestion_service import (
    LABEL_ONLY,
    RECEIPT_LINE,
    ApplyOutcome,
    UndoOutcome,
    apply_suggestion,
    running_search_filter,
    suggestion_files,
    undo_suggestion,
)
from app.services.receipt_reader import (
    MAX_LINES,
    MAX_PRICE,
    Receipt,
    ReceiptLine,
    read_receipt,
)
from app.services.tag_codes import tag_codes_or_none
from app.utils.auth import can_include_signed_image_urls, get_current_user
from app.utils.errors import CodedHTTPException, http_error
from app.utils.rate_limit import rate_limit_by_user
from app.utils.signed_urls import sign_optional
from app.workers.photo_search import latest_hint, photo_search_job_id
from app.workers.queues import TAGGING_QUEUE
from app.workers.settings import get_redis_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/photo-matching", tags=["Photo matching"])

DECISIONS_PER_MINUTE = 30
SEARCHES_PER_MINUTE = 10
LABEL_READS_PER_MINUTE = 10
DEFAULT_PAGE = 50
MAX_PAGE = 200

NotFoundState = Literal["failed", "declined", "not_searched", "searching"]


class PhotoUrls(BaseModel):
    image_url: str | None = None
    medium_url: str | None = None
    thumbnail_url: str | None = None


class MatchedPhoto(PhotoUrls):
    id: UUID
    view: str
    confidence: float | None = None
    # Set on options: the product page each photo came from.
    source_url: str | None = None
    product_name: str | None = None


class MatchingItem(PhotoUrls):
    id: UUID
    user_id: UUID | None = None
    name: str | None = None
    type: str
    primary_color: str | None = None


class SwappedRow(BaseModel):
    suggestion_id: UUID
    item: MatchingItem
    original: PhotoUrls | None = None
    photos: list[MatchedPhoto]
    product_name: str | None = None
    source_url: str | None = None
    decided_at: datetime | None = None


class WaitingRow(BaseModel):
    suggestion_id: UUID
    # "match": photos of the item to use or decline; "options": one photo of each product that
    # might be the item, to choose one of or none.
    kind: Literal["match", "options"] = "match"
    item: MatchingItem
    photos: list[MatchedPhoto]
    product_name: str | None = None
    source_url: str | None = None
    created_at: datetime


class SearchHintOut(BaseModel):
    brand: str | None = None
    shop: str | None = None
    product_name: str | None = None
    product_url: str | None = None
    notes: str | None = None
    label: PhotoUrls | None = None


class NotFoundRow(BaseModel):
    item: MatchingItem
    state: NotFoundState
    hint: SearchHintOut | None = None


RowT = TypeVar("RowT")


class Page(BaseModel, Generic[RowT]):
    rows: list[RowT]
    total: int


class MatchingSummary(BaseModel):
    enabled: bool
    swapped: int
    waiting: int
    not_found: int
    searching: int
    # The shops "Find one" searches, for filling in the shop from the brand on this page.
    shop_sites: list[str] = []


class SearchRequested(BaseModel):
    state: Literal["searching"] = "searching"


def _urls(urls_on: bool, image: str | None, medium: str | None, thumb: str | None) -> PhotoUrls:
    if not urls_on:
        return PhotoUrls()
    return PhotoUrls(
        image_url=sign_optional(image),
        medium_url=sign_optional(medium, image),
        thumbnail_url=sign_optional(thumb, medium or image),
    )


def _item(item: ClothingItem, urls_on: bool) -> MatchingItem:
    return MatchingItem(
        id=item.id,
        user_id=item.user_id,
        name=item.name,
        type=item.type,
        primary_color=item.primary_color,
        **_urls(urls_on, item.image_path, item.medium_path, item.thumbnail_path).model_dump(),
    )


def _photos(suggestion: PhotoSuggestion, urls_on: bool) -> list[MatchedPhoto]:
    options = suggestion.status == PhotoSuggestionStatus.options
    # Options stay in the order the search ranked their products.
    images = list(suggestion.images) if options else arrange(list(suggestion.images))
    return [
        MatchedPhoto(
            id=image.id,
            view=parse_view(image.view),
            confidence=image.confidence,
            source_url=image.source_url if options else None,
            product_name=image.product_name if options else None,
            **_urls(
                urls_on, image.image_path, image.medium_path, image.thumbnail_path
            ).model_dump(),
        )
        for image in images
    ]


def _swapped_query(user_id: UUID):
    return (
        select(PhotoSuggestion, ClothingItem)
        .join(ClothingItem, ClothingItem.id == PhotoSuggestion.item_id)
        .where(
            ClothingItem.user_id == user_id,
            ClothingItem.deleted_at.is_(None),
            PhotoSuggestion.status == PhotoSuggestionStatus.accepted,
            PhotoSuggestion.reviewed_at.is_(None),
        )
    )


def _waiting_query(user_id: UUID):
    return (
        select(PhotoSuggestion, ClothingItem)
        .join(ClothingItem, ClothingItem.id == PhotoSuggestion.item_id)
        .where(
            ClothingItem.user_id == user_id,
            ClothingItem.deleted_at.is_(None),
            PhotoSuggestion.status.in_(
                [PhotoSuggestionStatus.pending, PhotoSuggestionStatus.options]
            ),
            PhotoSuggestion.for_image_path == ClothingItem.image_path,
            PhotoSuggestion.images.any(),
        )
    )


def _not_found_query(user_id: UUID):
    """Items with no photos found: their current photo's search found nothing, or its photos
    were declined or undone, or it was never searched; never an item using found photos."""
    current = aliased(PhotoSuggestion)
    swapped_in = exists().where(
        PhotoSuggestion.item_id == ClothingItem.id,
        PhotoSuggestion.status == PhotoSuggestionStatus.accepted,
    )
    return (
        select(ClothingItem, current.status)
        .outerjoin(
            current,
            and_(
                current.item_id == ClothingItem.id,
                current.for_image_path == ClothingItem.image_path,
            ),
        )
        .where(
            ClothingItem.user_id == user_id,
            ClothingItem.deleted_at.is_(None),
            ClothingItem.is_archived.is_(False),
            ~swapped_in,
            or_(
                current.id.is_(None),
                current.status.in_([PhotoSuggestionStatus.failed, PhotoSuggestionStatus.declined]),
            ),
        )
    )


def _running_hint_filter():
    return running_search_filter()


# The page queries state deleted_at themselves (besides the filter in soft_delete.py) because
# these counts run them as subqueries.
async def _count(db: AsyncSession, query) -> int:
    return await db.scalar(select(func.count()).select_from(query.subquery())) or 0


def _page_args(limit: int, offset: int) -> tuple[int, int]:
    return min(max(limit, 1), MAX_PAGE), max(offset, 0)


@router.get("/summary", response_model=MatchingSummary)
async def matching_summary(
    db: DbSession, current_user: Annotated[User, Depends(get_current_user)]
) -> MatchingSummary:
    searching = await db.scalar(
        select(func.count(func.distinct(PhotoSearchHint.item_id)))
        .join(ClothingItem, ClothingItem.id == PhotoSearchHint.item_id)
        .where(ClothingItem.user_id == current_user.id, _running_hint_filter())
    )
    return MatchingSummary(
        enabled=get_settings().photo_search_active,
        swapped=await _count(db, _swapped_query(current_user.id)),
        waiting=await _count(db, _waiting_query(current_user.id)),
        not_found=await _count(db, _not_found_query(current_user.id)),
        searching=searching or 0,
        shop_sites=list(get_settings().shop_search_domains),
    )


@router.get("/swapped", response_model=Page[SwappedRow])
async def list_swapped(
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(DEFAULT_PAGE),
    offset: int = Query(0),
) -> Page[SwappedRow]:
    """Found photos now in use that the owner has not reviewed yet, newest first."""
    limit, offset = _page_args(limit, offset)
    urls_on = can_include_signed_image_urls(request)
    query = _swapped_query(current_user.id)
    rows = (
        await db.execute(
            query.options(selectinload(ClothingItem.additional_images))
            .order_by(PhotoSuggestion.decided_at.desc().nulls_last(), PhotoSuggestion.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    out = []
    for suggestion, item in rows:
        original = next(
            (img for img in item.additional_images if img.image_path == suggestion.for_image_path),
            None,
        )
        out.append(
            SwappedRow(
                suggestion_id=suggestion.id,
                item=_item(item, urls_on),
                original=(
                    _urls(
                        urls_on, original.image_path, original.medium_path, original.thumbnail_path
                    )
                    if original is not None
                    else None
                ),
                photos=_photos(suggestion, urls_on),
                product_name=suggestion.product_name,
                source_url=suggestion.source_url,
                decided_at=suggestion.decided_at,
            )
        )
    return Page[SwappedRow](rows=out, total=await _count(db, query))


@router.get("/waiting", response_model=Page[WaitingRow])
async def list_waiting(
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(DEFAULT_PAGE),
    offset: int = Query(0),
) -> Page[WaitingRow]:
    """Suggestions waiting for the owner to use or decline them, newest first."""
    limit, offset = _page_args(limit, offset)
    urls_on = can_include_signed_image_urls(request)
    query = _waiting_query(current_user.id)
    rows = (
        await db.execute(
            query.order_by(PhotoSuggestion.created_at.desc(), PhotoSuggestion.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    out = [
        WaitingRow(
            suggestion_id=suggestion.id,
            kind="options" if suggestion.status == PhotoSuggestionStatus.options else "match",
            item=_item(item, urls_on),
            photos=_photos(suggestion, urls_on),
            product_name=suggestion.product_name,
            source_url=suggestion.source_url,
            created_at=suggestion.created_at,
        )
        for suggestion, item in rows
    ]
    return Page[WaitingRow](rows=out, total=await _count(db, query))


@router.get("/not-found", response_model=Page[NotFoundRow])
async def list_not_found(
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(DEFAULT_PAGE),
    offset: int = Query(0),
) -> Page[NotFoundRow]:
    """Items without photos found online, with the details the owner last gave for them."""
    limit, offset = _page_args(limit, offset)
    urls_on = can_include_signed_image_urls(request)
    query = _not_found_query(current_user.id)
    rows = (
        await db.execute(
            query.order_by(ClothingItem.created_at.desc(), ClothingItem.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    item_ids = [item.id for item, _ in rows]
    hints: dict[UUID, PhotoSearchHint] = {}
    running: set[UUID] = set()
    if item_ids:
        for hint in await db.scalars(
            select(PhotoSearchHint)
            .where(PhotoSearchHint.item_id.in_(item_ids))
            .order_by(PhotoSearchHint.requested_at.desc())
        ):
            hints.setdefault(hint.item_id, hint)
        running = set(
            await db.scalars(
                select(PhotoSearchHint.item_id).where(
                    PhotoSearchHint.item_id.in_(item_ids), _running_hint_filter()
                )
            )
        )
    out = []
    for item, suggestion_status in rows:
        hint = hints.get(item.id)
        state: NotFoundState = (
            "searching" if item.id in running else suggestion_status or "not_searched"
        )
        out.append(
            NotFoundRow(
                item=_item(item, urls_on),
                state=state,
                hint=(
                    SearchHintOut(
                        brand=hint.brand,
                        shop=hint.shop,
                        product_name=hint.product_name,
                        product_url=hint.product_url,
                        notes=hint.notes,
                        label=(
                            _urls(
                                urls_on,
                                hint.label_image_path,
                                hint.label_medium_path,
                                hint.label_thumbnail_path,
                            )
                            if hint.label_image_path
                            else None
                        ),
                    )
                    if hint is not None
                    else None
                ),
            )
        )
    return Page[NotFoundRow](rows=out, total=await _count(db, query))


class SearchLogOut(BaseModel):
    log: str | None = None
    searched_at: datetime | None = None


@router.get("/items/{item_id}/search-log", response_model=SearchLogOut)
async def search_log(
    item_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> SearchLogOut:
    """What the item's last finished photo search did, step by step."""
    row = (
        await db.execute(
            select(PhotoSuggestion.search_log, PhotoSuggestion.created_at)
            .join(ClothingItem, ClothingItem.id == PhotoSuggestion.item_id)
            .where(PhotoSuggestion.item_id == item_id, ClothingItem.user_id == current_user.id)
            .order_by(PhotoSuggestion.created_at.desc())
            .limit(1)
        )
    ).first()
    return SearchLogOut(log=row[0], searched_at=row[1]) if row else SearchLogOut()


async def _owned_suggestion(
    db: AsyncSession,
    suggestion_id: UUID,
    user: User,
    wanted: PhotoSuggestionStatus = PhotoSuggestionStatus.accepted,
) -> tuple[PhotoSuggestion, ClothingItem]:
    """A suggestion of the user's in the wanted status, with its item, both locked."""
    item_id = await db.scalar(
        select(PhotoSuggestion.item_id)
        .join(ClothingItem, ClothingItem.id == PhotoSuggestion.item_id)
        .where(
            PhotoSuggestion.id == suggestion_id,
            ClothingItem.user_id == user.id,
            PhotoSuggestion.status == wanted,
        )
    )
    item = await ItemService(db).get_by_id_for_update(item_id, user.id) if item_id else None
    suggestion = (
        await db.scalar(
            select(PhotoSuggestion)
            .where(PhotoSuggestion.id == suggestion_id, PhotoSuggestion.status == wanted)
            .with_for_update()
        )
        if item is not None
        else None
    )
    if item is None or suggestion is None:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND,
            "PHOTO_SUGGESTION_NOT_FOUND",
            "No swapped photos to review",
        )
    return suggestion, item


@router.post("/swapped/{suggestion_id}/keep", status_code=status.HTTP_204_NO_CONTENT)
async def keep_swap(
    suggestion_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """The owner is happy with the swapped photos: the row leaves the Swapped list.

    When the owner's photo was only a tag, it has done its job and is deleted now; until the
    swap is kept it stays among the extras so undo can put it back.
    """
    await rate_limit_by_user(
        current_user.id, "photo-suggestion", max_requests=DECISIONS_PER_MINUTE, window_seconds=60
    )
    suggestion, item = await _owned_suggestion(db, suggestion_id, current_user)
    if suggestion.reviewed_at is None:
        suggestion.reviewed_at = datetime.now(UTC)
        tag_photo = (
            next(
                (i for i in item.additional_images if i.image_path == suggestion.for_image_path),
                None,
            )
            if LABEL_ONLY in suggestion.quality_issues
            else None
        )
        if tag_photo is not None:
            item.additional_images.remove(tag_photo)
        await db.commit()
        if tag_photo is not None:
            ImageService().delete_images(
                {
                    "image_path": tag_photo.image_path,
                    "medium_path": tag_photo.medium_path,
                    "thumbnail_path": tag_photo.thumbnail_path,
                }
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/swapped/{suggestion_id}/undo", response_model=ItemResponse)
async def undo_swap(
    suggestion_id: UUID,
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ItemResponse:
    """Put the owner's photo back as the main photo and remove every photo that was added."""
    await rate_limit_by_user(
        current_user.id, "photo-suggestion", max_requests=DECISIONS_PER_MINUTE, window_seconds=60
    )
    suggestion, item = await _owned_suggestion(db, suggestion_id, current_user)
    outcome = await undo_suggestion(db, item, suggestion)
    if outcome == UndoOutcome.busy:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "ITEM_BUSY", "Item has a background job in progress"
        )
    if outcome == UndoOutcome.changed:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "PHOTO_SWAP_CHANGED",
            "The item's photos were changed after the swap",
        )
    return ItemResponse.model_validate(item).set_image_urls_enabled(
        can_include_signed_image_urls(request)
    )


class ChooseOption(BaseModel):
    photo_id: UUID


async def _owned_options(
    db: AsyncSession, suggestion_id: UUID, user: User
) -> tuple[PhotoSuggestion, ClothingItem]:
    suggestion, item = await _owned_suggestion(
        db, suggestion_id, user, PhotoSuggestionStatus.options
    )
    if suggestion.for_image_path != item.image_path:
        # The owner has since given the item another main photo.
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "PHOTO_SUGGESTION_NOT_FOUND", "These options are gone"
        )
    return suggestion, item


@router.post("/waiting/{suggestion_id}/choose", response_model=ItemResponse)
async def choose_option(
    suggestion_id: UUID,
    body: ChooseOption,
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ItemResponse:
    """Use the chosen product's photo as Use does for a match; the other options are deleted."""
    await rate_limit_by_user(
        current_user.id, "photo-suggestion", max_requests=DECISIONS_PER_MINUTE, window_seconds=60
    )
    suggestion, item = await _owned_options(db, suggestion_id, current_user)
    chosen = next((image for image in suggestion.images if image.id == body.photo_id), None)
    if chosen is None:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "PHOTO_SUGGESTION_NOT_FOUND", "That option is gone"
        )
    others = [image for image in suggestion.images if image is not chosen]
    files = [suggestion_files(image) for image in others]
    for image in others:
        suggestion.images.remove(image)
    # From here on it is an ordinary match of one photo: the owner chose it as the item.
    chosen.view = PhotoView.front
    chosen.position = 0
    suggestion.status = PhotoSuggestionStatus.pending
    suggestion.source_url = chosen.source_url
    suggestion.product_name = chosen.product_name
    outcome = await apply_suggestion(db, item, suggestion)
    if outcome == ApplyOutcome.applied:
        # The owner picked this photo themselves: nothing left to check in Swapped.
        suggestion.reviewed_at = datetime.now(UTC)
    # Otherwise kept as a match waiting to be used, so Use works once the item is free or has room.
    await db.commit()
    image_service = ImageService()
    for paths in files:
        image_service.delete_images(paths)
    if outcome == ApplyOutcome.busy:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "ITEM_BUSY", "Item has a background job in progress"
        )
    if outcome == ApplyOutcome.extras_full:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "PHOTO_SUGGESTION_EXTRAS_FULL",
            "Remove one extra photo first: the current photo is kept as an extra one",
            {"limit": MAX_ADDITIONAL_IMAGES},
        )
    return ItemResponse.model_validate(item).set_image_urls_enabled(
        can_include_signed_image_urls(request)
    )


@router.post("/waiting/{suggestion_id}/none", status_code=status.HTTP_204_NO_CONTENT)
async def decline_options(
    suggestion_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """None of the options is the item: they are deleted and the item is back in Not found."""
    await rate_limit_by_user(
        current_user.id, "photo-suggestion", max_requests=DECISIONS_PER_MINUTE, window_seconds=60
    )
    suggestion, _ = await _owned_options(db, suggestion_id, current_user)
    files = [suggestion_files(image) for image in suggestion.images]
    suggestion.status = PhotoSuggestionStatus.declined
    suggestion.decided_at = datetime.now(UTC)
    suggestion.images.clear()
    await db.commit()
    image_service = ImageService()
    for paths in files:
        image_service.delete_images(paths)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _clean(value: str | None) -> str | None:
    value = " ".join((value or "").split())
    return value or None


async def _read_label_photo(label: UploadFile) -> bytes:
    content = await _read_image_or_413(label)
    if not ImageService().validate_image(content, label.content_type or ""):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "INVALID_IMAGE",
            "Invalid image file. Supported formats: JPEG, PNG, WebP, HEIC",
        )
    return content


async def _store_label(label: UploadFile, user_id: UUID, content: bytes) -> dict[str, str]:
    try:
        return await ImageService().process_and_store(
            user_id=user_id, image_data=content, original_filename=label.filename or "label.jpg"
        )
    except ValueError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INVALID_IMAGE") from None


async def _queue_search(
    db: AsyncSession, item: ClothingItem, hint: PhotoSearchHint, issues: list[str] | None = None
) -> bool:
    """Queue the search of the item's main photo with the hint just committed. On failure the
    hint is marked ended, so the item does not look searching, and False is returned."""
    try:
        redis = await create_pool(get_redis_settings())
        try:
            # The fixed job id turns this away while a search of the same photo is queued or
            # running; that search then uses these details if it has not started yet.
            await redis.enqueue_job(
                "search_item_photo",
                str(item.id),
                item.image_path,
                issues or [],
                _job_id=photo_search_job_id(item.id, item.image_path),
                _queue_name=TAGGING_QUEUE,
            )
        finally:
            await redis.aclose()
    except Exception as e:
        logger.warning(f"Could not queue a photo search for item {item.id}: {e}")
        hint.finished_at = datetime.now(UTC)
        await db.commit()
        return False
    return True


async def _check_searchable(db: AsyncSession, item: ClothingItem) -> None:
    """Raises 409 when the item's photo already has found photos or a search running."""
    blocking = await db.scalar(
        select(PhotoSuggestion.id).where(
            PhotoSuggestion.item_id == item.id,
            or_(
                PhotoSuggestion.status == PhotoSuggestionStatus.accepted,
                and_(
                    PhotoSuggestion.status == PhotoSuggestionStatus.pending,
                    PhotoSuggestion.for_image_path == item.image_path,
                ),
            ),
        )
    )
    if blocking is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "PHOTO_SEARCH_NOT_AVAILABLE",
            "This item already has photos found online",
        )
    running = await db.scalar(
        select(PhotoSearchHint.id).where(PhotoSearchHint.item_id == item.id, _running_hint_filter())
    )
    if running is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "PHOTO_SEARCH_RUNNING", "A search for this item is running"
        )


async def _reuse_last_label(db: AsyncSession, item: ClothingItem, hint: PhotoSearchHint) -> None:
    """No new label photo: the last one the owner gave for this item is used again."""
    previous = await db.scalar(
        select(PhotoSearchHint)
        .where(PhotoSearchHint.item_id == item.id, PhotoSearchHint.label_image_path.is_not(None))
        .order_by(PhotoSearchHint.requested_at.desc())
        .limit(1)
    )
    if previous is not None:
        hint.label_image_path = previous.label_image_path
        hint.label_medium_path = previous.label_medium_path
        hint.label_thumbnail_path = previous.label_thumbnail_path


async def _last_issues(db: AsyncSession, item: ClothingItem) -> list[str]:
    """What the last search of the item's photo knew about it, e.g. that the photo is a
    stand-in or a tag: a search again must know it too."""
    issues = await db.scalar(
        select(PhotoSuggestion.quality_issues)
        .where(
            PhotoSuggestion.item_id == item.id,
            PhotoSuggestion.for_image_path == item.image_path,
        )
        .order_by(PhotoSuggestion.created_at.desc())
        .limit(1)
    )
    return list(issues or [])


async def repeat_last_hint(
    db: AsyncSession,
    item: ClothingItem,
    *,
    article_number: str | None = None,
    product_url: str | None = None,
    notes: str | None = None,
) -> PhotoSearchHint:
    """A new search request with the details of the item's last one (brand, shop, article
    number, link, tag photo), with any of the given details in their place."""
    last = await latest_hint(db, item.id)
    last_notes = (last.notes if last else None) or ""
    if article_number:
        # The article number is the first notes line, as Scan the label writes it.
        rest = last_notes
        if rest.startswith(ARTICLE_NUMBER_PREFIX):
            rest = rest.split("\n", 1)[1] if "\n" in rest else ""
        last_notes = f"{ARTICLE_NUMBER_PREFIX} {article_number.strip()}\n{rest}".strip()
    return PhotoSearchHint(
        item_id=item.id,
        brand=(last.brand if last else None) or item.brand,
        shop=last.shop if last else None,
        product_name=(last.product_name if last else None) or item.name,
        product_url=product_url or (last.product_url if last else None),
        notes="\n".join(filter(None, [last_notes, _clean(notes)])) or None,
        label_image_path=last.label_image_path if last else None,
        label_thumbnail_path=last.label_thumbnail_path if last else None,
        label_medium_path=last.label_medium_path if last else None,
    )


async def _store_hint_and_queue(
    db: AsyncSession, item: ClothingItem, hint: PhotoSearchHint, issues: list[str] | None = None
) -> None:
    """Store the hint and queue the search of the item's photo; raises 503 if it cannot be
    queued."""
    if issues is None:
        # Read before the suggestions that carry them are replaced below.
        issues = await _last_issues(db, item)
    # The earlier search of this photo found nothing, its photos were declined, or it left
    # options the owner has not chosen from: this request replaces it, so the photo may be
    # searched again.
    replaced = (
        await db.scalars(
            select(PhotoSuggestion).where(
                PhotoSuggestion.item_id == item.id,
                PhotoSuggestion.for_image_path == item.image_path,
                PhotoSuggestion.status.in_(
                    [
                        PhotoSuggestionStatus.failed,
                        PhotoSuggestionStatus.declined,
                        PhotoSuggestionStatus.options,
                    ]
                ),
            )
        )
    ).all()
    old_files = [suggestion_files(image) for old in replaced for image in old.images]
    if replaced:
        await db.execute(
            delete(PhotoSuggestion).where(PhotoSuggestion.id.in_([r.id for r in replaced]))
        )
    db.add(hint)
    await db.commit()
    image_service = ImageService()
    for paths in old_files:
        image_service.delete_images(paths)

    if not await _queue_search(db, item, hint, issues):
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PHOTO_SEARCH_QUEUE_FAILED",
            "The search could not be started. Try again in a moment.",
        )


@router.post(
    "/items/{item_id}/search",
    response_model=SearchRequested,
    status_code=status.HTTP_202_ACCEPTED,
)
async def search_again(
    item_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    brand: Annotated[str | None, Form(max_length=100)] = None,
    shop: Annotated[str | None, Form(max_length=100)] = None,
    product_name: Annotated[str | None, Form(max_length=300)] = None,
    product_url: Annotated[str | None, Form(max_length=2048)] = None,
    notes: Annotated[str | None, Form(max_length=1000)] = None,
    label: Annotated[UploadFile | None, File()] = None,
) -> SearchRequested:
    """Store what the owner told us about the item and search for its photos again."""
    await rate_limit_by_user(
        current_user.id, "photo-search", max_requests=SEARCHES_PER_MINUTE, window_seconds=60
    )
    if not get_settings().photo_search_active:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "PHOTO_SEARCH_DISABLED", "Photo search is turned off"
        )
    item = await ItemService(db).get_by_id_for_update(item_id, current_user.id)
    if item is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    await _check_searchable(db, item)

    url = _clean(product_url)
    if url is not None:
        url = valid_web_url(url)
        if url is None:
            raise CodedHTTPException(
                status.HTTP_400_BAD_REQUEST,
                "INVALID_PRODUCT_URL",
                "The product link must be a web address starting with http:// or https://",
            )

    given = [brand, shop, product_name, url, notes]
    if not any(_clean(v) for v in given) and (label is None or not label.filename):
        # Nothing new from the owner (the item window's "Find photos online"): search with
        # what the last search knew rather than with nothing.
        await _store_hint_and_queue(db, item, await repeat_last_hint(db, item))
        return SearchRequested()
    hint = PhotoSearchHint(
        item_id=item.id,
        brand=_clean(brand),
        shop=_clean(shop),
        product_name=_clean(product_name),
        product_url=url,
        notes=(notes or "").strip() or None,
    )
    if label is not None and label.filename:
        label_content = await _read_label_photo(label)
        if hint.product_url is None:
            # The tag's QR code, read from the full-size photo before it is scaled down.
            hint.product_url, _ = await asyncio.to_thread(tag_codes_or_none, label_content)
        paths = await _store_label(label, current_user.id, label_content)
        hint.label_image_path = paths["image_path"]
        hint.label_medium_path = paths.get("medium_path")
        hint.label_thumbnail_path = paths.get("thumbnail_path")
    else:
        await _reuse_last_label(db, item, hint)
    await _store_hint_and_queue(db, item, hint)
    return SearchRequested()


@router.post(
    "/items/{item_id}/rematch",
    response_model=SearchRequested,
    status_code=status.HTTP_202_ACCEPTED,
)
async def rematch_from_link(
    item_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    product_url: Annotated[str, Form(max_length=2048)],
    notes: Annotated[str | None, Form(max_length=1000)] = None,
) -> SearchRequested:
    """The item was matched to the wrong product: drop that match and search again from the
    product page the owner gives."""
    await rate_limit_by_user(
        current_user.id, "photo-search", max_requests=SEARCHES_PER_MINUTE, window_seconds=60
    )
    _require_photo_search()
    url = valid_web_url(product_url.strip())
    if url is None:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "INVALID_PRODUCT_URL",
            "The product link must be a web address starting with http:// or https://",
        )
    item = await ItemService(db).get_by_id_for_update(item_id, current_user.id)
    if item is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    if item.status == ItemStatus.processing and item.processing_kind is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "ITEM_BUSY", "Item has a background job in progress"
        )
    matches = (
        await db.scalars(
            select(PhotoSuggestion)
            .where(
                PhotoSuggestion.item_id == item.id,
                PhotoSuggestion.status.in_(
                    [PhotoSuggestionStatus.accepted, PhotoSuggestionStatus.pending]
                ),
            )
            .order_by(PhotoSuggestion.created_at.desc())
            .with_for_update()
        )
    ).all()
    for match in matches:
        if match.status == PhotoSuggestionStatus.pending:
            # Found but never used: its photos are only the suggestion's, so they go.
            files = [suggestion_files(image) for image in match.images]
            match.status = PhotoSuggestionStatus.declined
            match.decided_at = datetime.now(UTC)
            match.images.clear()
            await db.commit()
            for paths in files:
                ImageService().delete_images(paths)
            continue
        if await undo_suggestion(db, item, match) == UndoOutcome.changed:
            # The owner's own photo is gone (a tag photo, deleted once kept) or the photos were
            # changed by hand: the item keeps the photos it has, only the match is dropped. The
            # rows go but not the files, which the item still uses.
            match.status = PhotoSuggestionStatus.declined
            match.reviewed_at = datetime.now(UTC)
            match.images.clear()
            await db.commit()
        item = await ItemService(db).get_by_id_for_update(item_id, current_user.id)
        if item is None:
            raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    await _check_searchable(db, item)
    # The owner's own link is the item's product page from now on.
    item.tags = {**(item.tags or {}), "source_url": url}
    hint = PhotoSearchHint(item_id=item.id, product_url=url, notes=(notes or "").strip() or None)
    await _reuse_last_label(db, item, hint)
    await _store_hint_and_queue(db, item, hint)
    return SearchRequested()


def _require_photo_search() -> None:
    if not get_settings().photo_search_active:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "PHOTO_SEARCH_DISABLED", "Photo search is turned off"
        )


@router.post("/label/read", response_model=LabelFields)
async def read_label_photo(
    current_user: Annotated[User, Depends(get_current_user)],
    label: Annotated[UploadFile, File()],
) -> LabelFields:
    """Scan the label, step 1: read what the tag says, and its QR code and barcode. Nothing is
    stored."""
    await rate_limit_by_user(
        current_user.id, "label-read", max_requests=LABEL_READS_PER_MINUTE, window_seconds=60
    )
    _require_photo_search()
    content = await _read_label_photo(label)
    try:
        fields, (product_url, barcode) = await asyncio.gather(
            read_label(content), asyncio.to_thread(tag_codes_or_none, content)
        )
    except PhotoSearchError as e:
        logger.info(f"Label read for user {current_user.id} gave no usable answer: {e}")
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "LABEL_NOT_READ", "The label could not be read"
        ) from None
    except ValueError as e:
        # Too many pixels, or not decodable after all.
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INVALID_IMAGE") from None
    except Exception as e:
        logger.warning(f"Label read for user {current_user.id} failed: {type(e).__name__}: {e}")
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "LABEL_NOT_READ", "The label could not be read"
        ) from None
    fields.product_url, fields.barcode = product_url, barcode
    return fields


def _label_notes(
    article_number: str | None,
    colour: str | None,
    size: str | None,
    material: str | None,
    barcode: str | None = None,
) -> str | None:
    """The tag's details for the search, the article number first (see item_context)."""
    lines = [
        f"{ARTICLE_NUMBER_PREFIX} {article_number}" if article_number else None,
        f"Barcode (EAN/UPC): {barcode}" if barcode else None,
        f"Colour on the tag: {colour}" if colour else None,
        f"Size: {size}" if size else None,
        f"Material: {material}" if material else None,
    ]
    return "\n".join(line for line in lines if line) or None


@router.post("/label/items", response_model=ItemResponse, status_code=status.HTTP_201_CREATED)
async def create_item_from_label(
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    label: Annotated[UploadFile, File()],
    image: Annotated[UploadFile | None, File()] = None,
    type: Annotated[str | None, Form(max_length=50)] = None,
    name: Annotated[str | None, Form(max_length=100)] = None,
    brand: Annotated[str | None, Form(max_length=100)] = None,
    primary_color: Annotated[str | None, Form(max_length=50)] = None,
    product_name: Annotated[str | None, Form(max_length=300)] = None,
    article_number: Annotated[str | None, Form(max_length=100)] = None,
    colour: Annotated[str | None, Form(max_length=100)] = None,
    size: Annotated[str | None, Form(max_length=50)] = None,
    material: Annotated[str | None, Form(max_length=200)] = None,
    shop: Annotated[str | None, Form(max_length=100)] = None,
) -> ItemResponse:
    """Scan the label, step 3: add the item from its photo with the reviewed details, keep the
    tag photo and details as its search hint, and start its photo search straight away.

    Without an item photo the tag photo is the item's photo until the search swaps it, and the
    search is told so ("label only"), so keeping the swap deletes it. That tag photo is not
    AI-tagged: the item keeps the reviewed details until a found photo is used."""
    await rate_limit_by_user(
        current_user.id, "photo-search", max_requests=SEARCHES_PER_MINUTE, window_seconds=60
    )
    _require_photo_search()
    label_content = await _read_label_photo(label)
    # The tag's QR code and barcode, read from the full-size photo before it is scaled down.
    product_url, barcode = await asyncio.to_thread(tag_codes_or_none, label_content)
    paths = await _store_label(label, current_user.id, label_content)
    item_data = ItemCreate(
        type=_clean(type) or "unknown",
        name=_clean(name),
        brand=_clean(brand),
        primary_color=_clean(primary_color),
    )
    if image is None:
        await label.seek(0)
    try:
        # A tag photo standing in for the item is not tagged as if it were the garment (nor its
        # background removed): the reviewed details stand until a found photo is used, which
        # tags the item from the listing.
        item = await _store_new_item(
            db, current_user, image or label, item_data, skip_ai=image is None
        )
    except Exception:
        # A bad item photo or a duplicate: nothing is added, so the tag photo goes too.
        ImageService().delete_images(stored_files(paths))
        raise
    # Size and article number stay on the item itself as well as in the search hint.
    on_tag = {"size": (_clean(size) or "")[:32], "article_number": _clean(article_number)}
    if any(on_tag.values()):
        item.tags = {**(item.tags or {}), **{k: v for k, v in on_tag.items() if v}}
    hint = PhotoSearchHint(
        item_id=item.id,
        brand=_clean(brand),
        shop=_clean(shop),
        product_name=_clean(product_name),
        # The page the tag's QR code opens; the search starts from it.
        product_url=product_url,
        notes=_label_notes(
            _clean(article_number), _clean(colour), _clean(size), _clean(material), barcode
        ),
        label_image_path=paths["image_path"],
        label_medium_path=paths.get("medium_path"),
        label_thumbnail_path=paths.get("thumbnail_path"),
    )
    db.add(hint)
    await db.commit()
    await db.refresh(item, attribute_names=["tags", "updated_at"])
    # The item is added either way; if the queue is down it waits in Not found, details kept.
    await _queue_search(db, item, hint, [] if image else [LABEL_ONLY])
    return ItemResponse.model_validate(item).set_image_urls_enabled(
        can_include_signed_image_urls(request)
    )


# --- Scan a receipt --------------------------------------------------------------------------

RECEIPT_READS_PER_MINUTE = 10
RECEIPT_APPLIES_PER_MINUTE = 5
# Items offered for each receipt line, best first.
MAX_LINE_MATCHES = 6
# A line's best item is chosen for the owner only from this score up (see _match_score).
SUGGEST_SCORE = 5
SAME_SHOP_RATIO = 0.8


class ReceiptLineOut(BaseModel):
    description: str | None = None
    brand: str | None = None
    article_number: str | None = None
    colour: str | None = None
    size: str | None = None
    price: Decimal | None = None
    item_type: str | None = None
    primary_color: str | None = None
    matches: list[MatchingItem] = []
    suggested_item_id: UUID | None = None


class ReceiptOut(BaseModel):
    shop: str | None = None
    purchase_date: date | None = None
    currency: str | None = None
    lines: list[ReceiptLineOut] = []


class ReceiptApplyLine(BaseModel):
    # The item the line is; without one, a new item is added for the line.
    item_id: UUID | None = None
    # Whose wardrobe the line belongs to (a family member); the signed-in person by default.
    user_id: UUID | None = None
    item_type: str | None = Field(default=None, max_length=50)
    primary_color: ColorName | None = None
    description: str | None = Field(default=None, max_length=300)
    brand: str | None = Field(default=None, max_length=100)
    article_number: str | None = Field(default=None, max_length=100)
    colour: str | None = Field(default=None, max_length=100)
    size: str | None = Field(default=None, max_length=50)
    price: Decimal | None = Field(default=None, ge=0, le=MAX_PRICE, decimal_places=2)


class ReceiptApply(BaseModel):
    shop: str | None = Field(default=None, max_length=100)
    purchase_date: date | None = None
    lines: list[ReceiptApplyLine] = Field(min_length=1, max_length=MAX_LINES)


class ReceiptLineResult(BaseModel):
    item_id: UUID | None
    state: Literal["searching", "has_photos", "running", "not_found", "failed"]


class ReceiptApplied(BaseModel):
    results: list[ReceiptLineResult]


def _shop_key(value: str | None) -> str:
    return "".join(c for c in (value or "").lower() if c.isalnum())


def _same_shop(a: str | None, b: str | None) -> bool:
    """'H&m' and 'H&M', 'Berska' and 'Bershka' are the same shop."""
    a, b = _shop_key(a), _shop_key(b)
    return bool(a and b) and (a == b or SequenceMatcher(None, a, b).ratio() >= SAME_SHOP_RATIO)


def _match_score(
    line: ReceiptLine, item: ClothingItem, shops: set[str], has_photos: bool, shop: str | None
) -> int:
    """How well an item fits a receipt line: type 4, colour 3, shop or brand 3, and 1 for an
    item still without found photos, which is what a receipt is mostly scanned for."""
    score = 0
    if line.item_type and line.item_type == item.type:
        score += 4
    if line.primary_color and line.primary_color == item.primary_color:
        score += 3
    names = [line.brand, shop]
    if any(_same_shop(name, known) for name in names for known in [*shops, item.brand]):
        score += 3
    if not has_photos:
        score += 1
    return score


def match_receipt_lines(
    receipt: Receipt,
    items: list[ClothingItem],
    shops: dict[UUID, set[str]],
    with_photos: set[UUID],
) -> list[tuple[list[ClothingItem], ClothingItem | None]]:
    """For each line: the items that may be it, best first, and the one chosen for the owner.

    An item is chosen for one line at most, the best scores first, and only for a line of its
    own type: the same colour from the same shop is offered, not chosen.
    """
    scored = [
        [
            (
                _match_score(
                    line, item, shops.get(item.id, set()), item.id in with_photos, receipt.shop
                ),
                item,
            )
            for item in items
        ]
        for line in receipt.lines
    ]
    ranked = [
        [item for score, item in sorted(row, key=lambda p: -p[0]) if score > 1][:MAX_LINE_MATCHES]
        for row in scored
    ]
    chosen: list[ClothingItem | None] = [None] * len(receipt.lines)
    taken: set[UUID] = set()
    pairs = sorted(
        ((score, n, item) for n, row in enumerate(scored) for score, item in row),
        key=lambda p: -p[0],
    )
    for score, n, item in pairs:
        if score < SUGGEST_SCORE:
            break
        if chosen[n] is None and item.id not in taken and receipt.lines[n].item_type == item.type:
            chosen[n] = item
            taken.add(item.id)
    return list(zip(ranked, chosen, strict=True))


@router.post("/receipt/read", response_model=ReceiptOut)
async def read_receipt_photo(
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    receipt: Annotated[UploadFile, File()],
) -> ReceiptOut:
    """Scan a receipt, step 1: read the clothing on a receipt or an order screenshot, and offer
    the owner's items that may be each line. Nothing is stored."""
    await rate_limit_by_user(
        current_user.id, "receipt-read", max_requests=RECEIPT_READS_PER_MINUTE, window_seconds=60
    )
    _require_photo_search()
    content = await _read_label_photo(receipt)
    try:
        read = await read_receipt(content)
    except PhotoSearchError as e:
        logger.info(f"Receipt read for user {current_user.id} gave no usable answer: {e}")
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "RECEIPT_NOT_READ",
            "The receipt could not be read",
        ) from None
    except ValueError as e:
        raise http_error(status.HTTP_400_BAD_REQUEST, e, "INVALID_IMAGE") from None
    except Exception as e:
        logger.warning(f"Receipt read for user {current_user.id} failed: {type(e).__name__}: {e}")
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "RECEIPT_NOT_READ", "The receipt could not be read"
        ) from None

    # A receipt can hold clothes for the whole family: every member's items are offered.
    items = (
        await db.scalars(
            select(ClothingItem).where(
                ClothingItem.user_id.in_(await _household(db, current_user)),
                ClothingItem.is_archived.is_(False),
            )
        )
    ).all()
    ids = [item.id for item in items]
    shops: dict[UUID, set[str]] = {}
    for item_id, shop in (
        await db.execute(
            select(PhotoSearchHint.item_id, PhotoSearchHint.shop)
            .where(PhotoSearchHint.item_id.in_(ids), PhotoSearchHint.shop.is_not(None))
            .distinct()
        )
    ).all():
        shops.setdefault(item_id, set()).add(shop)
    with_photos = set(
        (
            await db.scalars(
                select(PhotoSuggestion.item_id).where(
                    PhotoSuggestion.item_id.in_(ids),
                    PhotoSuggestion.status == PhotoSuggestionStatus.accepted,
                )
            )
        ).all()
    )
    urls_on = can_include_signed_image_urls(request)
    matched = match_receipt_lines(read, list(items), shops, with_photos)
    return ReceiptOut(
        shop=read.shop,
        purchase_date=read.purchase_date,
        currency=read.currency,
        lines=[
            ReceiptLineOut(
                **line.model_dump(),
                matches=[_item(item, urls_on) for item in ranked],
                suggested_item_id=chosen.id if chosen else None,
            )
            for line, (ranked, chosen) in zip(read.lines, matched, strict=True)
        ],
    )


async def _household(db: AsyncSession, user: User) -> list[UUID]:
    """The user and the active members of their family."""
    if user.family_id is None:
        return [user.id]
    return list(
        (
            await db.scalars(
                select(User.id).where(User.family_id == user.family_id, User.is_active.is_(True))
            )
        ).all()
    )


def _receipt_hint(item: ClothingItem, shop: str | None, line: ReceiptApplyLine) -> PhotoSearchHint:
    return PhotoSearchHint(
        item_id=item.id,
        brand=_clean(line.brand),
        shop=_clean(shop),
        product_name=_clean(line.description),
        notes=_label_notes(
            _clean(line.article_number), _clean(line.colour), _clean(line.size), None
        ),
    )


def _keep_receipt_details(item: ClothingItem, body: ReceiptApply, line: ReceiptApplyLine) -> None:
    """What the owner did not fill in themselves comes from the receipt."""
    if item.purchase_price is None and line.price is not None:
        item.purchase_price = line.price
    if item.purchase_date is None and body.purchase_date is not None:
        item.purchase_date = body.purchase_date
    on_receipt = {
        "size": (_clean(line.size) or "")[:32],
        "article_number": _clean(line.article_number),
    }
    new_tags = {k: v for k, v in on_receipt.items() if v and not (item.tags or {}).get(k)}
    if new_tags:
        item.tags = {**(item.tags or {}), **new_tags}


async def _add_receipt_item(
    db: AsyncSession,
    owner_id: UUID,
    receipt: bytes,
    body: ReceiptApply,
    line: ReceiptApplyLine,
) -> ReceiptLineResult:
    """A new item for a line: a copy of the receipt stands in for its photo until the search
    finds the product (as a tag photo does for Scan the label), so keeping the swap deletes it."""
    paths = await ImageService().process_and_store(
        user_id=owner_id, image_data=receipt, original_filename="receipt.jpg"
    )
    # Every line of the receipt has this picture: it is no sign of a duplicate item.
    paths.pop("image_hash", None)
    item_service = ItemService(db)
    item = await item_service.create(
        owner_id,
        ItemCreate(
            type=line.item_type or "unknown",
            name=(_clean(line.description) or "")[:100] or None,
            brand=_clean(line.brand),
            primary_color=line.primary_color,
        ),
        paths,
    )
    # Not AI-tagged: a receipt is no photo of the garment. A found photo tags it once used.
    await item_service.mark_pending(item, set_ready=True)
    _keep_receipt_details(item, body, line)
    hint = _receipt_hint(item, body.shop, line)
    db.add(hint)
    await db.commit()
    queued = await _queue_search(db, item, hint, [LABEL_ONLY, RECEIPT_LINE])
    return ReceiptLineResult(item_id=item.id, state="searching" if queued else "failed")


@router.post("/receipt/apply", response_model=ReceiptApplied)
async def apply_receipt(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    data: Annotated[str, Form(max_length=50_000)],
    receipt: Annotated[UploadFile | None, File()] = None,
) -> ReceiptApplied:
    """Scan a receipt, step 2: for each line matched to an item, keep the receipt's details on
    the item and search for its photos with them; for each line without one, add a new item to
    the chosen family member's wardrobe and search for its photos. data is the ReceiptApply
    JSON; the receipt photo is needed only for new items."""
    await rate_limit_by_user(
        current_user.id, "receipt-apply", max_requests=RECEIPT_APPLIES_PER_MINUTE, window_seconds=60
    )
    _require_photo_search()
    try:
        body = ReceiptApply.model_validate_json(data)
    except ValidationError as e:
        raise RequestValidationError(e.errors()) from None
    content = None
    if any(line.item_id is None for line in body.lines):
        if receipt is None:
            raise CodedHTTPException(
                status.HTTP_400_BAD_REQUEST, "INVALID_IMAGE", "The receipt photo is missing"
            )
        content = await _read_label_photo(receipt)
    household = set(await _household(db, current_user))
    results: list[ReceiptLineResult] = []
    seen: set[UUID] = set()
    for line in body.lines:
        owner_id = line.user_id or current_user.id
        if owner_id not in household:
            results.append(ReceiptLineResult(item_id=line.item_id, state="not_found"))
            continue
        if line.item_id is None:
            assert content is not None
            try:
                results.append(await _add_receipt_item(db, owner_id, content, body, line))
            except ValueError as e:
                raise http_error(status.HTTP_400_BAD_REQUEST, e, "INVALID_IMAGE") from None
            continue
        if line.item_id in seen:
            continue
        seen.add(line.item_id)
        item = await ItemService(db).get_by_id_for_update(line.item_id, owner_id)
        if item is None:
            results.append(ReceiptLineResult(item_id=line.item_id, state="not_found"))
            continue
        _keep_receipt_details(item, body, line)
        await db.commit()
        try:
            await _check_searchable(db, item)
        except CodedHTTPException as e:
            state = "running" if e.error_code == "PHOTO_SEARCH_RUNNING" else "has_photos"
            results.append(ReceiptLineResult(item_id=item.id, state=state))
            continue
        hint = _receipt_hint(item, body.shop, line)
        await _reuse_last_label(db, item, hint)
        try:
            await _store_hint_and_queue(db, item, hint)
        except CodedHTTPException:
            results.append(ReceiptLineResult(item_id=item.id, state="failed"))
            continue
        results.append(ReceiptLineResult(item_id=item.id, state="searching"))
    return ReceiptApplied(results=results)
