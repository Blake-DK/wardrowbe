"""Whole-outfit try-on: one row per outfit try-on, with its progress and the last good image.

A new table only; nothing existing changes. The downgrade drops it. Image files a row points
to stay on disk after a downgrade (they live under each owner's try-on folder).

Revision ID: b4d7f2a8c6e1
Revises: a9c4e2f7b1d3
Create Date: 2026-12-12 04:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision: str = "b4d7f2a8c6e1"
down_revision: str | None = "a9c4e2f7b1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "outfit_try_ons",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "outfit_id",
            UUID(as_uuid=True),
            sa.ForeignKey("outfits.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("garments", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_item_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "failed_item_id",
            UUID(as_uuid=True),
            sa.ForeignKey("clothing_items.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("error_code", sa.String(50), nullable=True),
        sa.Column("result_path", sa.String(500), nullable=True),
        sa.Column("result_medium_path", sa.String(500), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_outfit_try_ons_user_id", "outfit_try_ons", ["user_id"])
    op.create_index("ix_outfit_try_ons_outfit_id", "outfit_try_ons", ["outfit_id"])


def downgrade() -> None:
    op.drop_index("ix_outfit_try_ons_outfit_id", table_name="outfit_try_ons")
    op.drop_index("ix_outfit_try_ons_user_id", table_name="outfit_try_ons")
    op.drop_table("outfit_try_ons")
