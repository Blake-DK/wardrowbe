"""Things the owner wants for their wardrobe, and the staples they have ruled out."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class WantStatus(enum.StrEnum):
    wanted = "wanted"  # on the shopping list
    bought = "bought"
    owned = "owned"  # a staple the owner already has, though no item matches it
    dismissed = "dismissed"  # "not for me"


class ShopSearchStatus(enum.StrEnum):
    searching = "searching"
    found = "found"  # results wait for the owner to choose one
    failed = "failed"  # nothing found, or the search could not run


class WardrobeWant(Base):
    __tablename__ = "wardrobe_wants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # A want added from the staples list keeps its key, so the list shows its state.
    staple_key: Mapped[str | None] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str | None] = mapped_column(String(50))
    color: Mapped[str | None] = mapped_column(String(50))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=WantStatus.wanted)
    bought_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # "Find me one": products found in shops, shown until the owner chooses one or clears them.
    # Each is {name, shop, url, price, reason, image_path, medium_path, thumbnail_path}.
    search_status: Mapped[str | None] = mapped_column(String(16))
    search_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    search_results: Mapped[list[dict] | None] = mapped_column(JSONB)
    # The product the owner chose, in the same shape.
    product: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
