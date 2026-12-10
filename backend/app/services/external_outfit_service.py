"""Write surface for externally-authored outfits (suggestions and pairings).

Authored rows are regular outfits with source='external'; no separate table. Their formality and
season are filled from the items unless the author set them, and the rules' problems come back
as warnings (outfit_model.outfit_warnings), not refusals.
"""

from datetime import date
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.outfit import PAIRING_OCCASION, Outfit, OutfitKind, OutfitSource
from app.models.user import User
from app.services.outfit_model import create_outfit
from app.services.studio_service import load_full_outfit, validate_item_ownership
from app.utils.errors import CodedValueError
from app.utils.timezone import get_user_today


class ExternalOutfitService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_full_outfit(self, outfit_id: UUID) -> Outfit:
        return await load_full_outfit(self.db, outfit_id)

    async def _persist_outfit(
        self,
        user: User,
        *,
        ordered_item_ids: list[UUID],
        occasion: str,
        name: str | None = None,
        scheduled_for: date | None,
        source_item_id: UUID | None = None,
        reasoning: str | None,
        style_notes: str | None,
        season: str | None,
        formality: str | None,
        palette: list[str] | None,
        notes: str | None,
        vibe: str | None = None,
    ) -> Outfit:
        items = await validate_item_ownership(self.db, user.id, ordered_item_ids)
        return await create_outfit(
            self.db,
            user_id=user.id,
            item_ids=ordered_item_ids,
            items=items,
            occasion=occasion,
            source=OutfitSource.external,
            kind=OutfitKind.suggestion,
            scheduled_for=scheduled_for or get_user_today(user),
            name=name,
            source_item_id=source_item_id,
            reasoning=reasoning,
            style_notes=style_notes,
            season=season,
            formality=formality,
            palette=palette,
            notes=notes,
            vibe=vibe or None,
        )

    async def create_suggestion(
        self,
        user: User,
        *,
        item_ids: list[UUID],
        occasion: str,
        name: str | None = None,
        scheduled_for: date | None = None,
        reasoning: str | None = None,
        style_notes: str | None = None,
        season: str | None = None,
        formality: str | None = None,
        palette: list[str] | None = None,
        notes: str | None = None,
        vibe: str | None = None,
    ) -> Outfit:
        """Persist an authored suggestion; item positions follow the request order."""
        return await self._persist_outfit(
            user,
            ordered_item_ids=list(dict.fromkeys(item_ids)),
            occasion=occasion,
            name=name,
            scheduled_for=scheduled_for,
            reasoning=reasoning,
            style_notes=style_notes,
            season=season,
            formality=formality,
            palette=palette,
            notes=notes,
            vibe=vibe,
        )

    async def create_pairing(
        self,
        user: User,
        *,
        source_item_id: UUID,
        item_ids: list[UUID],
        scheduled_for: date | None = None,
        reasoning: str | None = None,
        style_notes: str | None = None,
        season: str | None = None,
        formality: str | None = None,
        palette: list[str] | None = None,
        notes: str | None = None,
    ) -> Outfit:
        """Persist an authored pairing; the source item leads when absent from item_ids."""
        ordered = (
            list(dict.fromkeys(item_ids))
            if source_item_id in item_ids
            else list(dict.fromkeys([source_item_id, *item_ids]))
        )
        if len(ordered) < 2:
            raise CodedValueError(
                "A pairing needs at least one partner item", code="PAIRING_PARTNER_REQUIRED"
            )

        return await self._persist_outfit(
            user,
            ordered_item_ids=ordered,
            occasion=PAIRING_OCCASION,
            scheduled_for=scheduled_for,
            source_item_id=source_item_id,
            reasoning=reasoning,
            style_notes=style_notes,
            season=season,
            formality=formality,
            palette=palette,
            notes=notes,
        )
