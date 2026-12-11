"""The whole-outfit try-on job, on the image worker (arq:images).

Each clothing garment of the outfit is rendered in turn onto the previous result with the
single-garment render (services/try_on.render), base layers first, then mid, then outer.
After every garment the result is saved, so a failure keeps the last good image and names the
garment that failed. The person is notified when it is ready.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models.item import ClothingItem
from app.models.outfit import OutfitItem
from app.models.try_on import GarmentTryOnStatus, OutfitTryOn, TryOnPhoto
from app.models.user import User
from app.services import try_on as try_on_service
from app.services.image_service import ImageService
from app.services.notification_providers import NotificationMessage
from app.services.notification_service import NotificationDispatcher
from app.utils.redis_lock import distributed_lock
from app.workers.db import get_db_session
from app.workers.try_on import LOCK_KEY

logger = logging.getLogger(__name__)


def outfit_try_on_job_timeout_seconds() -> int:
    # The whole chain, plus waiting for one render ahead of it, plus room to save.
    settings = get_settings()
    # The cap is checked before each garment, and one garment can still wait for the GPU lock
    # (tryon_timeout) and then render (tryon_timeout) after it, so both are allowed on top.
    return settings.tryon_outfit_timeout + 2 * settings.tryon_timeout + 180


async def outfit_items(db, outfit_id: UUID) -> list:
    """The outfit's items in its own order; deleted items are hidden by the soft-delete filter."""
    rows = await db.scalars(
        select(OutfitItem)
        .where(OutfitItem.outfit_id == outfit_id)
        .options(selectinload(OutfitItem.item))
        .order_by(OutfitItem.position)
    )
    return [row.item for row in rows if row.item is not None]


async def picked_items(db, user_id: UUID, item_ids: list[UUID]) -> list:
    """The person's own items among item_ids, in the order picked; deleted ones are hidden by
    the soft-delete filter."""
    rows = await db.scalars(
        select(ClothingItem).where(ClothingItem.id.in_(item_ids), ClothingItem.user_id == user_id)
    )
    found = {item.id: item for item in rows}
    return [found[i] for i in item_ids if i in found]


async def try_on_items(db, row: OutfitTryOn) -> list:
    if row.outfit_id is not None:
        return await outfit_items(db, row.outfit_id)
    return await picked_items(db, row.user_id, row.item_ids or [])


def _delete_files(paths: list[str | None]) -> None:
    try:
        ImageService().delete_images({p: p for p in paths if p})
    except OSError:
        logger.warning("Could not delete %d try-on file(s)", len(paths))


ACTIVE_STATUSES = (GarmentTryOnStatus.pending.value, GarmentTryOnStatus.processing.value)


async def _fail(db, row: OutfitTryOn, code: str, item_id: UUID | None = None) -> dict:
    # result_path stays: it is the last good image.
    row.status = GarmentTryOnStatus.failed.value
    row.error_code = code
    row.failed_item_id = item_id
    row.current_item_id = None
    row.completed_at = datetime.now(UTC)
    await db.commit()
    return {"status": "failed", "error": code, "done": row.done}


async def _notify_ready(db, row: OutfitTryOn) -> None:
    if row.outfit_id is not None:
        link, label = f"/dashboard/outfits/{row.outfit_id}", "View outfit"
        data = {"screen": "outfit", "outfit_id": str(row.outfit_id)}
    else:
        link, label, data = "/dashboard/try-on", "View try-on", {"screen": "try_on"}
    message = NotificationMessage(
        title="Your outfit try-on is ready",
        body="See how the whole outfit looks on you.",
        url=get_settings().app_link(link),
        url_label=label,
        tags=["shirt"],
        data=data,
    )
    try:
        dispatcher = NotificationDispatcher(db)
        results = await dispatcher.deliver(row.user_id, message)
        if results:
            payload = {
                "type": "outfit_try_on",
                "outfit_id": str(row.outfit_id) if row.outfit_id else None,
                "title": message.title,
                "body": message.body,
            }
            dispatcher.record_attempts(row.user_id, results, payload)
            await db.commit()
    except Exception:
        # The image is saved either way; a lost message is not worth failing the try-on.
        logger.exception("Could not send the outfit try-on notification for %s", row.id)
        await db.rollback()


async def generate_outfit_try_on(ctx: dict, outfit_try_on_id: str) -> dict:
    try:
        return await _generate_outfit_try_on(ctx, outfit_try_on_id)
    except BaseException:
        # A timeout, a cancelled job or an unexpected error must not leave the outfit's try-on
        # "running" for ever: mark it failed from a fresh session, keeping the last good image.
        logger.exception("Outfit try-on %s stopped", outfit_try_on_id)
        await _mark_stopped(ctx, outfit_try_on_id)
        raise


async def _mark_stopped(ctx: dict, outfit_try_on_id: str) -> None:
    db = get_db_session(ctx)
    try:
        row = await db.get(OutfitTryOn, UUID(outfit_try_on_id))
        if row is not None and row.status in ACTIVE_STATUSES:
            await _fail(db, row, "TRY_ON_FAILED", row.current_item_id)
    except Exception:
        logger.exception("Could not mark outfit try-on %s as failed", outfit_try_on_id)
    finally:
        await db.close()


async def _generate_outfit_try_on(ctx: dict, outfit_try_on_id: str) -> dict:
    db = get_db_session(ctx)
    try:
        row = await db.get(OutfitTryOn, UUID(outfit_try_on_id))
        if row is None or row.status != GarmentTryOnStatus.pending.value:
            return {"status": "skipped"}
        settings = get_settings()
        if not settings.try_on_enabled:
            return await _fail(db, row, "TRY_ON_DISABLED")
        user = await db.get(User, row.user_id)
        if user is None or user.life_stage == "child":
            return await _fail(db, row, "TRY_ON_NOT_FOR_CHILDREN")
        photo = await db.get(TryOnPhoto, row.user_id)
        if photo is None:
            return await _fail(db, row, "TRY_ON_MISSING_PHOTO")
        garments = try_on_service.outfit_garments(await try_on_items(db, row))
        if not garments:
            return await _fail(db, row, "TRY_ON_NO_GARMENTS")

        images = ImageService()
        try:
            person = await asyncio.to_thread(
                images.load_for_model, photo.image_path, try_on_service.PERSON_PX
            )
        except (OSError, ValueError):
            return await _fail(db, row, "TRY_ON_MISSING_PHOTO")

        row.garments = len(garments)
        row.status = GarmentTryOnStatus.processing.value
        row.started_at = datetime.now(UTC)
        await db.commit()

        per_garment = settings.tryon_timeout
        started = time.monotonic()
        total_seconds = 0.0
        for item, category, arms in garments:
            if time.monotonic() - started > settings.tryon_outfit_timeout:
                return await _fail(db, row, "TRY_ON_TIMED_OUT", item.id)
            row.current_item_id = item.id
            await db.commit()
            try:
                garment = await asyncio.to_thread(
                    images.load_for_model, item.image_path, try_on_service.MODEL_PX
                )
            except (OSError, ValueError):
                return await _fail(db, row, "TRY_ON_MISSING_PHOTO", item.id)
            try:
                # One render at a time on the GPU, shared with single try-ons.
                async with distributed_lock(
                    LOCK_KEY, timeout=per_garment + 60, blocking_timeout=per_garment
                ):
                    result, seconds = await try_on_service.render(
                        person, garment, category, arms, try_on_service.is_outer(item.type)
                    )
            except TimeoutError:
                return await _fail(db, row, "TRY_ON_BUSY", item.id)
            except try_on_service.TryOnError as e:
                logger.warning("Outfit try-on %s failed on %s: %s", row.id, item.id, e.code)
                return await _fail(db, row, e.code, item.id)
            try:
                paths = await asyncio.to_thread(images.store_try_on_image, row.user_id, result)
            except ValueError:
                return await _fail(db, row, "TRY_ON_FAILED", item.id)
            # Only the newest image is kept; the one before it was a step on the way.
            previous = row.file_paths
            row.result_path = paths["image_path"]
            row.result_medium_path = paths["medium_path"]
            row.done += 1
            total_seconds += seconds
            row.duration_seconds = round(total_seconds, 1)
            await db.commit()
            _delete_files(previous)
            person = result

        row.status = GarmentTryOnStatus.completed.value
        row.current_item_id = None
        row.completed_at = datetime.now(UTC)
        # A look shows only its newest try-on, so the finished one replaces the ones before it.
        older = []
        if row.outfit_id is not None:
            older = list(
                await db.scalars(
                    select(OutfitTryOn).where(
                        OutfitTryOn.outfit_id == row.outfit_id,
                        OutfitTryOn.user_id == row.user_id,
                        OutfitTryOn.id != row.id,
                    )
                )
            )
            for old in older:
                await db.delete(old)
        await db.commit()
        _delete_files([path for old in older for path in old.file_paths])
        await _notify_ready(db, row)
        return {"status": "completed", "garments": row.garments, "seconds": row.duration_seconds}
    finally:
        await db.close()
