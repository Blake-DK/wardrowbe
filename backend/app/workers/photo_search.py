"""Background search for a clearer photo of an item whose main photo was rated poor.

Queued by the tagging worker; the result is a PhotoSuggestion row the owner accepts or
declines in the app. Nothing about the item changes here.
"""

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import anthropic
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.item import ClothingItem
from app.models.photo_suggestion import (
    PhotoSearchHint,
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
)
from app.models.user import User
from app.services.ai_service import ClothingTags
from app.services.image_service import ImageService
from app.services.photo_search import (
    SAME_PICTURE_DISTANCE,
    SEARCH_LOG_HANDLER,
    FoundPhoto,
    PhotoSearchError,
    find_clearer_photo,
    item_context,
    keep_search_log,
    search_log_text,
    stored_files,
    tag_article_number,
    track_spend,
)
from app.services.photo_suggestion_service import (
    LABEL_ONLY,
    RECEIPT_LINE,
    ApplyOutcome,
    apply_pending_for_item,
)
from app.services.preference_service import PreferenceService
from app.services.shop_search import article_page, qr_article_page
from app.services.tag_codes import tag_page_on_files
from app.utils.person import shop_department
from app.utils.shop_countries import code_for
from app.workers.db import get_db_session
from app.workers.queues import TAGGING_QUEUE

logger = logging.getLogger(__name__)
logger.addHandler(SEARCH_LOG_HANDLER)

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
    options: list[FoundPhoto] | None = None,
) -> str:
    """Store the search's outcome: the matching photos, else products to choose from (options),
    else that nothing was found."""
    options = [] if found else list(options or [])
    db = get_db_session(ctx)
    try:
        current = await db.scalar(
            select(ClothingItem.image_path).where(ClothingItem.id == item_id).with_for_update()
        )
        if current != for_image_path:
            # Deleted, or given another main photo while the search ran.
            _delete_all(found + options, image_service)
            return "stale"
        if found:
            outcome = PhotoSuggestionStatus.pending
        elif options:
            outcome = PhotoSuggestionStatus.options
        else:
            outcome = PhotoSuggestionStatus.failed
        suggestion = PhotoSuggestion(
            item_id=item_id,
            for_image_path=for_image_path,
            status=outcome,
            quality_issues=quality_issues,
            search_log=search_log_text(),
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
        elif options:
            # One photo per product, best product first; the owner picks one or none.
            suggestion.images = [
                PhotoSuggestionImage(
                    image_path=photo.paths["image_path"],
                    medium_path=photo.paths.get("medium_path"),
                    thumbnail_path=photo.paths.get("thumbnail_path"),
                    image_hash=photo.paths.get("image_hash"),
                    view=photo.view,
                    confidence=photo.confidence,
                    source_url=photo.source_url,
                    product_name=photo.product_name[:300] or None,
                    position=position,
                )
                for position, photo in enumerate(options)
            ]
        db.add(suggestion)
        try:
            await db.commit()
        except IntegrityError:
            # Another run already recorded this photo.
            await db.rollback()
            _delete_all(found + options, image_service)
            return "duplicate"
        return suggestion.status
    finally:
        await db.close()


async def _auto_apply(ctx: dict, item_id: UUID) -> str:
    """Apply the suggestion just stored. When it cannot be (no room for the owner's photo as an
    extra one, the photo is being edited, any error), it stays pending for the owner to decide."""
    db = get_db_session(ctx)
    try:
        outcome = await apply_pending_for_item(db, item_id)
    finally:
        await db.close()
    if outcome == ApplyOutcome.applied:
        return PhotoSuggestionStatus.accepted
    return PhotoSuggestionStatus.pending


MAX_LOGGED_MESSAGE = 300


def describe_failure(exc: BaseException) -> str:
    """A log line for an interrupted search: the API status, error type and message, never the
    request (which holds the photo) or the key."""
    if isinstance(exc, anthropic.APIStatusError):
        body = exc.body if isinstance(exc.body, dict) else {}
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        kind = error.get("type") or type(exc).__name__
        message = error.get("message") or exc.message or ""
        return f"HTTP {exc.status_code} {kind}: {str(message)[:MAX_LOGGED_MESSAGE]}"
    if isinstance(exc, anthropic.APITimeoutError):
        return "the API request timed out"
    if isinstance(exc, anthropic.APIConnectionError):
        return "could not reach the API"
    if isinstance(exc, TimeoutError):
        return f"the search took longer than {PHOTO_SEARCH_BUDGET_SECONDS}s"
    return f"{type(exc).__name__}: {str(exc)[:MAX_LOGGED_MESSAGE]}"


async def search_item_photo(
    ctx: dict, item_id: str, for_image_path: str, quality_issues: list[str] | None = None
) -> dict[str, Any]:
    """Look online for photos of the item and store them as one pending suggestion.

    Records "failed" when a finished search found nothing confidently matching (or was
    refused), so the photo is not searched again. When the API, the network or the time budget
    fails instead, nothing is recorded and the photo can be searched again. Never raises.
    """
    if not get_settings().photo_search_active:
        await _finish_hints(ctx, item_id)
        return {"status": "skipped", "item_id": item_id}
    try:
        with keep_search_log():
            return await _search(ctx, item_id, for_image_path, quality_issues)
    finally:
        await _finish_hints(ctx, item_id)


async def _finish_hints(ctx: dict, item_id: str) -> None:
    """Mark the owner's search request for the item as ended, however the search ended, so the
    photo matching page stops showing it as searching. Never raises."""
    try:
        item_uuid = UUID(item_id)
        db = get_db_session(ctx)
        try:
            await db.execute(
                update(PhotoSearchHint)
                .where(PhotoSearchHint.item_id == item_uuid, PhotoSearchHint.finished_at.is_(None))
                .values(finished_at=datetime.now(UTC))
            )
            await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"Could not mark the photo search request for item {item_id} ended: {e}")


async def latest_hint(db: AsyncSession, item_id: UUID) -> PhotoSearchHint | None:
    return await db.scalar(
        select(PhotoSearchHint)
        .where(PhotoSearchHint.item_id == item_id)
        .order_by(PhotoSearchHint.requested_at.desc())
        .limit(1)
    )


def photo_is_tag(image_service: ImageService, label_photo: Path | None, *photos: Path) -> bool:
    """True when the item's photo is its tag photo (Scan the label without an item photo), so
    "Search again" knows it too, not only the first search."""
    if label_photo is None:
        return False
    try:
        label_hash = image_service.compute_phash_from_path(label_photo)
    except Exception:
        return False
    for photo in photos:
        try:
            other = image_service.compute_phash_from_path(photo)
        except Exception:
            continue
        if ImageService.hash_distance(label_hash, other) <= SAME_PICTURE_DISTANCE:
            return True
    return False


async def _search(
    ctx: dict, item_id: str, for_image_path: str, quality_issues: list[str] | None
) -> dict[str, Any]:
    try:
        item_uuid = UUID(item_id)
        db = get_db_session(ctx)
        try:
            item = await db.get(ClothingItem, item_uuid)
            if item is None or item.image_path != for_image_path:
                return {"status": "stale", "item_id": item_id}
            if await _searched_before(db, item_uuid, for_image_path):
                return {"status": "done", "item_id": item_id}
            hint = await latest_hint(db, item_uuid)
            owner = await db.get(User, item.user_id)
            context = item_context(item, hint, shop_department(owner) if owner else None)
            user_id = item.user_id
            original_path = item.original_image_path
            brand = (hint.brand if hint is not None else None) or item.brand or ""
            tag_notes = "\n".join(filter(None, [hint.notes if hint else None, item.notes]))
            preferences = await PreferenceService(db).get_preferences(user_id)
            country = (preferences.shop_country if preferences else None) or code_for(
                get_settings().shop_search_country
            )
        finally:
            await db.close()

        image_service = ImageService()
        label_photo = (
            image_service.get_image_path(hint.label_image_path)
            if hint is not None and hint.label_image_path
            else None
        )
        issues = list(quality_issues or [])
        if LABEL_ONLY not in issues and await asyncio.to_thread(
            photo_is_tag,
            image_service,
            label_photo,
            image_service.get_image_path(for_image_path),
            *([image_service.get_image_path(original_path)] if original_path else []),
        ):
            issues.append(LABEL_ONLY)
        product_url = hint.product_url if hint is not None else None
        if product_url is None:
            # Any search: a QR code on the tag photo or the item's photo gives the product page.
            product_url = await asyncio.to_thread(
                tag_page_on_files, label_photo, image_service.get_image_path(for_image_path)
            )
            if product_url:
                context += f"\n- product page from the tag's QR code (start from it): {product_url}"
                logger.info(f"The tag's QR code gives {product_url}")
        # Shops whose page addresses are built from the tag's article number: that page is the
        # item's own, with or without a QR code.
        article_url = (
            qr_article_page(product_url, country)
            if product_url
            else article_page(brand, tag_notes, country)
        )
        if article_url:
            product_url = article_url
            context += f"\n- the brand's page for the tag's article number: {article_url}"
            logger.info(f"The tag's article number gives {article_url}")
        receipt_line = (
            "\n".join(filter(None, [hint.shop, hint.product_name, hint.notes]))
            if RECEIPT_LINE in issues and hint is not None
            else None
        )
        found: list[FoundPhoto] = []
        options: list[FoundPhoto] = []
        with track_spend() as spend:
            try:
                found = await asyncio.wait_for(
                    find_clearer_photo(
                        user_id,
                        image_service.get_image_path(for_image_path),
                        context,
                        label_photo=label_photo,
                        product_url=product_url,
                        product_name=hint.product_name if hint is not None else None,
                        article_number=tag_article_number(hint),
                        brand=brand,
                        owner_photo_is_tag=LABEL_ONLY in issues,
                        receipt_line=receipt_line,
                        image_service=image_service,
                        options=options,
                    ),
                    timeout=PHOTO_SEARCH_BUDGET_SECONDS,
                )
            except PhotoSearchError as e:
                # A finished search with no usable answer (a refusal, an unusable reply): recorded,
                # so the photo is not searched again.
                logger.info(f"Photo search for item {item_id} found nothing usable: {e}")
            except Exception as e:
                # The API or the network failed, or the time ran out: nothing is recorded, so the
                # photo can be searched again later. find_clearer_photo deleted what it stored.
                logger.warning(
                    f"Photo search for item {item_id} did not finish: {describe_failure(e)}"
                )
                return {"status": "not_finished", "item_id": item_id}
            finally:
                logger.info(f"Photo search for item {item_id} cost {spend.summary()}")
        if not found:
            logger.info(
                f"No confidently matching photo found online for item {item_id}; "
                f"{len(options)} product(s) offered to choose from"
            )
        else:
            views = ", ".join(photo.view for photo in found)
            logger.info(f"Found {len(found)} photo(s) of item {item_id} online: {views}")
        status = await _record(
            ctx,
            item_uuid,
            for_image_path,
            found,
            issues,
            image_service,
            options,
        )
        settings = get_settings()
        if status == PhotoSuggestionStatus.pending and settings.photo_search_auto_apply:
            best = max(photo.confidence for photo in found)
            if best >= settings.photo_search_auto_apply_min_confidence:
                status = await _auto_apply(ctx, item_uuid)
            else:
                logger.info(
                    f"Photo search for item {item_id}: best match {best:.2f} is below "
                    f"{settings.photo_search_auto_apply_min_confidence:.2f}, left for the owner"
                )
        return {"status": status, "item_id": item_id}
    except Exception as e:
        logger.warning(f"Photo search for item {item_id} stopped: {e}")
        return {"status": "error", "item_id": item_id}
