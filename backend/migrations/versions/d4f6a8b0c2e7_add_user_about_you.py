"""add users.gender, users.life_stage and users.birth_year

Revision ID: d4f6a8b0c2e7
Revises: c9e1a3b5d7f2
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f6a8b0c2e7"
down_revision: str | None = "c9e1a3b5d7f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # All optional and nothing guessed: existing people keep NULL until they choose.
    op.add_column("users", sa.Column("gender", sa.String(8), nullable=True))
    op.add_column("users", sa.Column("life_stage", sa.String(8), nullable=True))
    op.add_column("users", sa.Column("birth_year", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "birth_year")
    op.drop_column("users", "life_stage")
    op.drop_column("users", "gender")
