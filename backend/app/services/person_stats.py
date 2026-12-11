"""The numbers Insights and the family feed both show, from one set of definitions so they agree.

Deleted items are hidden by the soft-delete filter on every ORM SELECT (models/soft_delete.py).
Archived items count for history (most worn, wears) but not for "not worn lately".
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, case, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import FamilyOutfitRating, Outfit, OutfitSource, UserFeedback
from app.services.outfit_model import accepted_clause, average_rating_query, rejected_clause
from app.services.outfit_service import wears_subquery

# An item not worn for this long (and owned for this long) is "not worn lately".
NOT_WORN_DAYS = 90


def answered_by_suggestion(clause):
    # The acceptance rate is about suggestions: a look built by hand is always "accepted".
    return and_(Outfit.source != OutfitSource.manual, clause)


@dataclass
class PersonStats:
    looks_accepted: int
    looks_answered: int
    looks_worn: int
    average_rating: float | None

    @property
    def acceptance_rate(self) -> float | None:
        """Percent of answered suggestions that were accepted, one decimal."""
        if not self.looks_answered:
            return None
        return round(self.looks_accepted / self.looks_answered * 100, 1)


async def person_stats(db: AsyncSession, user_id: UUID, since: date | None = None) -> PersonStats:
    """Looks accepted and answered (suggestions only), looks worn and the average rating.

    With `since`, only looks made, worn or rated on or after that day count.
    """
    answers = select(
        func.sum(case((answered_by_suggestion(accepted_clause()), 1), else_=0)),
        func.sum(case((answered_by_suggestion(rejected_clause()), 1), else_=0)),
    ).where(Outfit.user_id == user_id)
    rating = average_rating_query(user_id)
    wears = wears_subquery()
    worn = (
        select(func.count())
        .select_from(wears)
        .join(Outfit, Outfit.id == wears.c.outfit_id)
        .where(Outfit.user_id == user_id)
    )
    if since is not None:
        answers = answers.where(Outfit.created_at >= since)
        rating = rating.where(UserFeedback.created_at >= since)
        worn = worn.where(wears.c.worn_at >= since)

    accepted, rejected = (await db.execute(answers)).one()
    accepted, rejected = accepted or 0, rejected or 0
    average = (await db.execute(rating)).scalar()
    return PersonStats(
        looks_accepted=accepted,
        looks_answered=accepted + rejected,
        looks_worn=(await db.execute(worn)).scalar_one(),
        average_rating=round(float(average), 2) if average is not None else None,
    )


async def most_worn_items(db: AsyncSession, user_id: UUID, limit: int = 5) -> list[ClothingItem]:
    """Most worn first; archived items keep their place, they were worn."""
    result = await db.execute(
        select(ClothingItem)
        .where(
            ClothingItem.user_id == user_id,
            ClothingItem.status.in_((ItemStatus.ready, ItemStatus.archived)),
            ClothingItem.wear_count > 0,
        )
        .order_by(ClothingItem.wear_count.desc(), ClothingItem.id)
        .limit(limit)
    )
    return list(result.scalars().all())


async def not_worn_lately_items(
    db: AsyncSession, user_id: UUID, today: date, limit: int = 5
) -> list[ClothingItem]:
    """Items in the wardrobe (not archived) not worn for NOT_WORN_DAYS, the longest first.

    An item never worn counts once it has been owned that long, so a new item is not listed.
    """
    cutoff = today - timedelta(days=NOT_WORN_DAYS)
    result = await db.execute(
        select(ClothingItem)
        .where(
            ClothingItem.user_id == user_id,
            ClothingItem.status == ItemStatus.ready,
            ClothingItem.is_archived.is_(False),
            (ClothingItem.last_worn_at < cutoff)
            | (
                ClothingItem.last_worn_at.is_(None)
                & (ClothingItem.created_at < datetime.combine(cutoff, datetime.min.time()))
            ),
        )
        .order_by(
            ClothingItem.last_worn_at.asc().nulls_first(),
            ClothingItem.created_at.asc(),
            ClothingItem.id,
        )
        .limit(limit)
    )
    return list(result.scalars().all())


@dataclass
class RatedLook:
    outfit_id: UUID
    user_id: UUID
    average_rating: float
    ratings: int


async def top_rated_looks(
    db: AsyncSession, user_ids: list[UUID], limit: int = 5
) -> list[RatedLook]:
    """Looks of these people by their average stars: the owner's own rating and every family
    member's rating of it count alike. Highest first, then the most ratings."""
    stars = union_all(
        select(UserFeedback.outfit_id, UserFeedback.rating.label("rating")).where(
            UserFeedback.rating.is_not(None)
        ),
        select(FamilyOutfitRating.outfit_id, FamilyOutfitRating.rating.label("rating")),
    ).subquery("stars")
    average = func.avg(stars.c.rating)
    result = await db.execute(
        select(Outfit.id, Outfit.user_id, average, func.count())
        .join(stars, stars.c.outfit_id == Outfit.id)
        .where(Outfit.user_id.in_(user_ids))
        .group_by(Outfit.id, Outfit.user_id)
        .order_by(average.desc(), func.count().desc(), Outfit.id)
        .limit(limit)
    )
    return [
        RatedLook(outfit_id=oid, user_id=uid, average_rating=round(float(avg), 2), ratings=count)
        for oid, uid, avg, count in result.all()
    ]
