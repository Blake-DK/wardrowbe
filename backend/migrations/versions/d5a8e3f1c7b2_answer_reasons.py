"""Accept or Dismiss with a reason: why the person answered an outfit the way they did.

Three nullable columns on user_feedback, nothing filled in, so every existing row stays valid
(no reason given). The downgrade drops only these columns.

- reason_code: a code from the short list (see app/utils/answer_reasons.py)
- reason_note: the person's own words, optional
- reason_item_id: the item they did not like, for dont_like_item; empties if the item row goes

Revision ID: d5a8e3f1c7b2
Revises: c1d4e7a2b9f6
Create Date: 2026-12-12 01:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision: str = "d5a8e3f1c7b2"
down_revision: str | None = "c1d4e7a2b9f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_feedback", sa.Column("reason_code", sa.String(30), nullable=True))
    op.add_column("user_feedback", sa.Column("reason_note", sa.Text(), nullable=True))
    op.add_column(
        "user_feedback",
        sa.Column(
            "reason_item_id",
            UUID(as_uuid=True),
            sa.ForeignKey(
                "clothing_items.id",
                ondelete="SET NULL",
                name="fk_user_feedback_reason_item_id",
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_constraint("fk_user_feedback_reason_item_id", "user_feedback", type_="foreignkey")
    op.drop_column("user_feedback", "reason_item_id")
    op.drop_column("user_feedback", "reason_note")
    op.drop_column("user_feedback", "reason_code")
