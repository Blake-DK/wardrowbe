"""add try_on_photos and garment_try_ons

Revision ID: e2f4a6c8b0d1
Revises: d5a1c8e2f4b7
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e2f4a6c8b0d1"
down_revision: str | None = "d5a1c8e2f4b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUS = postgresql.ENUM(
    "pending", "processing", "completed", "failed", name="garment_try_on_status", create_type=False
)


def upgrade() -> None:
    op.create_table(
        "try_on_photos",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("image_path", sa.String(500), nullable=False),
        sa.Column("medium_path", sa.String(500)),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    STATUS.create(op.get_bind(), checkfirst=True)
    op.create_table(
        "garment_try_ons",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clothing_items.id", ondelete="SET NULL"),
        ),
        sa.Column("garment_path", sa.String(500)),
        sa.Column("category", sa.String(10), nullable=False),
        sa.Column("arms", sa.String(10), nullable=False),
        sa.Column("status", STATUS, nullable=False),
        sa.Column("error_code", sa.String(50)),
        sa.Column("result_path", sa.String(500)),
        sa.Column("result_medium_path", sa.String(500)),
        sa.Column("duration_seconds", sa.Float()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_garment_try_ons_user_id", "garment_try_ons", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_garment_try_ons_user_id", table_name="garment_try_ons")
    op.drop_table("garment_try_ons")
    STATUS.drop(op.get_bind(), checkfirst=True)
    op.drop_table("try_on_photos")
