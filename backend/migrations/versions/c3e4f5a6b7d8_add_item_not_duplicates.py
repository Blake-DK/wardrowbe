"""add item_not_duplicates

Revision ID: c3e4f5a6b7d8
Revises: b2d3f4a5c6e7
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c3e4f5a6b7d8"
down_revision: str | None = "b2d3f4a5c6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "item_not_duplicates",
        sa.Column(
            "item_a_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clothing_items.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "item_b_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clothing_items.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("item_a_id < item_b_id", name="ck_item_not_duplicates_order"),
    )
    # Lookups by either item, e.g. the cascade when the second item of a pair is deleted.
    op.create_index("ix_item_not_duplicates_item_b_id", "item_not_duplicates", ["item_b_id"])


def downgrade() -> None:
    op.drop_index("ix_item_not_duplicates_item_b_id", table_name="item_not_duplicates")
    op.drop_table("item_not_duplicates")
