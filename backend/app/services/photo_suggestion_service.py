"""Applying a found-photo suggestion to its item: used by the accept route, by the search job
when PHOTO_SEARCH_AUTO_APPLY is on, and by apply_pending_suggestions for ones already waiting.

The owner's own photo is never lost: it is kept as an extra photo, and when there is no room
for it the suggestion is not applied.
"""

import asyncio
import enum
import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from arq import create_pool
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import MAX_ADDITIONAL_IMAGES, ClothingItem, ItemImage, ItemStatus
from app.models.photo_suggestion import (
    PhotoSearchHint,
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
)
from app.services.image_service import ImageService
from app.services.item_service import delete_unshared_images
from app.services.photo_search import arrange
from app.workers.queues import TAGGING_QUEUE
from app.workers.settings import get_redis_settings

logger = logging.getLogger(__name__)

ITEM_NAME_MAX = 100
# The photo issue tagging gives a photo that shows mostly a tag or label (clothing_analysis.txt).
LABEL_ONLY = "label only"
# With LABEL_ONLY: the stand-in photo is a receipt (Scan a receipt), searched for one of its lines.
RECEIPT_LINE = "receipt line"
# A search request older than this with no end recorded is taken as lost, not running.
SEARCHING_WINDOW = timedelta(minutes=15)


class ApplyOutcome(enum.StrEnum):
    applied = "applied"
    not_found = "not_found"  # no pending suggestion for the item's current photo
    busy = "busy"  # a rotate or background-removal job is changing the photo
    extras_full = "extras_full"  # no room to keep the owner's photo as an extra one
    error = "error"


def suggestion_files(photo: PhotoSuggestion | PhotoSuggestionImage) -> dict[str, str | None]:
    return {
        "image_path": photo.image_path,
        "medium_path": photo.medium_path,
        "thumbnail_path": photo.thumbnail_path,
    }


async def pending_suggestion(
    db: AsyncSession, item: ClothingItem, *, for_update: bool = False
) -> PhotoSuggestion | None:
    # Only a suggestion for the photo the item shows now: one found for a photo the owner
    # has since replaced no longer applies.
    query = select(PhotoSuggestion).where(
        PhotoSuggestion.item_id == item.id,
        PhotoSuggestion.for_image_path == item.image_path,
        PhotoSuggestion.status == PhotoSuggestionStatus.pending,
        PhotoSuggestion.images.any(),
    )
    if for_update:
        query = query.with_for_update()
    return await db.scalar(query)


def running_search_filter():
    """A search request with no end recorded that is recent enough to still be running."""
    return and_(
        PhotoSearchHint.finished_at.is_(None),
        PhotoSearchHint.requested_at > datetime.now(UTC) - SEARCHING_WINDOW,
    )


async def searches_running(db: AsyncSession, item_ids: list[UUID]) -> dict[UUID, datetime]:
    """When the running photo search of each of these items started; items without one are left
    out. Lets the wardrobe show that an item is still being worked on."""
    if not item_ids:
        return {}
    rows = await db.execute(
        select(PhotoSearchHint.item_id, func.min(PhotoSearchHint.requested_at))
        .where(PhotoSearchHint.item_id.in_(item_ids), running_search_filter())
        .group_by(PhotoSearchHint.item_id)
    )
    return dict(rows.all())


async def apply_suggestion(
    db: AsyncSession, item: ClothingItem, suggestion: PhotoSuggestion
) -> ApplyOutcome:
    """Use the found photos and commit: the best front (else the best worn front, else the best
    photo) becomes the main photo, the owner's photo is kept as the first extra one, and the
    back and other views fill the extra slots that are left. Photos that do not fit are deleted.

    When the owner's photo was only the item's tag (Scan the label), it has done its job: it is
    deleted rather than kept, and the swap counts as reviewed, since undo would only bring the
    tag back. The tag photo itself stays on the item's search hint.

    The caller holds the item and the suggestion locked (SELECT ... FOR UPDATE) with
    additional_images loaded. Nothing changes and nothing is committed when the outcome is
    busy or extras_full.
    """
    if item.status == ItemStatus.processing and item.processing_kind is not None:
        return ApplyOutcome.busy
    tag_only = LABEL_ONLY in (suggestion.quality_issues or [])
    owner_slots = 0 if tag_only else 1
    room = MAX_ADDITIONAL_IMAGES - len(item.additional_images)
    if room < owner_slots:
        return ApplyOutcome.extras_full

    main, *others = arrange(list(suggestion.images))
    # The owner's own photo always comes first among the extras; found photos fill what is left.
    owner_photo = (item.image_path, item.thumbnail_path, item.medium_path)
    kept_extras = [
        *([] if tag_only else [owner_photo]),
        *[(o.image_path, o.thumbnail_path, o.medium_path) for o in others[: room - owner_slots]],
    ]
    unused = others[room - owner_slots :]
    position = max((img.position for img in item.additional_images), default=-1) + 1
    for offset, (image_path, thumbnail_path, medium_path) in enumerate(kept_extras):
        item.additional_images.append(
            ItemImage(
                item_id=item.id,
                image_path=image_path,
                thumbnail_path=thumbnail_path,
                medium_path=medium_path,
                position=position + offset,
            )
        )

    old_backup = item.original_image_path
    suggestion.previous_image_hash = item.image_hash
    item.image_path = main.image_path
    item.thumbnail_path = main.thumbnail_path
    item.medium_path = main.medium_path
    item.image_hash = main.image_hash
    # The background-removal backup belonged to the photo that is now an extra one, so
    # "restore original" must not write it over the new main photo.
    item.original_image_path = None
    # The listing describes the item better than the owner's photo did: its name fills an empty
    # one, its page becomes the item's link, and the item is tagged again from the new photo.
    listing = (suggestion.product_name or "").strip()
    if listing and not item.name:
        item.name = listing[:ITEM_NAME_MAX]
    if suggestion.source_url and not (item.tags or {}).get("source_url"):
        item.tags = {**(item.tags or {}), "source_url": suggestion.source_url}
    suggestion.status = PhotoSuggestionStatus.accepted
    suggestion.decided_at = datetime.now(UTC)
    if tag_only:
        suggestion.reviewed_at = suggestion.decided_at
    unused_files = [suggestion_files(image) for image in unused]
    for image in unused:
        suggestion.images.remove(image)
    await db.commit()
    await db.refresh(
        item,
        attribute_names=[
            "image_path",
            "thumbnail_path",
            "medium_path",
            "image_hash",
            "original_image_path",
            "name",
            "tags",
            "updated_at",
            "additional_images",
        ],
    )

    image_service = ImageService()
    if old_backup:
        await delete_unshared_images(db, {"original_backup_path": old_backup})
    if tag_only:
        image_service.delete_images(
            {
                "image_path": owner_photo[0],
                "thumbnail_path": owner_photo[1],
                "medium_path": owner_photo[2],
            }
        )
    for files in unused_files:
        image_service.delete_images(files)
    await _tag_again(db, item, listing, remove_background=True)
    return ApplyOutcome.applied


async def _tag_again(
    db: AsyncSession, item: ClothingItem, listing: str, *, remove_background: bool = False
) -> None:
    """Tag the item again from its main photo (with the listing's name as context after a match),
    replacing the AI's earlier tags but never a person's. After a match the found photo's
    background is removed next (in place, backup kept, so Undo still finds it); nothing else
    follows: no rotation or new search. When it cannot be queued the item keeps its status:
    the swap itself stands."""
    before = item.status
    item.status = ItemStatus.processing
    item.processing_kind = None
    item.ai_started_at = None
    await db.commit()
    try:
        redis = await create_pool(get_redis_settings())
        try:
            job = await redis.enqueue_job(
                "tag_item_image",
                str(item.id),
                str(ImageService().get_image_path(item.image_path)),
                replace=True,
                listing=listing or None,
                follow_ups=False,
                then_remove_background=remove_background,
                _queue_name=TAGGING_QUEUE,
            )
        finally:
            await redis.aclose()
        if job is None:
            raise RuntimeError("enqueue_job returned None")
        item.ai_job_id = job.job_id
    except Exception as e:
        logger.warning(f"Could not queue tagging from the listing for item {item.id}: {e}")
        item.status = before
    await db.commit()
    await db.refresh(item, attribute_names=["status", "ai_job_id", "updated_at"])


class UndoOutcome(enum.StrEnum):
    undone = "undone"
    busy = "busy"
    # The item's photos were changed by hand after the swap (the found photo is no longer the
    # main one, or the owner's photo is no longer among the extras): nothing is touched.
    changed = "changed"


def _previous_hash(suggestion: PhotoSuggestion, owner_photo: ItemImage) -> str | None:
    if suggestion.previous_image_hash:
        return suggestion.previous_image_hash
    # Applied before the hash was recorded: the owner's photo is unchanged on disk, so its
    # hash is computed again from the file.
    try:
        return ImageService().compute_phash_from_path(
            ImageService().get_image_path(owner_photo.image_path)
        )
    except Exception as e:
        logger.warning(f"Could not hash the restored photo {owner_photo.image_path}: {e}")
        return None


async def undo_suggestion(
    db: AsyncSession, item: ClothingItem, suggestion: PhotoSuggestion
) -> UndoOutcome:
    """Put the owner's photo back as the main photo and remove every photo the suggestion
    added (rows and files), then mark it declined so it is never applied again. Commits.

    Works the same for suggestions applied before undo was tracked: the owner's photo is the
    extra photo whose path is the suggestion's for_image_path, and the added photos are the
    ones whose paths are among the suggestion's photos. The caller holds the item and the
    suggestion locked with additional_images loaded.
    """
    if item.status == ItemStatus.processing and item.processing_kind is not None:
        return UndoOutcome.busy
    found_paths = {image.image_path for image in suggestion.images}
    owner_photo = next(
        (img for img in item.additional_images if img.image_path == suggestion.for_image_path),
        None,
    )
    if owner_photo is None or item.image_path not in found_paths:
        return UndoOutcome.changed

    previous_hash = await asyncio.to_thread(_previous_hash, suggestion, owner_photo)
    found_files = [suggestion_files(image) for image in suggestion.images]
    listing = (suggestion.product_name or "").strip()
    if listing and item.name == listing[:ITEM_NAME_MAX]:
        item.name = None
    if suggestion.source_url and (item.tags or {}).get("source_url") == suggestion.source_url:
        item.tags = {k: v for k, v in item.tags.items() if k != "source_url"}
    item.image_path = owner_photo.image_path
    item.thumbnail_path = owner_photo.thumbnail_path
    item.medium_path = owner_photo.medium_path
    item.image_hash = previous_hash
    # A background-removal backup now belongs to the found photo that is going away.
    found_backup = item.original_image_path
    item.original_image_path = None
    for image in [owner_photo, *[i for i in item.additional_images if i.image_path in found_paths]]:
        item.additional_images.remove(image)
    now = datetime.now(UTC)
    suggestion.status = PhotoSuggestionStatus.declined
    suggestion.reviewed_at = now
    suggestion.images.clear()
    await db.commit()
    await db.refresh(
        item,
        attribute_names=[
            "image_path",
            "thumbnail_path",
            "medium_path",
            "image_hash",
            "original_image_path",
            "name",
            "tags",
            "updated_at",
            "additional_images",
        ],
    )
    image_service = ImageService()
    if found_backup:
        await delete_unshared_images(db, {"original_backup_path": found_backup})
    for files in found_files:
        image_service.delete_images(files)
    await _tag_again(db, item, "")
    return UndoOutcome.undone


async def apply_pending_for_item(db: AsyncSession, item_id: UUID) -> ApplyOutcome:
    """Apply the item's pending suggestion, if any. Never raises; anything but applied leaves
    the suggestion pending, so the item dialog still offers it."""
    try:
        item = await db.scalar(
            select(ClothingItem)
            .where(ClothingItem.id == item_id)
            .with_for_update()
            .options(selectinload(ClothingItem.additional_images))
        )
        suggestion = await pending_suggestion(db, item, for_update=True) if item else None
        outcome = (
            ApplyOutcome.not_found
            if suggestion is None
            else await apply_suggestion(db, item, suggestion)
        )
    except Exception as e:
        logger.warning(f"Could not apply the photo suggestion for item {item_id}: {e}")
        outcome = ApplyOutcome.error
    if outcome != ApplyOutcome.applied:
        await db.rollback()
    if outcome in (ApplyOutcome.busy, ApplyOutcome.extras_full):
        logger.info(f"Photo suggestion for item {item_id} kept pending: {outcome}")
    elif outcome == ApplyOutcome.applied:
        logger.info(f"Applied the photos found online to item {item_id}")
    return outcome


async def apply_pending_suggestions(
    session_factory: Callable[[], AsyncSession], user_id: UUID | None = None
) -> dict[str, int]:
    """Apply every pending suggestion (of one user, or all), one item per transaction.

    Returns how many items ended in each outcome (applied, busy, extras_full, not_found,
    error); every outcome but applied leaves the suggestion pending.
    """
    async with session_factory() as db:
        query = (
            select(PhotoSuggestion.item_id)
            .join(ClothingItem, ClothingItem.id == PhotoSuggestion.item_id)
            .where(
                PhotoSuggestion.status == PhotoSuggestionStatus.pending,
                PhotoSuggestion.for_image_path == ClothingItem.image_path,
            )
            .order_by(PhotoSuggestion.created_at)
        )
        if user_id is not None:
            query = query.where(ClothingItem.user_id == user_id)
        item_ids = list(dict.fromkeys((await db.scalars(query)).all()))
    counts: Counter[str] = Counter()
    for item_id in item_ids:
        async with session_factory() as db:
            counts[await apply_pending_for_item(db, item_id)] += 1
    return {outcome.value: counts.get(outcome, 0) for outcome in ApplyOutcome}
