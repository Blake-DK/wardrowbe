"""Cold and hot temperatures from each person's location unless they set their own.

The two columns were already nullable; their server defaults (10 and 25) go, so a new row leaves
them empty, which now means "work them out from the person's location". Rows still holding exactly
the old default pair (10 and 25) are taken as never set and emptied too; any other pair was
chosen by the person and stays. The downgrade puts the defaults back and fills empty rows with
them, so nothing is lost either way.

Revision ID: e2a4c6b8d0f1
Revises: d8f1b3c5e7a9
Create Date: 2026-12-10 19:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e2a4c6b8d0f1"
down_revision: str | None = "d8f1b3c5e7a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_COLD, OLD_HOT = 10, 25


def upgrade() -> None:
    op.alter_column("user_preferences", "cold_threshold", server_default=None)
    op.alter_column("user_preferences", "hot_threshold", server_default=None)
    op.execute(
        sa.text(
            "UPDATE user_preferences SET cold_threshold = NULL, hot_threshold = NULL "
            "WHERE cold_threshold = :cold AND hot_threshold = :hot"
        ).bindparams(cold=OLD_COLD, hot=OLD_HOT)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE user_preferences SET cold_threshold = COALESCE(cold_threshold, :cold), "
            "hot_threshold = COALESCE(hot_threshold, :hot)"
        ).bindparams(cold=OLD_COLD, hot=OLD_HOT)
    )
    op.alter_column("user_preferences", "cold_threshold", server_default=str(OLD_COLD))
    op.alter_column("user_preferences", "hot_threshold", server_default=str(OLD_HOT))
