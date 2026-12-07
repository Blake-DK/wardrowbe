"""Item types the people using this instance added to the built-in vocabulary."""

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CustomItemType(Base):
    __tablename__ = "custom_item_types"

    # What an item's ``type`` column holds: the name in lower case with hyphens for spaces.
    value: Mapped[str] = mapped_column(String(50), primary_key=True)
    # How it is worn, one of the vocabulary's roles.
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
