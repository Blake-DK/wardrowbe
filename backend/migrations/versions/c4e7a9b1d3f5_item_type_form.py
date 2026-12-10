"""Store every item type lower case with hyphens.

A few items were saved as "tank top" next to "tank-top", so the type lists and spending showed
the same type twice and the outfit rules missed them. The model now normalises the type on every
write; this brings the existing rows into that form. There is no way back to the old spellings.

Revision ID: c4e7a9b1d3f5
Revises: b3d9f1a2c4e6
Create Date: 2026-12-10 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e7a9b1d3f5"
down_revision: str | None = "b3d9f1a2c4e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        r"""
        UPDATE clothing_items
        SET type = trim(both '-' from regexp_replace(lower(trim(type)), '[\s_-]+', '-', 'g'))
        WHERE type <> trim(both '-' from regexp_replace(lower(trim(type)), '[\s_-]+', '-', 'g'))
        """
    )


def downgrade() -> None:
    pass
