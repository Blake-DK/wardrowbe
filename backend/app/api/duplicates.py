"""Possible duplicate items: listed for the owner to keep one, or to say they are not duplicates.

Keeping one archives the others through the item archive route, with reason "duplicate"."""

from itertools import combinations
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.database import DbSession
from app.models.item import ClothingItem, ItemNotDuplicate
from app.models.user import User
from app.schemas.item import ItemResponse
from app.services.duplicates import find_duplicate_groups, pair_key
from app.utils.auth import can_include_signed_image_urls, get_current_user
from app.utils.errors import CodedHTTPException

router = APIRouter(prefix="/duplicates", tags=["duplicates"])

# A group holds at most this many items in one dismissal: its pairs grow with the square.
MAX_DISMISS_ITEMS = 20


class DuplicateGroupOut(BaseModel):
    reasons: list[Literal["photo", "link", "details"]]
    items: list[ItemResponse]


class DuplicatesOut(BaseModel):
    groups: list[DuplicateGroupOut]


class NotDuplicatesIn(BaseModel):
    item_ids: list[UUID] = Field(min_length=2, max_length=MAX_DISMISS_ITEMS)


@router.get("", response_model=DuplicatesOut)
async def list_duplicates(
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> DuplicatesOut:
    """Groups of the owner's items that look like the same piece of clothing."""
    urls = can_include_signed_image_urls(request)
    groups = await find_duplicate_groups(db, current_user.id)
    return DuplicatesOut(
        groups=[
            DuplicateGroupOut(
                reasons=sorted(group.reasons),
                items=[
                    ItemResponse.model_validate(item).set_image_urls_enabled(urls)
                    for item in group.items
                ],
            )
            for group in groups
        ]
    )


@router.post("/not-duplicates", status_code=status.HTTP_204_NO_CONTENT)
async def mark_not_duplicates(
    body: NotDuplicatesIn,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """None of these items is a duplicate of another: they stop being grouped together."""
    ids = set(body.item_ids)
    owned = await db.scalar(
        select(func.count())
        .select_from(ClothingItem)
        .where(ClothingItem.id.in_(ids), ClothingItem.user_id == current_user.id)
    )
    if len(ids) < 2 or owned != len(ids):
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    rows = [
        dict(zip(("item_a_id", "item_b_id"), pair_key(a, b), strict=True))
        for a, b in combinations(ids, 2)
    ]
    await db.execute(insert(ItemNotDuplicate).values(rows).on_conflict_do_nothing())
    await db.commit()
