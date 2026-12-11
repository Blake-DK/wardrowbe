"""Virtual try-on: the owner's full-body photo and garments rendered onto it.

Hidden (503 TRY_ON_DISABLED) while TRYON_COMFYUI_URL is empty, except the DELETEs, so people
can always remove their photo and results. Only the owner reaches these routes: they are
refused while acting as a family member (see app.utils.auth).
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from arq import create_pool
from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import get_settings
from app.database import DbSession
from app.models.item import ClothingItem
from app.models.outfit import Outfit
from app.models.try_on import GarmentTryOn, GarmentTryOnStatus, OutfitTryOn, TryOnPhoto
from app.models.user import User
from app.services.image_service import ImageService, ImageTooLargeError
from app.services.try_on import outfit_garments, try_on_defaults, try_on_layers
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException, http_error
from app.utils.signed_urls import sign_image_url, sign_optional
from app.utils.uploads import UploadTooLargeError, read_upload_within_limit
from app.workers.outfit_try_on import (
    outfit_items,
    outfit_try_on_job_timeout_seconds,
    picked_items,
)
from app.workers.queues import IMAGE_QUEUE
from app.workers.settings import get_redis_settings

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Try-on"])

Category = Literal["upper", "lower", "overall"]
Arms = Literal["keep", "repaint"]
ACTIVE = (GarmentTryOnStatus.pending, GarmentTryOnStatus.processing)


def require_enabled() -> None:
    if not get_settings().try_on_enabled:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "TRY_ON_DISABLED", "Try-on is not set up"
        )


ENABLED = [Depends(require_enabled)]
CurrentUser = Annotated[User, Depends(get_current_user)]


class TryOnPhotoResponse(BaseModel):
    image_url: str
    medium_url: str | None
    updated_at: datetime | None


class TryOnDefaults(BaseModel):
    category: Category
    arms: Arms


class TryOnResponse(BaseModel):
    id: UUID
    item_id: UUID | None
    item_name: str | None
    garment_url: str | None
    category: Category
    arms: Arms
    status: GarmentTryOnStatus
    error_code: str | None
    result_url: str | None
    result_medium_url: str | None
    duration_seconds: float | None
    created_at: datetime
    completed_at: datetime | None


def _photo_response(photo: TryOnPhoto) -> TryOnPhotoResponse:
    return TryOnPhotoResponse(
        image_url=sign_image_url(photo.image_path),
        medium_url=sign_optional(photo.medium_path),
        updated_at=photo.updated_at,
    )


def _response(row: GarmentTryOn, item: ClothingItem | None) -> TryOnResponse:
    garment = row.garment_path or (item.medium_path or item.image_path if item else None)
    return TryOnResponse(
        id=row.id,
        item_id=row.item_id,
        item_name=item.name if item else None,
        garment_url=sign_optional(garment),
        category=row.category,
        arms=row.arms,
        status=row.status,
        error_code=row.error_code,
        result_url=sign_optional(row.result_path),
        result_medium_url=sign_optional(row.result_medium_path, row.result_path),
        duration_seconds=row.duration_seconds,
        created_at=row.created_at,
        completed_at=row.completed_at,
    )


def _refuse_child(user: User) -> None:
    # A body photo of a child is not something to send for rendering.
    if user.life_stage == "child":
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN, "TRY_ON_NOT_FOR_CHILDREN", "Try-on is for adults only"
        )


async def _read_image(upload: UploadFile) -> tuple[bytes, str]:
    try:
        data = await read_upload_within_limit(upload, get_settings().max_upload_size_mb)
    except UploadTooLargeError as e:
        raise http_error(status.HTTP_413_CONTENT_TOO_LARGE, e, "IMAGE_TOO_LARGE") from None
    return data, Path(upload.filename or "").suffix.lower() or ".jpg"


async def _store(user_id: UUID, upload: UploadFile) -> dict[str, str]:
    data, extension = await _read_image(upload)
    try:
        return await asyncio.to_thread(ImageService().store_try_on_image, user_id, data, extension)
    except ImageTooLargeError as e:
        raise http_error(status.HTTP_413_CONTENT_TOO_LARGE, e, "IMAGE_TOO_LARGE") from None
    except ValueError:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST, "INVALID_IMAGE", "Not a readable image"
        ) from None


def _delete_files(paths: list[str | None]) -> None:
    try:
        ImageService().delete_images({p: p for p in paths if p})
    except OSError:
        logger.warning("Could not delete %d try-on file(s)", len(paths))


@router.get(
    "/users/me/try-on-photo", response_model=TryOnPhotoResponse | None, dependencies=ENABLED
)
async def get_photo(db: DbSession, current_user: CurrentUser) -> TryOnPhotoResponse | None:
    photo = await db.get(TryOnPhoto, current_user.id)
    return _photo_response(photo) if photo else None


@router.put("/users/me/try-on-photo", response_model=TryOnPhotoResponse, dependencies=ENABLED)
async def put_photo(
    db: DbSession, current_user: CurrentUser, image: Annotated[UploadFile, File()]
) -> TryOnPhotoResponse:
    _refuse_child(current_user)
    paths = await _store(current_user.id, image)
    photo = await db.get(TryOnPhoto, current_user.id)
    old = photo.file_paths if photo else []
    if photo is None:
        photo = TryOnPhoto(user_id=current_user.id, **paths)
        db.add(photo)
    else:
        photo.image_path = paths["image_path"]
        photo.medium_path = paths["medium_path"]
        photo.content_hash = paths["content_hash"]
        photo.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(photo)
    _delete_files(old)
    return _photo_response(photo)


@router.delete("/users/me/try-on-photo", status_code=status.HTTP_204_NO_CONTENT)
async def delete_photo(db: DbSession, current_user: CurrentUser) -> Response:
    photo = await db.get(TryOnPhoto, current_user.id)
    if photo:
        paths = photo.file_paths
        await db.delete(photo)
        await db.commit()
        _delete_files(paths)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _own_item(db: DbSession, user: User, item_id: UUID) -> ClothingItem:
    item = await db.scalar(
        select(ClothingItem).where(ClothingItem.id == item_id, ClothingItem.user_id == user.id)
    )
    if item is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    return item


@router.get(
    "/try-on/items/{item_id}/defaults",
    response_model=TryOnDefaults | None,
    dependencies=ENABLED,
)
async def item_defaults(
    item_id: UUID, db: DbSession, current_user: CurrentUser
) -> TryOnDefaults | None:
    """The category and arms setting for an item, or null when it cannot be tried on."""
    item = await _own_item(db, current_user, item_id)
    found = try_on_defaults(item.type, item.subtype)
    return TryOnDefaults(category=found[0], arms=found[1]) if found else None


async def _enqueue(try_on_id: UUID, job: str = "generate_try_on", prefix: str = "try-on") -> None:
    redis = await create_pool(get_redis_settings())
    try:
        await redis.enqueue_job(
            job,
            str(try_on_id),
            _job_id=f"{prefix}:{try_on_id}",
            _queue_name=IMAGE_QUEUE,
        )
    finally:
        await redis.aclose()


@router.post(
    "/try-on",
    response_model=TryOnResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=ENABLED,
)
async def create_try_on(
    db: DbSession,
    current_user: CurrentUser,
    item_id: Annotated[UUID | None, Form()] = None,
    garment: Annotated[UploadFile | None, File()] = None,
    category: Annotated[Category | None, Form()] = None,
    arms: Annotated[Arms | None, Form()] = None,
) -> TryOnResponse:
    """Start a render of a wardrobe item or an uploaded garment photo on the owner's photo."""
    _refuse_child(current_user)
    if (item_id is None) == (garment is None):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "TRY_ON_ONE_GARMENT",
            "Choose a wardrobe item or upload one garment photo",
        )
    if await db.get(TryOnPhoto, current_user.id) is None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_NO_PHOTO", "Add your full-body photo first"
        )
    # One at a time; a job older than its own timeout has died with its worker.
    cutoff = datetime.now(UTC) - timedelta(seconds=get_settings().tryon_timeout * 2 + 120)
    running = await db.scalar(
        select(GarmentTryOn.id).where(
            GarmentTryOn.user_id == current_user.id,
            GarmentTryOn.status.in_(ACTIVE),
            GarmentTryOn.created_at > cutoff,
        )
    )
    if running is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_IN_PROGRESS", "A try-on is already running"
        )

    item = None
    garment_path = None
    if item_id is not None:
        item = await _own_item(db, current_user, item_id)
        found = try_on_defaults(item.type, item.subtype)
        if found is None and category is None:
            raise CodedHTTPException(
                status.HTTP_400_BAD_REQUEST,
                "TRY_ON_NOT_WEARABLE",
                "This item cannot be tried on",
            )
        if found is not None:
            category, arms = category or found[0], arms or found[1]
    else:
        if category is None:
            raise CodedHTTPException(
                status.HTTP_400_BAD_REQUEST, "TRY_ON_CATEGORY", "Choose where the garment goes"
            )
        garment_path = (await _store(current_user.id, garment))["image_path"]
    arms = arms or ("keep" if category == "overall" else "repaint")

    row = GarmentTryOn(
        user_id=current_user.id,
        item_id=item_id,
        garment_path=garment_path,
        category=category,
        arms=arms,
        status=GarmentTryOnStatus.pending,
        created_at=datetime.now(UTC),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    try:
        await _enqueue(row.id)
    except Exception as e:
        logger.warning("Could not queue try-on %s: %s", row.id, type(e).__name__)
        row.status = GarmentTryOnStatus.failed
        row.error_code = "TRY_ON_QUEUE_FAILED"
        await db.commit()
    return _response(row, item)


async def _with_items(db: DbSession, rows: list[GarmentTryOn]) -> list[TryOnResponse]:
    ids = {r.item_id for r in rows if r.item_id}
    items = (
        {i.id: i for i in await db.scalars(select(ClothingItem).where(ClothingItem.id.in_(ids)))}
        if ids
        else {}
    )
    return [_response(r, items.get(r.item_id)) for r in rows]


@router.get("/try-on", response_model=list[TryOnResponse], dependencies=ENABLED)
async def list_try_ons(
    db: DbSession,
    current_user: CurrentUser,
    category: Annotated[Category | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TryOnResponse]:
    query = select(GarmentTryOn).where(GarmentTryOn.user_id == current_user.id)
    if category:
        query = query.where(GarmentTryOn.category == category)
    rows = list(await db.scalars(query.order_by(GarmentTryOn.created_at.desc()).limit(limit)))
    return await _with_items(db, rows)


async def _own_try_on(db: DbSession, user: User, try_on_id: UUID) -> GarmentTryOn:
    row = await db.get(GarmentTryOn, try_on_id)
    if row is None or row.user_id != user.id:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "TRY_ON_NOT_FOUND", "Try-on not found")
    return row


@router.get("/try-on/{try_on_id}", response_model=TryOnResponse, dependencies=ENABLED)
async def get_try_on(try_on_id: UUID, db: DbSession, current_user: CurrentUser) -> TryOnResponse:
    row = await _own_try_on(db, current_user, try_on_id)
    return (await _with_items(db, [row]))[0]


@router.delete("/try-on/{try_on_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_try_on(try_on_id: UUID, db: DbSession, current_user: CurrentUser) -> Response:
    row = await _own_try_on(db, current_user, try_on_id)
    if row.status == GarmentTryOnStatus.processing:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_IN_PROGRESS", "Wait for this try-on to finish"
        )
    paths = row.file_paths
    await db.delete(row)
    await db.commit()
    _delete_files(paths)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Whole-outfit try-on -----------------------------------------------------------------------


class OutfitTryOnResponse(BaseModel):
    id: UUID
    # A saved look's try-on, or None for items picked on the Try on page.
    outfit_id: UUID | None
    # The picked items' names, in the order picked (empty for a saved look).
    item_names: list[str] = []
    status: GarmentTryOnStatus
    # "2 of 4 garments": done of garments.
    garments: int
    done: int
    current_item_id: UUID | None
    failed_item_id: UUID | None
    error_code: str | None
    # The finished image, or the last good one after a failure.
    result_url: str | None
    result_medium_url: str | None
    duration_seconds: float | None
    created_at: datetime
    completed_at: datetime | None


def _outfit_response(row: OutfitTryOn, item_names: list[str] | None = None) -> OutfitTryOnResponse:
    return OutfitTryOnResponse(
        id=row.id,
        outfit_id=row.outfit_id,
        item_names=item_names or [],
        status=row.status,
        garments=row.garments,
        done=row.done,
        current_item_id=row.current_item_id,
        failed_item_id=row.failed_item_id,
        error_code=row.error_code,
        result_url=sign_optional(row.result_path),
        result_medium_url=sign_optional(row.result_medium_path, row.result_path),
        duration_seconds=row.duration_seconds,
        created_at=row.created_at,
        completed_at=row.completed_at,
    )


async def _own_outfit(db: DbSession, user: User, outfit_id: UUID) -> Outfit:
    outfit = await db.scalar(
        select(Outfit).where(Outfit.id == outfit_id, Outfit.user_id == user.id)
    )
    if outfit is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found")
    return outfit


@router.post(
    "/try-on/outfits/{outfit_id}",
    response_model=OutfitTryOnResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=ENABLED,
)
async def start_outfit_try_on(
    outfit_id: UUID, db: DbSession, current_user: CurrentUser
) -> OutfitTryOnResponse:
    """Try on the whole outfit: every clothing garment in turn, in the background."""
    _refuse_child(current_user)
    outfit = await _own_outfit(db, current_user, outfit_id)
    if await db.get(TryOnPhoto, current_user.id) is None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_NO_PHOTO", "Add your full-body photo first"
        )
    if not outfit_garments(await outfit_items(db, outfit.id)):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "TRY_ON_NO_GARMENTS",
            "This outfit has no clothes that can be tried on",
        )
    row = await _queue_outfit_try_on(db, OutfitTryOn(user_id=current_user.id, outfit_id=outfit.id))
    return _outfit_response(row)


async def _queue_outfit_try_on(db: DbSession, row: OutfitTryOn) -> OutfitTryOn:
    """Store and queue a whole-outfit try-on; refused while one of the person's is running."""
    running = await db.scalar(
        select(OutfitTryOn.id).where(
            OutfitTryOn.user_id == row.user_id,
            OutfitTryOn.status.in_([s.value for s in ACTIVE]),
            OutfitTryOn.created_at > _outfit_try_on_cutoff(),
        )
    )
    if running is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_IN_PROGRESS", "A try-on is already running"
        )
    row.status = GarmentTryOnStatus.pending.value
    row.created_at = datetime.now(UTC)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    try:
        await _enqueue(row.id, "generate_outfit_try_on", "outfit-try-on")
    except Exception as e:
        logger.warning("Could not queue outfit try-on %s: %s", row.id, type(e).__name__)
        row.status = GarmentTryOnStatus.failed.value
        row.error_code = "TRY_ON_QUEUE_FAILED"
        await db.commit()
    return row


@router.get(
    "/try-on/outfits/{outfit_id}",
    response_model=OutfitTryOnResponse | None,
    dependencies=ENABLED,
)
async def get_outfit_try_on(
    outfit_id: UUID, db: DbSession, current_user: CurrentUser
) -> OutfitTryOnResponse | None:
    """The outfit's newest whole-outfit try-on (running, done or failed), or null."""
    await _own_outfit(db, current_user, outfit_id)
    row = await db.scalar(
        select(OutfitTryOn)
        .where(OutfitTryOn.outfit_id == outfit_id, OutfitTryOn.user_id == current_user.id)
        .order_by(OutfitTryOn.created_at.desc())
        .limit(1)
    )
    if row is not None and _mark_if_stale(row):
        await db.commit()
    return _outfit_response(row) if row else None


@router.delete("/try-on/outfits/{outfit_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_outfit_try_on(
    outfit_id: UUID, db: DbSession, current_user: CurrentUser
) -> Response:
    """Delete the look's try-on pictures, files included."""
    await _own_outfit(db, current_user, outfit_id)
    rows = list(
        await db.scalars(
            select(OutfitTryOn).where(
                OutfitTryOn.outfit_id == outfit_id, OutfitTryOn.user_id == current_user.id
            )
        )
    )
    if not rows:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "TRY_ON_NOT_FOUND", "Try-on not found")
    if any(row.status == GarmentTryOnStatus.processing.value for row in rows):
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_IN_PROGRESS", "Wait for this try-on to finish"
        )
    paths = [path for row in rows for path in row.file_paths]
    for row in rows:
        await db.delete(row)
    await db.commit()
    _delete_files(paths)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _mark_if_stale(row: OutfitTryOn) -> bool:
    """A running row older than its job's timeout died with its worker: show it as failed so
    the person can try again. True when it changed."""
    if row.status in [s.value for s in ACTIVE] and row.created_at <= _outfit_try_on_cutoff():
        row.status = GarmentTryOnStatus.failed.value
        row.error_code = "TRY_ON_TIMED_OUT"
        row.current_item_id = None
        row.completed_at = datetime.now(UTC)
        return True
    return False


# --- Several items picked on the Try on page ---------------------------------------------------

# One top, one bottom, one jumper and one jacket.
MAX_PICKED = 4


class PickedTryOnRequest(BaseModel):
    item_ids: Annotated[list[UUID], Field(min_length=2, max_length=MAX_PICKED)]


async def _picked_responses(db: DbSession, rows: list[OutfitTryOn]) -> list[OutfitTryOnResponse]:
    ids = {i for row in rows for i in row.item_ids or []}
    names = {}
    if ids:
        items = await db.scalars(select(ClothingItem).where(ClothingItem.id.in_(ids)))
        names = {item.id: item.name or item.type for item in items}
    return [
        _outfit_response(row, [names[i] for i in row.item_ids or [] if i in names]) for row in rows
    ]


@router.post(
    "/try-on-picks",
    response_model=OutfitTryOnResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=ENABLED,
)
async def start_picked_try_on(
    body: PickedTryOnRequest, db: DbSession, current_user: CurrentUser
) -> OutfitTryOnResponse:
    """Try on several of the person's items together, like a saved look, in the background."""
    _refuse_child(current_user)
    if await db.get(TryOnPhoto, current_user.id) is None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_NO_PHOTO", "Add your full-body photo first"
        )
    item_ids = list(dict.fromkeys(body.item_ids))
    items = await picked_items(db, current_user.id, item_ids)
    if len(items) != len(item_ids):
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    if not outfit_garments(items):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "TRY_ON_NO_GARMENTS",
            "None of these items can be tried on",
        )
    taken = [layer for item in items for layer in try_on_layers(item.type)]
    if len(taken) != len(set(taken)):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "TRY_ON_SAME_LAYER",
            "Pick one item per layer: one top, one bottom, one jumper and one jacket",
        )
    row = await _queue_outfit_try_on(db, OutfitTryOn(user_id=current_user.id, item_ids=item_ids))
    return (await _picked_responses(db, [row]))[0]


@router.get("/try-on-picks", response_model=list[OutfitTryOnResponse], dependencies=ENABLED)
async def list_picked_try_ons(
    db: DbSession, current_user: CurrentUser
) -> list[OutfitTryOnResponse]:
    """The person's try-ons of picked items, newest first."""
    rows = list(
        await db.scalars(
            select(OutfitTryOn)
            .where(OutfitTryOn.user_id == current_user.id, OutfitTryOn.outfit_id.is_(None))
            .order_by(OutfitTryOn.created_at.desc())
            .limit(100)
        )
    )
    # Every row is checked (no short-circuit), then one commit.
    stale = [row for row in rows if _mark_if_stale(row)]
    if stale:
        await db.commit()
    return await _picked_responses(db, rows)


@router.delete("/try-on-picks/{try_on_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_picked_try_on(
    try_on_id: UUID, db: DbSession, current_user: CurrentUser
) -> Response:
    row = await db.scalar(
        select(OutfitTryOn).where(
            OutfitTryOn.id == try_on_id,
            OutfitTryOn.user_id == current_user.id,
            OutfitTryOn.outfit_id.is_(None),
        )
    )
    if row is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "TRY_ON_NOT_FOUND", "Try-on not found")
    if row.status == GarmentTryOnStatus.processing.value:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "TRY_ON_IN_PROGRESS", "Wait for this try-on to finish"
        )
    paths = row.file_paths
    await db.delete(row)
    await db.commit()
    _delete_files(paths)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _outfit_try_on_cutoff() -> datetime:
    # A job older than its own timeout has died with its worker.
    return datetime.now(UTC) - timedelta(seconds=outfit_try_on_job_timeout_seconds() + 60)
