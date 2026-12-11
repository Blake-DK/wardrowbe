from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, computed_field
from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import DbSession
from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import Outfit, OutfitItem
from app.models.user import User
from app.services.outfit_model import accepted_clause, rejected_clause
from app.services.outfit_service import OutfitService
from app.services.person_stats import (
    answered_by_suggestion,
    most_worn_items,
    not_worn_lately_items,
    person_stats,
    top_rated_looks,
)
from app.utils.auth import get_current_user
from app.utils.clothing import WardrobeComposition, count_composition
from app.utils.signed_urls import sign_optional
from app.utils.timezone import get_user_today

router = APIRouter(prefix="/analytics", tags=["Analytics"])


class ColorDistribution(BaseModel):
    color: str
    count: int
    percentage: float


class TypeDistribution(BaseModel):
    type: str
    count: int
    percentage: float


class WearStats(BaseModel):
    id: UUID
    name: str | None
    type: str
    primary_color: str | None
    thumbnail_path: str | None
    wear_count: int
    last_worn_at: date | None

    @computed_field
    @property
    def thumbnail_url(self) -> str | None:
        return sign_optional(self.thumbnail_path)


class AcceptanceRateTrend(BaseModel):
    # English "%b %d" label, kept for clients that predate period_start.
    period: str
    period_start: date
    total: int
    accepted: int
    rejected: int
    # None for a week with no accepted or dismissed outfit: there is no rate to show.
    rate: float | None


class WardrobeStats(BaseModel):
    total_items: int
    items_by_status: dict[str, int]
    total_outfits: int
    outfits_this_week: int
    outfits_this_month: int
    acceptance_rate: float | None
    average_rating: float | None
    total_wears: int
    # Days a look was worn (person_stats), the same number the family feed shows.
    looks_worn: int = 0


class SpendingGroup(BaseModel):
    total: float
    count: int


class SpendingByYear(SpendingGroup):
    year: int


class SpendingByType(SpendingGroup):
    type: str


class ItemCostPerWear(BaseModel):
    id: UUID
    name: str | None
    type: str
    thumbnail_path: str | None
    price: float
    wear_count: int
    # The price split over its wears; an item never worn counts as one wear.
    cost_per_wear: float

    @computed_field
    @property
    def thumbnail_url(self) -> str | None:
        return sign_optional(self.thumbnail_path)


class SpendingStats(BaseModel):
    # Over the items still in the wardrobe that have a purchase price.
    total: float
    priced_items: int
    average: float | None
    # Total spent on the priced items over their total wears; None until one of them is worn.
    cost_per_wear: float | None = None
    # Lowest cost per wear first (worn items only), and highest first.
    best_value: list[ItemCostPerWear] = []
    least_value: list[ItemCostPerWear] = []
    # Oldest year first; priced items without a purchase date are in undated_*.
    by_year: list[SpendingByYear]
    undated_total: float
    undated_count: int
    # Biggest spend first.
    by_type: list[SpendingByType]


class Insight(BaseModel):
    key: str
    params: dict[str, str | int | float] = {}


# English text for the legacy `insights` strings that older clients show. The keys match
# frontend/messages/en/analytics.json, where newer clients read them; "_one"/"_other" pick the
# form by params["count"].
_INSIGHT_TEXT_EN: dict[str, str] = {
    "insightStartAdding": "Start by adding some items to your wardrobe!",
    "insightNeverWorn_one": "You have 1 item you've never worn. Consider styling it!",
    "insightNeverWorn_other": "You have {count} items you've never worn. Consider styling them!",
    "insightColorHeavy": "Your wardrobe is heavy on {color} ({percent}%). Consider adding variety!",
    "insightLimitedColors": "Your wardrobe has limited color variety. Explore new colors!",
    "insightMostlyLayers": (
        "Most of your tops are layers like cardigans and vests. "
        "Add a few basics to wear under them!"
    ),
    "insightMoreTopsThanBottoms": (
        "You have many more tops than bottoms. Consider adding pants or skirts!"
    ),
    "insightMoreBottomsThanTops": "You have more bottoms than tops. Consider adding some shirts!",
    "insightGreatTaste": "Great taste! You accept {percent}% of suggestions.",
    "insightManyRejections": (
        "You reject many suggestions. Consider updating your style preferences."
    ),
    "insightNoOutfitsThisWeek": (
        "You haven't generated any outfits this week. Try getting a suggestion!"
    ),
}


def insight_text_en(insight: Insight) -> str:
    key = insight.key
    if f"{key}_one" in _INSIGHT_TEXT_EN:
        key += "_one" if insight.params.get("count") == 1 else "_other"
    return _INSIGHT_TEXT_EN[key].format(**insight.params)


class AnalyticsResponse(BaseModel):
    wardrobe: WardrobeStats
    color_distribution: list[ColorDistribution]
    type_distribution: list[TypeDistribution]
    most_worn: list[WearStats]
    least_worn: list[WearStats]
    never_worn: list[WearStats]
    # In the wardrobe but not worn for person_stats.NOT_WORN_DAYS.
    not_worn_lately: list[WearStats] = []
    acceptance_trend: list[AcceptanceRateTrend]
    spending: SpendingStats
    # English sentences, kept for clients that predate insight_items.
    insights: list[str]
    insight_items: list[Insight]


def composition_insights(c: WardrobeComposition) -> list[Insight]:
    # Layers (cardigans, vests) need something underneath, so they are judged against
    # base tops rather than counted as tops themselves. Dresses count as something to
    # layer over too, because cardigans and vests are worn over dresses as often as over shirts.
    if c.layers >= 3 and c.layers > 2 * (c.base_tops + c.full_body):
        return [Insight(key="insightMostlyLayers")]

    # A dress-first wardrobe doesn't need its few separates to balance.
    if c.full_body >= c.base_tops + c.bottoms:
        return []

    if c.base_tops > 0 and c.bottoms > 0:
        ratio = c.base_tops / c.bottoms
        if ratio > 3:
            return [Insight(key="insightMoreTopsThanBottoms")]
        if ratio < 0.5:
            return [Insight(key="insightMoreBottomsThanTops")]
    return []


@router.get("", response_model=AnalyticsResponse)
async def get_analytics(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    days: int = Query(30, ge=7, le=365, description="Number of days for trends"),
) -> AnalyticsResponse:
    # Calculate date ranges
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    # === Wardrobe Stats ===
    # Total items and status breakdown
    # The total counts what the Wardrobe page lists, so archived items are left out of it.
    items_query = select(
        func.sum(case((ClothingItem.is_archived.is_(False), 1), else_=0)).label("total"),
        func.sum(case((ClothingItem.status == ItemStatus.ready, 1), else_=0)).label("ready"),
        func.sum(case((ClothingItem.status == ItemStatus.processing, 1), else_=0)).label(
            "processing"
        ),
        func.sum(case((ClothingItem.status == ItemStatus.archived, 1), else_=0)).label("archived"),
        func.sum(case((ClothingItem.status == ItemStatus.error, 1), else_=0)).label("error"),
        func.sum(ClothingItem.wear_count).label("total_wears"),
    ).where(ClothingItem.user_id == current_user.id)

    items_result = await db.execute(items_query)
    items_row = items_result.one()

    total_items = items_row.total or 0
    items_by_status = {
        "ready": items_row.ready or 0,
        "processing": items_row.processing or 0,
        "archived": items_row.archived or 0,
        "error": items_row.error or 0,
    }
    total_wears = items_row.total_wears or 0

    # Outfit stats
    outfits_query = select(
        func.count(Outfit.id).label("total"),
        func.sum(case((Outfit.created_at >= week_ago, 1), else_=0)).label("this_week"),
        func.sum(case((Outfit.created_at >= month_ago, 1), else_=0)).label("this_month"),
    ).where(Outfit.user_id == current_user.id)

    outfits_row = (await db.execute(outfits_query)).one()
    total_outfits = outfits_row.total or 0
    outfits_this_week = outfits_row.this_week or 0

    # Acceptance, rating and looks worn: the definitions the family feed uses too.
    stats = await person_stats(db, current_user.id)
    acceptance_rate = stats.acceptance_rate

    wardrobe_stats = WardrobeStats(
        total_items=total_items,
        items_by_status=items_by_status,
        total_outfits=total_outfits,
        outfits_this_week=outfits_this_week,
        outfits_this_month=outfits_row.this_month or 0,
        acceptance_rate=acceptance_rate,
        average_rating=stats.average_rating,
        total_wears=total_wears,
        looks_worn=stats.looks_worn,
    )

    # === Color Distribution ===
    color_query = (
        select(
            ClothingItem.primary_color,
            func.count(ClothingItem.id).label("count"),
        )
        .where(
            and_(
                ClothingItem.user_id == current_user.id,
                ClothingItem.primary_color.isnot(None),
                ClothingItem.status == ItemStatus.ready,
            )
        )
        .group_by(ClothingItem.primary_color)
        .order_by(func.count(ClothingItem.id).desc())
        .limit(10)
    )
    color_result = await db.execute(color_query)
    color_rows = color_result.all()

    ready_items = items_by_status["ready"]
    color_distribution = [
        ColorDistribution(
            color=row.primary_color,
            count=row.count,
            percentage=round(row.count / ready_items * 100, 1) if ready_items > 0 else 0,
        )
        for row in color_rows
    ]

    # === Type Distribution ===
    type_query = (
        select(
            ClothingItem.type,
            func.count(ClothingItem.id).label("count"),
        )
        .where(
            and_(
                ClothingItem.user_id == current_user.id,
                ClothingItem.status == ItemStatus.ready,
            )
        )
        .group_by(ClothingItem.type)
        .order_by(func.count(ClothingItem.id).desc())
    )
    type_result = await db.execute(type_query)
    type_rows = type_result.all()

    type_distribution = [
        TypeDistribution(
            type=row.type,
            count=row.count,
            percentage=round(row.count / ready_items * 100, 1) if ready_items > 0 else 0,
        )
        for row in type_rows
    ]

    # === Most/Least/Never Worn ===
    def wear_stats_query(order_desc: bool, limit: int, never_worn: bool = False):
        q = select(ClothingItem).where(
            and_(
                ClothingItem.user_id == current_user.id,
                ClothingItem.status == ItemStatus.ready,
            )
        )
        if never_worn:
            q = q.where(ClothingItem.wear_count == 0)
            q = q.order_by(ClothingItem.created_at.desc())
        elif order_desc:
            q = q.where(ClothingItem.wear_count > 0)
            q = q.order_by(ClothingItem.wear_count.desc())
        else:
            q = q.where(ClothingItem.wear_count > 0)
            q = q.order_by(ClothingItem.wear_count.asc())
        return q.limit(limit)

    most_worn = [wear_stats(item) for item in await most_worn_items(db, current_user.id, limit=5)]
    not_worn_lately = [
        wear_stats(item)
        for item in await not_worn_lately_items(
            db, current_user.id, get_user_today(current_user), limit=5
        )
    ]

    least_worn_result = await db.execute(wear_stats_query(order_desc=False, limit=5))
    least_worn = [
        WearStats(
            id=item.id,
            name=item.name,
            type=item.type,
            primary_color=item.primary_color,
            thumbnail_path=item.thumbnail_path,
            wear_count=item.wear_count,
            last_worn_at=item.last_worn_at,
        )
        for item in least_worn_result.scalars().all()
    ]

    never_worn_result = await db.execute(
        wear_stats_query(order_desc=False, limit=5, never_worn=True)
    )
    never_worn = [
        WearStats(
            id=item.id,
            name=item.name,
            type=item.type,
            primary_color=item.primary_color,
            thumbnail_path=item.thumbnail_path,
            wear_count=item.wear_count,
            last_worn_at=item.last_worn_at,
        )
        for item in never_worn_result.scalars().all()
    ]

    never_worn_total = (
        await db.execute(
            select(func.count(ClothingItem.id)).where(
                ClothingItem.user_id == current_user.id,
                ClothingItem.status == ItemStatus.ready,
                ClothingItem.wear_count == 0,
            )
        )
    ).scalar_one()

    # === Acceptance Rate Trend (weekly) ===
    acceptance_trend = []
    weeks = min(days // 7, 12)  # Max 12 weeks

    for i in range(weeks):
        week_end = now - timedelta(days=i * 7)
        week_start = week_end - timedelta(days=7)

        week_query = select(
            func.count(Outfit.id).label("total"),
            func.sum(case((answered_by_suggestion(accepted_clause()), 1), else_=0)).label(
                "accepted"
            ),
            func.sum(case((answered_by_suggestion(rejected_clause()), 1), else_=0)).label(
                "rejected"
            ),
        ).where(
            and_(
                Outfit.user_id == current_user.id,
                Outfit.created_at >= week_start,
                Outfit.created_at < week_end,
            )
        )

        week_result = await db.execute(week_query)
        week_row = week_result.one()

        week_total = week_row.total or 0
        week_accepted = week_row.accepted or 0
        week_rejected = week_row.rejected or 0
        week_responded = week_accepted + week_rejected

        acceptance_trend.append(
            AcceptanceRateTrend(
                period=week_start.strftime("%b %d"),
                period_start=week_start.date(),
                total=week_total,
                accepted=week_accepted,
                rejected=week_rejected,
                rate=round(week_accepted / week_responded * 100, 1) if week_responded > 0 else None,
            )
        )

    acceptance_trend.reverse()  # Oldest first

    spending = await spending_stats(db, current_user.id)

    # === Generate Insights ===
    insights: list[Insight] = []

    if total_items == 0:
        insights.append(Insight(key="insightStartAdding"))
    else:
        if never_worn_total:
            insights.append(Insight(key="insightNeverWorn", params={"count": never_worn_total}))

        if color_distribution:
            top = color_distribution[0]
            if top.percentage > 40:
                insights.append(
                    Insight(
                        key="insightColorHeavy",
                        params={"color": top.color, "percent": top.percentage},
                    )
                )
            elif len(color_distribution) <= 3 and ready_items > 10:
                insights.append(Insight(key="insightLimitedColors"))

        # Type insights
        if type_distribution:
            insights.extend(
                composition_insights(
                    count_composition([(t.type, t.count) for t in type_distribution])
                )
            )

        # Outfit insights
        if acceptance_rate is not None:
            if acceptance_rate > 80:
                insights.append(
                    Insight(key="insightGreatTaste", params={"percent": round(acceptance_rate)})
                )
            elif acceptance_rate < 50:
                insights.append(Insight(key="insightManyRejections"))

        if outfits_this_week == 0 and total_outfits > 0:
            insights.append(Insight(key="insightNoOutfitsThisWeek"))

    return AnalyticsResponse(
        wardrobe=wardrobe_stats,
        color_distribution=color_distribution,
        type_distribution=type_distribution,
        most_worn=most_worn,
        least_worn=least_worn,
        never_worn=never_worn,
        not_worn_lately=not_worn_lately,
        acceptance_trend=acceptance_trend,
        spending=spending,
        insights=[insight_text_en(insight) for insight in insights],
        insight_items=insights,
    )


def wear_stats(item: ClothingItem) -> WearStats:
    return WearStats(
        id=item.id,
        name=item.name,
        type=item.type,
        primary_color=item.primary_color,
        thumbnail_path=item.thumbnail_path,
        wear_count=item.wear_count,
        last_worn_at=item.last_worn_at,
    )


def _money(value: Decimal | None) -> float:
    return float(Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


async def spending_stats(db: AsyncSession, user_id: UUID) -> SpendingStats:
    # One statement, grouped by type and year, so the total and both breakdowns come from the
    # same snapshot and always add up. Archived items left the wardrobe, so they are not counted.
    year = func.extract("year", ClothingItem.purchase_date)
    rows = (
        await db.execute(
            select(
                ClothingItem.type,
                year,
                func.sum(ClothingItem.purchase_price),
                func.count(ClothingItem.id),
            )
            .where(
                ClothingItem.user_id == user_id,
                ClothingItem.purchase_price.isnot(None),
                ClothingItem.is_archived.is_(False),
                ClothingItem.status != ItemStatus.archived,
            )
            .group_by(ClothingItem.type, year)
        )
    ).all()

    total = Decimal(0)
    priced_items = 0
    years: dict[int | None, list] = {}
    types: dict[str, list] = {}
    for item_type, item_year, amount, count in rows:
        total += amount
        priced_items += count
        key = int(item_year) if item_year is not None else None
        for groups, group in ((years, key), (types, item_type)):
            sums = groups.setdefault(group, [Decimal(0), 0])
            sums[0] += amount
            sums[1] += count

    undated = years.pop(None, [Decimal(0), 0])
    cost_per_wear, best_value, least_value = await _cost_per_wear(db, user_id)
    return SpendingStats(
        total=_money(total),
        priced_items=priced_items,
        average=_money(total / priced_items) if priced_items else None,
        cost_per_wear=cost_per_wear,
        best_value=best_value,
        least_value=least_value,
        by_year=[
            SpendingByYear(year=y, total=_money(amount), count=count)
            for y, (amount, count) in sorted(years.items())
        ],
        undated_total=_money(undated[0]),
        undated_count=undated[1],
        by_type=[
            SpendingByType(type=t, total=_money(amount), count=count)
            for t, (amount, count) in sorted(types.items(), key=lambda kv: (-kv[1][0], kv[0]))
            # Items bought for nothing (gifts) still count above, but a 0.00 row says nothing.
            if _money(amount) > 0
        ],
    )


async def _cost_per_wear(
    db: AsyncSession, user_id: UUID, limit: int = 5
) -> tuple[float | None, list[ItemCostPerWear], list[ItemCostPerWear]]:
    # The same items as the spending totals: priced and still in the wardrobe.
    items = (
        (
            await db.execute(
                select(ClothingItem).where(
                    ClothingItem.user_id == user_id,
                    ClothingItem.purchase_price.isnot(None),
                    ClothingItem.purchase_price > 0,
                    ClothingItem.is_archived.is_(False),
                    ClothingItem.status != ItemStatus.archived,
                )
            )
        )
        .scalars()
        .all()
    )
    total = sum((Decimal(item.purchase_price) for item in items), Decimal(0))
    wears = sum(item.wear_count for item in items)
    rows = [
        ItemCostPerWear(
            id=item.id,
            name=item.name,
            type=item.type,
            thumbnail_path=item.thumbnail_path,
            price=_money(item.purchase_price),
            wear_count=item.wear_count,
            cost_per_wear=_money(Decimal(item.purchase_price) / max(item.wear_count, 1)),
        )
        for item in items
    ]
    best = sorted((r for r in rows if r.wear_count), key=lambda r: (r.cost_per_wear, str(r.id)))
    least = sorted(rows, key=lambda r: (-r.cost_per_wear, str(r.id)))
    return (_money(total / wears) if wears else None), best[:limit], least[:limit]


# --- The family feed's stats and rankings ------------------------------------------------------


class FamilyPersonStats(BaseModel):
    user_id: UUID
    display_name: str
    avatar_url: str | None
    looks_accepted: int
    looks_answered: int
    looks_worn: int
    average_rating: float | None
    acceptance_rate: float | None
    most_worn: list[WearStats]
    not_worn_lately: list[WearStats]


class FamilyTopLook(BaseModel):
    outfit_id: UUID
    user_id: UUID
    occasion: str
    average_rating: float
    ratings: int
    thumbnail_urls: list[str]


class LeaderboardEntry(BaseModel):
    user_id: UUID
    value: float


class FamilyStatsResponse(BaseModel):
    members: list[FamilyPersonStats]
    top_rated_looks: list[FamilyTopLook]
    # Since month_start (the first of this month, in the asking person's time zone); highest
    # first, people with nothing this month left out.
    month_start: date
    most_worn_this_month: list[LeaderboardEntry]
    best_rating_this_month: list[LeaderboardEntry]


@router.get("/family", response_model=FamilyStatsResponse)
async def get_family_stats(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
    member_id: UUID | None = Query(None, description="Only this family member"),
) -> FamilyStatsResponse:
    """The numbers Insights shows, side by side for everyone in the family."""
    service = OutfitService(db)
    # Refuses someone without a family, or a member_id from another family.
    await service.verify_family_access(current_user, member_id or current_user.id)
    query = select(User).where(
        User.family_id == current_user.family_id,
        User.is_active == True,  # noqa: E712
    )
    if member_id:
        query = query.where(User.id == member_id)
    people = list((await db.execute(query.order_by(User.display_name, User.id))).scalars())

    today = get_user_today(current_user)
    month_start = today.replace(day=1)
    members: list[FamilyPersonStats] = []
    worn_month: list[LeaderboardEntry] = []
    rating_month: list[LeaderboardEntry] = []
    for person in people:
        await service.verify_family_access(current_user, person.id)
        stats = await person_stats(db, person.id)
        members.append(
            FamilyPersonStats(
                user_id=person.id,
                display_name=person.display_name,
                avatar_url=person.avatar_url,
                looks_accepted=stats.looks_accepted,
                looks_answered=stats.looks_answered,
                looks_worn=stats.looks_worn,
                average_rating=stats.average_rating,
                acceptance_rate=stats.acceptance_rate,
                most_worn=[wear_stats(i) for i in await most_worn_items(db, person.id)],
                not_worn_lately=[
                    wear_stats(i) for i in await not_worn_lately_items(db, person.id, today)
                ],
            )
        )
        month = await person_stats(db, person.id, since=month_start)
        if month.looks_worn:
            worn_month.append(LeaderboardEntry(user_id=person.id, value=month.looks_worn))
        if month.average_rating is not None:
            rating_month.append(LeaderboardEntry(user_id=person.id, value=month.average_rating))

    looks = await top_rated_looks(db, [p.id for p in people])
    outfits = {
        o.id: o
        for o in (
            await db.execute(
                select(Outfit)
                .where(Outfit.id.in_([look.outfit_id for look in looks]))
                .options(selectinload(Outfit.items).selectinload(OutfitItem.item))
            )
        ).scalars()
    }
    top_looks = [
        FamilyTopLook(
            outfit_id=look.outfit_id,
            user_id=look.user_id,
            occasion=outfits[look.outfit_id].occasion,
            average_rating=look.average_rating,
            ratings=look.ratings,
            thumbnail_urls=[
                url
                for oi in sorted(outfits[look.outfit_id].items, key=lambda oi: oi.position)
                if oi.item is not None and (url := sign_optional(oi.item.thumbnail_path))
            ][:4],
        )
        for look in looks
        if look.outfit_id in outfits
    ]

    def ranked(entries: list[LeaderboardEntry]) -> list[LeaderboardEntry]:
        return sorted(entries, key=lambda e: -e.value)

    return FamilyStatsResponse(
        members=members,
        top_rated_looks=top_looks,
        month_start=month_start,
        most_worn_this_month=ranked(worn_month),
        best_rating_this_month=ranked(rating_month),
    )
