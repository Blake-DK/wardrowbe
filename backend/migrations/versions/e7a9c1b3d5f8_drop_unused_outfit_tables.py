"""Drop outfit_performances and outfits.viewed_at, which nothing reads or writes.

Pair learning and the style profile work from feedback directly, so outfit_performances has not
been written since; nothing ever wrote outfits.viewed_at. Both were empty on live when this was
written. The downgrade puts back the empty table and column.

Revision ID: e7a9c1b3d5f8
Revises: c5e8a1d3f7b2
Create Date: 2026-12-11 13:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

# revision identifiers, used by Alembic.
revision: str = "e7a9c1b3d5f8"
down_revision: str | None = "c5e8a1d3f7b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("outfit_performances")
    op.drop_column("outfits", "viewed_at")


def downgrade() -> None:
    op.add_column("outfits", sa.Column("viewed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "outfit_performances",
        sa.Column(
            "outfit_id",
            UUID(as_uuid=True),
            sa.ForeignKey("outfits.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("performance_score", sa.Numeric(5, 4), nullable=False, server_default="0"),
        sa.Column("acceptance_score", sa.Numeric(5, 4), nullable=True),
        sa.Column("rating_score", sa.Numeric(5, 4), nullable=True),
        sa.Column("wear_score", sa.Numeric(5, 4), nullable=True),
        sa.Column("occasion", sa.String(50), nullable=False),
        sa.Column("weather_temp", sa.Integer, nullable=True),
        sa.Column("weather_condition", sa.String(50), nullable=True),
        sa.Column("item_composition", JSONB, nullable=False, server_default="{}"),
        sa.Column("color_composition", JSONB, nullable=False, server_default="{}"),
        sa.Column("was_modified", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("modification_notes", sa.Text, nullable=True),
        sa.Column(
            "computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_outfit_performances_user_id", "outfit_performances", ["user_id"])
    op.create_index(
        "ix_outfit_performances_occasion", "outfit_performances", ["user_id", "occasion"]
    )
