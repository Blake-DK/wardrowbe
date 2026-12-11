"""Matching outfits across family members (see services/outfit_group_service.py)."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.outfits import OutfitResponse, _plan_day, outfit_to_response
from app.database import DbSession
from app.models.outfit import OutfitGroup
from app.models.user import User
from app.schemas.outfit import Occasion
from app.services.ai_service import AIDisabledError
from app.services.outfit_group_service import (
    MAX_MEMBERS,
    STYLE_WORD_LENGTH,
    GroupBrief,
    GroupMemberError,
    OutfitGroupService,
    group_brief,
)
from app.services.outfit_service import OutfitService
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException, http_error
from app.utils.rate_limit import rate_limit_by_user
from app.utils.timezone import get_user_today

router = APIRouter(prefix="/outfit-groups", tags=["Outfit groups"])


class BriefModel(BaseModel):
    formality: Annotated[str | None, Field(max_length=50)] = None
    palette: list[Annotated[str, Field(max_length=30)]] = Field(default_factory=list, max_length=3)
    style_word: Annotated[str | None, Field(max_length=STYLE_WORD_LENGTH)] = None

    def clean(self) -> GroupBrief:
        return GroupBrief.clean(self.formality, self.palette, self.style_word)


class GroupStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_ids: list[UUID] = Field(min_length=1, max_length=MAX_MEMBERS)
    occasion: Occasion
    # Today when left out; up to six days ahead.
    day: date | None = None
    # Left out, one small model call proposes it from the wardrobes.
    brief: BriefModel | None = None


class GroupAgainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_ids: list[UUID] = Field(min_length=1, max_length=MAX_MEMBERS)


class GroupBriefRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brief: BriefModel


class GroupLook(BaseModel):
    member_id: UUID
    display_name: str
    # Only the wearer answers their look.
    is_you: bool
    outfit: OutfitResponse | None = None
    # Why no look could be made for this person this time (an error code).
    error_code: str | None = None


class GroupResponse(BaseModel):
    id: UUID
    occasion: str
    day: date
    brief: BriefModel
    created_by: UUID | None
    looks: list[GroupLook]


async def _response(
    db, current_user: User, group: OutfitGroup, failed: dict[UUID, str] | None = None
) -> GroupResponse:
    service = OutfitGroupService(db)
    # Failures kept on the set (a schedule's set has no answer to carry them), then this try's.
    failed = {**service.failures(group), **(failed or {})}
    newest: dict[UUID, OutfitResponse] = {}
    for outfit in await service.looks(group):
        newest.setdefault(outfit.user_id, outfit_to_response(outfit))
    people = list(newest) + [m for m in (failed or {}) if m not in newest]
    names = dict(
        (await db.execute(select(User.id, User.display_name).where(User.id.in_(people)))).all()
    )
    brief = group_brief(group)
    return GroupResponse(
        id=group.id,
        occasion=group.occasion,
        day=group.day,
        brief=BriefModel(
            formality=brief.formality, palette=brief.palette, style_word=brief.style_word
        ),
        created_by=group.created_by,
        looks=[
            GroupLook(
                member_id=person,
                display_name=names.get(person) or "",
                is_you=person == current_user.id,
                outfit=newest.get(person),
                error_code=(failed or {}).get(person) if person not in newest else None,
            )
            for person in people
        ],
    )


async def _group(db, current_user: User, group_id: UUID) -> OutfitGroup:
    group = await OutfitGroupService(db).get(current_user, group_id)
    if group is None:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OUTFIT_GROUP_NOT_FOUND", "Matching set not found"
        )
    return group


async def _members(db, current_user: User, member_ids: list[UUID]) -> list[User]:
    # The same check as viewing a family member's outfits, so the starter need not switch person.
    for member_id in dict.fromkeys(member_ids):
        await OutfitService(db).verify_family_access(current_user, member_id)
    try:
        return await OutfitGroupService(db).members(current_user, member_ids)
    except GroupMemberError as e:
        raise http_error(status.HTTP_403_FORBIDDEN, e, "GROUP_MEMBER_NOT_IN_FAMILY") from None


def _ai_off() -> CodedHTTPException:
    return CodedHTTPException(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "AI_SUGGESTIONS_DISABLED",
        "Internal AI is disabled; outfit suggestions are deferred to an external agent.",
    )


@router.post("", response_model=GroupResponse, status_code=status.HTTP_201_CREATED)
async def start_group(
    request: GroupStartRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupResponse:
    """Start a matching set for any family members, present or not, the starter included or not."""
    await rate_limit_by_user(str(current_user.id), "suggest", max_requests=10, window_seconds=60)
    members = await _members(db, current_user, request.member_ids)
    day = _plan_day(current_user, request.day) or get_user_today(current_user)
    try:
        group, failed = await OutfitGroupService(db).start(
            current_user,
            members,
            request.occasion,
            day,
            request.brief.clean() if request.brief else None,
        )
    except AIDisabledError:
        raise _ai_off() from None
    return await _response(db, current_user, group, failed)


@router.get("/{group_id}", response_model=GroupResponse)
async def get_group(
    group_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupResponse:
    return await _response(db, current_user, await _group(db, current_user, group_id))


@router.patch("/{group_id}", response_model=GroupResponse)
async def edit_group_brief(
    group_id: UUID,
    request: GroupBriefRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupResponse:
    """Change the brief; the looks already made stay until someone asks again."""
    group = await _group(db, current_user, group_id)
    brief = request.brief.clean()
    group.formality, group.palette, group.style_word = (
        brief.formality,
        brief.palette,
        brief.style_word,
    )
    await db.commit()
    return await _response(db, current_user, group)


@router.post("/{group_id}/again", response_model=GroupResponse)
async def suggest_group_again(
    group_id: UUID,
    request: GroupAgainRequest,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupResponse:
    """New looks for some or all of the set, against the same brief."""
    await rate_limit_by_user(str(current_user.id), "suggest", max_requests=10, window_seconds=60)
    group = await _group(db, current_user, group_id)
    members = await _members(db, current_user, request.member_ids)
    service = OutfitGroupService(db)
    # An accepted look is kept: only the others are made again.
    accepted = await service.accepted_members(group)
    members = [m for m in members if m.id not in accepted]
    try:
        failed = await service.suggest(group, members) if members else {}
    except AIDisabledError:
        raise _ai_off() from None
    return await _response(db, current_user, group, failed)
