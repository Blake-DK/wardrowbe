"""Background search for a clearer photo of an item whose main photo was rated poor.

Queued by the tagging worker; the result is a PhotoSuggestion row the owner accepts or
declines in the app. Nothing about the item changes here.
"""

import asyncio
import hashlib
import logging
from typing import Any
from uuid import UUID

import anthropic
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.item import ClothingItem
from app.models.photo_suggestion import (
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
)
from app.services.ai_service import ClothingTags
from app.services.image_service import ImageService
from app.services.photo_search import (
    FoundPhoto,
    find_clearer_photo,
    item_context,
    stored_files,
)
from app.workers.db import get_db_session
from app.workers.queues import TAGGING_QUEUE

logger = logging.getLogger(__name__)

# The search and its verifications must finish inside this, so the job always records an
# outcome before arq's own job timeout (at least 600s, see worker_job_timeout_seconds)
# could stop it. The job never raises, so arq never retries it.
PHOTO_SEARCH_BUDGET_SECONDS = 540
# When the photo is also being turned upright, the search waits for that to finish.
AFTER_ROTATION_DELAY_SECONDS = 60


def photo_search_job_id(item_id: UUID | str, image_path: str) -> str:
    # One job per photo: arq refuses a second job with the same id while the first exists.
    digest = hashlib.sha256(image_path.encode()).hexdigest()[:16]
    return f"photo-search:{item_id}:{digest}"


async def _searched_before(db: AsyncSession, item_id: UUID, image_path: str) -> bool:
    found = await db.scalar(
        select(PhotoSuggestion.id)
        .where(PhotoSuggestion.item_id == item_id, PhotoSuggestion.for_image_path == image_path)
        .limit(1)
    )
    return found is not None


async def queue_photo_search(
    ctx: dict, db: AsyncSession, item: ClothingItem, tags: ClothingTags, *, after_rotation: bool
) -> None:
    """Queue a search for photos of the item online after tagging.

    Only when the feature is on and has a key, only for a photo tagging rated poor unless
    PHOTO_SEARCH_ONLY_POOR is off, and only once per photo (a pending, declined
    or failed suggestion for it already exists means no). Never raises: tagging already
    succeeded.
    """
    settings = get_settings()
    if not settings.photo_search_active:
        return
    if settings.photo_search_only_poor and tags.photo_quality != "poor":
        return
    try:
        if await _searched_before(db, item.id, item.image_path):
            return
        redis = ctx.get("redis")
        if redis is None:
            raise RuntimeError("no job queue in the worker context")
        job = await redis.enqueue_job(
            "search_item_photo",
            str(item.id),
            item.image_path,
            list(tags.photo_issues),
            _job_id=photo_search_job_id(item.id, item.image_path),
            _queue_name=TAGGING_QUEUE,
            _defer_by=AFTER_ROTATION_DELAY_SECONDS if after_rotation else None,
        )
        if job is None:
            logger.info(f"Photo search for item {item.id} is already queued")
            return
        logger.info(f"Queued a search for a clearer photo of item {item.id}")
    except Exception as e:
        logger.warning(f"Could not queue a photo search for item {item.id}: {e}")


def _delete_all(found: list[FoundPhoto], image_service: ImageService) -> None:
    for photo in found:
        image_service.delete_images(stored_files(photo.paths))


async def _record(
    ctx: dict,
    item_id: UUID,
    for_image_path: str,
    found: list[FoundPhoto],
    quality_issues: list[str],
    image_service: ImageService,
) -> str:
    db = get_db_session(ctx)
    try:
        current = await db.scalar(
            select(ClothingItem.image_path).where(ClothingItem.id == item_id).with_for_update()
        )
        if current != for_image_path:
            # Deleted, or given another main photo while the search ran.
            _delete_all(found, image_service)
            return "stale"
        suggestion = PhotoSuggestion(
            item_id=item_id,
            for_image_path=for_image_path,
            status=PhotoSuggestionStatus.pending if found else PhotoSuggestionStatus.failed,
            quality_issues=quality_issues,
        )
        if found:
            # found is already in the order of use: the first photo is the best front.
            suggestion.source_url = found[0].source_url
            suggestion.product_name = found[0].product_name or None
            suggestion.images = [
                PhotoSuggestionImage(
                    image_path=photo.paths["image_path"],
                    medium_path=photo.paths.get("medium_path"),
                    thumbnail_path=photo.paths.get("thumbnail_path"),
                    image_hash=photo.paths.get("image_hash"),
                    view=photo.view,
                    confidence=photo.confidence,
                    source_url=photo.source_url,
                    position=position,
                )
                for position, photo in enumerate(found)
            ]
        db.add(suggestion)
        try:
            await db.commit()
        except IntegrityError:
            # Another run already recorded this photo.
            await db.rollback()
            _delete_all(found, image_service)
            return "duplicate"
        return suggestion.status
    finally:
        await db.close()


async def search_item_photo(
    ctx: dict, item_id: str, for_image_path: str, quality_issues: list[str] | None = None
) -> dict[str, Any]:
    """Look online for photos of the item and store them as one pending suggestion.

    Records "failed" when nothing confidently matching was found, so the photo is not searched
    again. Never raises.
    """
    if not get_settings().photo_search_active:
        return {"status": "skipped", "item_id": item_id}
    try:
        item_uuid = UUID(item_id)
        db = get_db_session(ctx)
        try:
            item = await db.get(ClothingItem, item_uuid)
            if item is None or item.image_path != for_image_path:
                return {"status": "stale", "item_id": item_id}
            if await _searched_before(db, item_uuid, for_image_path):
                return {"status": "done", "item_id": item_id}
            context = item_context(item)
            user_id = item.user_id
        finally:
            await db.close()

        image_service = ImageService()
        found: list[FoundPhoto] = []
        try:
            found = await asyncio.wait_for(
                find_clearer_photo(
                    user_id,
                    image_service.get_image_path(for_image_path),
                    context,
                    image_service=image_service,
                ),
                timeout=PHOTO_SEARCH_BUDGET_SECONDS,
            )
        except anthropic.RateLimitError:
            logger.warning(f"Photo search for item {item_id} was rate limited")
        except anthropic.APIStatusError as e:
            logger.warning(f"Photo search for item {item_id} failed: HTTP {e.status_code}")
        except anthropic.APIConnectionError:
            logger.warning(f"Photo search for item {item_id} could not reach the API")
        except Exception as e:
            logger.info(f"Photo search for item {item_id} found nothing usable: {e}")
        if not found:
            logger.info(f"No confidently matching photo found online for item {item_id}")
        else:
            views = ", ".join(photo.view for photo in found)
            logger.info(f"Found {len(found)} photo(s) of item {item_id} online: {views}")
        status = await _record(
            ctx, item_uuid, for_image_path, found, list(quality_issues or []), image_service
        )
        return {"status": status, "item_id": item_id}
    except Exception as e:
        logger.warning(f"Photo search for item {item_id} stopped: {e}")
        return {"status": "error", "item_id": item_id}
