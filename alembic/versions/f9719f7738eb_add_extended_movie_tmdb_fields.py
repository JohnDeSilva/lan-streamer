"""add_extended_movie_tmdb_fields

Revision ID: f9719f7738eb
Revises: 6185cb090874
Create Date: 2026-12-03 11:58:48.000000

"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "f9719f7738eb"
down_revision: str | Sequence[str] | None = "6185cb090874"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("movies", sa.Column("imdb_identifier", sa.String(), nullable=True))
    op.add_column("movies", sa.Column("origin_country", sa.String(), nullable=True))
    op.add_column("movies", sa.Column("status", sa.String(), nullable=True))
    op.add_column("movies", sa.Column("budget", sa.Integer(), nullable=True))
    op.add_column("movies", sa.Column("revenue", sa.Integer(), nullable=True))
    op.add_column("movies", sa.Column("content_rating", sa.String(), nullable=True))
    op.add_column(
        "movies", sa.Column("recommendations_json", sa.String(), nullable=True)
    )
    op.add_column(
        "movies", sa.Column("similar_movies_json", sa.String(), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("movies", "similar_movies_json")
    op.drop_column("movies", "recommendations_json")
    op.drop_column("movies", "content_rating")
    op.drop_column("movies", "revenue")
    op.drop_column("movies", "budget")
    op.drop_column("movies", "status")
    op.drop_column("movies", "origin_country")
    op.drop_column("movies", "imdb_identifier")
