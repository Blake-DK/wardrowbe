import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from arq import Retry
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.item import (
    TAG_COLUMNS,
    ClothingItem,
    ItemImage,
    ItemStatus,
    ProcessingKind,
    TaggedBy,
    TaggingStatus,
)
from app.models.preference import UserPreference
from app.models.soft_delete import INCLUDE_DELETED
from app.models.user import User
from app.services.ai_service import (
    AIDisabledError,
    AIService,
    ClothingTags,
    repeats_identically,
)
from app.services.background_removal import get_provider as get_bg_removal_provider
from app.services.image_service import ImageService
from app.services.item_service import (
    ItemService,
    files_shown_by_suggestions,
    status_unless_archived,
)
from app.utils.errors import Coded
from app.utils.locale import DEFAULT_LOCALE
from app.utils.outfit_rules import suit_subtype_from_text
from app.workers.db import get_db_session
from app.workers.photo_search import queue_photo_search
from app.workers.queues import IMAGE_PROCESSING_KINDS, IMAGE_QUEUE, WORKER_MAX_TRIES

logger = logging.getLogger(__name__)


# Margin left below job_timeout so the in-job call budget always fires before
# arq's own kill (which does not retry - see _tagging_call_budget).
CALL_BUDGET_MARGIN_SECONDS = 30
MIN_CALL_BUDGET_SECONDS = 30


class ItemVanishedError(Exception):
    """The item row is not visible to this worker's connection.

    Almost always means the producing request has not committed yet, so the job
    must be retried rather than dropped: returning here would leave the item
    stuck in `processing` until the stale sweep condemns it.
    """


async def _was_deleted(db, item_id: str) -> bool:
    """The item is in Recently deleted: a job queued before the delete has nothing to do."""
    deleted_at = await db.scalar(
        select(ClothingItem.deleted_at)
        .where(ClothingItem.id == UUID(item_id))
        .execution_options(**{INCLUDE_DELETED: True})
    )
    return deleted_at is not None


def _skipped_deleted(item_id: str) -> dict[str, Any]:
    logger.info(f"Item {item_id} was deleted; its queued analysis stops here")
    return {"status": "skipped", "reason": "item deleted", "item_id": item_id}


def _is_final_attempt(ctx: dict) -> bool:
    return int(ctx.get("job_try") or 1) >= WORKER_MAX_TRIES


def retry_delay_seconds(ctx: dict) -> int:
    # Exponential, so a provider that is rate limiting or restarting gets room to
    # recover instead of being hit again immediately.
    return min(2 ** int(ctx.get("job_try") or 1) * 5, 120)


def worker_job_timeout_seconds() -> int:
    settings = get_settings()
    return max(settings.ai_timeout * settings.ai_max_retries + 60, 600)


def _tagging_call_budget(ai_service: AIService) -> float:
    # No fixed formula bounds the real worst case (per-user endpoint count is
    # unknowable at import time), so this is an upper bound clamped to
    # job_timeout, not an exact figure - it deliberately omits inter-retry
    # backoff sleeps. What matters is that it always fires before arq's own
    # job_timeout kill, since that kill does not retry the job at all.
    settings = get_settings()
    endpoint_count = len(getattr(ai_service, "_endpoints", None) or [None])
    raw = endpoint_count * settings.ai_max_retries * 2 * settings.ai_timeout
    return max(
        MIN_CALL_BUDGET_SECONDS,
        min(raw, worker_job_timeout_seconds() - CALL_BUDGET_MARGIN_SECONDS),
    )


async def _clear_ai_started_at(ctx: dict, item_id: str) -> None:
    db = get_db_session(ctx)
    try:
        # Guarded so this only touches a row still in `processing` - a row already
        # moved to a terminal state (cancelled -> ready, or a final-attempt error)
        # must not be re-touched. Not a race guard between this attempt and the
        # next: arq only starts attempt N+1 after this write's enclosing exception
        # has propagated and the retry defer has elapsed, so there is no window
        # where two attempts' writes could interleave.
        await db.execute(
            update(ClothingItem)
            .where(ClothingItem.id == UUID(item_id), ClothingItem.status == ItemStatus.processing)
            .values(ai_started_at=None)
        )
        await db.commit()
    finally:
        await db.close()


async def clear_ai_started_at(ctx: dict, item_id: str) -> None:
    # Best-effort: this runs from an exception handler, so a failure here must
    # never replace the exception already in flight. Bounded so a failing write
    # can't hang arq's run_job wait indefinitely.
    try:
        await asyncio.wait_for(_clear_ai_started_at(ctx, item_id), timeout=5)
    except Exception:
        pass


def tags_to_item_fields(tags: ClothingTags, raw_response: str | None = None) -> dict[str, Any]:
    """Convert ClothingTags to item database fields."""
    # Build the tags JSONB object for frontend display
    tags_jsonb = {
        "colors": tags.colors or [],
        "pattern": tags.pattern,
        "material": tags.material,
        "style": tags.style or [],
        "season": tags.season or [],
        "formality": tags.formality,
        "fit": tags.fit,
    }
    if tags.logprobs_confidence is not None:
        tags_jsonb["logprobs_confidence"] = tags.logprobs_confidence

    fields = {
        "type": tags.type,
        "subtype": tags.subtype,
        "primary_color": tags.primary_color,
        "colors": tags.colors,
        "pattern": tags.pattern,
        "material": tags.material,
        "style": tags.style,
        "formality": tags.formality,
        "season": tags.season,
        "tags": tags_jsonb,  # Populate the tags JSONB field for frontend
        "ai_processed": True,
        "ai_confidence": tags.confidence,
        "ai_description": tags.description,  # Human-readable description
        "status": ItemStatus.ready,
        "tagging_status": TaggingStatus.tagged,
        "tagged_by": TaggedBy.auto,
        "tagged_at": datetime.now(UTC),
    }
    if raw_response:
        fields["ai_raw_response"] = {"raw_text": raw_response}
    if tags.unrecognized_type:
        fields.setdefault("ai_raw_response", {})["unrecognized_type"] = tags.unrecognized_type
    return fields


async def mark_item_tagging_skipped(ctx: dict, item_id: str) -> None:
    db = get_db_session(ctx)
    try:
        result = await db.execute(select(ClothingItem).where(ClothingItem.id == UUID(item_id)))
        item = result.scalar_one_or_none()
        if item and item.status == ItemStatus.processing:
            item.status = ItemStatus.archived if item.is_archived else ItemStatus.ready
            item.tagging_status = TaggingStatus.pending
            await db.commit()
    finally:
        await db.close()


MISSING_PHOTO_FAILURE = {
    "error": "Image not found",
    "error_code": "IMAGE_FILE_MISSING",
    "error_params": {},
}


def _failure_code(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, Coded):
        return {"error_code": exc.code, "error_params": dict(exc.params)}
    if isinstance(exc, httpx.HTTPStatusError):
        return {"error_code": "AI_HTTP_ERROR", "error_params": {"status": exc.response.status_code}}
    if isinstance(exc, httpx.TimeoutException):
        return {"error_code": "AI_TIMEOUT", "error_params": {}}
    if isinstance(exc, httpx.DecodingError):
        return {"error_code": "AI_RESPONSE_UNUSABLE", "error_params": {}}
    if isinstance(exc, httpx.RequestError):
        return {"error_code": "AI_UNREACHABLE", "error_params": {}}
    if isinstance(exc, TimeoutError):
        return {"error_code": "ANALYSIS_TIMED_OUT", "error_params": {}}
    if isinstance(exc, AIDisabledError):
        return {"error_code": "AI_VISION_DISABLED", "error_params": {}}
    return {"error_code": "AI_ANALYSIS_FAILED", "error_params": {}}


def analysis_failure(exc: BaseException, photo: Path) -> dict[str, Any]:
    if (
        isinstance(exc, FileNotFoundError)
        and exc.filename is not None
        and Path(exc.filename) == photo
    ):
        return dict(MISSING_PHOTO_FAILURE)
    return {"error": str(exc) or type(exc).__name__, **_failure_code(exc)}


async def update_item_status_to_error(ctx: dict, item_id: str, failure: dict[str, Any]) -> None:
    try:
        db = get_db_session(ctx)
        try:
            # Guarded: only flip status if still processing, because an orphaned job
            # (worker crash, or a job the user already cancelled) must not un-ready or
            # re-error an item the user has already moved past.
            await db.execute(
                update(ClothingItem)
                .where(
                    ClothingItem.id == UUID(item_id), ClothingItem.status == ItemStatus.processing
                )
                .values(
                    status=status_unless_archived(ItemStatus.error),
                    ai_raw_response=failure,
                    ai_failed_at=datetime.now(UTC),
                )
            )
            await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"Failed to update item {item_id} status to error: {e}")


# The model's clockwise turn in degrees, as a rotate_item_image_job direction.
AUTO_ROTATE_DIRECTIONS = {90: "cw", 180: "180", 270: "ccw"}


async def _queue_item_image_job(
    ctx: dict,
    db: AsyncSession,
    item_id: UUID,
    user_id: UUID,
    kind: ProcessingKind,
    function: str,
    *args: Any,
    **job_kwargs: Any,
) -> bool:
    """Claim the item and queue one of the image worker's jobs, as a manual action does.

    Returns False when the item is busy or archived. Raises on a queue failure after
    releasing the claim; callers decide whether that matters.
    """
    redis = ctx.get("redis")
    if redis is None:
        raise RuntimeError("no job queue in the worker context")
    item_service = ItemService(db)
    claim = await item_service.claim_for_image_job(item_id, user_id, kind)
    await db.commit()
    if claim is None:
        return False
    try:
        job = await redis.enqueue_job(
            function,
            str(item_id),
            *args,
            _job_id=claim.job_id,
            _queue_name=IMAGE_QUEUE,
            final_status=claim.final_status.value,
            **job_kwargs,
        )
        if job is None:
            raise RuntimeError("enqueue_job returned None")
    except Exception:
        await item_service.release_image_job_claim(item_id, claim)
        await db.commit()
        raise
    return True


def _auto_background_removal_wanted(original_image_path: str | None) -> bool:
    # original_image_path set: the background was already removed once.
    if not get_settings().auto_remove_background or original_image_path:
        return False
    try:
        get_bg_removal_provider()
    except Exception:
        return False
    return True


async def queue_auto_background_removal(
    ctx: dict, db: AsyncSession, item_id: UUID, user_id: UUID
) -> None:
    """Queue background removal for an item's main photo. Never raises."""
    try:
        queued = await _queue_item_image_job(
            ctx,
            db,
            item_id,
            user_id,
            ProcessingKind.background_removal,
            "remove_item_background_job",
            get_settings().auto_remove_background_color,
        )
        if queued:
            logger.info(f"Queued automatic background removal for item {item_id}")
        else:
            logger.info(
                f"Skipping automatic background removal for item {item_id}: busy or archived"
            )
    except Exception as e:
        logger.warning(f"Could not queue background removal for item {item_id}: {e}")


async def queue_auto_rotation(
    ctx: dict,
    db: AsyncSession,
    item_id: UUID,
    user_id: UUID,
    degrees: int,
    *,
    then_remove_background: bool = False,
) -> bool:
    """Queue the image worker's rotate job to turn a tagged item's photo upright.

    Claims the item as a manual rotate does, so thumbnails are regenerated the
    same way and a busy item is left alone. Returns True when a rotation was
    queued. Never raises: tagging already succeeded.
    """
    direction = AUTO_ROTATE_DIRECTIONS.get(degrees)
    if direction is None or not get_settings().ai_auto_rotate:
        return False
    try:
        extra = {"then_remove_background": True} if then_remove_background else {}
        queued = await _queue_item_image_job(
            ctx,
            db,
            item_id,
            user_id,
            ProcessingKind.rotate,
            "rotate_item_image_job",
            direction,
            **extra,
        )
        if not queued:
            logger.info(f"Skipping auto-rotation for item {item_id}: it is busy or archived")
            return False
        logger.info(f"Queued auto-rotation for item {item_id}: {degrees} degrees clockwise")
        return True
    except Exception as e:
        logger.warning(f"Could not queue auto-rotation for item {item_id}: {e}")
        return False


async def orient_item_image(ctx: dict, image_id: str) -> dict[str, Any]:
    """Turn a newly added extra photo upright when the vision model says it is not.

    Asks only about orientation; the item's tags are never touched. The photo is
    rotated in place with every size regenerated, as a manual rotate does. Never
    raises: on any failure the photo stays as it was.
    """
    settings = get_settings()
    if not (settings.ai_auto_rotate and settings.effective_ai_vision_enabled):
        return {"status": "skipped", "image_id": image_id}
    gone = {"status": "gone", "image_id": image_id}
    try:
        image_uuid = UUID(image_id)
        db = get_db_session(ctx)
        try:
            row = (
                await db.execute(
                    select(ItemImage.image_path, UserPreference.ai_endpoints)
                    .join(ClothingItem, ClothingItem.id == ItemImage.item_id)
                    .outerjoin(UserPreference, UserPreference.user_id == ClothingItem.user_id)
                    .where(ItemImage.id == image_uuid)
                )
            ).first()
        finally:
            await db.close()
        if row is None:
            return gone

        image_service = ImageService()
        ai_service = AIService(endpoints=row.ai_endpoints or None)
        degrees = await asyncio.wait_for(
            ai_service.detect_rotation(image_service.get_image_path(row.image_path)),
            timeout=_tagging_call_budget(ai_service),
        )
        direction = AUTO_ROTATE_DIRECTIONS.get(degrees)
        if direction is None:
            return {"status": "upright", "image_id": image_id}

        db = get_db_session(ctx)
        try:
            locked = (
                await db.execute(
                    select(ItemImage, ClothingItem.status, ClothingItem.processing_kind)
                    .join(ClothingItem, ClothingItem.id == ItemImage.item_id)
                    .where(ItemImage.id == image_uuid)
                    .with_for_update(of=ItemImage)
                )
            ).first()
            if locked is None:
                return gone
            image, item_status, processing_kind = locked
            if image.image_path != row.image_path or (
                item_status == ItemStatus.processing and processing_kind in IMAGE_PROCESSING_KINDS
            ):
                logger.info(f"Skipping auto-rotation of extra photo {image_id}: it is busy")
                return {"status": "skipped", "image_id": image_id}
            paths = await asyncio.to_thread(image_service.rotate_image, image.image_path, direction)
            old_paths = {
                "image_path": image.image_path,
                "thumbnail_path": image.thumbnail_path,
                "medium_path": image.medium_path,
            }
            image.image_path = paths["image_path"]
            image.thumbnail_path = paths.get("thumbnail_path")
            image.medium_path = paths.get("medium_path")
            await db.commit()
            # The rotated photo has new file names; the old ones go unless a suggestion shows them.
            shared = await files_shown_by_suggestions(db, old_paths.values())
            image_service.delete_superseded(old_paths, paths, shared)
        finally:
            await db.close()
        logger.info(f"Auto-rotated extra photo {image_id}: {degrees} degrees clockwise")
        return {"status": "rotated", "image_id": image_id, "degrees": degrees}
    except Exception as e:
        logger.warning(f"Could not auto-rotate extra photo {image_id}: {e}")
        return {"status": "error", "image_id": image_id}


_NOTHING = (None, [], "", {})
_UNSET_LABEL = (None, "", "unknown")


def _ai_may_set(
    field: str, current: Any, value: Any, *, replace: bool, kept: frozenset[str]
) -> bool:
    """Whether the AI's `value` goes into `field`, given what the item holds now.

    Normally the AI only fills what is empty (an unknown type or colour counts as empty).
    On "re-analyse and replace" it overwrites its own earlier answers, but never a field
    in `kept` (the keys a person set or cleared by hand, which it never refills either)
    and never with an empty or unknown answer.
    """
    if field in kept:
        return False
    if replace:
        return value not in _NOTHING and value != "unknown"
    if field in ("type", "primary_color"):
        return not current or current == "unknown"
    return current in _NOTHING


async def tag_item_image(
    ctx: dict,
    item_id: str,
    image_path: str,
    replace: bool = False,
    listing: str | None = None,
    follow_ups: bool = True,
    then_remove_background: bool = False,
) -> dict[str, Any]:
    """
    Analyze an item's image and update it with AI-generated tags.

    Args:
        ctx: arq context
        item_id: UUID of the item to tag
        image_path: Path to the image file
        replace: overwrite the AI's earlier tags (except those a person edited) instead
            of only filling the empty ones
        listing: the name of the shop listing the photo was matched to, given as context
        follow_ups: queue auto-rotation, background removal and the photo search afterwards
        then_remove_background: without follow_ups, still queue background removal (after a
            found photo became the main one)

    Returns:
        Dict with status and tags
    """
    logger.info(f"Starting AI tagging for item {item_id}")

    if not get_settings().effective_ai_vision_enabled:
        logger.info(f"Internal vision disabled; skipping AI tagging for item {item_id}")
        await mark_item_tagging_skipped(ctx, item_id)
        return {"status": "skipped", "reason": "vision disabled", "item_id": item_id}

    path = Path(image_path)
    try:
        # Get user's AI endpoints from preferences, and mark this attempt as started
        ai_endpoints = None
        locale = DEFAULT_LOCALE
        notes: str | None = None
        db = get_db_session(ctx)
        try:
            # Get the item to find user_id
            result = await db.execute(select(ClothingItem).where(ClothingItem.id == UUID(item_id)))
            item = result.scalar_one_or_none()
            if item is None:
                if await _was_deleted(db, item_id):
                    return _skipped_deleted(item_id)
                raise ItemVanishedError(f"Item {item_id} not visible to worker")

            # The queued path predates any photo change since queueing; a background
            # removal leaves the old file behind as the backup, so existence proves nothing.
            current = (
                Path(get_settings().storage_path) / item.image_path if item.image_path else None
            )
            if current and current.exists():
                path = current
            if not path.exists():
                logger.error(f"Image not found for item {item_id}: {path}")
                await update_item_status_to_error(ctx, item_id, dict(MISSING_PHOTO_FAILURE))
                return {"status": "error", "error": "Image not found"}

            locale_result = await db.execute(select(User.locale).where(User.id == item.user_id))
            locale = locale_result.scalar_one_or_none() or DEFAULT_LOCALE
            notes = item.notes
            if listing:
                notes = "\n".join(
                    filter(None, [notes, f"This exact item is sold online as: {listing}"])
                )

            # Overwritten on every attempt (not set-once), so a retry's backoff wait
            # reads as "queued for retry," not "still analyzing."
            item.ai_started_at = datetime.now(UTC)
            # Cleared with it, because the pair must describe one attempt: a
            # re-analysis that kept the earlier completion would measure a
            # duration across two runs.
            item.ai_completed_at = None

            pref_result = await db.execute(
                select(UserPreference).where(UserPreference.user_id == item.user_id)
            )
            prefs = pref_result.scalar_one_or_none()
            if prefs and prefs.ai_endpoints:
                ai_endpoints = prefs.ai_endpoints
                logger.info(
                    f"Using {len(ai_endpoints)} custom AI endpoints for user {item.user_id}"
                )

            await db.commit()
        finally:
            await db.close()

        # Analyze with AI (uses custom endpoints if available)
        ai_service = AIService(endpoints=ai_endpoints)
        tags = await asyncio.wait_for(
            ai_service.analyze_image(path, locale=locale, notes=notes),
            timeout=_tagging_call_budget(ai_service),
        )

        logger.info(
            f"AI analysis complete for item {item_id}: type={tags.type}, color={tags.primary_color}"
        )

        # Update item in database
        db = get_db_session(ctx)
        try:
            result = await db.execute(
                select(ClothingItem).where(ClothingItem.id == UUID(item_id)).with_for_update()
            )
            item = result.scalar_one_or_none()

            if item is None:
                if await _was_deleted(db, item_id):
                    return _skipped_deleted(item_id)
                raise ItemVanishedError(f"Item {item_id} not visible to worker")

            # Unguarded by design: worst case after a cancel this backfills tags onto an
            # item the user already moved past, which is harmless (unlike the error path).
            # Update item fields - only update if user hasn't already set a value
            # Always update: ai_processed, ai_confidence, status, ai_raw_response
            # Conditionally update: type, subtype, primary_color, colors, pattern, material, style, formality, season
            ai_fields = tags_to_item_fields(tags, tags.raw_response)
            # Snapshotted once: applying tagging_status before tagged_by/tagged_at in the
            # same loop would otherwise make the guard for the later two fields see the
            # already-updated status and skip them even outside of a race.
            was_pending = item.tagging_status == TaggingStatus.pending
            # Keys the person set or cleared by hand; an empty one stays empty.
            kept = frozenset((item.tags or {}).get("user_edited_keys") or [])
            # A subtype set by hand confirms the type it belongs to.
            if replace and "subtype" in kept and item.subtype and item.type not in _UNSET_LABEL:
                kept |= {"type"}
            type_before = item.type

            for field, value in ai_fields.items():
                # An item archived before or while its analysis ran keeps its archived status.
                if field == "status" and item.is_archived:
                    value = ItemStatus.archived
                # Always update AI metadata fields (including tags JSONB and description)
                if field in (
                    "ai_processed",
                    "ai_confidence",
                    "status",
                    "ai_raw_response",
                    "ai_description",
                ):
                    setattr(item, field, value)
                elif field == "tags":
                    # Merge, do not replace. The JSONB also carries user-owned
                    # keys the model never emits (size, care_instructions,
                    # source_url). Same rule as the column guards below: the
                    # AI fills a key that is empty and never overwrites one
                    # that is set, so a manual `fit` survives re-analysis.
                    # Empty AI values are skipped, so a null cannot erase a
                    # real value.
                    merged = dict(item.tags or {})
                    # logprobs_confidence scores this run like ai_confidence does,
                    # so an earlier run's score must not survive the fill below.
                    merged.pop("logprobs_confidence", None)
                    for key, val in (value or {}).items():
                        if val in _NOTHING:
                            continue
                        if _ai_may_set(key, merged.get(key), val, replace=replace, kept=kept):
                            merged[key] = val
                    item.tags = merged
                elif field in ("tagging_status", "tagged_by", "tagged_at"):
                    if was_pending:
                        setattr(item, field, value)
                elif (
                    field == "subtype"
                    and replace
                    and item.type != type_before
                    and "subtype" not in kept
                ):
                    item.subtype = None if value in _UNSET_LABEL else value
                elif (
                    field == "primary_color"
                    and replace
                    and "colors" in kept
                    and value not in (item.colors or [])
                ):
                    continue
                elif field == "subtype" and item.type != ai_fields["type"]:
                    # A subtype only fits the type it was seen as ("crew-neck" on a T-shirt the
                    # person has since made a blouse).
                    continue
                # Content fields: fill what is empty, or replace the AI's own earlier answer
                # (see _ai_may_set); a value a person set is never touched.
                elif _ai_may_set(
                    field, getattr(item, field, None), value, replace=replace, kept=kept
                ):
                    setattr(item, field, value)

            # A name or description that says "suit" marks a blazer or trousers as a suit piece,
            # which outfit suggestions pair only with its match. A subtype set by hand is kept.
            suit = suit_subtype_from_text(item.type, item.name, item.ai_description)
            if suit and "subtype" not in kept:
                item.subtype = suit

            # The primary colour must stay in the list when the AI replaced the rest of it,
            # including when the list ends up empty.
            if (
                replace
                and "colors" not in kept
                and item.primary_color not in _UNSET_LABEL
                and item.primary_color not in (item.colors or [])
            ):
                item.colors = [item.primary_color, *(item.colors or [])]

            # The guards above may have kept a user's column value while the
            # AI's went into tags; mirror the columns back so the JSONB and the
            # columns cannot disagree.
            item.tags = {
                **(item.tags or {}),
                **{
                    k: getattr(item, k)
                    for k in TAG_COLUMNS
                    if getattr(item, k) not in (None, [], "")
                },
            }

            item.ai_completed_at = datetime.now(UTC)

            await db.commit()
            logger.info(f"Updated item {item_id} with AI tags (status=ready)")

            if not follow_ups:
                if then_remove_background and _auto_background_removal_wanted(
                    item.original_image_path
                ):
                    await queue_auto_background_removal(ctx, db, item.id, item.user_id)
                return {"status": "success", "item_id": item_id}

            remove_background = _auto_background_removal_wanted(item.original_image_path)
            rotating = await queue_auto_rotation(
                ctx,
                db,
                item.id,
                item.user_id,
                tags.rotation,
                then_remove_background=remove_background,
            )
            # The rotate job removes the background once the photo is upright.
            if remove_background and not rotating:
                await queue_auto_background_removal(ctx, db, item.id, item.user_id)
            # Search once the photo is in its final state (upright, background removed).
            await queue_photo_search(
                ctx, db, item, tags, after_rotation=rotating or remove_background
            )

            return {
                "status": "success",
                "item_id": item_id,
                "tags": tags.model_dump(
                    exclude={"raw_response", "rotation", "photo_quality", "photo_issues"}
                ),
            }

        finally:
            await db.close()

    except asyncio.CancelledError:
        # A cancelled attempt (worker shutdown, or cancel_item_analysis's abort) must
        # not touch `status` - cancel_item_analysis owns the terminal state for an
        # aborted job via its own guarded update, and marking this `error` here would
        # race it. Only clear the in-flight marker, then let the cancellation and
        # arq's own handling proceed normally.
        await clear_ai_started_at(ctx, item_id)
        raise
    except Exception as e:
        logger.exception(f"Error tagging item {item_id}: {e}")
        # Returning normally here made max_tries dead: arq books a returned value
        # as success. arq only reschedules on Retry, so a plain re-raise would
        # surface the failure but still never retry.
        if _is_final_attempt(ctx) or repeats_identically(e):
            await update_item_status_to_error(ctx, item_id, analysis_failure(e, path))
            raise
        await clear_ai_started_at(ctx, item_id)
        raise Retry(defer=retry_delay_seconds(ctx)) from e
