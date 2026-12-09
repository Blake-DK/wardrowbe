"""add clothing_items.quantity

Revision ID: b8d0f2a4c6e1
Revises: a7c9e1f3b5d2
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8d0f2a4c6e1"
down_revision: str | None = "a7c9e1f3b5d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clothing_items",
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_check_constraint(
        "ck_clothing_items_quantity", "clothing_items", "quantity BETWEEN 1 AND 99"
    )


def downgrade() -> None:
    op.drop_constraint("ck_clothing_items_quantity", "clothing_items", type_="check")
    op.drop_column("clothing_items", "quantity")
