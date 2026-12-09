"""Background "find me one" search for a thing on the owner's shopping list.

Queued by the Wardrobe gaps page. The products found are stored on the want for the owner to
choose from; nothing else changes. Never raises, so arq never retries it.
"""

import asyncio
import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.models.user import User
from app.models.wardrobe_want import ShopSearchStatus, WardrobeWant
from app.services.image_service import ImageService
from app.services.photo_search import PhotoSearchError, make_client, track_spend
from app.services.preference_service import PreferenceService
from app.services.shop_search import (
    ShopProduct,
    article_page,
    find_products,
    product_files,
    qr_article_page,
    read_article_page,
    store_photo,
    tag_page,
    want_context,
)
from app.services.wardrobe_gaps import active_items, guess_staples_set
from app.utils.person import shop_department
from app.utils.shop_countries import code_for
from app.workers.db import get_db_session
from app.workers.photo_search import describe_failure

logger = logging.getLogger(__name__)

# Inside arq's job timeout (at least 600s), so the job always records an outcome.
SHOP_SEARCH_BUDGET_SECONDS = 540


def shop_search_job_id(want_id: UUID | str, started_at: datetime) -> str:
    # One job per search the owner started; the start time is also its token.
    return f"shop-search:{want_id}:{started_at.isoformat()}"


async def _search(ctx: dict, want_id: UUID) -> list[ShopProduct] | None:
    """The products found, [] when the search finished with nothing, None when it could not
    run or the want is no longer waiting for it."""
    settings = get_settings()
    db = get_db_session(ctx)
    try:
        want = await db.get(WardrobeWant, want_id)
        if want is None or want.search_status != ShopSearchStatus.searching:
            return None
        items = await active_items(db, want.user_id)
        preferences = await PreferenceService(db).get_preferences(want.user_id)
        chosen = preferences.staples_set if preferences else None
        owner = await db.get(User, want.user_id)
        gender = owner.gender if owner else None
        department = shop_department(owner) if owner else None
        context = want_context(want, chosen or guess_staples_set(items, gender), items, department)
        product_url = tag_page(want.notes)
        country_code = preferences.shop_country if preferences else None
        # A tag without a QR code: the brand's page is built from its article number.
        shop_country = country_code or code_for(settings.shop_search_country)
        article_url = (
            qr_article_page(product_url, shop_country)
            if product_url
            else article_page(want.title, want.notes, shop_country)
        )
        user_id = want.user_id
    finally:
        await db.close()

    image_service = ImageService()
    with track_spend() as spend:
        try:
            exact = await read_article_page(article_url) if article_url else None
            if exact:
                # The exact product needs no search.
                products = [exact]
            else:
                products = await asyncio.wait_for(
                    find_products(
                        make_client(settings), settings, context, product_url, country_code
                    ),
                    timeout=SHOP_SEARCH_BUDGET_SECONDS,
                )
            for product in products:
                await store_photo(product, user_id, image_service)
        except PhotoSearchError as e:
            logger.info(f"Shop search for want {want_id} found nothing usable: {e}")
            return []
        except Exception as e:
            logger.warning(f"Shop search for want {want_id} did not finish: {describe_failure(e)}")
            return None
        finally:
            logger.info(f"Shop search for want {want_id} cost {spend.summary()}")
    return products


async def find_want_products(ctx: dict, want_id: str, started_at: str) -> dict[str, Any]:
    """Search the shops for the want and store what was found for the owner to choose from."""
    want_uuid = UUID(want_id)
    image_service = ImageService()
    products: list[ShopProduct] | None = None
    try:
        products = await _search(ctx, want_uuid)
    except Exception as e:
        logger.warning(f"Shop search for want {want_id} stopped: {e}")

    db = get_db_session(ctx)
    try:
        want = await db.get(WardrobeWant, want_uuid, with_for_update=True)
        still_wanted = (
            want is not None
            and want.search_status == ShopSearchStatus.searching
            and want.search_started_at is not None
            and want.search_started_at == datetime.fromisoformat(started_at)
        )
        if not still_wanted:
            # The owner cleared or restarted the search, or removed the want, meanwhile.
            for product in products or []:
                image_service.delete_images(product_files(product.stored()))
            return {"status": "dropped", "want_id": want_id}
        assert want is not None
        if products:
            want.search_status = ShopSearchStatus.found
            want.search_results = [product.stored() for product in products]
        else:
            want.search_status = ShopSearchStatus.failed
            want.search_results = None
        await db.commit()
        return {"status": want.search_status, "want_id": want_id}
    finally:
        await db.close()
