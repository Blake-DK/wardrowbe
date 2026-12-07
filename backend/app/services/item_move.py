"""Giving items to another family member.

An item's photos, extra images, wear and wash history, photo searches and tags hang off the
item, so they go with it. Photo files stay in the old owner's folder: the image route lets
family members open each other's files. What belongs to the old owner's wardrobe is undone
for the moved items: their pairing scores, their place in the old owner's outfits, outfits
built around them, wear-log links to those outfits and the old owner's "never suggest" list.
"""

from uuid import UUID

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem, ItemHistory
from app.models.learning import ItemPairScore
from app.models.outfit import Outfit, OutfitItem
from app.models.preference import UserPreference
from app.models.user import User


class MoveError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def family_member(db: AsyncSession, user: User, member_id: UUID) -> User:
    """The active member of the user's family with this id, or MoveError."""
    member = await db.get(User, member_id)
    if (
        member is None
        or not member.is_active
        or user.family_id is None
        or member.family_id != user.family_id
    ):
        raise MoveError("MEMBER_NOT_IN_FAMILY", "That person isn't in your family")
    return member


async def find_family_member(db: AsyncSession, user: User, ref: str) -> User:
    """A family member named by id, email or display name (any case), or MoveError naming
    the members there are."""
    members = []
    if user.family_id is not None:
        members = list(
            (
                await db.scalars(
                    select(User).where(User.family_id == user.family_id, User.is_active.is_(True))
                )
            ).all()
        )
    wanted = ref.strip().lower()

    def names(m: User) -> set[str]:
        display = (m.display_name or "").strip().lower()
        return {str(m.id), (m.email or "").lower(), display, *display.split()[:1]}

    found = [m for m in members if wanted in names(m)]
    if len(found) == 1:
        return found[0]
    listed = ", ".join(f"{m.display_name or m.email} ({m.id})" for m in members) or "none"
    raise MoveError("MEMBER_NOT_IN_FAMILY", f"No single family member {ref!r}; members: {listed}")


async def move_items(
    db: AsyncSession, user: User, item_ids: list[UUID], member_id: UUID
) -> list[ClothingItem]:
    """Move the user's items to a family member, all or none. Commits on success; a failure
    while writing rolls the session back, so nothing is moved."""
    member = await family_member(db, user, member_id)
    owner_id, member_id = user.id, member.id
    ids = list(dict.fromkeys(item_ids))
    items = list(
        (
            await db.scalars(
                select(ClothingItem)
                .where(ClothingItem.id.in_(ids), ClothingItem.user_id == owner_id)
                .options(selectinload(ClothingItem.additional_images))
                .with_for_update()
            )
        ).all()
    )
    if len(items) != len(ids):
        found = {i.id for i in items}
        missing = ", ".join(str(i) for i in ids if i not in found)
        raise MoveError("ITEM_NOT_FOUND", f"Not in your wardrobe: {missing}")
    if member_id == owner_id or not items:
        return items

    try:
        old_outfits = select(Outfit.id).where(Outfit.user_id == owner_id)
        await db.execute(
            delete(ItemPairScore).where(
                ItemPairScore.user_id == owner_id,
                or_(ItemPairScore.item1_id.in_(ids), ItemPairScore.item2_id.in_(ids)),
            )
        )
        await db.execute(
            delete(OutfitItem).where(
                OutfitItem.item_id.in_(ids), OutfitItem.outfit_id.in_(old_outfits)
            )
        )
        await db.execute(
            update(Outfit)
            .where(Outfit.user_id == owner_id, Outfit.source_item_id.in_(ids))
            .values(source_item_id=None)
        )
        await db.execute(
            update(ItemHistory)
            .where(ItemHistory.item_id.in_(ids), ItemHistory.outfit_id.in_(old_outfits))
            .values(outfit_id=None)
        )
        prefs = await db.scalar(
            select(UserPreference).where(
                and_(
                    UserPreference.user_id == owner_id,
                    UserPreference.excluded_item_ids.isnot(None),
                )
            )
        )
        if prefs and set(prefs.excluded_item_ids or []) & set(ids):
            prefs.excluded_item_ids = [i for i in prefs.excluded_item_ids if i not in set(ids)]
        for item in items:
            item.user_id = member_id
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    for item in items:
        await db.refresh(item, attribute_names=["user_id", "updated_at"])
    return items
