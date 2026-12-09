"""add outfits.vibe

Revision ID: a7c9e1f3b5d2
Revises: d5a1c8e2f4b7
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c9e1f3b5d2"
down_revision: str | None = "d5a1c8e2f4b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("outfits", sa.Column("vibe", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("outfits", "vibe")
