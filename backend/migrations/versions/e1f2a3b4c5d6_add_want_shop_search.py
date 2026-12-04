"""add shop search results and the chosen product to wardrobe wants

Revision ID: e1f2a3b4c5d6
Revises: d9e0f1a2b3c4
Create Date: 2026-12-04

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d9e0f1a2b3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("wardrobe_wants", sa.Column("search_status", sa.String(length=16)))
    op.add_column("wardrobe_wants", sa.Column("search_started_at", sa.DateTime(timezone=True)))
    op.add_column("wardrobe_wants", sa.Column("search_results", postgresql.JSONB()))
    op.add_column("wardrobe_wants", sa.Column("product", postgresql.JSONB()))


def downgrade() -> None:
    op.drop_column("wardrobe_wants", "product")
    op.drop_column("wardrobe_wants", "search_results")
    op.drop_column("wardrobe_wants", "search_started_at")
    op.drop_column("wardrobe_wants", "search_status")
