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

    images: Mapped[list["PhotoSuggestionImage"]] = relationship(
        "PhotoSuggestionImage",
        cascade="all, delete-orphan",
        order_by="PhotoSuggestionImage.position",
        lazy="selectin",
    )


class PhotoSuggestionImage(Base):
    """One confirmed photo of the item, stored like any upload."""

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
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
