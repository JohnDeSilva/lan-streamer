"""Subtitle persistence and query operations."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from scan_agent.db.models import Subtitle
from scan_agent.db.serializers import subtitle_to_dict

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def list_subtitles(
    connection: Session, media_type: str, media_identifier: int
) -> list[dict[str, Any]]:
    """Return stored subtitle entries for an episode or movie."""
    statement = (
        select(Subtitle)
        .where(
            Subtitle.media_type == media_type,
            Subtitle.media_id == media_identifier,
        )
        .order_by(Subtitle.language)
    )
    return [
        subtitle_to_dict(subtitle) for subtitle in connection.scalars(statement).all()
    ]


def add_subtitle(
    connection: Session,
    media_type: str,
    media_identifier: int,
    file_path: str,
    language: str,
    provider: str,
    forced: bool = False,
    default: bool = False,
) -> dict[str, Any]:
    """Persist a subtitle row and log the database write."""
    subtitle = Subtitle(
        media_type=media_type,
        media_id=media_identifier,
        path=file_path,
        language=language,
        provider=provider,
        forced=forced,
        default=default,
    )
    connection.add(subtitle)
    connection.flush()
    logger.info(
        "Added subtitle row media_type=%s media_id=%s path=%s language=%s",
        media_type,
        media_identifier,
        file_path,
        language,
    )
    return subtitle_to_dict(subtitle)
