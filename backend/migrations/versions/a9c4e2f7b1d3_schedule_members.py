"""Scheduled matching sets: a schedule can include other family members.

- schedule_members (new table): who else a schedule dresses. A row per person; the schedule's
  owner is not listed. Rows go with the schedule or the person (ON DELETE CASCADE).
- outfit_groups.schedule_id: the schedule that made the set (empty for one started by hand),
  so a retried job finds the set it already made.
- outfit_groups.failed_members: {user id: error code} for the people no look could be made for,
  shown on the set as PR 102 shows a failure in its answer.

Both columns are nullable and nothing is filled in, so every existing row stays valid. The
downgrade drops only what this adds.

Revision ID: a9c4e2f7b1d3
Revises: d5a8e3f1c7b2
Create Date: 2026-12-12 03:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

# revision identifiers, used by Alembic.
revision: str = "a9c4e2f7b1d3"
down_revision: str | None = "d5a8e3f1c7b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "schedule_members",
        sa.Column(
            "schedule_id",
            UUID(as_uuid=True),
            sa.ForeignKey("schedules.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "added_by_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_schedule_members_user_id", "schedule_members", ["user_id"])
    op.add_column(
        "outfit_groups",
        sa.Column(
            "schedule_id",
            UUID(as_uuid=True),
            sa.ForeignKey("schedules.id", ondelete="SET NULL", name="fk_outfit_groups_schedule_id"),
            nullable=True,
        ),
    )
    op.add_column("outfit_groups", sa.Column("failed_members", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("outfit_groups", "failed_members")
    op.drop_constraint("fk_outfit_groups_schedule_id", "outfit_groups", type_="foreignkey")
    op.drop_column("outfit_groups", "schedule_id")
    op.drop_index("ix_schedule_members_user_id", table_name="schedule_members")
    op.drop_table("schedule_members")
