import uuid
from datetime import datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Time, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.user import User


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    day_of_week: Mapped[int] = mapped_column(
        Integer, nullable=False
    )  # 0=Monday (day to WEAR the outfit)
    notification_time: Mapped[time] = mapped_column(Time, nullable=False)
    occasion: Mapped[str] = mapped_column(String(50), default="casual")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_day_before: Mapped[bool] = mapped_column(
        Boolean, default=False
    )  # If True, notify evening before

    # Track last trigger to prevent duplicate notifications
    last_triggered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationship
    user: Mapped["User"] = relationship("User", back_populates="schedules")
    # Other family members the schedule dresses too: when it runs it makes a matching set.
    member_links: Mapped[list["ScheduleMember"]] = relationship(
        "ScheduleMember", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def member_ids(self) -> list[uuid.UUID]:
        return [link.user_id for link in self.member_links]

    __table_args__ = (
        # One schedule per user per day
        {"sqlite_autoincrement": True},
    )


class ScheduleMember(Base):
    """A family member a schedule dresses besides its owner; they can take themselves off."""

    __tablename__ = "schedule_members"

    schedule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("schedules.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
