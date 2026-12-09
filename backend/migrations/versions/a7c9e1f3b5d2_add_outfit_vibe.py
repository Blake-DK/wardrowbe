"""add outfits.vibe

Revision ID: a7c9e1f3b5d2
Revises: e2f4a6c8b0d1
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c9e1f3b5d2"
down_revision: str | None = "e2f4a6c8b0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("outfits", sa.Column("vibe", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("outfits", "vibe")
