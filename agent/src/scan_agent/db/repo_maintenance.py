"""Library deletion, renaming, and orphaned-record cleanup operations."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import and_, delete, or_, select

from scan_agent.db.models import (
    Episode,
    Library,
    MediaFile,
    Movie,
    Season,
    Series,
    Subtitle,
    WatchEvent,
)
from scan_agent.db.repo_upsert import get_library

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _delete_polymorphic_children(
    connection: Session,
    episode_identifiers: list[int],
    movie_identifiers: list[int],
) -> tuple[int, int]:
    """Delete MediaFile, Subtitle, and WatchEvent rows for deleted episodes/movies."""
    deleted_media_files = 0
    deleted_subtitles = 0
    for media_type, identifiers in (
        ("episode", episode_identifiers),
        ("movie", movie_identifiers),
    ):
        if not identifiers:
            continue
        media_file_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(MediaFile).where(
                    MediaFile.media_type == media_type,
                    MediaFile.media_id.in_(identifiers),
                )
            ),
        )
        deleted_media_files += int(media_file_result.rowcount or 0)
        subtitle_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(Subtitle).where(
                    Subtitle.media_type == media_type,
                    Subtitle.media_id.in_(identifiers),
                )
            ),
        )
        deleted_subtitles += int(subtitle_result.rowcount or 0)
        connection.execute(
            delete(WatchEvent).where(
                WatchEvent.media_type == media_type,
                WatchEvent.media_id.in_(identifiers),
            )
        )
    return deleted_media_files, deleted_subtitles


def _collect_library_child_identifiers(
    connection: Session, library_identifier: int
) -> tuple[list[int], list[int]]:
    """Return ``(episode_identifiers, movie_identifiers)`` belonging to a library."""
    episode_identifiers = list(
        connection.scalars(
            select(Episode.id)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .where(Series.library_id == library_identifier)
        ).all()
    )
    movie_identifiers = list(
        connection.scalars(
            select(Movie.id).where(Movie.library_id == library_identifier)
        ).all()
    )
    return episode_identifiers, movie_identifiers


def delete_library(connection: Session, library_identifier: str | int) -> bool:
    """Delete a :class:`Library` and all of its cascaded and polymorphic records."""
    library = get_library(connection, library_identifier)
    if library is None:
        return False
    library_name = library.name
    episode_identifiers, movie_identifiers = _collect_library_child_identifiers(
        connection, library.id
    )
    _delete_polymorphic_children(connection, episode_identifiers, movie_identifiers)
    connection.delete(library)
    connection.flush()
    logger.info(
        "Deleted library '%s' from database (%d episodes, %d movies)",
        library_name,
        len(episode_identifiers),
        len(movie_identifiers),
    )
    return True


def rename_library(connection: Session, old_name: str, new_name: str) -> bool:
    """Rename a :class:`Library` row if *old_name* exists and *new_name* is free."""
    if not old_name or not new_name or old_name == new_name:
        return False
    existing_target = connection.scalars(
        select(Library).where(Library.name == new_name)
    ).first()
    if existing_target is not None:
        return False
    library = connection.scalars(
        select(Library).where(Library.name == old_name)
    ).first()
    if library is None:
        return False
    library.name = new_name
    connection.flush()
    logger.info("Renamed library '%s' -> '%s' in database", old_name, new_name)
    return True


def cleanup_orphaned_records(
    connection: Session,
    configured_library_names: set[str],
) -> dict[str, int]:
    """Remove unconfigured libraries, empty series/movies, and orphaned media files."""
    deleted_libraries = 0
    deleted_series = 0
    deleted_movies = 0
    deleted_media_files = 0
    deleted_subtitles = 0

    all_libraries = list(connection.scalars(select(Library)).all())
    for library in all_libraries:
        if library.name not in configured_library_names:
            episode_identifiers, movie_identifiers = _collect_library_child_identifiers(
                connection, library.id
            )
            media_delta, subtitle_delta = _delete_polymorphic_children(
                connection, episode_identifiers, movie_identifiers
            )
            deleted_media_files += media_delta
            deleted_subtitles += subtitle_delta
            connection.delete(library)
            deleted_libraries += 1
            logger.info("Removed unconfigured library '%s' from database", library.name)
    connection.flush()

    empty_series = list(
        connection.scalars(
            select(Series).where(
                ~Series.seasons.any(
                    Season.episodes.any(
                        or_(
                            and_(Episode.path.isnot(None), Episode.path != ""),
                            Episode.media_files.any(),
                        )
                    )
                )
            )
        ).all()
    )
    for series in empty_series:
        episode_identifiers = list(
            connection.scalars(
                select(Episode.id)
                .join(Season, Episode.season_id == Season.id)
                .where(Season.series_id == series.id)
            ).all()
        )
        media_delta, subtitle_delta = _delete_polymorphic_children(
            connection, episode_identifiers, []
        )
        deleted_media_files += media_delta
        deleted_subtitles += subtitle_delta
        connection.delete(series)
        deleted_series += 1

    empty_movies = list(
        connection.scalars(
            select(Movie).where(
                or_(Movie.path.is_(None), Movie.path == ""),
                ~Movie.media_files.any(),
            )
        ).all()
    )
    for movie in empty_movies:
        media_delta, subtitle_delta = _delete_polymorphic_children(
            connection, [], [movie.id]
        )
        deleted_media_files += media_delta
        deleted_subtitles += subtitle_delta
        connection.delete(movie)
        deleted_movies += 1

    connection.flush()

    valid_episode_ids = select(Episode.id)
    valid_movie_ids = select(Movie.id)
    for model_class, counter_key in ((MediaFile, "media"), (Subtitle, "sub")):
        orphan_episode_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(model_class).where(
                    model_class.media_type == "episode",
                    ~model_class.media_id.in_(valid_episode_ids),
                )
            ),
        )
        orphan_movie_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(model_class).where(
                    model_class.media_type == "movie",
                    ~model_class.media_id.in_(valid_movie_ids),
                )
            ),
        )
        total_orphans = int(orphan_episode_result.rowcount or 0) + int(
            orphan_movie_result.rowcount or 0
        )
        if counter_key == "media":
            deleted_media_files += total_orphans
        else:
            deleted_subtitles += total_orphans

    connection.flush()
    summary = {
        "deleted_libraries": deleted_libraries,
        "deleted_series": deleted_series,
        "deleted_movies": deleted_movies,
        "deleted_media_files": deleted_media_files,
        "deleted_subtitles": deleted_subtitles,
    }
    logger.info("Database orphan cleanup summary: %s", json.dumps(summary))
    return summary
