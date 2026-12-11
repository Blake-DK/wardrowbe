"""Matching sets across family members: outfit_groups, and outfits.group_id.

A new table for the set (family, who started it, occasion, day and the brief: formality, a
palette of two or three colours, a style word) and a nullable group_id on outfits. Existing rows
are untouched (group_id stays empty). The downgrade drops both.

Revision ID: 8a3f6c1e9d24
Revises: 5e8b2d4f7a13
Create Date: 2026-12-11 02:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

# revision identifiers, used by Alembic.
revision: str = "8a3f6c1e9d24"
down_revision: str | None = "5e8b2d4f7a13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "outfit_groups",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "family_id",
            UUID(as_uuid=True),
            sa.ForeignKey("families.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("occasion", sa.String(50), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("formality", sa.String(50), nullable=True),
        sa.Column("palette", JSONB(), nullable=True),
        sa.Column("style_word", sa.String(40), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_outfit_groups_family_id", "outfit_groups", ["family_id"])
    op.add_column(
        "outfits",
        sa.Column(
            "group_id",
            UUID(as_uuid=True),
            sa.ForeignKey("outfit_groups.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_outfits_group_id", "outfits", ["group_id"])


def downgrade() -> None:
    op.drop_index("ix_outfits_group_id", table_name="outfits")
    op.drop_column("outfits", "group_id")
    op.drop_index("ix_outfit_groups_family_id", table_name="outfit_groups")
    op.drop_table("outfit_groups")
