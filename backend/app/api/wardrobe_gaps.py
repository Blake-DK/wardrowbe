"""The Wardrobe gaps page: missing staples, gaps in the owner's wardrobe, and a shopping list."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from app.database import DbSession
from app.models.item import ClothingItem
from app.models.user import User
from app.models.wardrobe_want import WantStatus, WardrobeWant
from app.services.preference_service import PreferenceService
from app.services.wardrobe_gaps import (
    STAPLES,
    active_items,
    dressed_for_occasions,
    find_gaps,
    guess_staples_set,
    item_fits_staple,
    staples_for,
    tick_off_bought,
)
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException
from app.utils.rate_limit import rate_limit_by_user
from app.utils.signed_urls import sign_optional

router = APIRouter(prefix="/wardrobe-gaps", tags=["Wardrobe gaps"])

WRITES_PER_MINUTE = 60
MAX_WANTS = 300

StaplesSet = Literal["menswear", "womenswear", "mixed"]
WantState = Literal["wanted", "bought", "owned", "dismissed"]


class GapItem(BaseModel):
    id: UUID
    name: str | None = None
    type: str
    primary_color: str | None = None
    thumbnail_url: str | None = None
    wear_count: int = 0


class StapleRow(BaseModel):
    key: str
    item: GapItem | None = None
    want_id: UUID | None = None
    want_status: WantState | None = None


class GapRow(BaseModel):
    key: str
    params: dict[str, str | int] = {}
    items: list[GapItem] = []


class WantRow(BaseModel):
    id: UUID
    staple_key: str | None = None
    title: str
    type: str | None = None
    color: str | None = None
    notes: str | None = None
    status: WantState
    bought_at: datetime | None = None
    created_at: datetime


class GapsResponse(BaseModel):
    staples_set: StaplesSet
    staples_set_guessed: bool
    staples: list[StapleRow]
    gaps: list[GapRow]
    wants: list[WantRow]


class StaplesSetRequest(BaseModel):
    # None goes back to guessing from the wardrobe.
    staples_set: StaplesSet | None = None


class WantCreate(BaseModel):
    staple_key: str | None = Field(default=None, max_length=50)
    title: str | None = Field(default=None, max_length=120)
    type: str | None = Field(default=None, max_length=50)
    color: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=1000)
    status: WantState = "wanted"

    @model_validator(mode="after")
    def _staple_or_title(self) -> "WantCreate":
        if self.staple_key is not None and self.staple_key not in STAPLES:
            raise ValueError("unknown staple")
        if self.staple_key is None and not (self.title or "").strip():
            raise ValueError("a title or a staple is needed")
        return self


class WantUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)
    status: WantState | None = None


def _gap_item(item: ClothingItem) -> GapItem:
    return GapItem(
        id=item.id,
        name=item.name,
        type=item.type,
        primary_color=item.primary_color,
        thumbnail_url=sign_optional(item.thumbnail_path),
        wear_count=item.wear_count or 0,
    )


async def _wants(db: DbSession, user_id: UUID) -> list[WardrobeWant]:
    result = await db.execute(
        select(WardrobeWant)
        .where(WardrobeWant.user_id == user_id)
        .order_by(WardrobeWant.created_at.desc())
    )
    return list(result.scalars().all())


async def _owned_want(db: DbSession, want_id: UUID, user: User) -> WardrobeWant:
    want = await db.get(WardrobeWant, want_id)
    if want is None or want.user_id != user.id:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "WANT_NOT_FOUND", "Not found")
    return want


def _set_status(want: WardrobeWant, new_status: str) -> None:
    if new_status == WantStatus.bought and want.status != WantStatus.bought:
        want.bought_at = datetime.now(UTC)
    elif new_status != WantStatus.bought:
        want.bought_at = None
    want.status = new_status


@router.get("", response_model=GapsResponse)
async def get_gaps(
    db: DbSession, current_user: Annotated[User, Depends(get_current_user)]
) -> GapsResponse:
    items = await active_items(db, current_user.id)
    preferences = await PreferenceService(db).get_preferences(current_user.id)
    chosen = preferences.staples_set if preferences else None
    staples_set = chosen or guess_staples_set(items)

    wants = await _wants(db, current_user.id)
    if tick_off_bought(wants, items):
        await db.commit()
    by_staple = {w.staple_key: w for w in wants if w.staple_key}

    staples = []
    for staple in staples_for(staples_set):
        match = next((i for i in items if item_fits_staple(i, staple)), None)
        want = by_staple.get(staple["key"])
        staples.append(
            StapleRow(
                key=staple["key"],
                item=_gap_item(match) if match else None,
                want_id=want.id if want else None,
                want_status=want.status if want else None,
            )
        )

    by_id = {i.id: i for i in items}
    occasions = await dressed_for_occasions(
        db, current_user.id, preferences.default_occasion if preferences else None
    )
    gaps = [
        GapRow(key=gap.key, params=gap.params, items=[_gap_item(by_id[i]) for i in gap.item_ids])
        for gap in find_gaps(items, occasions)
    ]
    return GapsResponse(
        staples_set=staples_set,
        staples_set_guessed=chosen is None,
        staples=staples,
        gaps=gaps,
        wants=[WantRow.model_validate(w, from_attributes=True) for w in wants],
    )


@router.post("/staples-set", status_code=status.HTTP_204_NO_CONTENT)
async def set_staples_set(
    body: StaplesSetRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    preferences = await PreferenceService(db).get_or_create_preferences(current_user.id)
    preferences.staples_set = body.staples_set
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/wants", response_model=WantRow, status_code=status.HTTP_201_CREATED)
async def add_want(
    body: WantCreate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = None
    if body.staple_key is not None:
        # A staple has one row, so choosing again for it changes that row.
        want = await db.scalar(
            select(WardrobeWant).where(
                WardrobeWant.user_id == current_user.id,
                WardrobeWant.staple_key == body.staple_key,
            )
        )
    if want is None:
        mine = WardrobeWant.user_id == current_user.id
        count = await db.scalar(select(func.count()).select_from(WardrobeWant).where(mine))
        if (count or 0) >= MAX_WANTS:
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                "WANT_LIMIT_REACHED",
                "The shopping list is full",
                params={"limit": MAX_WANTS},
            )
        want = WardrobeWant(
            user_id=current_user.id,
            staple_key=body.staple_key,
            title=(body.title or "").strip() or body.staple_key,
            type=body.type,
            color=body.color,
            notes=body.notes,
        )
        db.add(want)
    _set_status(want, body.status)
    await db.commit()
    await db.refresh(want)
    return WantRow.model_validate(want, from_attributes=True)


@router.patch("/wants/{want_id}", response_model=WantRow)
async def update_want(
    want_id: UUID,
    body: WantUpdate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WantRow:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = await _owned_want(db, want_id, current_user)
    if body.title is not None:
        want.title = body.title.strip() or want.title
    if "notes" in body.model_fields_set:
        want.notes = body.notes
    if body.status is not None:
        _set_status(want, body.status)
    await db.commit()
    await db.refresh(want)
    return WantRow.model_validate(want, from_attributes=True)


@router.delete("/wants/{want_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_want(
    want_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    await rate_limit_by_user(
        current_user.id, "wardrobe-gaps", max_requests=WRITES_PER_MINUTE, window_seconds=60
    )
    want = await _owned_want(db, want_id, current_user)
    await db.delete(want)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
