"""Achievements page: points, level, streaks and badges, worked out from the owner's activity."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import update

from app.database import DbSession
from app.models.achievement import AchievementUnlock
from app.models.user import User
from app.services.achievements import achievements_for
from app.utils.auth import get_current_user
from app.utils.timezone import get_user_today

router = APIRouter(prefix="/achievements", tags=["Achievements"])


class BadgeOut(BaseModel):
    id: str
    category: str
    counter: str
    target: int
    progress: int
    unlocked_at: datetime | None = None
    seen: bool = False


class AchievementsOut(BaseModel):
    points: int
    level: int
    level_start: int
    next_level_at: int
    current_streak: int
    longest_streak: int
    freezes_left: int
    counts: dict[str, int]
    badges: list[BadgeOut]


@router.get("", response_model=AchievementsOut)
async def get_achievements(
    db: DbSession, current_user: Annotated[User, Depends(get_current_user)]
) -> AchievementsOut:
    result, unlocks, _ = await achievements_for(db, current_user, get_user_today(current_user))
    await db.commit()
    badges = []
    for b in result.badges:
        unlock = unlocks.get(b.badge.id)
        badges.append(
            BadgeOut(
                id=b.badge.id,
                category=b.badge.category,
                counter=b.badge.counter,
                target=b.badge.target,
                progress=b.progress,
                unlocked_at=unlock.unlocked_at if unlock else None,
                seen=unlock.seen if unlock else False,
            )
        )
    return AchievementsOut(
        points=result.points,
        level=result.level,
        level_start=result.level_start,
        next_level_at=result.next_level_at,
        current_streak=result.current_streak,
        longest_streak=result.longest_streak,
        freezes_left=result.freezes_left,
        counts=result.counts,
        badges=badges,
    )


@router.post("/seen", status_code=status.HTTP_204_NO_CONTENT)
async def mark_seen(
    db: DbSession, current_user: Annotated[User, Depends(get_current_user)]
) -> Response:
    await db.execute(
        update(AchievementUnlock)
        .where(AchievementUnlock.user_id == current_user.id, AchievementUnlock.seen.is_(False))
        .values(seen=True)
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
