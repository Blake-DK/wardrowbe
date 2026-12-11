"""Try on several picked items at once: an outfit try-on row without an outfit.

outfit_try_ons.outfit_id becomes nullable and item_ids (the picked items, in the order picked)
is added. Existing rows keep their outfit and get no item_ids. The downgrade deletes the rows
that have no outfit (their image files stay on disk, under each owner's try-on folder), then
drops item_ids and makes outfit_id required again.

Revision ID: c5e8a1d3f7b2
Revises: b4d7f2a8c6e1
Create Date: 2026-12-11 10:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, UUID

# revision identifiers, used by Alembic.
revision: str = "c5e8a1d3f7b2"
down_revision: str | None = "b4d7f2a8c6e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("outfit_try_ons", sa.Column("item_ids", ARRAY(UUID(as_uuid=True)), nullable=True))
    op.alter_column("outfit_try_ons", "outfit_id", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM outfit_try_ons WHERE outfit_id IS NULL")
    op.alter_column("outfit_try_ons", "outfit_id", nullable=False)
    op.drop_column("outfit_try_ons", "item_ids")
