"""add photo suggestion images

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f8a9b0c1d2e3"
down_revision: str | None = "e7f8a9b0c1d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "photo_suggestion_images",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("suggestion_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("image_path", sa.String(length=500), nullable=False),
        sa.Column("thumbnail_path", sa.String(length=500), nullable=True),
        sa.Column("medium_path", sa.String(length=500), nullable=True),
        sa.Column("image_hash", sa.String(length=16), nullable=True),
        sa.Column("view", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["suggestion_id"], ["photo_suggestions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_photo_suggestion_images_suggestion_id"),
        "photo_suggestion_images",
        ["suggestion_id"],
        unique=False,
    )
    # A pending suggestion from before this migration holds its one photo in its own columns:
    # copy it in as the suggestion's only photo, shown as the front.
    op.execute(
        """
        INSERT INTO photo_suggestion_images
            (id, suggestion_id, image_path, thumbnail_path, medium_path, image_hash, view,
             source_url, position)
        SELECT gen_random_uuid(), id, image_path, thumbnail_path, medium_path, image_hash,
               'front', source_url, 0
        FROM photo_suggestions
        WHERE status = 'pending' AND image_path IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_photo_suggestion_images_suggestion_id"), table_name="photo_suggestion_images"
    )
    op.drop_table("photo_suggestion_images")
