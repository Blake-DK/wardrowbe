import enum
import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    and_,
    func,
    or_,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.item import ClothingItem
    from app.models.user import User


class OutfitStatus(enum.StrEnum):
    pending = "pending"
    sent = "sent"
    viewed = "viewed"
    accepted = "accepted"
    rejected = "rejected"
    skipped = "skipped"
    expired = "expired"


class TimeOfDay(enum.StrEnum):
    morning = "morning"
    afternoon = "afternoon"
    evening = "evening"
    night = "night"
    full_day = "full day"


class OutfitSource(enum.StrEnum):
    scheduled = "scheduled"
    on_demand = "on_demand"
    manual = "manual"
    pairing = "pairing"
    external = "external"


class OutfitKind(enum.StrEnum):
    """What an outfit row is, so readers need not work it out from source, status and dates."""

    suggestion = "suggestion"
    saved = "saved"
    worn = "worn"
    replacement = "replacement"


class OutfitGroup(Base):
    """A matching set: family members dressed for one occasion and day against a shared brief.

    Each member's look is their own outfit row (group_id points here), built from their own
    wardrobe and answered only by them.
    """

    __tablename__ = "outfit_groups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("families.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    occasion: Mapped[str] = mapped_column(String(50), nullable=False)
    day: Mapped[date] = mapped_column("date", Date, nullable=False)
    # The brief: a formality, a palette of two or three colours and a style word.
    formality: Mapped[str | None] = mapped_column(String(50), nullable=True)
    palette: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    style_word: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # The schedule that made the set; empty for a set started by hand.
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("schedules.id", ondelete="SET NULL"), nullable=True
    )
    # {user id: error code} for each person no look could be made for this time.
    failed_members: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Outfit(Base):
    __tablename__ = "outfits"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # Context
    weather_data: Mapped[dict | None] = mapped_column(JSONB)
    occasion: Mapped[str] = mapped_column(String(50), nullable=False)
    # The person's own words for the mood they wanted, from Suggest Outfit; None when not given.
    vibe: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scheduled_for: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The matching set this look belongs to, if any.
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("outfit_groups.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # The day a saved look (no scheduled_for) is put on in the Week view; one day at a time.
    planned_for: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)

    # AI output
    reasoning: Mapped[str | None] = mapped_column(Text)
    style_notes: Mapped[str | None] = mapped_column(Text)
    ai_raw_response: Mapped[dict | None] = mapped_column(JSONB)

    # Authoring attributes
    season: Mapped[str | None] = mapped_column(String(20), nullable=True)
    formality: Mapped[str | None] = mapped_column(String(50), nullable=True)
    palette: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Status
    status: Mapped[OutfitStatus] = mapped_column(
        Enum(OutfitStatus, name="outfit_status", create_type=False),
        default=OutfitStatus.pending,
    )
    source: Mapped[OutfitSource] = mapped_column(
        Enum(OutfitSource, name="outfit_source", create_type=False),
        default=OutfitSource.scheduled,
    )
    # OutfitKind; nullable so rows written before it existed stay valid (the migration fills them).
    kind: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Source item for pairings
    source_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clothing_items.id", ondelete="SET NULL"),
        nullable=True,
    )

    name: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Weather-aware extras the AI may name: a wardrobe layer to add if it gets cooler, and one
    # of the outfit's own layers to take off if it warms up. Both are validated before saving.
    if_cooler_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clothing_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    if_warmer_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clothing_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    replaces_outfit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("outfits.id", ondelete="SET NULL"),
        nullable=True,
    )

    cloned_from_outfit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("outfits.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Timestamps
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # outfits.viewed_at is still in the database but nothing ever wrote it; it is left out of the
    # model and waits for a migration that drops it.
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who answered, when a family member switched to the owner to do it; None when the owner did
    # (see app/utils/acting.py). The same holds for every *_by_id below.
    answered_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="outfits", foreign_keys=[user_id])
    items: Mapped[list["OutfitItem"]] = relationship(
        "OutfitItem", back_populates="outfit", cascade="all, delete-orphan"
    )
    feedback: Mapped[Optional["UserFeedback"]] = relationship(
        "UserFeedback", back_populates="outfit", uselist=False, cascade="all, delete-orphan"
    )
    family_ratings: Mapped[list["FamilyOutfitRating"]] = relationship(
        "FamilyOutfitRating", back_populates="outfit", cascade="all, delete-orphan"
    )
    source_item: Mapped[Optional["ClothingItem"]] = relationship(
        "ClothingItem", foreign_keys=[source_item_id]
    )
    # Loaded with the outfit, so every query that serializes one includes the extras.
    if_cooler_item: Mapped[Optional["ClothingItem"]] = relationship(
        "ClothingItem", foreign_keys=[if_cooler_item_id], lazy="selectin"
    )
    if_warmer_item: Mapped[Optional["ClothingItem"]] = relationship(
        "ClothingItem", foreign_keys=[if_warmer_item_id], lazy="selectin"
    )
    replaces: Mapped[Optional["Outfit"]] = relationship(
        "Outfit",
        foreign_keys=[replaces_outfit_id],
        remote_side="Outfit.id",
        post_update=True,
    )
    cloned_from: Mapped[Optional["Outfit"]] = relationship(
        "Outfit",
        foreign_keys=[cloned_from_outfit_id],
        remote_side="Outfit.id",
        post_update=True,
    )


class OutfitItem(Base):
    __tablename__ = "outfit_items"

    outfit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outfits.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clothing_items.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    layer_type: Mapped[str | None] = mapped_column(String(20))

    # Relationships
    outfit: Mapped["Outfit"] = relationship("Outfit", back_populates="items")
    item: Mapped["ClothingItem"] = relationship("ClothingItem")


class OutfitWear(Base):
    """One day a saved look was worn ("Wear today"), so a look is not copied for every wear."""

    __tablename__ = "outfit_wears"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    outfit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outfits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    worn_on: Mapped[date] = mapped_column(Date, nullable=False)
    logged_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserFeedback(Base):
    __tablename__ = "user_feedback"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    outfit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("outfits.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )

    accepted: Mapped[bool | None] = mapped_column(Boolean)
    rating: Mapped[int | None] = mapped_column(Integer)
    comfort_rating: Mapped[int | None] = mapped_column(Integer)
    style_rating: Mapped[int | None] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)

    worn_at: Mapped[date | None] = mapped_column(Date)
    worn_with_modifications: Mapped[bool] = mapped_column(Boolean, default=False)
    modification_notes: Mapped[str | None] = mapped_column(Text)

    # Tracking what user actually wore
    actually_worn: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    wore_instead_items: Mapped[list | None] = mapped_column(
        JSONB, nullable=True
    )  # List of item UUIDs worn instead

    given_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # Why the person accepted or dismissed it (app/utils/answer_reasons.py), all optional.
    reason_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reason_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clothing_items.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Relationship
    outfit: Mapped["Outfit"] = relationship("Outfit", back_populates="feedback")


class FamilyOutfitRating(Base):
    __tablename__ = "family_outfit_ratings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    outfit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outfits.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    # user_id is the member the rating is from; given_by_id who really gave it while switched.
    given_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    outfit: Mapped["Outfit"] = relationship("Outfit", back_populates="family_ratings")
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])


# A pairing is an internally-generated row, or an externally-authored one carrying the
# server-set "pairing" occasion (external rows with any other occasion are suggestions).
# Keyed on occasion rather than source_item_id because that column is ON DELETE SET NULL:
# hard-deleting the source item must not silently reclassify the row as a suggestion.
# "pairing" is absent from the occasion vocabulary, so an authoring client cannot forge it.
PAIRING_OCCASION = "pairing"

PAIRING_SOURCE_CLAUSE = or_(
    Outfit.source == OutfitSource.pairing,
    and_(Outfit.source == OutfitSource.external, Outfit.occasion == PAIRING_OCCASION),
)
