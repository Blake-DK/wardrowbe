"""Switch person: record who really acted when a family member switched to the owner.

One nullable column per table, a foreign key to users that empties when that person's account
goes. Null means the owner did it themself, so every existing row stays valid and nothing is
filled in. The downgrade drops only these columns.

- outfits.answered_by_id: who accepted, dismissed or skipped the outfit
- user_feedback.given_by_id: who gave the rating, comment or wear
- family_outfit_ratings.given_by_id: who rated someone's outfit in the family feed
- item_history.logged_by_id, wash_history.logged_by_id: who logged a wear or a wash
- outfit_wears.logged_by_id: who logged a wear of a saved look

Revision ID: c1d4e7a2b9f6
Revises: 8a3f6c1e9d24
Create Date: 2026-12-11 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision: str = "c1d4e7a2b9f6"
down_revision: str | None = "8a3f6c1e9d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("outfits", "answered_by_id"),
    ("user_feedback", "given_by_id"),
    ("family_outfit_ratings", "given_by_id"),
    ("item_history", "logged_by_id"),
    ("wash_history", "logged_by_id"),
    ("outfit_wears", "logged_by_id"),
)


def upgrade() -> None:
    for table, column in COLUMNS:
        op.add_column(
            table,
            sa.Column(
                column,
                UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{table}_{column}"),
                nullable=True,
            ),
        )


def downgrade() -> None:
    for table, column in reversed(COLUMNS):
        op.drop_constraint(f"fk_{table}_{column}", table, type_="foreignkey")
        op.drop_column(table, column)
