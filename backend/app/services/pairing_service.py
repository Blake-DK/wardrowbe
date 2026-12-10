import logging
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import (
    PAIRING_SOURCE_CLAUSE,
    FamilyOutfitRating,
    Outfit,
    OutfitItem,
    OutfitSource,
)
from app.models.user import User
from app.services.ai_service import require_internal_ai
from app.services.recommendation_service import InsufficientWardrobeError, RecommendationService
from app.utils.errors import Coded, CodedValueError

logger = logging.getLogger(__name__)

# The occasion a pairing is suggested for when the caller names none.
DEFAULT_PAIRING_OCCASION = "casual"
# Suggest answers with three looks.
MAX_PAIRINGS = 3


class PairingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_source_item(self, user_id: UUID, item_id: UUID) -> ClothingItem | None:
        result = await self.db.execute(
            select(ClothingItem).where(
                and_(
                    ClothingItem.id == item_id,
                    ClothingItem.user_id == user_id,
                    ClothingItem.status == ItemStatus.ready,
                    ClothingItem.is_archived.is_(False),
                )
            )
        )
        return result.scalar_one_or_none()

    async def generate_pairings(
        self,
        user: User,
        source_item_id: UUID,
        num_pairings: int = 3,
        occasion: str = DEFAULT_PAIRING_OCCASION,
    ) -> list[Outfit]:
        """Outfits around one item: Suggest with the item as a must-include and a real occasion.

        Suggest answers with up to three looks, so at most three come back. They are kept as
        pairings (source "pairing", the item as source_item) so the Pairings views still list them.
        Suggest's own AI errors (AIRecommendationError) pass through with their codes.
        """
        # Guard first so deferral is unconditional, before any item lookup.
        require_internal_ai("text")

        source_item = await self.get_source_item(user.id, source_item_id)
        if not source_item:
            raise CodedValueError(
                "Source item not found or not available", code="SOURCE_ITEM_UNAVAILABLE"
            )

        try:
            outfits = await RecommendationService(self.db).generate_recommendations(
                user=user,
                occasion=occasion,
                include_items=[source_item_id],
                source=OutfitSource.pairing,
                count=max(1, min(MAX_PAIRINGS, num_pairings)),
                source_item_id=source_item_id,
            )
        except InsufficientWardrobeError as e:
            raise InsufficientItemsError(
                "Not enough items in wardrobe for pairing. Add more items."
            ) from e

        logger.info(f"Created {len(outfits)} pairings for item {source_item_id}")
        return outfits

    async def get_pairings_for_item(
        self,
        user_id: UUID,
        source_item_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Outfit], int]:
        # Base query
        base_query = select(Outfit).where(
            and_(
                Outfit.user_id == user_id,
                PAIRING_SOURCE_CLAUSE,
                Outfit.source_item_id == source_item_id,
            )
        )

        # Count
        count_result = await self.db.execute(
            select(Outfit.id).where(
                and_(
                    Outfit.user_id == user_id,
                    PAIRING_SOURCE_CLAUSE,
                    Outfit.source_item_id == source_item_id,
                )
            )
        )
        total = len(count_result.all())

        # Fetch with pagination
        query = (
            base_query.options(
                selectinload(Outfit.items).selectinload(OutfitItem.item),
                selectinload(Outfit.feedback),
                selectinload(Outfit.source_item),
                selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
            )
            .order_by(Outfit.created_at.desc(), Outfit.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        result = await self.db.execute(query)
        outfits = list(result.scalars().all())

        return outfits, total

    async def get_all_pairings(
        self,
        user_id: UUID,
        page: int = 1,
        page_size: int = 20,
        source_type: str | None = None,
        item_id: UUID | None = None,
    ) -> tuple[list[Outfit], int]:
        # Base conditions
        conditions = [
            Outfit.user_id == user_id,
            PAIRING_SOURCE_CLAUSE,
        ]

        # Filter by source item type if specified
        if source_type:
            conditions.append(Outfit.source_item.has(ClothingItem.type == source_type))

        if item_id is not None:
            conditions.append(Outfit.items.any(OutfitItem.item_id == item_id))

        # Count
        count_query = select(Outfit.id).where(and_(*conditions))
        count_result = await self.db.execute(count_query)
        total = len(count_result.all())

        # Fetch with pagination
        query = (
            select(Outfit)
            .where(and_(*conditions))
            .options(
                selectinload(Outfit.items).selectinload(OutfitItem.item),
                selectinload(Outfit.feedback),
                selectinload(Outfit.source_item),
                selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
            )
            .order_by(Outfit.created_at.desc(), Outfit.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        result = await self.db.execute(query)
        outfits = list(result.scalars().all())

        return outfits, total


class InsufficientItemsError(Coded, Exception):
    code = "INSUFFICIENT_ITEMS_FOR_PAIRING"


class AIGenerationError(Coded, Exception):
    code = "AI_SERVICE_UNAVAILABLE"
