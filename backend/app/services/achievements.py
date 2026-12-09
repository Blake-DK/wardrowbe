"""Achievements: points, levels, streaks and badges.

Everything is worked out on read from what the owner already did (items, wear logs, outfits,
feedback), so there is no points ledger to keep in step. compute() holds every rule and is pure;
the rest of this module only loads dates from the database and stores badge unlocks.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.achievement import AchievementUnlock
from app.models.item import ClothingItem, ItemHistory
from app.models.outfit import Outfit, OutfitSource, OutfitStatus, UserFeedback
from app.models.user import User
from app.utils.timezone import get_user_timezone

# Points per action. Marking an outfit worn also logs a wear for each of its items.
POINTS = {
    "items_added": 10,
    "wears_logged": 5,
    "outfits_worn": 15,
    "suggestions_accepted": 20,
    "feedback_given": 10,
}
ACTIVE_DAY_POINTS = 5
FIRST_LEVEL_POINTS = 100
LEVEL_STEP = 50
FREEZES_PER_MONTH = 2
ACTIVE_MONTH_DAYS = 12


@dataclass(frozen=True)
class Badge:
    id: str
    category: str
    counter: str
    target: int


def _badges(category: str, counter: str, targets: list[int]) -> list[Badge]:
    return [Badge(f"{counter}_{t}", category, counter, t) for t in targets]


BADGES: list[Badge] = [
    *_badges("wardrobe", "items_added", [1, 10, 50, 100]),
    *_badges("wardrobe", "wears_logged", [50, 250]),
    *_badges("outfits", "suggestions_accepted", [1, 25]),
    *_badges("outfits", "feedback_given", [10]),
    *_badges("streak", "streak", [3, 7, 14, 30, 60, 100, 200, 365]),
    *_badges("loyalty", "active_months", [1, 6, 12]),
]


@dataclass
class BadgeProgress:
    badge: Badge
    progress: int
    achieved_on: date | None


@dataclass
class Achievements:
    points: int
    level: int
    level_start: int
    next_level_at: int
    current_streak: int
    longest_streak: int
    freezes_left: int
    counts: dict[str, int]
    badges: list[BadgeProgress]


def level_for(points: int) -> tuple[int, int, int]:
    """(level, points where it starts, points where the next one starts)."""
    level, start, step = 1, 0, FIRST_LEVEL_POINTS
    while points >= start + step:
        start += step
        step += LEVEL_STEP
        level += 1
    return level, start, start + step


def _streaks(active: set[date], today: date) -> tuple[int, int, int, dict[int, date]]:
    """Walk every day from the first active one. A missed day spends a freeze from its own
    month while a streak is running; with none left the streak ends. Today never breaks it,
    because today is not over."""
    used: Counter[tuple[int, int]] = Counter()
    reached: dict[int, date] = {}
    streak = longest = 0
    day = min(active) if active else today
    while day <= today:
        month = (day.year, day.month)
        if day in active:
            streak += 1
            longest = max(longest, streak)
            reached.setdefault(streak, day)
        elif day == today:
            pass
        elif streak and used[month] < FREEZES_PER_MONTH:
            used[month] += 1
        else:
            streak = 0
        day += timedelta(days=1)
    freezes_left = FREEZES_PER_MONTH - used[(today.year, today.month)]
    return streak, longest, freezes_left, reached


def compute(activity: dict[str, list[date]], today: date) -> Achievements:
    """activity maps each action in POINTS to the owner's local date of each time they did it."""
    dates = {k: sorted(d for d in activity.get(k, []) if d <= today) for k in POINTS}
    active = {d for ds in dates.values() for d in ds}
    days_by_month = Counter((d.year, d.month) for d in active)
    # The day a month became active is its 12th active day.
    active_months = sorted(
        sorted(d for d in active if (d.year, d.month) == month)[ACTIVE_MONTH_DAYS - 1]
        for month, n in days_by_month.items()
        if n >= ACTIVE_MONTH_DAYS
    )
    counts = {k: len(v) for k, v in dates.items()}
    counts["active_days"] = len(active)
    counts["active_months"] = len(active_months)

    points = sum(counts[k] * p for k, p in POINTS.items()) + len(active) * ACTIVE_DAY_POINTS
    level, level_start, next_level_at = level_for(points)
    current, longest, freezes_left, reached = _streaks(active, today)

    progress = []
    for badge in BADGES:
        if badge.counter == "streak":
            have, achieved = longest, reached.get(badge.target)
        else:
            ds = active_months if badge.counter == "active_months" else dates[badge.counter]
            have = len(ds)
            achieved = ds[badge.target - 1] if have >= badge.target else None
        progress.append(BadgeProgress(badge, min(have, badge.target), achieved))

    return Achievements(
        points=points,
        level=level,
        level_start=level_start,
        next_level_at=next_level_at,
        current_streak=current,
        longest_streak=longest,
        freezes_left=freezes_left,
        counts=counts,
        badges=progress,
    )


def local_date(moment: datetime | date, zone: ZoneInfo) -> date:
    if not isinstance(moment, datetime):
        return moment
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(zone).date()


async def load_activity(db: AsyncSession, user: User) -> dict[str, list[date]]:
    zone = get_user_timezone(user)
    owned_outfit = Outfit.user_id == user.id
    queries = {
        "items_added": select(ClothingItem.created_at).where(ClothingItem.user_id == user.id),
        "wears_logged": select(ItemHistory.created_at)
        .join(ClothingItem, ItemHistory.item_id == ClothingItem.id)
        .where(ClothingItem.user_id == user.id),
        # worn_at is already the owner's own date.
        "outfits_worn": select(UserFeedback.worn_at)
        .join(Outfit, UserFeedback.outfit_id == Outfit.id)
        .where(
            owned_outfit,
            UserFeedback.worn_at.is_not(None),
            UserFeedback.actually_worn.is_not(False),
        ),
        "suggestions_accepted": select(Outfit.responded_at).where(
            owned_outfit,
            Outfit.status == OutfitStatus.accepted,
            Outfit.source.in_([OutfitSource.scheduled, OutfitSource.on_demand]),
            Outfit.responded_at.is_not(None),
        ),
        # Only feedback the owner wrote: outfits made in the studio carry a blank feedback row,
        # and a "wore instead" outfit repeats the rating given to the one it replaces.
        "feedback_given": select(UserFeedback.created_at)
        .join(Outfit, UserFeedback.outfit_id == Outfit.id)
        .where(
            owned_outfit,
            Outfit.replaces_outfit_id.is_(None),
            or_(
                UserFeedback.rating.is_not(None),
                UserFeedback.comfort_rating.is_not(None),
                UserFeedback.style_rating.is_not(None),
                UserFeedback.comment.is_not(None),
            ),
        ),
    }
    activity = {}
    for key, query in queries.items():
        rows = (await db.execute(query)).scalars().all()
        activity[key] = [local_date(r, zone) for r in rows if r is not None]
    return activity


async def store_unlocks(
    db: AsyncSession, user: User, result: Achievements
) -> tuple[dict[str, AchievementUnlock], set[str]]:
    """Store every badge reached and not stored yet. Returns all the owner's unlocks and the ids
    this call stored, so the caller can tell what is new."""
    zone = get_user_timezone(user)
    rows = [
        {
            "user_id": user.id,
            "badge_id": b.badge.id,
            "unlocked_at": datetime.combine(b.achieved_on, time.min, tzinfo=zone),
        }
        for b in result.badges
        if b.achieved_on
    ]
    new_ids: set[str] = set()
    if rows:
        stored = await db.execute(
            insert(AchievementUnlock)
            .values(rows)
            .on_conflict_do_nothing()
            .returning(AchievementUnlock.badge_id)
        )
        new_ids = set(stored.scalars().all())
    unlocks = await db.execute(
        select(AchievementUnlock).where(AchievementUnlock.user_id == user.id)
    )
    return {u.badge_id: u for u in unlocks.scalars().all()}, new_ids


async def achievements_for(
    db: AsyncSession, user: User, today: date
) -> tuple[Achievements, dict[str, AchievementUnlock], set[str]]:
    result = compute(await load_activity(db, user), today)
    unlocks, new_ids = await store_unlocks(db, user, result)
    return result, unlocks, new_ids
