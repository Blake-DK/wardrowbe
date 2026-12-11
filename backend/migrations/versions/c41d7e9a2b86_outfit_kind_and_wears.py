"""What each outfit is (kind), and a table of the days a saved look was worn.

`outfits.kind` is nullable and filled here from today's rules: a row that replaces another is a
replacement; AI, pairing and externally authored rows are suggestions; a hand-built row with a
date and a logged wear is worn; any other hand-built row is saved. `outfit_wears` is new and
starts empty: "Wear today" writes there from now on instead of copying the look, and the copies
made before stay as they are. The downgrade drops both; the wears logged on items stay.

Revision ID: c41d7e9a2b86
Revises: e2a4c6b8d0f1
Create Date: 2026-12-10 23:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision: str = "c41d7e9a2b86"
down_revision: str | None = "e2a4c6b8d0f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FILL_KIND = """
UPDATE outfits AS o SET kind = CASE
    WHEN o.replaces_outfit_id IS NOT NULL THEN 'replacement'
    WHEN o.source <> 'manual' THEN 'suggestion'
    WHEN o.scheduled_for IS NOT NULL AND EXISTS (
        SELECT 1 FROM user_feedback f
        WHERE f.outfit_id = o.id AND f.worn_at IS NOT NULL
          AND f.actually_worn IS DISTINCT FROM false
    ) THEN 'worn'
    ELSE 'saved'
END
"""


def upgrade() -> None:
    op.add_column("outfits", sa.Column("kind", sa.String(20), nullable=True))
    op.execute(FILL_KIND)
    op.create_table(
        "outfit_wears",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "outfit_id",
            UUID(as_uuid=True),
            sa.ForeignKey("outfits.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("worn_on", sa.Date(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_outfit_wears_outfit_id", "outfit_wears", ["outfit_id"])


def downgrade() -> None:
    op.drop_index("ix_outfit_wears_outfit_id", table_name="outfit_wears")
    op.drop_table("outfit_wears")
    op.drop_column("outfits", "kind")
