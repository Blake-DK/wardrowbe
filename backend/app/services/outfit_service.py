import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from typing import TypeVar
from uuid import UUID

from fastapi import status
from sqlalchemy import Select, Subquery, and_, exists, func, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem
from app.models.outfit import (
    PAIRING_SOURCE_CLAUSE,
    FamilyOutfitRating,
    Outfit,
    OutfitItem,
    OutfitKind,
    OutfitSource,
    OutfitStatus,
    OutfitWear,
    UserFeedback,
)
from app.models.schedule import Schedule
from app.models.user import User
from app.schemas.outfit import FeedbackRequest
from app.services.item_service import ItemService
from app.services.learning_service import LearningService
from app.services.outfit_model import set_status
from app.services.studio_service import StudioService
from app.utils.acting import acted_by
from app.utils.errors import CodedHTTPException
from app.utils.timezone import get_user_today

logger = logging.getLogger(__name__)


class OutfitSort(StrEnum):
    least_worn = "least_worn"
    worn_longest_ago = "worn_longest_ago"


@dataclass
class OutfitListFilters:
    user_id: UUID
    status: str | None = None
    occasion: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    source: str | None = None
    is_lookbook: bool | None = None
    is_replacement: bool | None = None
    has_source_item: bool | None = None
    worn: bool | None = None
    not_worn: bool | None = None
    item_type: str | None = None
    family_member_view: bool = False
    search: str | None = None
    occasions: list[str] | None = None
    cloned_from_outfit_id: UUID | None = None
    item_id: UUID | None = None
    is_pairing: bool | None = None
    sort_by: OutfitSort | None = None


E = TypeVar("E", bound=StrEnum)


def parse_enum_csv(raw: str, enum_type: type[E]) -> tuple[list[E], list[str]]:
    parsed: list[E] = []
    unknown: list[str] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            parsed.append(enum_type(token))
        except ValueError:
            unknown.append(token)
    return parsed, unknown


@dataclass(frozen=True)
class WearStats:
    count: int = 0
    last_worn_at: date | None = None


def _is_worn():
    return and_(UserFeedback.worn_at.is_not(None), UserFeedback.actually_worn.is_not(False))


def wears_subquery() -> Subquery:
    # An outfit's wears are its own worn record, the worn copies "Wear today" made of it before
    # outfit_wears existed, and the rows it writes there now.
    own = (
        select(Outfit.id.label("outfit_id"), UserFeedback.worn_at)
        .join(UserFeedback, UserFeedback.outfit_id == Outfit.id)
        .where(_is_worn())
    )
    copies = (
        select(Outfit.cloned_from_outfit_id.label("outfit_id"), UserFeedback.worn_at)
        .join(UserFeedback, UserFeedback.outfit_id == Outfit.id)
        .where(
            Outfit.cloned_from_outfit_id.is_not(None),
            Outfit.scheduled_for.is_not(None),
            _is_worn(),
        )
    )
    logged = select(OutfitWear.outfit_id, OutfitWear.worn_on.label("worn_at"))
    return union_all(own, copies, logged).subquery("wears")


def _wear_aggregates(wears: Subquery):
    return func.count(), func.max(wears.c.worn_at)


def _order_clauses(sort: OutfitSort | None) -> list:
    default = [Outfit.created_at.desc(), Outfit.id.asc()]
    if sort is None:
        return default
    wears = wears_subquery()
    count, last_worn_at = _wear_aggregates(wears)
    belongs_to_outfit = wears.c.outfit_id == Outfit.id
    wear_count = select(count).where(belongs_to_outfit).scalar_subquery()
    last_worn = select(last_worn_at).where(belongs_to_outfit).scalar_subquery()
    if sort is OutfitSort.least_worn:
        return [wear_count.asc(), last_worn.asc().nulls_first(), *default]
    return [last_worn.asc().nulls_first(), *default]


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class OutfitService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def set_status(self, outfit_id: UUID, user_id: UUID, new_status: OutfitStatus) -> Outfit:
        result = await self.db.execute(
            select(Outfit).where(and_(Outfit.id == outfit_id, Outfit.user_id == user_id))
        )
        outfit = result.scalar_one_or_none()

        if not outfit:
            raise CodedHTTPException(
                status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found"
            )

        set_status(outfit, new_status)
        await self.db.commit()
        return await self._load_full(outfit_id)

    async def _load_full(self, outfit_id: UUID) -> Outfit:
        refreshed = await self.db.execute(
            select(Outfit)
            .where(Outfit.id == outfit_id)
            .options(
                selectinload(Outfit.items).selectinload(OutfitItem.item),
                selectinload(Outfit.feedback),
                selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
            )
            .execution_options(populate_existing=True)
        )
        return refreshed.scalar_one()

    async def answer(self, user: User, outfit_id: UUID, request: FeedbackRequest) -> Outfit:
        """Accept or Dismiss, with or without a reason, from the web, MCP or a matching set: the
        status through set_status, the answer and its reason as feedback, then pair learning."""
        outfit = await self.db.scalar(
            select(Outfit)
            .where(and_(Outfit.id == outfit_id, Outfit.user_id == user.id))
            .options(selectinload(Outfit.feedback), selectinload(Outfit.items))
            .with_for_update(of=Outfit)
        )
        if not outfit:
            raise CodedHTTPException(
                status.HTTP_404_NOT_FOUND, "OUTFIT_NOT_FOUND", "Outfit not found"
            )
        await self.apply_feedback(user, outfit, request)
        await self.db.commit()
        try:
            await LearningService(self.db).process_feedback(outfit_id, user.id)
        except Exception:
            logger.exception("learning process_feedback failed for outfit %s", outfit_id)
            await self.db.rollback()
        return await self._load_full(outfit_id)

    def _build_filter_clauses(self, filters: OutfitListFilters) -> list:
        clauses = [Outfit.user_id == filters.user_id]

        if filters.family_member_view:
            clauses.append(Outfit.scheduled_for.is_not(None))

        if filters.status:
            parsed_statuses, _ = parse_enum_csv(filters.status, OutfitStatus)
            if len(parsed_statuses) == 1:
                clauses.append(Outfit.status == parsed_statuses[0])
            elif parsed_statuses:
                clauses.append(Outfit.status.in_(parsed_statuses))

        if filters.occasion:
            clauses.append(Outfit.occasion == filters.occasion)

        if filters.date_from:
            clauses.append(Outfit.scheduled_for >= filters.date_from)

        if filters.date_to:
            clauses.append(Outfit.scheduled_for <= filters.date_to)

        if filters.source:
            source_values, _ = parse_enum_csv(filters.source, OutfitSource)
            if len(source_values) == 1:
                clauses.append(Outfit.source == source_values[0])
            elif source_values:
                clauses.append(Outfit.source.in_(source_values))

        if filters.is_lookbook is True:
            clauses.append(Outfit.scheduled_for.is_(None))
        elif filters.is_lookbook is False:
            clauses.append(Outfit.scheduled_for.is_not(None))

        if filters.is_replacement is True:
            clauses.append(Outfit.replaces_outfit_id.is_not(None))
        elif filters.is_replacement is False:
            clauses.append(Outfit.replaces_outfit_id.is_(None))

        if filters.has_source_item is True:
            clauses.append(Outfit.source_item_id.is_not(None))
        elif filters.has_source_item is False:
            clauses.append(Outfit.source_item_id.is_(None))

        if filters.worn is not None:
            worn = or_(
                Outfit.feedback.has(_is_worn()),
                exists().where(OutfitWear.outfit_id == Outfit.id),
            )
            clauses.append(worn if filters.worn else ~worn)

        if filters.not_worn is not None:
            wears = wears_subquery()
            ever_worn = exists().where(wears.c.outfit_id == Outfit.id)
            clauses.append(~ever_worn if filters.not_worn else ever_worn)

        if filters.item_type:
            clauses.append(Outfit.source_item.has(ClothingItem.type == filters.item_type))

        # Occasions match too because unnamed outfits are titled by their translated occasion;
        # the client sends the occasion keys whose label contains the search term.
        search_matches = []
        if filters.search:
            search_matches.append(
                Outfit.name.ilike(f"%{_escape_like(filters.search)}%", escape="\\")
            )
        if filters.occasions:
            search_matches.append(Outfit.occasion.in_(filters.occasions))
        if search_matches:
            clauses.append(or_(*search_matches))

        if filters.cloned_from_outfit_id is not None:
            clauses.append(Outfit.cloned_from_outfit_id == filters.cloned_from_outfit_id)

        if filters.item_id is not None:
            clauses.append(Outfit.items.any(OutfitItem.item_id == filters.item_id))

        if filters.is_pairing is True:
            clauses.append(PAIRING_SOURCE_CLAUSE)
        elif filters.is_pairing is False:
            clauses.append(~PAIRING_SOURCE_CLAUSE)

        return clauses

    async def get_ids_by_filter(
        self,
        filters: OutfitListFilters,
        excluded_ids: list[UUID] | None = None,
        after_id: UUID | None = None,
        limit: int | None = None,
    ) -> list[UUID]:
        clauses = self._build_filter_clauses(filters)
        if excluded_ids:
            clauses.append(Outfit.id.notin_(excluded_ids))
        if after_id is not None:
            clauses.append(Outfit.id > after_id)

        # invariant: a capped bulk delete resumes with after_id, so the order
        # has to be total and stable across requests.
        query = select(Outfit.id).where(and_(*clauses)).order_by(Outfit.id.asc())
        if limit is not None:
            query = query.limit(limit)

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def list_with_filters(
        self, filters: OutfitListFilters, page: int, page_size: int
    ) -> tuple[list[Outfit], int]:
        clauses = self._build_filter_clauses(filters)
        if filters.sort_by is not None:
            # The wear sorts answer "what should I wear next": an outfit whose items have all been
            # deleted has nothing left to wear, so it is left out instead of ranking first.
            clauses.append(
                exists().where(
                    OutfitItem.outfit_id == Outfit.id,
                    OutfitItem.item_id == ClothingItem.id,
                    ClothingItem.deleted_at.is_(None),
                )
            )

        count_query: Select = select(func.count()).select_from(Outfit).where(and_(*clauses))
        total = (await self.db.execute(count_query)).scalar_one()

        query = (
            select(Outfit)
            .where(and_(*clauses))
            .options(
                selectinload(Outfit.items).selectinload(OutfitItem.item),
                selectinload(Outfit.feedback),
                selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
            )
            .order_by(*_order_clauses(filters.sort_by))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        result = await self.db.execute(query)
        outfits = list(result.scalars().all())
        return outfits, total

    async def get_wear_stats(self, outfit_ids: Iterable[UUID]) -> dict[UUID, WearStats]:
        ids = list(dict.fromkeys(outfit_ids))
        if not ids:
            return {}
        wears = wears_subquery()
        result = await self.db.execute(
            select(wears.c.outfit_id, *_wear_aggregates(wears))
            .where(wears.c.outfit_id.in_(ids))
            .group_by(wears.c.outfit_id)
        )
        stats = {outfit_id: WearStats() for outfit_id in ids}
        for outfit_id, count, last_worn_at in result.all():
            stats[outfit_id] = WearStats(count=count, last_worn_at=last_worn_at)
        return stats

    async def list_wears(self, outfit_id: UUID) -> list[dict]:
        """Every day this look was worn, newest first: logged wears and the older worn copies."""
        logged = await self.db.execute(
            select(OutfitWear.id, OutfitWear.worn_on, OutfitWear.logged_by_id).where(
                OutfitWear.outfit_id == outfit_id
            )
        )
        copies = await self.db.execute(
            select(Outfit.id, UserFeedback.worn_at, UserFeedback.rating, UserFeedback.given_by_id)
            .join(UserFeedback, UserFeedback.outfit_id == Outfit.id)
            .where(Outfit.cloned_from_outfit_id == outfit_id, Outfit.scheduled_for.is_not(None))
            .where(_is_worn())
        )
        wears = [
            {
                "id": wear_id,
                "worn_on": worn_on,
                "copy_outfit_id": None,
                "rating": None,
                "logged_by_id": by_id,
            }
            for wear_id, worn_on, by_id in logged.all()
        ] + [
            {
                "id": copy_id,
                "worn_on": worn_at,
                "copy_outfit_id": copy_id,
                "rating": rating,
                "logged_by_id": by_id,
            }
            for copy_id, worn_at, rating, by_id in copies.all()
        ]
        return sorted(wears, key=lambda w: w["worn_on"], reverse=True)

    async def worn_saved_looks(
        self, user_id: UUID, date_from: date | None, date_to: date | None
    ) -> list[tuple[date, Outfit]]:
        """Saved looks worn in a date range through "Wear today", for the calendar."""
        query = (
            select(OutfitWear.worn_on, Outfit)
            .join(Outfit, Outfit.id == OutfitWear.outfit_id)
            .where(Outfit.user_id == user_id)
            .options(
                selectinload(Outfit.items).selectinload(OutfitItem.item),
                selectinload(Outfit.feedback),
                selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
            )
            .order_by(OutfitWear.worn_on.desc())
        )
        if date_from:
            query = query.where(OutfitWear.worn_on >= date_from)
        if date_to:
            query = query.where(OutfitWear.worn_on <= date_to)
        return [(worn_on, outfit) for worn_on, outfit in (await self.db.execute(query)).all()]

    async def week(self, user_id: UUID, start: date, days: int = 7) -> list[dict]:
        """What each day from `start` holds, for the Week view.

        Each day lists its outfits with the part they play: "suggestion" (Suggest's outfit for
        the day, not answered yet), "planned" (accepted, built for the day, or a saved look put
        on the day) or "worn"; dismissed, skipped and expired outfits are left out. Each day also
        names the occasions its scheduled suggestions are for, so the view can hold a slot for
        each even before the suggestion arrives.
        """
        end = start + timedelta(days=days - 1)
        loads = (
            selectinload(Outfit.items).selectinload(OutfitItem.item),
            selectinload(Outfit.feedback),
            selectinload(Outfit.family_ratings).selectinload(FamilyOutfitRating.user),
        )
        hidden = (OutfitStatus.rejected, OutfitStatus.skipped, OutfitStatus.expired)
        dated = (
            await self.db.execute(
                select(Outfit)
                .where(
                    Outfit.user_id == user_id,
                    Outfit.scheduled_for.between(start, end),
                    Outfit.status.notin_(hidden),
                )
                .options(*loads)
                .order_by(Outfit.created_at.asc())
            )
        ).scalars()
        planned = (
            await self.db.execute(
                select(Outfit)
                .where(
                    Outfit.user_id == user_id,
                    Outfit.scheduled_for.is_(None),
                    Outfit.planned_for.between(start, end),
                )
                .options(*loads)
                .order_by(Outfit.created_at.asc())
            )
        ).scalars()
        schedules = (
            await self.db.execute(
                select(Schedule).where(Schedule.user_id == user_id, Schedule.enabled.is_(True))
            )
        ).scalars()

        by_day: dict[date, list[tuple[str, Outfit]]] = {
            start + timedelta(days=n): [] for n in range(days)
        }
        for outfit in dated:
            by_day[outfit.scheduled_for].append((_week_part(outfit), outfit))
        for outfit in planned:
            by_day[outfit.planned_for].append(("planned", outfit))
        for worn_on, outfit in await self.worn_saved_looks(user_id, start, end):
            by_day[worn_on].append(("worn", outfit))

        occasions: dict[int, set[str]] = {}
        for schedule in schedules:
            occasions.setdefault(schedule.day_of_week, set()).add(schedule.occasion)

        return [
            {
                "date": day,
                "scheduled_occasions": sorted(occasions.get(day.weekday(), ())),
                "outfits": entries,
            }
            for day, entries in by_day.items()
        ]

    async def verify_family_access(self, current_user: User, family_member_id: UUID) -> UUID:
        if not current_user.family_id:
            raise CodedHTTPException(
                status.HTTP_403_FORBIDDEN,
                "NOT_IN_FAMILY",
                "You must be in a family to view family member outfits",
            )
        member_result = await self.db.execute(
            select(User).where(User.id == family_member_id, User.is_active == True)  # noqa: E712
        )
        member = member_result.scalar_one_or_none()
        if not member or member.family_id != current_user.family_id:
            raise CodedHTTPException(
                status.HTTP_403_FORBIDDEN, "MEMBER_NOT_IN_FAMILY", "User is not in your family"
            )
        return family_member_id

    async def apply_feedback(
        self, user: User, outfit: Outfit, request: FeedbackRequest
    ) -> tuple[UserFeedback, Outfit | None]:
        if outfit.feedback:
            feedback = outfit.feedback
        else:
            feedback = UserFeedback(outfit_id=outfit.id)
            outfit.feedback = feedback
            self.db.add(feedback)
        # Once someone else has answered or rated for the owner, the feedback stays theirs: a
        # later answer by the owner must not make another person's rating teach the owner.
        feedback.given_by_id = acted_by(self.db) or feedback.given_by_id

        if request.accepted is not None:
            if request.reason_item_id is not None and request.reason_item_id not in {
                outfit_item.item_id for outfit_item in outfit.items
            }:
                raise CodedHTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    "REASON_ITEM_NOT_IN_OUTFIT",
                    "The item given as the reason is not in this outfit",
                )
            feedback.accepted = request.accepted
            # A new answer replaces the reason given with the last one.
            feedback.reason_code = request.reason_code
            feedback.reason_note = (request.reason_note or "").strip() or None
            feedback.reason_item_id = request.reason_item_id
            set_status(outfit, OutfitStatus.accepted if request.accepted else OutfitStatus.rejected)

        if request.rating is not None:
            feedback.rating = request.rating
        if request.comfort_rating is not None:
            feedback.comfort_rating = request.comfort_rating
        if request.style_rating is not None:
            feedback.style_rating = request.style_rating
        if request.comment is not None:
            feedback.comment = request.comment
        if request.actually_worn is False and feedback.worn_at:
            await ItemService(self.db).undo_outfit_wears(user.id, outfit.id)
            feedback.worn_at = None
        if request.worn and feedback.actually_worn is False and request.actually_worn is None:
            feedback.actually_worn = None
        if request.worn and not feedback.worn_at:
            user_today = get_user_today(user)
            feedback.worn_at = user_today
            await ItemService(self.db).record_wears(
                user.id,
                [outfit_item.item_id for outfit_item in outfit.items],
                user_today,
                occasion=outfit.occasion,
                outfit_id=outfit.id,
            )
        if request.worn_with_modifications is not None:
            feedback.worn_with_modifications = request.worn_with_modifications
        if request.modification_notes is not None:
            feedback.modification_notes = request.modification_notes
        if request.actually_worn is not None:
            feedback.actually_worn = request.actually_worn
        replacement: Outfit | None = None
        if request.wore_instead_items is not None:
            feedback.wore_instead_items = [str(item_id) for item_id in request.wore_instead_items]
            if request.wore_instead_items:
                studio_service = StudioService(self.db)
                replacement = await studio_service.create_wore_instead(
                    user=user,
                    original_outfit_id=outfit.id,
                    item_ids=list(request.wore_instead_items),
                    rating=request.rating,
                    comment=request.comment,
                    scheduled_for=None,
                )

        return feedback, replacement


def _week_part(outfit: Outfit) -> str:
    feedback = outfit.feedback
    if (
        feedback is not None
        and feedback.worn_at is not None
        and feedback.actually_worn is not False
    ):
        return "worn"
    if outfit.status == OutfitStatus.accepted or outfit.kind != OutfitKind.suggestion:
        return "planned"
    if feedback is not None and feedback.accepted is True:
        return "planned"
    return "suggestion"
