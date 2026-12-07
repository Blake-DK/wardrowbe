"""Item types added by the people using this instance.

A custom type is a name and how it is worn (a vocabulary role). The outfit code reads roles from
``ITEM_ROLE`` wherever it needs them, so the custom types are kept in that same dict: every
process reloads them from the database when its copy is older than ``REFRESH_SECONDS``.
"""

import re
import time
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item_type import CustomItemType
from app.utils.garment_vocabulary import ITEM_ROLE, NOT_IN_OUTFITS, ROLES, TYPES

REFRESH_SECONDS = 30
MAX_VALUE_LENGTH = 50

_VALUE = re.compile(r"[\w-]+")
_loaded: set[str] = set()
_loaded_at = float("-inf")


def type_value(name: str) -> str | None:
    """What an item's type column holds for this name, or None when the name cannot be used."""
    value = re.sub(r"[\s_-]+", "-", name.strip().lower()).strip("-")
    if not _VALUE.fullmatch(value) or len(value) > MAX_VALUE_LENGTH:
        return None
    return value


def _apply(rows: Iterable[tuple[str, str]]) -> None:
    global _loaded_at
    for value in _loaded:
        ITEM_ROLE.pop(value, None)
        NOT_IN_OUTFITS.discard(value)
    _loaded.clear()
    for value, role in rows:
        if value in TYPES or role not in ROLES:
            continue
        ITEM_ROLE[value] = role
        if role == "underwear":
            NOT_IN_OUTFITS.add(value)
        _loaded.add(value)
    _loaded_at = time.monotonic()


async def refresh_custom_types(db: AsyncSession, max_age: float = REFRESH_SECONDS) -> None:
    if time.monotonic() - _loaded_at < max_age:
        return
    rows = await db.execute(select(CustomItemType.value, CustomItemType.role))
    _apply(rows.tuples().all())
