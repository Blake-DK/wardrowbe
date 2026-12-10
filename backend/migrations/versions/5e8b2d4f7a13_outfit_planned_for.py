"""The day a saved look is planned for, in the Week view.

A nullable date on outfits: empty on every existing row, set when a saved look is put on a day.
Suggestions keep using scheduled_for for their day. The downgrade drops the column; the looks
themselves are untouched.

Revision ID: 5e8b2d4f7a13
Revises: c41d7e9a2b86
Create Date: 2026-12-11 01:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5e8b2d4f7a13"
down_revision: str | None = "c41d7e9a2b86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("outfits", sa.Column("planned_for", sa.Date(), nullable=True))
    op.create_index("ix_outfits_planned_for", "outfits", ["planned_for"])


def downgrade() -> None:
    op.drop_index("ix_outfits_planned_for", table_name="outfits")
    op.drop_column("outfits", "planned_for")
