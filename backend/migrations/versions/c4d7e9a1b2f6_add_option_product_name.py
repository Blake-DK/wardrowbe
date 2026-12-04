"""add a product name to each found photo, for photos offered as options to choose between

Revision ID: c4d7e9a1b2f6
Revises: e1f2a3b4c5d6
Create Date: 2026-12-04

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d7e9a1b2f6"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("photo_suggestion_images", sa.Column("product_name", sa.String(length=300)))


def downgrade() -> None:
    op.drop_column("photo_suggestion_images", "product_name")
