"""add_custom_collections_tables

Revision ID: 6185cb090874
Revises: c3325cfe693f
Create Date: 2026-12-03 11:42:44.027373

"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

import lan_streamer.db.models

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "6185cb090874"
down_revision: str | Sequence[str] | None = "c3325cfe693f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "custom_collections",
        sa.Column("id", lan_streamer.db.models.UUIDBLOB(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("overview", sa.String(), nullable=True),
        sa.Column("poster_path", sa.String(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "custom_collection_items",
        sa.Column("id", lan_streamer.db.models.UUIDBLOB(), nullable=False),
        sa.Column("collection_id", lan_streamer.db.models.UUIDBLOB(), nullable=False),
        sa.Column("movie_id", lan_streamer.db.models.UUIDBLOB(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["collection_id"], ["custom_collections.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["movie_id"], ["movies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "collection_id", "movie_id", name="uq_custom_collection_item"
        ),
    )
    op.create_index(
        op.f("ix_custom_collection_items_collection_id"),
        "custom_collection_items",
        ["collection_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custom_collection_items_movie_id"),
        "custom_collection_items",
        ["movie_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f("ix_custom_collection_items_movie_id"),
        table_name="custom_collection_items",
    )
    op.drop_index(
        op.f("ix_custom_collection_items_collection_id"),
        table_name="custom_collection_items",
    )
    op.drop_table("custom_collection_items")
    op.drop_table("custom_collections")
