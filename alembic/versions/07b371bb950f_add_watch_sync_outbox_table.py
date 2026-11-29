"""add_watch_sync_outbox_table

Revision ID: 07b371bb950f
Revises: 75eb11852329
Create Date: 2026-11-29 09:35:33.959104

"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

import lan_streamer.db.models

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "07b371bb950f"
down_revision: str | Sequence[str] | None = "75eb11852329"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "watch_sync_outbox",
        sa.Column("id", lan_streamer.db.models.UUIDBLOB(), nullable=False),
        sa.Column("agent_url", sa.String(), nullable=False),
        sa.Column("media_type", sa.String(), nullable=False),
        sa.Column("remote_path", sa.String(), nullable=False),
        sa.Column("local_path", sa.String(), nullable=True),
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("watched", sa.Boolean(), nullable=True),
        sa.Column("position_seconds", sa.Float(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.Float(), nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "agent_url", "remote_path", name="uq_watch_sync_outbox_agent_path"
        ),
    )
    op.create_index(
        op.f("ix_watch_sync_outbox_agent_url"),
        "watch_sync_outbox",
        ["agent_url"],
        unique=False,
    )
    op.create_index(
        "ix_watch_sync_outbox_due",
        "watch_sync_outbox",
        ["agent_url", "next_retry_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_watch_sync_outbox_due", table_name="watch_sync_outbox")
    op.drop_index(
        op.f("ix_watch_sync_outbox_agent_url"), table_name="watch_sync_outbox"
    )
    op.drop_table("watch_sync_outbox")
