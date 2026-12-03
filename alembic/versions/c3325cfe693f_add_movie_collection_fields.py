"""add_movie_collection_fields

Revision ID: c3325cfe693f
Revises: 07b371bb950f
Create Date: 2026-12-03 10:48:34.094343

"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "c3325cfe693f"
down_revision: str | Sequence[str] | None = "07b371bb950f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "movies", sa.Column("collection_identifier", sa.Integer(), nullable=True)
    )
    op.add_column("movies", sa.Column("collection_name", sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("movies", "collection_name")
    op.drop_column("movies", "collection_identifier")
