"""The try-on render job, on the image worker (arq:images)."""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app.config import get_settings
from app.models.item import ClothingItem
from app.models.try_on import GarmentTryOn, GarmentTryOnStatus, TryOnPhoto
from app.services import try_on as try_on_service
from app.services.image_service import ImageService
from app.utils.redis_lock import distributed_lock
from app.workers.db import get_db_session

logger = logging.getLogger(__name__)

LOCK_KEY = "try-on-render"


def try_on_job_timeout_seconds() -> int:
    # Waiting for the render before this one, then this render, plus room to save it.
    return get_settings().tryon_timeout * 2 + 60


async def _fail(db, row: GarmentTryOn, code: str) -> dict:
    row.status = GarmentTryOnStatus.failed
    row.error_code = code
    row.completed_at = datetime.now(UTC)
    await db.commit()
    return {"status": "failed", "error": code}


async def generate_try_on(ctx: dict, try_on_id: str) -> dict:
    db = get_db_session(ctx)
    try:
        row = await db.get(GarmentTryOn, UUID(try_on_id))
        if row is None or row.status != GarmentTryOnStatus.pending:
            return {"status": "skipped"}
        if not get_settings().try_on_enabled:
            return await _fail(db, row, "TRY_ON_DISABLED")
        photo = await db.get(TryOnPhoto, row.user_id)
        garment_path = row.garment_path
        if garment_path is None and row.item_id is not None:
            garment_path = await db.scalar(
                select(ClothingItem.image_path).where(
                    ClothingItem.id == row.item_id, ClothingItem.user_id == row.user_id
                )
            )
        if photo is None or garment_path is None:
            return await _fail(db, row, "TRY_ON_MISSING_PHOTO")

        images = ImageService()
        try:
            person = await asyncio.to_thread(
                images.load_for_model, photo.image_path, try_on_service.PERSON_PX
            )
            garment = await asyncio.to_thread(
                images.load_for_model, garment_path, try_on_service.MODEL_PX
            )
        except (OSError, ValueError):
            return await _fail(db, row, "TRY_ON_MISSING_PHOTO")

        timeout = get_settings().tryon_timeout
        try:
            # One render at a time: the GPU holds one CatVTON pipeline.
            async with distributed_lock(LOCK_KEY, timeout=timeout + 60, blocking_timeout=timeout):
                row.status = GarmentTryOnStatus.processing
                row.started_at = datetime.now(UTC)
                await db.commit()
                result, seconds = await try_on_service.render(
                    person, garment, row.category, row.arms
                )
        except TimeoutError:
            return await _fail(db, row, "TRY_ON_BUSY")
        except try_on_service.TryOnError as e:
            logger.warning("Try-on %s failed: %s", try_on_id, e.code)
            return await _fail(db, row, e.code)

        try:
            paths = await asyncio.to_thread(images.store_try_on_image, row.user_id, result)
        except ValueError:
            return await _fail(db, row, "TRY_ON_FAILED")
        row.result_path = paths["image_path"]
        row.result_medium_path = paths["medium_path"]
        row.duration_seconds = round(seconds, 1)
        row.status = GarmentTryOnStatus.completed
        row.completed_at = datetime.now(UTC)
        await db.commit()
        return {"status": "completed", "seconds": row.duration_seconds}
    finally:
        await db.close()
