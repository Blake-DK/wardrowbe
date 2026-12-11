"""One outfit model: how every outfit row is made, checked, answered and counted.

Every path that writes an outfit (Suggest, scheduled suggestions, pairings, the studio, MCP
authoring, "wore instead", saving a copy) goes through `create_outfit`, and every one is checked
by `check_outfit`, which is the PR 97 rules (`outfit_problems`) plus the outfit's own formality
and season (`outfit_labels`). Suggest drops outfits that fail the rules; hand-built and authored
outfits are saved anyway and the problems come back as warnings the person can ignore.

Accept, dismiss and skip all go through `set_status`. What counts as accepted (an accepted
status, a "yes" in the feedback, or a logged wear) and the average rating are defined once here,
for analytics, insights and learning.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, func, not_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import object_session

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import (
    Outfit,
    OutfitItem,
    OutfitKind,
    OutfitSource,
    OutfitStatus,
    OutfitWear,
    UserFeedback,
)
from app.utils.acting import acted_by
from app.utils.garment_vocabulary import ITEM_ROLE
from app.utils.outfit_rules import OutfitIssue, outfit_issues, outfit_labels

# Suggestions nobody answered are marked expired after this long (see workers/outfit_expiry.py).
UNANSWERED_HOURS = 24
UNANSWERED_STATUSES = (OutfitStatus.pending, OutfitStatus.sent, OutfitStatus.viewed)
# Pairings are kept for the item they were made for, so only Suggest's own outfits expire.
EXPIRING_SOURCES = (OutfitSource.on_demand, OutfitSource.scheduled)


@dataclass(frozen=True)
class OutfitCheck:
    issues: list[OutfitIssue]
    formality: str | None
    season: str | None

    @property
    def problems(self) -> list[str]:
        """The issues in plain English, for the model's retry prompt and MCP clients."""
        return [issue.sentence for issue in self.issues]


def check_outfit(
    items: list[ClothingItem],
    occasion: str,
    *,
    footwear_available: bool,
    band: str | None = None,
    keep_ids: set | None = None,
) -> OutfitCheck:
    """The PR 97 rules and the outfit's own labels, for any outfit from any path."""
    labels = outfit_labels(items, band)
    return OutfitCheck(
        issues=outfit_issues(items, occasion, footwear_available, keep_ids),
        formality=labels.formality,
        season=labels.season,
    )


async def wardrobe_has_footwear(db: AsyncSession, user_id: UUID) -> bool:
    footwear_types = [t for t, role in ITEM_ROLE.items() if role == "footwear"]
    found = await db.scalar(
        select(ClothingItem.id)
        .where(
            ClothingItem.user_id == user_id,
            ClothingItem.status == ItemStatus.ready,
            ClothingItem.is_archived.is_(False),
            ClothingItem.deleted_at.is_(None),
            func.lower(ClothingItem.type).in_(footwear_types),
        )
        .limit(1)
    )
    return found is not None


async def check_hand_built(
    db: AsyncSession, user_id: UUID, items: list[ClothingItem], occasion: str
) -> OutfitCheck:
    """The check for an outfit a person (or their assistant) put together: warnings, not refusals."""
    return check_outfit(
        items, occasion, footwear_available=await wardrobe_has_footwear(db, user_id)
    )


async def outfit_issues_of(db: AsyncSession, outfit: Outfit) -> list[OutfitIssue]:
    """What the rules say about a saved outfit, with its items loaded."""
    items = [oi.item for oi in sorted(outfit.items, key=lambda oi: oi.position) if oi.item]
    if not items:
        return []
    return (await check_hand_built(db, outfit.user_id, items, outfit.occasion)).issues


async def outfit_warnings(db: AsyncSession, outfit: Outfit) -> list[str]:
    """The same in plain English (MCP clients read these)."""
    return [issue.sentence for issue in await outfit_issues_of(db, outfit)]


async def create_outfit(
    db: AsyncSession,
    *,
    user_id: UUID,
    item_ids: Iterable[UUID],
    occasion: str,
    source: OutfitSource,
    kind: OutfitKind,
    status: OutfitStatus = OutfitStatus.pending,
    layer_types: dict[UUID, str | None] | None = None,
    items: list[ClothingItem] | None = None,
    **fields,
) -> Outfit:
    """Write one outfit and its items, in the order given, and flush.

    `items` are the ClothingItem rows when the caller has them: the outfit's formality and season
    are then filled from them unless the caller set their own.
    """
    ordered = list(dict.fromkeys(item_ids))
    if items is not None and (fields.get("formality") is None or fields.get("season") is None):
        by_id = {i.id: i for i in items}
        labels = outfit_labels([by_id[i] for i in ordered if i in by_id], None)
        if fields.get("formality") is None:
            fields["formality"] = labels.formality
        if fields.get("season") is None:
            fields["season"] = labels.season

    outfit = Outfit(
        user_id=user_id,
        occasion=occasion,
        source=source,
        status=status,
        kind=kind.value,
        **fields,
    )
    db.add(outfit)
    await db.flush()
    layer_types = layer_types or {}
    for position, item_id in enumerate(ordered):
        db.add(
            OutfitItem(
                outfit_id=outfit.id,
                item_id=item_id,
                position=position,
                layer_type=layer_types.get(item_id),
            )
        )
    await db.flush()
    return outfit


def set_status(outfit: Outfit, new_status: OutfitStatus) -> None:
    """Accept, dismiss, skip or expire: the only place an outfit's answer is written, with who
    answered when someone switched to the owner to do it."""
    outfit.status = new_status
    if new_status != OutfitStatus.expired:
        outfit.responded_at = datetime.now(UTC).replace(tzinfo=None)
        outfit.answered_by_id = acted_by(object_session(outfit)) or outfit.answered_by_id


async def log_saved_look_wear(db: AsyncSession, outfit: Outfit, worn_on: date) -> OutfitWear:
    wear = OutfitWear(outfit_id=outfit.id, worn_on=worn_on, logged_by_id=acted_by(db))
    db.add(wear)
    await db.flush()
    return wear


async def expire_unanswered_suggestions(db: AsyncSession, now: datetime | None = None) -> int:
    """Mark Suggest's outfits nobody answered within UNANSWERED_HOURS as expired.

    Only the status changes: the rows stay, under the Expired filter. An outfit with any feedback
    (a rating, a wear) counts as answered and is left alone.
    """
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=UNANSWERED_HOURS)
    result = await db.execute(
        update(Outfit)
        .where(
            Outfit.source.in_(EXPIRING_SOURCES),
            Outfit.status.in_(UNANSWERED_STATUSES),
            Outfit.created_at < cutoff,
            ~Outfit.feedback.has(),
        )
        .values(status=OutfitStatus.expired)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


# --- What counts as accepted, rejected and answered -------------------------------------------


def _worn_feedback():
    return and_(UserFeedback.worn_at.is_not(None), UserFeedback.actually_worn.is_not(False))


def accepted_clause():
    """Accepted: the outfit was accepted, its feedback says yes, or it was worn."""
    return or_(
        Outfit.status == OutfitStatus.accepted,
        Outfit.feedback.has(or_(UserFeedback.accepted.is_(True), _worn_feedback())),
    )


def rejected_clause():
    """Rejected: dismissed, or a "no" in the feedback, and not accepted after all."""
    return and_(
        or_(
            Outfit.status == OutfitStatus.rejected,
            Outfit.feedback.has(UserFeedback.accepted.is_(False)),
        ),
        not_(accepted_clause()),
    )


def answered_clause():
    return or_(accepted_clause(), rejected_clause())


def given_by_owner():
    """The outfit's answer and feedback came from its owner. When someone switched to the owner
    to answer or give feedback (answered_by_id or given_by_id set), the outfit teaches the owner's
    learning nothing: their style profile, pair scores and AI style notes all filter on this.
    Analytics and status still count it."""
    return and_(
        Outfit.answered_by_id.is_(None),
        not_(Outfit.feedback.has(UserFeedback.given_by_id.is_not(None))),
    )


def outfit_accepted(outfit: Outfit) -> bool | None:
    """True if accepted, False if rejected, None if not answered; the same rule as the clauses."""
    feedback = outfit.feedback
    worn = (
        feedback is not None
        and feedback.worn_at is not None
        and feedback.actually_worn is not False
    )
    if outfit.status == OutfitStatus.accepted or worn or (feedback and feedback.accepted is True):
        return True
    if outfit.status == OutfitStatus.rejected or (feedback and feedback.accepted is False):
        return False
    return None


def average_rating_query(user_id: UUID):
    """The person's average overall rating over every outfit they rated."""
    return (
        select(func.avg(UserFeedback.rating))
        .join(Outfit, UserFeedback.outfit_id == Outfit.id)
        .where(Outfit.user_id == user_id, UserFeedback.rating.is_not(None))
    )


def average_rating(ratings: Iterable[int | None]) -> float | None:
    """The same average, over ratings already loaded."""
    values = [r for r in ratings if r is not None]
    return sum(values) / len(values) if values else None
