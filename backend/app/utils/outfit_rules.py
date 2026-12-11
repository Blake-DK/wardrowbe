"""Rules a suggested outfit must keep to hang together: formality, season, suits and shoes.

The suggestion flow uses them twice. Before the prompt, `prefilter_candidates` drops items the
occasion or the day's temperature rules out, so the model never sees them. After the model
answers, `outfit_problems` checks each outfit in code, and a failing outfit is asked for again
once and then dropped. Both are plain code: no AI call.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from app.models.item import ClothingItem
from app.utils.clothing import _regions
from app.utils.garment_vocabulary import FORMALITY, ITEM_ROLE, OCCASION_FORMALITY

# Suit pieces, by the type each one is stored as. A piece counts as a suit piece only by its
# subtype; tagging sets it from the item's name or description (`suit_subtype_from_text`), and a
# person can set or clear it by hand, which then stays locked.
SUIT_SUBTYPES: dict[str, str] = {"blazer": "suit-jacket", "pants": "suit-trousers"}
_SUIT_WORD = re.compile(r"\bsuit(?:s|ing)?\b", re.IGNORECASE)

# A suit piece without its match is only worn where the occasion reaches this formality.
SUIT_ALONE_MIN_FORMALITY = "business-casual"

COLD_SEASONS = frozenset({"fall", "winter"})
WARM_SEASONS = frozenset({"spring", "summer"})

# How far apart, in steps along FORMALITY, two pieces of one outfit may be.
MAX_FORMALITY_SPREAD = 1

_DEFAULT_OCCASION_RANGE = ("casual", "smart-casual")


def is_suit_piece(item: ClothingItem) -> bool:
    return SUIT_SUBTYPES.get((item.type or "").lower()) == (item.subtype or "").lower()


def suit_subtype_from_text(item_type: str | None, *texts: str | None) -> str | None:
    """The suit subtype an item's name or description asks for, or None."""
    subtype = SUIT_SUBTYPES.get((item_type or "").lower())
    if subtype and any(text and _SUIT_WORD.search(text) for text in texts):
        return subtype
    return None


def _colour(item: ClothingItem) -> str:
    return (item.primary_color or "").lower()


def suit_match(item: ClothingItem, others: Iterable[ClothingItem]) -> ClothingItem | None:
    """The other half of a suit: the other suit subtype, in the same colour."""
    if not is_suit_piece(item):
        return None
    for other in others:
        if (
            other.id != item.id
            and is_suit_piece(other)
            and other.subtype != item.subtype
            and _colour(other)
            and _colour(other) == _colour(item)
        ):
            return other
    return None


def occasion_range(occasion: str) -> tuple[str, ...]:
    return OCCASION_FORMALITY.get((occasion or "").lower(), _DEFAULT_OCCASION_RANGE)


def _rank(formality: str | None) -> int | None:
    value = (formality or "").lower()
    return FORMALITY.index(value) if value in FORMALITY else None


def suit_alone_allowed(occasion: str) -> bool:
    top = max((_rank(f) or 0) for f in occasion_range(occasion))
    return top >= FORMALITY.index(SUIT_ALONE_MIN_FORMALITY)


def in_occasion_range(item: ClothingItem, occasion: str) -> bool:
    # An item with no formality is unknown, not wrong, so it stays.
    return _rank(item.formality) is None or item.formality.lower() in occasion_range(occasion)


def _seasons(item: ClothingItem) -> set[str]:
    return {s.lower() for s in (item.season or [])}


def cold_only(item: ClothingItem) -> bool:
    seasons = _seasons(item)
    return bool(seasons) and seasons <= COLD_SEASONS


def warm_only(item: ClothingItem) -> bool:
    seasons = _seasons(item)
    return bool(seasons) and seasons <= WARM_SEASONS


def prefilter_candidates(
    items: list[ClothingItem],
    occasion: str,
    band: str | None,
    keep_ids: set | None = None,
) -> list[ClothingItem]:
    """Drop what the occasion or the day rules out, before the prompt is built.

    `band` is the day's temperature band (cold, mild, hot) or None without weather. Out of the
    occasion's formality range goes, except a suit piece whose match is also here. A suit piece
    without its match goes unless the occasion reaches business-casual. On a hot day items tagged
    only for fall/winter go; on a cold day items tagged only for spring/summer go, unless that
    leaves a part of the body (top, bottom, feet) with nothing. Items the person asked for
    (`keep_ids`) always stay.
    """
    keep_ids = keep_ids or set()
    alone_ok = suit_alone_allowed(occasion)

    def fits_day(item: ClothingItem) -> bool:
        if band == "hot":
            return not cold_only(item)
        if band == "cold":
            return not warm_only(item)
        return True

    day = [item for item in items if item.id in keep_ids or fits_day(item)]
    # A season tag never leaves a part of the body with nothing to wear: with every top tagged
    # for summer on a cool day, the tops stay rather than a jacket going out over nothing.
    covered = set().union(*(_regions((i.type or "").lower()) for i in day))
    day += [
        item for item in items if item not in day and _regions((item.type or "").lower()) - covered
    ]
    kept = []
    for item in day:
        if item.id in keep_ids:
            kept.append(item)
        elif is_suit_piece(item):
            if suit_match(item, day) is not None or (
                alone_ok and in_occasion_range(item, occasion)
            ):
                kept.append(item)
        elif in_occasion_range(item, occasion):
            kept.append(item)
    return kept


def _is_footwear(item: ClothingItem) -> bool:
    return ITEM_ROLE.get((item.type or "").lower()) == "footwear"


def _is_outer(item: ClothingItem) -> bool:
    return ITEM_ROLE.get((item.type or "").lower()) == "outer_layer"


@dataclass(frozen=True)
class OutfitIssue:
    """One reason an outfit does not hang together: a code and its values for the UI to translate,
    and `sentence`, the same in plain English for the retry prompt."""

    code: str
    params: dict[str, str]
    sentence: str


def outfit_issues(
    items: list[ClothingItem],
    occasion: str,
    footwear_available: bool,
    keep_ids: set | None = None,
) -> list[OutfitIssue]:
    """Why this outfit does not hang together; [] if it does.

    Items the person asked for (`keep_ids`) are never the reason an outfit fails.
    """
    keep_ids = keep_ids or set()
    issues: list[OutfitIssue] = []
    checked = [item for item in items if item.id not in keep_ids]
    paired = {item.id for item in items if suit_match(item, items) is not None}

    for item in checked:
        if is_suit_piece(item) and item.id not in paired and not suit_alone_allowed(occasion):
            issues.append(
                OutfitIssue(
                    "SUIT_PIECE_ALONE",
                    {"subtype": item.subtype or "", "occasion": occasion},
                    f"the {item.subtype} is worn without its matching suit piece at a {occasion} "
                    "occasion",
                )
            )
        elif item.id not in paired and not in_occasion_range(item, occasion):
            issues.append(
                OutfitIssue(
                    "OUTSIDE_OCCASION",
                    {"type": item.type, "formality": item.formality or "", "occasion": occasion},
                    f"the {item.type} is {item.formality}, outside what a {occasion} occasion "
                    f"allows ({', '.join(occasion_range(occasion))})",
                )
            )

    ranks = [r for r in (_rank(item.formality) for item in checked) if r is not None]
    if ranks and max(ranks) - min(ranks) > MAX_FORMALITY_SPREAD:
        low, high = FORMALITY[min(ranks)], FORMALITY[max(ranks)]
        issues.append(
            OutfitIssue(
                "FORMALITY_SPREAD",
                {"low": low, "high": high},
                f"pieces range from {low} to {high}; keep them within one step of each other",
            )
        )

    if any(cold_only(i) for i in items) and any(warm_only(i) for i in items):
        issues.append(
            OutfitIssue(
                "SEASON_MIX",
                {},
                "it mixes pieces tagged only for fall/winter with pieces tagged only for "
                "spring/summer",
            )
        )

    if footwear_available and not any(_is_footwear(i) for i in items):
        issues.append(
            OutfitIssue("NO_FOOTWEAR", {}, "it has no footwear although the wardrobe has some")
        )

    return issues


def outfit_problems(
    items: list[ClothingItem],
    occasion: str,
    footwear_available: bool,
    keep_ids: set | None = None,
) -> list[str]:
    """The issues in plain words for the retry prompt; [] if the outfit hangs together."""
    return [
        issue.sentence for issue in outfit_issues(items, occasion, footwear_available, keep_ids)
    ]


def cooler_swap_ok(
    items: list[ClothingItem], cooler: ClothingItem, occasion: str, keep_ids: set | None = None
) -> bool:
    """Whether the cooler pick still makes a sound outfit once it is put on.

    An outer layer replaces the outfit's own outer layer (it is shown as a swap), so it is never a
    second jacket on top; any other layer is added. The outfit after the change must pass the same
    rules, shoes aside (they do not change).
    """
    worn = [i for i in items if not (_is_outer(cooler) and _is_outer(i))] + [cooler]
    return not outfit_problems(worn, occasion, footwear_available=False, keep_ids=keep_ids)


@dataclass(frozen=True)
class OutfitLabels:
    formality: str | None
    season: str | None


def outfit_labels(items: list[ClothingItem], band: str | None) -> OutfitLabels:
    """The outfit's own formality and season, filled from its items.

    Formality: the most common value among the pieces, the more formal one on a tie. Season: the
    most common season tag that is not all-season, preferring the one that fits the day's
    temperature on a tie; all-season when the pieces name none.
    """
    formalities = Counter(f.lower() for f in (i.formality for i in items) if _rank(f) is not None)
    formality = (
        max(formalities, key=lambda f: (formalities[f], FORMALITY.index(f)))
        if formalities
        else None
    )

    preferred = {"hot": ("summer", "spring"), "cold": ("winter", "fall")}.get(band or "", ())
    seasons = Counter(s for i in items for s in _seasons(i) if s != "all-season")
    if seasons:
        season = max(seasons, key=lambda s: (seasons[s], s in preferred))
    elif any("all-season" in _seasons(i) for i in items):
        season = "all-season"
    else:
        season = None
    return OutfitLabels(formality=formality, season=season)


@dataclass(frozen=True)
class SuggestionRules:
    """The rules for one suggestion run, over the candidates the prompt was built from."""

    items_by_id: dict
    occasion: str
    band: str | None
    keep_ids: frozenset = frozenset()

    @classmethod
    def build(cls, candidates: list[ClothingItem], occasion: str, band: str | None, keep_ids=None):
        return cls({i.id: i for i in candidates}, occasion, band, frozenset(keep_ids or ()))

    @property
    def footwear_available(self) -> bool:
        return any(_is_footwear(i) for i in self.items_by_id.values())

    def _items(self, item_ids) -> list[ClothingItem]:
        return [self.items_by_id[i] for i in item_ids if i in self.items_by_id]

    def problems(self, item_ids) -> list[str]:
        return outfit_problems(
            self._items(item_ids), self.occasion, self.footwear_available, set(self.keep_ids)
        )

    def cooler_ok(self, item_ids, cooler_id) -> bool:
        cooler = self.items_by_id.get(cooler_id)
        return cooler is not None and cooler_swap_ok(
            self._items(item_ids), cooler, self.occasion, set(self.keep_ids)
        )

    def labels(self, item_ids) -> OutfitLabels:
        return outfit_labels(self._items(item_ids), self.band)


def coherence_retry_note(rejected: list[list[str]]) -> str:
    """What to tell the model when its outfits were turned down, for the one retry."""
    lines = "\n".join(
        f"- Option {n}: {'; '.join(problems)}" for n, problems in enumerate(rejected, 1)
    )
    return (
        "\n\nYOUR PREVIOUS ANSWER BROKE THESE RULES, SO THOSE OUTFITS WERE NOT USED:\n"
        f"{lines}\n"
        "Answer again in the same JSON format, with outfits that keep every rule above."
    )
