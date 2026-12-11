import json
import re
from pathlib import Path

_VOCABULARY_PATH = Path(__file__).parent.parent / "data" / "garment_vocabulary.json"
_DATA = json.loads(_VOCABULARY_PATH.read_text())

# Order matters because canonical_item_order sorts an outfit's items by their role's position here.
ROLES: tuple[str, ...] = tuple(_DATA["roles"])
TYPES: tuple[str, ...] = tuple(entry["value"] for entry in _DATA["types"])
ITEM_ROLE: dict[str, str] = {entry["value"]: entry["role"] for entry in _DATA["types"]}
# Layers that are commonly worn with nothing under them, so they dress the upper body alone.
WORN_ALONE_TYPES: frozenset[str] = frozenset(
    entry["value"] for entry in _DATA["types"] if entry.get("worn_alone")
)
# Suggestions rather than a closed set: subtype is free text, and the model may answer outside it.
SUBTYPES: dict[str, tuple[str, ...]] = {
    entry["value"]: tuple(entry["subtypes"]) for entry in _DATA["types"] if "subtypes" in entry
}
DEFAULT_WASH_INTERVALS: dict[str, int] = {
    entry["value"]: entry["wash_interval"] for entry in _DATA["types"]
}


# Free names that mean a built-in type: each built-in type's English and British English labels
# where they differ from its value ("Trousers" is how en-GB shows pants). Kept in step with the
# frontend catalogues by frontend/tests/type-synonyms.test.ts.
TYPE_SYNONYMS: dict[str, str] = json.loads(
    (Path(__file__).parent.parent / "data" / "type_synonyms.json").read_text()
)


def builtin_type(value: str | None) -> str | None:
    """The built-in type a synonym names ("trousers" -> "pants"); any other value unchanged."""
    if not value:
        return value
    return TYPE_SYNONYMS.get(re.sub(r"[\s_]+", "-", value.strip().lower()), value)


MAX_WASH_INTERVAL = 99

# Settings -> Washing groups the roles into the categories people think in. A type outside the
# built-in vocabulary (a custom type) has no category and is set on its own.
WASH_CATEGORIES: dict[str, tuple[str, ...]] = {
    "tops": ("base_top",),
    "bottoms": ("bottom",),
    "dresses": ("full_body",),
    "knitwear": ("mid_layer",),
    "outerwear": ("outer_layer",),
    "suits": ("suit",),
    "shoes": ("footwear",),
    "socks": ("socks", "legwear"),
    "accessories": ("neckwear", "accessory"),
    "underwear": ("underwear",),
}
_ROLE_CATEGORY = {role: name for name, roles in WASH_CATEGORIES.items() for role in roles}


def wash_category(item_type: str) -> str | None:
    return _ROLE_CATEGORY.get(ITEM_ROLE.get(item_type, ""))


def wash_interval_for(item_type: str, own: int | None, owner: dict | None) -> int:
    """The item's own number, else the owner's number for its type, else for its category
    (Settings -> Washing, stored as {"types": {...}, "categories": {...}}), else the default."""
    if own is not None:
        return own
    owner = owner or {}
    by_type = (owner.get("types") or {}).get(item_type)
    if by_type is not None:
        return by_type
    by_category = (owner.get("categories") or {}).get(wash_category(item_type) or "")
    if by_category is not None:
        return by_category
    return default_wash_interval(item_type)


def default_wash_interval(item_type: str) -> int:
    """Wears between washes when the item sets none. Intimates, custom ones too, are worn once."""
    if item_type in DEFAULT_WASH_INTERVALS:
        return DEFAULT_WASH_INTERVALS[item_type]
    return 1 if ITEM_ROLE.get(item_type) == "underwear" else 3


MATERIALS: tuple[str, ...] = tuple(_DATA["materials"])
# Ordered from least to most formal; the scorer measures distance along this scale.
FORMALITY: tuple[str, ...] = tuple(_DATA["formality"])
PATTERNS: tuple[str, ...] = tuple(_DATA["patterns"])
STYLES: tuple[str, ...] = tuple(_DATA["styles"])
SEASONS: tuple[str, ...] = tuple(_DATA["seasons"])
FITS: tuple[str, ...] = tuple(_DATA["fits"])
OCCASIONS: tuple[str, ...] = tuple(entry["value"] for entry in _DATA["occasions"])
OCCASION_FORMALITY: dict[str, tuple[str, ...]] = {
    entry["value"]: tuple(entry["formality"]) for entry in _DATA["occasions"]
}
COLORS: tuple[str, ...] = tuple(entry["value"] for entry in _DATA["colors"])
COLOR_ALIASES: dict[str, str] = dict(_DATA["color_aliases"])


# Zero-width space, word joiner and BOM are dropped so that a name made only of them reads as blank
# rather than as an invisible colour; ZWJ and ZWNJ stay because they shape scripts and emoji.
_ZERO_WIDTH = re.compile("[\u200b\u2060\ufeff]")

# Unicode White_Space spelled out rather than \s, because migrations 952169051179 and 6c1e8f2a9d47
# and frontend/lib/colors.ts use this same class and must agree on tabs, NBSP and ideographic spaces.
_WHITESPACE_RUN = re.compile(
    r"[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+"
)


def _color_key(name: str) -> str:
    return _WHITESPACE_RUN.sub(" ", _ZERO_WIDTH.sub("", name)).strip(" ").lower()


# "Light Blue" from a free-text client or an old row means the stored "light-blue", so a name is
# also tried with its spaces turned into hyphens.
def normalize_color(name: str) -> str | None:
    key = _color_key(name)
    for candidate in (key, key.replace(" ", "-")):
        if candidate in COLORS:
            return candidate
        if candidate in COLOR_ALIASES:
            return COLOR_ALIASES[candidate]
    return None


# Unlike normalize_color, unknown names pass through (whitespace-collapsed and lowercased) so that
# API clients sending colours outside the vocabulary keep working.
def canonical_color(name: str) -> str:
    key = _color_key(name)
    return normalize_color(key) or key


def canonical_primary_color(name: str) -> str | None:
    return canonical_color(name) or None


def canonical_colors(names: list[str]) -> list[str]:
    return list(dict.fromkeys(c for c in map(canonical_color, names) if c))


def types_for_role(role: str) -> list[str]:
    # Derived from the vocabulary rather than restated, so an outfit prompt cannot drift from the
    # taxonomy the tagger validates against. For example, base_top is everything a separates top
    # may be (shirt, sweater, tank-top, ...), not a hand-kept subset.
    return [entry["value"] for entry in _DATA["types"] if entry["role"] == role]


# Never offered for an outfit or a pairing: nobody plans the day around them. A set, like the
# ITEM_ROLE dict, because custom types are added to both (services/item_types.py).
NOT_IN_OUTFITS: set[str] = set(types_for_role("underwear"))


def render_tagging_prompt(template: str) -> str:
    return (
        template.replace("<<TYPES>>", ", ".join(TYPES))
        .replace(
            "<<SUBTYPES>>",
            "\n".join(f"- {type_} → {', '.join(subtypes)}" for type_, subtypes in SUBTYPES.items()),
        )
        .replace("<<MATERIALS>>", ", ".join(MATERIALS))
        .replace("<<FORMALITY>>", ", ".join(FORMALITY))
        .replace("<<COLORS>>", ", ".join(COLORS))
        .replace("<<PATTERNS>>", ", ".join(PATTERNS))
        .replace("<<STYLES>>", ", ".join(STYLES))
        .replace("<<SEASONS>>", ", ".join(SEASONS))
        .replace("<<FITS>>", ", ".join(FITS))
    )


def render_outfit_prompt(template: str) -> str:
    # Outfit prompts name the garments that fill each role; <<ROLE_TYPES>> tokens are filled from
    # ITEM_ROLE so separates, one-piece and legwear lists stay in step with the vocabulary.
    for role in ROLES:
        template = template.replace(f"<<{role.upper()}_TYPES>>", ", ".join(types_for_role(role)))
    worn_alone = ", ".join(t for t in TYPES if t in WORN_ALONE_TYPES)
    return template.replace("<<WORN_ALONE_TYPES>>", worn_alone)
