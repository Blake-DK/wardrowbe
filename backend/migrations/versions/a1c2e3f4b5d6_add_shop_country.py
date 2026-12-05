"""add the country the Shopping list shops in to user preferences

Revision ID: a1c2e3f4b5d6
Revises: c4d7e9a1b2f6
Create Date: 2026-12-05

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c2e3f4b5d6"
down_revision: str | None = "c4d7e9a1b2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column("shop_country", sa.String(length=2)))


def downgrade() -> None:
    op.drop_column("user_preferences", "shop_country")
