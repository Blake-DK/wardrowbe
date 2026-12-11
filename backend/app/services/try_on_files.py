"""Try-on pictures that no row uses any more: a deleted look (its try-ons go with it in the
database), a deleted account, or a render that stopped between saving and recording."""

import logging
import time
from pathlib import Path

from sqlalchemy import select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.try_on import GarmentTryOn, OutfitTryOn, TryOnPhoto
from app.services.image_service import TRY_ON_DIR

logger = logging.getLogger(__name__)

# Files younger than this are left alone: a render may have saved one and not yet recorded it.
MIN_AGE_SECONDS = 24 * 3600


async def purge_unused_try_on_files(
    db: AsyncSession, storage_path: Path, min_age_seconds: int = MIN_AGE_SECONDS
) -> int:
    """Delete files under `{user}/try-on/` that no try-on row or photo names. Returns how many."""
    columns = (
        TryOnPhoto.image_path,
        TryOnPhoto.medium_path,
        GarmentTryOn.garment_path,
        GarmentTryOn.result_path,
        GarmentTryOn.result_medium_path,
        OutfitTryOn.result_path,
        OutfitTryOn.result_medium_path,
    )
    used = set(await db.scalars(union_all(*(select(column) for column in columns))))
    cutoff = time.time() - min_age_seconds
    deleted = 0
    for path in storage_path.glob(f"*/{TRY_ON_DIR}/*"):
        if path.relative_to(storage_path).as_posix() in used or not path.is_file():
            continue
        if path.stat().st_mtime >= cutoff:
            continue
        try:
            path.unlink()
            deleted += 1
        except OSError:
            logger.warning("Could not delete unused try-on file %s", path.name)
    return deleted
