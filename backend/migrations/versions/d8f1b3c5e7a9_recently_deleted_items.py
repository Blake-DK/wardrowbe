"""Recently deleted: deleting an item keeps it for a while instead of removing it at once.

Two nullable columns, so every existing row stays as it is (not deleted). The partial index
serves the Recently deleted list and the daily purge, which only look at deleted rows.

Revision ID: d8f1b3c5e7a9
Revises: c4e7a9b1d3f5
Create Date: 2026-12-10 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision: str = "d8f1b3c5e7a9"
down_revision: str | None = "c4e7a9b1d3f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clothing_items", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "clothing_items",
        sa.Column(
            "deleted_by_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_clothing_items_deleted_by_id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_clothing_items_deleted",
        "clothing_items",
        ["user_id", "deleted_at"],
        postgresql_where=sa.text("deleted_at IS NOT NULL"),
    )


def downgrade() -> None:
    # Nothing is deleted on the way down: items still in Recently deleted come back into the
    # wardrobe, whole, and can be deleted again by hand.
    op.drop_index("ix_clothing_items_deleted", table_name="clothing_items")
    op.drop_constraint("fk_clothing_items_deleted_by_id", "clothing_items", type_="foreignkey")
    op.drop_column("clothing_items", "deleted_by_id")
    op.drop_column("clothing_items", "deleted_at")
