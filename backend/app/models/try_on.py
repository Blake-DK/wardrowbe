"""Virtual try-on: the owner's full-body photo and the garments rendered onto it."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TryOnPhoto(Base):
    """One full-body photo per user (same table as upstream's outfit try-on, #336)."""

    __tablename__ = "try_on_photos"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    medium_path: Mapped[str | None] = mapped_column(String(500))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @property
    def file_paths(self) -> list[str | None]:
        return [self.image_path, self.medium_path]


class GarmentTryOnStatus(enum.StrEnum):
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class GarmentTryOn(Base):
    """One render of one garment (a wardrobe item or an uploaded photo) on the owner's photo."""

    __tablename__ = "garment_try_ons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clothing_items.id", ondelete="SET NULL")
    )
    # An uploaded garment photo, stored under {user}/try-on/; None for a wardrobe item.
    garment_path: Mapped[str | None] = mapped_column(String(500))
    category: Mapped[str] = mapped_column(String(10), nullable=False)
    arms: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[GarmentTryOnStatus] = mapped_column(
        Enum(GarmentTryOnStatus, name="garment_try_on_status"),
        nullable=False,
        default=GarmentTryOnStatus.pending,
    )
    error_code: Mapped[str | None] = mapped_column(String(50))
    result_path: Mapped[str | None] = mapped_column(String(500))
    result_medium_path: Mapped[str | None] = mapped_column(String(500))
    duration_seconds: Mapped[float | None] = mapped_column(Float)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def file_paths(self) -> list[str | None]:
        return [self.garment_path, self.result_path, self.result_medium_path]


class OutfitTryOn(Base):
    """A whole outfit tried on: each clothing garment rendered in turn onto the previous result,
    base layers first, then mid, then outer. The single-garment try-ons are left as they are.

    status uses GarmentTryOnStatus's values. On a failure result_path keeps the last good image
    and failed_item_id says which garment failed.
    """

    __tablename__ = "outfit_try_ons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # A saved look, or None for items picked on the Try on page (item_ids, in the order picked).
    outfit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outfits.id", ondelete="CASCADE"), index=True
    )
    item_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)))
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=GarmentTryOnStatus.pending.value
    )
    # How many garments the chain renders, and how many are done.
    garments: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    failed_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clothing_items.id", ondelete="SET NULL")
    )
    error_code: Mapped[str | None] = mapped_column(String(50))
    result_path: Mapped[str | None] = mapped_column(String(500))
    result_medium_path: Mapped[str | None] = mapped_column(String(500))
    duration_seconds: Mapped[float | None] = mapped_column(Float)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def file_paths(self) -> list[str | None]:
        return [self.result_path, self.result_medium_path]
