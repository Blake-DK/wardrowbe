"""Giving items to another family member.

An item's photos, extra images, wear and wash history, photo searches and tags hang off the
item, so they go with it, and its photo files move into the new owner's folder. What belongs
to the old owner's wardrobe is undone
for the moved items: their pairing scores, their place in the old owner's outfits, outfits
built around them, wear-log links to those outfits and the old owner's "never suggest" list.
"""

import asyncio
import shutil
from pathlib import Path
from uuid import UUID

from sqlalchemy import Column, and_, delete, func, literal, or_, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem, ItemHistory, ItemImage
from app.models.learning import ItemPairScore
from app.models.outfit import Outfit, OutfitItem
from app.models.photo_suggestion import PhotoSearchHint, PhotoSuggestion, PhotoSuggestionImage
from app.models.preference import UserPreference
from app.models.soft_delete import INCLUDE_DELETED
from app.models.user import User
from app.services.image_service import ImageService

# Every column that names a stored file.
FILE_COLUMNS = [
    *(getattr(ClothingItem, c) for c in ("image_path", "thumbnail_path", "medium_path")),
    ClothingItem.original_image_path,
    *(getattr(ItemImage, c) for c in ("image_path", "thumbnail_path", "medium_path")),
    *(
        getattr(PhotoSuggestion, c)
        for c in ("for_image_path", "image_path", "thumbnail_path", "medium_path")
    ),
    *(getattr(PhotoSuggestionImage, c) for c in ("image_path", "thumbnail_path", "medium_path")),
    *(
        getattr(PhotoSearchHint, c)
        for c in ("label_image_path", "label_thumbnail_path", "label_medium_path")
    ),
]


def _owned_by(column: Column, ids: list[UUID]):
    """The rows of the column's table that belong to these items."""
    table = column.class_
    if table is ClothingItem:
        return ClothingItem.id.in_(ids)
    if table is PhotoSuggestionImage:
        return PhotoSuggestionImage.suggestion_id.in_(
            select(PhotoSuggestion.id).where(PhotoSuggestion.item_id.in_(ids))
        )
    return table.item_id.in_(ids)


async def _paths_in(db: AsyncSession, ids: list[UUID], folder: str) -> set[str]:
    found: set[str] = set()
    for column in FILE_COLUMNS:
        found.update(
            (
                await db.scalars(
                    select(column).where(_owned_by(column, ids), column.like(f"{folder}%"))
                )
            ).all()
        )
    return found


async def _still_named(db: AsyncSession, paths: set[str]) -> set[str]:
    named = union_all(
        *(select(column.label("path")).where(column.in_(paths)) for column in FILE_COLUMNS)
    ).subquery()
    # Items in Recently deleted still use their files.
    return set(
        (await db.scalars(select(named.c.path).execution_options(**{INCLUDE_DELETED: True}))).all()
    )


def _copy(root: Path, paths: list[str], old: str, new: str) -> list[Path]:
    copied = []
    for path in paths:
        source, target = root / path, root / (new + path.removeprefix(old))
        if source.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied.append(target)
    return copied


def _delete(root: Path, paths: list[str]) -> None:
    for path in paths:
        (root / path).unlink(missing_ok=True)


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

    old, new = f"{owner_id}/", f"{member_id}/"
    root = ImageService().storage_path
    paths: list[str] = []
    copied: list[Path] = []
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
        # The photo files go to the new owner's folder: copied now, the paths changed with the
        # move, the old copies deleted once it is committed.
        paths = sorted(await _paths_in(db, ids, old))
        copied = await asyncio.to_thread(_copy, root, paths, old, new)
        for column in FILE_COLUMNS:
            await db.execute(
                update(column.class_)
                .where(_owned_by(column, ids), column.like(f"{old}%"))
                .values({column.key: literal(new) + func.substr(column, len(old) + 1)})
                .execution_options(synchronize_session=False)
            )
        await db.commit()
    except BaseException:
        await db.rollback()
        await asyncio.to_thread(_delete, root, [str(p.relative_to(root)) for p in copied])
        raise
    if paths:
        # A file another row still names (none should) is left where it is.
        named = await _still_named(db, set(paths))
        await asyncio.to_thread(_delete, root, [p for p in paths if p not in named])
    # Reloaded as they are now: new owner, new file paths (extra photos too).
    items = list(
        (
            await db.scalars(
                select(ClothingItem)
                .where(ClothingItem.id.in_(ids))
                .options(selectinload(ClothingItem.additional_images))
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    return items
