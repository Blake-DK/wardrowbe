import asyncio
import logging
from uuid import UUID

from sqlalchemy import select

from app.models.item import ClothingItem, ItemStatus
from app.services.image_service import ImageService
from app.workers.db import get_db_session
from app.workers.image_job import ImagePaths, run_image_job

logger = logging.getLogger(__name__)


async def rotate_item_image_job(
    ctx: dict,
    item_id: str,
    direction: str,
    *,
    final_status: str = ItemStatus.ready,
    then_remove_background: bool = False,
) -> dict:
    async def rotate(paths: ImagePaths) -> dict:
        return await asyncio.to_thread(ImageService().rotate_image, paths["image_path"], direction)

    result = await run_image_job(
        get_db_session(ctx), ctx, item_id, final_status, "Rotation", rotate
    )
    if then_remove_background and result.get("status") == "success":
        await _remove_background_next(ctx, item_id)
    return result


async def _remove_background_next(ctx: dict, item_id: str) -> None:
    # Imported here: tagging imports this module's job name only as a string, but
    # importing the tagging worker at module load would pull the AI stack into the
    # image worker for nothing.
    from app.workers.tagging import queue_auto_background_removal

    db = get_db_session(ctx)
    try:
        row = (
            await db.execute(
                select(ClothingItem.user_id, ClothingItem.original_image_path).where(
                    ClothingItem.id == UUID(item_id)
                )
            )
        ).one_or_none()
        if row is None or row.original_image_path:
            return
        await queue_auto_background_removal(ctx, db, UUID(item_id), row.user_id)
    except Exception as e:
        logger.warning(f"Could not queue background removal after rotating item {item_id}: {e}")
    finally:
        await db.close()
