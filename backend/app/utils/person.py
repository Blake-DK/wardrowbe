"""Who the wardrobe belongs to (Settings -> About you), so suggestions and AI text suit them.

Everything is optional and nothing is guessed: a person counts as a child only when the
Adult / Child choice says so. The age is worked out from the birth year, so it is "about N".
"""

from datetime import UTC, datetime

GENDERS = ("woman", "man")
LIFE_STAGES = ("adult", "child")
MIN_BIRTH_YEAR = 1900

# Age bands for a child; "child" alone when no birth year is set.
UNDER_5 = "under-5"
AGE_5_12 = "5-12"
TEEN = "13-17"

# Filtered in code, before the AI sees the wardrobe. The prompt rules cover what tags cannot
# (revealing cuts, adult styling words).
CHILD_DROPPED_TYPES = frozenset({"heels"})
# A bodysuit or camisole is a baby's vest under 5 and ordinary for a teen, but adult-styled
# at primary-school age.
BAND_DROPPED_TYPES = {AGE_5_12: frozenset({"bodysuit", "camisole"})}
CHILD_DROPPED_FORMALITY = frozenset({"business-casual"})

_BAND_RULES = {
    UNDER_5: "a young child: practical, comfortable clothes that are easy to put on, "
    "fine for play and mess, with safe, flat footwear",
    AGE_5_12: "a school-age child: comfortable, playful clothes for school, play and family "
    "occasions",
    TEEN: "a teenager: current, casual styles teenagers really wear, modest and relaxed; "
    "no nightlife or office looks",
    "child": "a child: comfortable, age-appropriate clothes",
}


def current_year() -> int:
    return datetime.now(UTC).year


def age_of(birth_year: int | None, year: int | None = None) -> int | None:
    if birth_year is None:
        return None
    return max(0, (year or current_year()) - birth_year)


def child_band(user: object, year: int | None = None) -> str | None:
    """The child's age band, "child" when the age is unknown, None for anyone else."""
    if getattr(user, "life_stage", None) != "child":
        return None
    age = age_of(getattr(user, "birth_year", None), year)
    if age is None:
        return "child"
    if age < 5:
        return UNDER_5
    if age <= 12:
        return AGE_5_12
    return TEEN


def suits_child(item_type: str | None, formality: str | None, band: str | None) -> bool:
    if band is None:
        return True
    item_type = (item_type or "").lower()
    if item_type in CHILD_DROPPED_TYPES or item_type in BAND_DROPPED_TYPES.get(band, ()):
        return False
    return formality not in CHILD_DROPPED_FORMALITY


def person_key(user: object) -> str | None:
    """Part of a cache key: changes when anything the prompt says about the person changes.
    None when nothing is set."""
    parts = (
        getattr(user, "gender", None),
        getattr(user, "life_stage", None),
        child_band(user) or age_of(getattr(user, "birth_year", None)),
    )
    if all(part is None for part in parts):
        return None
    return "|".join(str(part) for part in parts)


def describe(user: object) -> str | None:
    """ "a girl, about 8" / "a man, about 34" / "a woman" / None when nothing is set."""
    gender = getattr(user, "gender", None)
    stage = getattr(user, "life_stage", None)
    age = age_of(getattr(user, "birth_year", None))
    if stage == "child":
        noun = {"woman": "girl", "man": "boy"}.get(gender or "", "child")
    elif gender:
        noun = gender
    elif stage == "adult" or age is not None:
        noun = "adult"
    else:
        return None
    text = f"an {noun}" if noun[0] in "aeiou" else f"a {noun}"
    return f"{text}, about {age}" if age is not None else text


def person_lines(user: object) -> list[str]:
    """Lines for a prompt about whose clothes these are, with the rules for a child."""
    who = describe(user)
    if who is None:
        return []
    lines = [f"- The person: {who}"]
    band = child_band(user)
    if band is not None:
        lines.append(
            f"- This is {_BAND_RULES[band]}. Never suggest business or office wear, heels, "
            "anything revealing or adult-only, and write in plain, friendly words a family "
            "would use: no adult styling language (nothing about looking sexy, slimming, "
            "date nights, nightlife or the office)."
        )
    return lines


def person_section(user: object) -> str:
    """person_lines as a prompt section of its own, or "" when nothing is set."""
    lines = person_lines(user)
    return "\nWHO THE CLOTHES ARE FOR:\n" + "\n".join(lines) + "\n" if lines else ""


def shop_department(user: object) -> str | None:
    """The shop department and sizes to look in, for searches."""
    band = child_band(user)
    if band is None:
        return None
    age = age_of(getattr(user, "birth_year", None))
    sizes = f" (age {age} sizes)" if age is not None else ""
    gender = getattr(user, "gender", None)
    section = {"woman": "girls'", "man": "boys'"}.get(gender or "", "children's")
    if band == UNDER_5:
        section = "baby and toddler" if age is not None and age < 2 else section
    return f"{section} department{sizes}"
