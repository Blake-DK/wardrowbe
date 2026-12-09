"""What a wardrobe is missing: basics from the staples list, and gaps read from the owner's
own items and outfits. Rules only, so it costs nothing to run."""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import Outfit
from app.models.wardrobe_want import WantStatus, WardrobeWant
from app.utils.clothing import WardrobeComposition, count_composition
from app.utils.garment_vocabulary import ITEM_ROLE, OCCASION_FORMALITY

_STAPLES = json.loads((Path(__file__).parent.parent / "data" / "staples.json").read_text())
STAPLE_SETS: tuple[str, ...] = tuple(_STAPLES["sets"])
STAPLES: dict[str, dict] = {staple["key"]: staple for staple in _STAPLES["staples"]}

# Types that point to one staples list when the owner has not picked one.
_WOMENSWEAR_TYPES = frozenset(
    {"dress", "skirt", "blouse", "heels", "camisole", "tights", "bodysuit"}
)
_MENSWEAR_TYPES = frozenset({"tie", "suit"})
_GENDER_SETS = {"woman": "womenswear", "man": "menswear"}

# An occasion the owner dresses for needs at least this many pieces of the right formality.
OCCASION_MIN_PIECES = 3
# Occasions from the last this-many days of outfits count as ones the owner dresses for.
OCCASION_LOOKBACK = timedelta(days=90)
# A piece worn this often is likely to need replacing first.
WORN_OUT_WEARS = 40
WORN_OUT_SHOWN = 5
# Season checks only make sense once a wardrobe has some items in it.
SEASON_CHECK_MIN_ITEMS = 5

_CLOTHING_ROLES = frozenset({"base_top", "mid_layer", "full_body", "bottom", "suit"})
_TOP_ROLES = frozenset({"base_top", "mid_layer", "full_body"})
_BOTTOM_ROLES = frozenset({"bottom", "full_body", "suit"})


@dataclass
class Gap:
    key: str
    params: dict[str, str | int] = field(default_factory=dict)
    item_ids: list[UUID] = field(default_factory=list)


def _colors(item: ClothingItem) -> set[str]:
    return {c for c in [item.primary_color, *(item.colors or [])] if c}


def item_fits_staple(item: ClothingItem, staple: dict) -> bool:
    for rule in staple["match"]:
        if item.type not in rule["types"]:
            continue
        if "subtypes" in rule and (item.subtype or "").lower() not in rule["subtypes"]:
            continue
        if "colors" in rule and not _colors(item) & set(rule["colors"]):
            continue
        return True
    return False


def staples_for(staples_set: str) -> list[dict]:
    return [staple for staple in STAPLES.values() if staples_set in staple["sets"]]


def guess_staples_set(items: list[ClothingItem], gender: str | None = None) -> str:
    # The person's own gender (Settings -> About you) beats a guess from the clothes.
    if gender in _GENDER_SETS:
        return _GENDER_SETS[gender]
    types = Counter(item.type for item in items)
    womenswear = sum(types[t] for t in _WOMENSWEAR_TYPES)
    menswear = sum(types[t] for t in _MENSWEAR_TYPES)
    if not items or (womenswear >= 2 and menswear >= 2):
        return "mixed"
    return "womenswear" if womenswear >= 2 else "menswear"


async def active_items(db: AsyncSession, user_id: UUID) -> list[ClothingItem]:
    result = await db.execute(
        select(ClothingItem).where(
            ClothingItem.user_id == user_id,
            ClothingItem.is_archived.is_(False),
            ClothingItem.status.in_([ItemStatus.ready, ItemStatus.processing]),
        )
    )
    return list(result.scalars().all())


def _season_gaps(items: list[ClothingItem]) -> list[Gap]:
    clothing = [i for i in items if ITEM_ROLE.get(i.type) in _CLOTHING_ROLES]
    if len(clothing) < SEASON_CHECK_MIN_ITEMS:
        return []
    gaps = []
    for season in ("winter", "summer"):
        # An item with no season tag could be worn any time, so it never makes a gap.
        fits = [i for i in clothing if not i.season or {season, "all-season"} & set(i.season)]
        for part, roles in (("tops", _TOP_ROLES), ("bottoms", _BOTTOM_ROLES)):
            if not any(ITEM_ROLE.get(i.type) in roles for i in fits):
                gaps.append(Gap("noSeasonPiece", {"season": season, "part": part}))
    return gaps


def _occasion_gaps(items: list[ClothingItem], occasions: list[str]) -> list[Gap]:
    gaps = []
    for occasion in occasions:
        formality = OCCASION_FORMALITY.get(occasion)
        if not formality:
            continue
        pieces = [i for i in items if ITEM_ROLE.get(i.type) in _CLOTHING_ROLES]
        count = sum(1 for i in pieces if i.formality in formality)
        if count < OCCASION_MIN_PIECES:
            gaps.append(Gap("fewForOccasion", {"occasion": occasion, "count": count}))
    return gaps


def _worn_out_gap(items: list[ClothingItem]) -> list[Gap]:
    worn = sorted(
        (
            i
            for i in items
            if ITEM_ROLE.get(i.type) not in (None, "accessory")
            and (i.wear_count or 0) >= WORN_OUT_WEARS
        ),
        key=lambda i: -(i.wear_count or 0),
    )
    if not worn:
        return []
    return [Gap("wearingOut", {"count": len(worn)}, [i.id for i in worn[:WORN_OUT_SHOWN]])]


def _balance_gap(composition: WardrobeComposition) -> list[Gap]:
    # Imported here because the analytics module is a router that imports this package's peers.
    from app.api.analytics import composition_insights

    return [Gap(insight.key) for insight in composition_insights(composition)]


async def dressed_for_occasions(db: AsyncSession, user_id: UUID, default: str | None) -> list[str]:
    since = datetime.now(UTC) - OCCASION_LOOKBACK
    result = await db.execute(
        select(Outfit.occasion)
        .where(Outfit.user_id == user_id, Outfit.created_at >= since)
        .group_by(Outfit.occasion)
        .having(func.count() >= 2)
    )
    occasions = [default] if default else []
    occasions += [o for o in result.scalars().all() if o not in occasions]
    return occasions


def find_gaps(items: list[ClothingItem], occasions: list[str]) -> list[Gap]:
    composition = count_composition(list(Counter(i.type for i in items).items()))
    return [
        *_balance_gap(composition),
        *_season_gaps(items),
        *_occasion_gaps(items, occasions),
        *_worn_out_gap(items),
    ]


def _fits_want(item: ClothingItem, want: WardrobeWant) -> bool:
    staple = STAPLES.get(want.staple_key or "")
    if staple is not None:
        return item_fits_staple(item, staple)
    if not want.type:
        return False
    return item.type == want.type and (not want.color or want.color in _colors(item))


def tick_off_bought(wants: list[WardrobeWant], items: list[ClothingItem]) -> bool:
    """Mark a wanted thing bought once an item that fits it is added after it was wanted."""
    changed = False
    for want in wants:
        if want.status != WantStatus.wanted:
            continue
        added_since = [i for i in items if i.created_at and i.created_at > want.created_at]
        if any(_fits_want(i, want) for i in added_since):
            want.status = WantStatus.bought
            want.bought_at = datetime.now(UTC)
            changed = True
    return changed
