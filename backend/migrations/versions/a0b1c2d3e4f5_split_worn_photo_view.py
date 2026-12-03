"""split the worn photo view into worn_front and worn_back

Revision ID: a0b1c2d3e4f5
Revises: f8a9b0c1d2e3
Create Date: 2026-12-03

"""

from collections.abc import Sequence

from alembic import op

revision: str = "a0b1c2d3e4f5"
down_revision: str | None = "f8a9b0c1d2e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # "worn" covered a person wearing the item from any side; most such shop photos show the
    # front, so that is what an existing one becomes.
    op.execute("UPDATE photo_suggestion_images SET view = 'worn_front' WHERE view = 'worn'")


def downgrade() -> None:
    op.execute(
        "UPDATE photo_suggestion_images SET view = 'worn' WHERE view IN ('worn_front', 'worn_back')"
    )
