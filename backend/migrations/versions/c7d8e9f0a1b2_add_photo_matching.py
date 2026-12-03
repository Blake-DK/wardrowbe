"""add photo matching: undo tracking, review state and search hints

Revision ID: c7d8e9f0a1b2
Revises: a0b1c2d3e4f5
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7d8e9f0a1b2"
down_revision: str | None = "a0b1c2d3e4f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "photo_suggestions", sa.Column("previous_image_hash", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "photo_suggestions",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "photo_search_hints",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("brand", sa.String(length=100), nullable=True),
        sa.Column("shop", sa.String(length=100), nullable=True),
        sa.Column("product_name", sa.String(length=300), nullable=True),
        sa.Column("product_url", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("label_image_path", sa.String(length=500), nullable=True),
        sa.Column("label_thumbnail_path", sa.String(length=500), nullable=True),
        sa.Column("label_medium_path", sa.String(length=500), nullable=True),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["item_id"], ["clothing_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_photo_search_hints_item_id"), "photo_search_hints", ["item_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_photo_search_hints_item_id"), table_name="photo_search_hints")
    op.drop_table("photo_search_hints")
    op.drop_column("photo_suggestions", "reviewed_at")
    op.drop_column("photo_suggestions", "previous_image_hash")
