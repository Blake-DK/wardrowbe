"""Items in a wardrobe that look like the same piece of clothing, for the owner to sort out."""

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem, ItemNotDuplicate

# The same pHash distance the upload check treats as the same photo.
PHOTO_DISTANCE = 8


@dataclass
class DuplicateGroup:
    items: list[ClothingItem]
    # Why the items were grouped: "photo", "link" and/or "details".
    reasons: set[str] = field(default_factory=set)


def _norm(value: str | None) -> str:
    return " ".join((value or "").lower().split())


def _hash_int(value: str | None) -> int | None:
    try:
        return int(value, 16) if value else None
    except ValueError:
        return None


def pair_key(a: UUID, b: UUID) -> tuple[UUID, UUID]:
    return (a, b) if a < b else (b, a)


def _has_details(item: ClothingItem) -> bool:
    """Tagged items have a main colour; until then only the photo and link say anything."""
    return bool(item.primary_color)


def _tag(item: ClothingItem, key: str) -> str:
    value = (item.tags or {}).get(key)
    return _norm(value) if isinstance(value, str) else ""


def _details_differ(a: ClothingItem, b: ClothingItem) -> bool:
    """A clear difference in what both items have filled in: never the same piece."""
    if a.type != b.type:
        return True
    pairs = [
        (_norm(a.primary_color), _norm(b.primary_color)),
        (_norm(a.pattern), _norm(b.pattern)),
        (_norm(a.brand), _norm(b.brand)),
        (_tag(a, "size"), _tag(b, "size")),
        (_tag(a, "article_number"), _tag(b, "article_number")),
    ]
    return any(x and y and x != y for x, y in pairs)


def duplicate_reasons(a: ClothingItem, b: ClothingItem) -> set[str]:
    """Why two items look like the same piece. The details decide when both items have them;
    the photo decides only while one of them has none (Alex, 2026-12-09)."""
    both_detailed = _has_details(a) and _has_details(b)
    if both_detailed and _details_differ(a, b):
        return set()

    reasons = set()
    ha, hb = _hash_int(a.image_hash), _hash_int(b.image_hash)
    if ha is not None and hb is not None and (ha ^ hb).bit_count() <= PHOTO_DISTANCE:
        reasons.add("photo")
    link_a, link_b = _tag(a, "source_url"), _tag(b, "source_url")
    if link_a and link_a == link_b:
        reasons.add("link")
    if both_detailed:
        article = _tag(a, "article_number")
        if article and article == _tag(b, "article_number"):
            reasons.add("details")
        same_name = _norm(a.name) and _norm(a.name) == _norm(b.name)
        if same_name and _norm(a.brand) and _norm(b.brand):
            reasons.add("details")
    return reasons


def group_duplicates(
    items: list[ClothingItem], not_duplicates: set[tuple[UUID, UUID]]
) -> list[DuplicateGroup]:
    """Items joined by any duplicate pair the owner has not ruled out, largest groups first."""
    # shortcut: compares every pair, fine for a few thousand items; index by hash/link beyond that.
    parent = list(range(len(items)))
    reasons: dict[int, set[str]] = {}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(items):
        for j in range(i + 1, len(items)):
            b = items[j]
            if pair_key(a.id, b.id) in not_duplicates:
                continue
            found = duplicate_reasons(a, b)
            if found:
                ri, rj = root(i), root(j)
                if ri != rj:
                    parent[rj] = ri
                    found |= reasons.pop(rj, set())
                reasons.setdefault(ri, set()).update(found)

    groups: dict[int, DuplicateGroup] = {}
    for i, item in enumerate(items):
        r = root(i)
        groups.setdefault(r, DuplicateGroup(items=[])).items.append(item)
    result = []
    for r, group in groups.items():
        if len(group.items) > 1:
            group.reasons = reasons.get(r, set())
            result.append(group)
    # Stable: groups of one size stay in the order of their oldest item.
    result.sort(key=lambda g: -len(g.items))
    return result


async def find_duplicate_groups(db: AsyncSession, user_id: UUID) -> list[DuplicateGroup]:
    items = list(
        (
            await db.scalars(
                select(ClothingItem)
                .where(ClothingItem.user_id == user_id, ClothingItem.is_archived.is_(False))
                .order_by(ClothingItem.created_at, ClothingItem.id)
                .options(selectinload(ClothingItem.additional_images))
            )
        ).all()
    )
    ids = [item.id for item in items]
    ruled_out = (
        await db.execute(
            select(ItemNotDuplicate.item_a_id, ItemNotDuplicate.item_b_id).where(
                ItemNotDuplicate.item_a_id.in_(ids)
            )
        )
    ).all()
    return group_duplicates(items, {(a, b) for a, b in ruled_out})
