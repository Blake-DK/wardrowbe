"""Photos of an item found online, waiting for the owner to accept or decline them."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class PhotoSuggestionStatus(enum.StrEnum):
    pending = "pending"
    accepted = "accepted"
    declined = "declined"
    failed = "failed"
    # Nothing matched for sure, but a few products might be the item: one photo of each waits
    # for the owner to choose one or none.
    options = "options"


class PhotoView(enum.StrEnum):
    front = "front"
    back = "back"
    side = "side"
    detail = "detail"
    worn_front = "worn_front"  # a person wearing it, seen from the front
    worn_back = "worn_back"  # a person wearing it, seen from behind


class PhotoSuggestion(Base):
    __tablename__ = "photo_suggestions"
    # One search per main photo: whatever came of it (a match, a decline, nothing
    # found), that photo is never searched again.
    __table_args__ = (UniqueConstraint("item_id", "for_image_path"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clothing_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # The item's main photo when the search ran; the suggestion only applies while it still is.
    for_image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)

    # Legacy single-photo columns, from before a suggestion held several photos. The
    # migration copied pending ones into photo_suggestion_images; nothing writes them now.
    image_path: Mapped[str | None] = mapped_column(String(500))
    thumbnail_path: Mapped[str | None] = mapped_column(String(500))
    medium_path: Mapped[str | None] = mapped_column(String(500))
    image_hash: Mapped[str | None] = mapped_column(String(16))

    source_url: Mapped[str | None] = mapped_column(Text)
    product_name: Mapped[str | None] = mapped_column(String(300))
    quality_issues: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when an accepted suggestion is applied: the owner's main photo hash before the swap,
    # so undoing it restores the item exactly. NULL on rows applied before it was recorded.
    previous_image_hash: Mapped[str | None] = mapped_column(String(16))
    # When the owner kept or undid an applied suggestion on the photo matching page.
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the search logged, step by step, for the owner to read.
    search_log: Mapped[str | None] = mapped_column(Text)

    images: Mapped[list["PhotoSuggestionImage"]] = relationship(
        "PhotoSuggestionImage",
        cascade="all, delete-orphan",
        order_by="PhotoSuggestionImage.position",
        lazy="selectin",
    )


class PhotoSuggestionImage(Base):
    """One photo found online, stored like any upload: a confirmed photo of the item, or one
    product's photo offered as an option."""

    __tablename__ = "photo_suggestion_images"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    suggestion_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("photo_suggestions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    thumbnail_path: Mapped[str | None] = mapped_column(String(500))
    medium_path: Mapped[str | None] = mapped_column(String(500))
    image_hash: Mapped[str | None] = mapped_column(String(16))
    view: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    source_url: Mapped[str | None] = mapped_column(Text)
    # The product this photo shows, for a photo offered as one of several options.
    product_name: Mapped[str | None] = mapped_column(String(300))
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PhotoSearchHint(Base):
    """What the owner told us to search with: used by the item's next photo search."""

    __tablename__ = "photo_search_hints"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clothing_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    brand: Mapped[str | None] = mapped_column(String(100))
    shop: Mapped[str | None] = mapped_column(String(100))
    product_name: Mapped[str | None] = mapped_column(String(300))
    product_url: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    # A photo of the label or logo, stored like any upload.
    label_image_path: Mapped[str | None] = mapped_column(String(500))
    label_thumbnail_path: Mapped[str | None] = mapped_column(String(500))
    label_medium_path: Mapped[str | None] = mapped_column(String(500))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Set when the search these hints asked for has ended, however it ended.
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
