"""A clearer photo of an item, found online, waiting for the owner to accept or decline it."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PhotoSuggestionStatus(enum.StrEnum):
    pending = "pending"
    accepted = "accepted"
    declined = "declined"
    failed = "failed"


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

    # The downloaded photo, stored like any upload. NULL when nothing was found.
    image_path: Mapped[str | None] = mapped_column(String(500))
    thumbnail_path: Mapped[str | None] = mapped_column(String(500))
    medium_path: Mapped[str | None] = mapped_column(String(500))
    image_hash: Mapped[str | None] = mapped_column(String(16))

    source_url: Mapped[str | None] = mapped_column(Text)
    product_name: Mapped[str | None] = mapped_column(String(300))
    quality_issues: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
