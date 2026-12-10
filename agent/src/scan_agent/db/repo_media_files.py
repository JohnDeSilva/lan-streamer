"""MediaFile version synchronization and missing-file tracking helpers."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from scan_agent.db.models import Episode, MediaFile, Movie, Season, Series

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_SEASON_NUMBER_RE = re.compile(r"(\d+)")


def _derive_season_number(season_name: str) -> int:
    """Derive a numeric season index from a season folder name.

    ``"Specials"`` maps to 0; otherwise the first integer found in the name
    is used, falling back to 1.
    """
    if season_name.lower() == "specials":
        return 0
    match = _SEASON_NUMBER_RE.search(season_name)
    return int(match.group(1)) if match else 1


def _season_name_from_number(season_number: int) -> str:
    """Return the conventional season name for a numeric index."""
    return "Specials" if season_number == 0 else f"Season {season_number}"


def _version_to_media_file(version: dict[str, Any]) -> dict[str, Any]:
    """Map a scanner version dict onto :class:`MediaFile` column values."""
    return {
        "path": version.get("path"),
        "size_bytes": version.get("size_bytes"),
        "duration_seconds": version.get("runtime"),
        "codec": version.get("video_codec"),
        "resolution": version.get("resolution"),
        "container": version.get("video_type"),
    }


def _media_file_to_version(media_file: MediaFile) -> dict[str, Any]:
    """Map a :class:`MediaFile` row back onto a scanner version dict."""
    return {
        "path": media_file.path,
        "size_bytes": media_file.size_bytes,
        "video_type": media_file.container,
        "video_codec": media_file.codec,
        "resolution": media_file.resolution,
        "bit_rate": None,
        "audio_tracks": [],
        "subtitle_tracks": [],
        "runtime": media_file.duration_seconds,
    }


def _sync_media_files(
    connection: Session,
    media_type: str,
    media_id: int,
    versions: list[dict[str, Any]] | None,
) -> int:
    """Replace or update the :class:`MediaFile` rows for one episode/movie.

    Handles deduplication and path re-assignment so that the unique
    constraint on ``media_files.path`` is never violated when files are moved
    or shared across items.
    """
    incoming_versions_by_path: dict[str, dict[str, Any]] = {}
    for version in versions or []:
        version_path = version.get("path")
        if version_path and version_path not in incoming_versions_by_path:
            incoming_versions_by_path[version_path] = version

    existing_for_item = connection.scalars(
        select(MediaFile).where(
            MediaFile.media_type == media_type, MediaFile.media_id == media_id
        )
    ).all()
    for existing_item_file in existing_for_item:
        if existing_item_file.path not in incoming_versions_by_path:
            connection.delete(existing_item_file)

    written_count = 0
    for version_path, version in incoming_versions_by_path.items():
        values = _version_to_media_file(version)

        existing_media_file: MediaFile | None = None
        for session_object in connection.new:
            if (
                isinstance(session_object, MediaFile)
                and session_object.path == version_path
            ):
                existing_media_file = session_object
                break

        if existing_media_file is None:
            existing_media_file = connection.scalars(
                select(MediaFile).where(MediaFile.path == version_path)
            ).first()

        if existing_media_file is not None:
            existing_media_file.media_type = media_type
            existing_media_file.media_id = media_id
            existing_media_file.size_bytes = values["size_bytes"]
            existing_media_file.duration_seconds = values["duration_seconds"]
            existing_media_file.codec = values["codec"]
            existing_media_file.resolution = values["resolution"]
            existing_media_file.container = values["container"]
            existing_media_file.active = True
        else:
            connection.add(
                MediaFile(
                    media_type=media_type,
                    media_id=media_id,
                    path=version_path,
                    size_bytes=values["size_bytes"],
                    duration_seconds=values["duration_seconds"],
                    codec=values["codec"],
                    resolution=values["resolution"],
                    container=values["container"],
                    active=True,
                )
            )
        written_count += 1
    return written_count


def _deactivate_missing_media_files(
    connection: Session, media_type: str, media_id: int
) -> None:
    """Deactivate :class:`MediaFile` rows whose files no longer exist on disk."""
    media_files = connection.scalars(
        select(MediaFile).where(
            MediaFile.media_type == media_type, MediaFile.media_id == media_id
        )
    ).all()
    for media_file in media_files:
        if media_file.path and not Path(media_file.path).exists():
            media_file.active = False
            logger.info("Deactivated missing media file '%s'", media_file.path)


def record_missing_files(
    connection: Session,
    library_identifier: str | int,
    library_dict: dict[str, Any],
) -> int:
    """Mark episodes/movies whose files are gone as missing.

    Walks the scanner output dict; for every episode/movie whose path is
    ``None`` or no longer exists on disk, sets ``is_missing`` (episodes) or
    clears the path (movies) and deactivates stale :class:`MediaFile` rows.

    Returns the number of items marked missing.
    """
    from scan_agent.db.repo_upsert import get_library

    library = get_library(connection, library_identifier)
    if library is None:
        raise ValueError(f"Unknown library identifier: {library_identifier}")
    missing_count = 0
    if library.media_type == "movie":
        for folder_name, movie_data in library_dict.items():
            movie = connection.scalars(
                select(Movie).where(
                    Movie.library_id == library.id, Movie.folder_name == folder_name
                )
            ).first()
            if movie is None:
                continue
            movie_path = movie_data.get("path")
            if movie_path is None or not Path(movie_path).exists():
                movie.path = None
                _deactivate_missing_media_files(connection, "movie", movie.id)
                missing_count += 1
        return missing_count
    for folder_name, series_data in library_dict.items():
        series = connection.scalars(
            select(Series).where(
                Series.library_id == library.id, Series.folder_name == folder_name
            )
        ).first()
        if series is None:
            continue
        for season_name, season_data in series_data.get("seasons", {}).items():
            season_number = _derive_season_number(season_name)
            for episode_data in season_data.get("episodes", []):
                episode_number = episode_data.get("episode_number") or episode_data.get(
                    "tmdb_number"
                )
                if episode_number is None:
                    continue
                episode = connection.scalars(
                    select(Episode)
                    .join(Season)
                    .where(
                        Season.series_id == series.id,
                        Season.season_number == season_number,
                        Episode.episode_number == episode_number,
                    )
                ).first()
                if episode is None:
                    continue
                episode_path = episode_data.get("path")
                if episode_path is None or not Path(episode_path).exists():
                    episode.is_missing = True
                    episode.path = None
                    _deactivate_missing_media_files(connection, "episode", episode.id)
                    missing_count += 1
    return missing_count
