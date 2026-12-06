"""Repository: convert scanner dictionary output into agent ORM rows.

The scanner produces plain dictionaries (the ``LibraryDict`` shape: keys are
series/movie folder names, values carry ``metadata``, ``seasons``,
``episodes``, ``versions``, ``path``, …). These functions upsert that shape
into the agent database, preserving every ``versions`` entry as a separate
:class:`MediaFile` row (AGENTS.md section 7 invariant), and convert rows back
into the same dictionary shape for the scanner's ``existing_library`` input.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session, joinedload, selectinload

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult

from scan_agent.db.models import (
    CustomCollection,
    CustomCollectionItem,
    Episode,
    Library,
    MediaCast,
    MediaFile,
    Movie,
    Person,
    ScanJob,
    Season,
    Series,
    Subtitle,
    WatchEvent,
)
from scan_agent.db.serializers import (
    episode_to_dict,
    movie_to_dict,
    scan_job_to_dict,
    series_to_dict,
    subtitle_to_dict,
    watch_event_to_dict,
)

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

    # Remove any existing media files for this media item whose path is no longer present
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

        # Check if a MediaFile with this path already exists in session.new or DB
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


def _apply_episode_fields(
    connection: Session,
    episode: Episode,
    episode_data: dict[str, Any],
    resolved_episode_number: int | None = None,
) -> int:
    """Copy scanner episode fields onto an :class:`Episode` row."""
    episode_path = episode_data.get("path")
    if resolved_episode_number is not None:
        episode.episode_number = resolved_episode_number
    elif episode.episode_number is None:
        episode.episode_number = episode_data.get("episode_number") or episode_data.get(
            "tmdb_number"
        )
    episode.tmdb_number = episode_data.get("tmdb_number")
    target_name = episode_data.get("tmdb_name") or episode_data.get("name")
    if target_name:
        episode.name = target_name
    if episode_data.get("overview") is not None:
        episode.overview = episode_data.get("overview")

    if episode_path:
        episode.path = episode_path
        episode.is_missing = not Path(episode_path).exists()
    elif not episode.path:
        episode.path = None
        episode.is_missing = True
    else:
        episode.is_missing = not Path(episode.path).exists()

    runtime = episode_data.get("runtime") or episode_data.get("file_runtime")
    if runtime:
        episode.runtime_seconds = runtime
    if episode_data.get("air_date"):
        episode.air_date = episode_data.get("air_date")

    if "tmdb_episode_identifier" in episode_data:
        episode.tmdb_episode_identifier = episode_data.get("tmdb_episode_identifier")
    if episode_data.get("myanimelist_anime_id") is not None:
        episode.myanimelist_anime_id = episode_data.get("myanimelist_anime_id")
    if episode_data.get("myanimelist_episode_number") is not None:
        episode.myanimelist_episode_number = episode_data.get(
            "myanimelist_episode_number"
        )
    if episode_data.get("jellyfin_id") is not None:
        episode.jellyfin_id = str(episode_data.get("jellyfin_id"))

    if "watched" in episode_data:
        new_watched = bool(episode_data.get("watched"))
        if episode.watched != new_watched:
            logger.info(
                "Upsert changing episode watched status: id=%s path=%s %s -> %s (last_played_at=%s)",
                episode.id,
                episode.path,
                episode.watched,
                new_watched,
                episode_data.get("last_played_at"),
            )
        episode.watched = new_watched
    if "last_played_at" in episode_data:
        episode.last_played_at = episode_data.get("last_played_at")
    if "last_played_position" in episode_data:
        episode.resume_position_seconds = episode_data.get("last_played_position")

    versions = episode_data.get("versions")
    if not versions:
        if not episode.media_files and episode_path:
            versions = [{"path": episode_path}]
        elif versions is None or episode_path:
            # Multiple video files may map to this episode. Without a non-empty
            # versions list, preserve the existing media files rather than
            # collapsing or clearing them when the episode still has a path.
            return len(episode.media_files)
    return _sync_media_files(connection, "episode", episode.id, versions)


def _upsert_episodes(
    connection: Session,
    season: Season,
    episodes_data: list[dict[str, Any]],
) -> tuple[int, int]:
    """Upsert all episodes of a season, removing stale rows.

    Returns ``(episode_count, media_file_count)``.
    """
    existing_by_id: dict[int, Episode] = {
        episode.id: episode for episode in season.episodes
    }
    existing_by_path: dict[str, Episode] = {}
    existing_by_number: dict[int, Episode] = {}
    used_numbers: set[int] = set()

    for episode in season.episodes:
        if episode.path:
            existing_by_path[episode.path] = episode
        for media_file in episode.media_files:
            if media_file.path:
                existing_by_path[media_file.path] = episode
        if episode.episode_number is not None and episode.episode_number > 0:
            existing_by_number[episode.episode_number] = episode
            used_numbers.add(episode.episode_number)

    processed_episode_ids: set[int] = set()
    media_file_count = 0

    for episode_data in episodes_data:
        desired_number = episode_data.get("episode_number") or episode_data.get(
            "tmdb_number"
        )
        path = episode_data.get("path")

        candidate: Episode | None = None
        if path and path in existing_by_path:
            candidate = existing_by_path[path]
        elif (
            desired_number is not None
            and desired_number > 0
            and desired_number in existing_by_number
        ):
            candidate = existing_by_number[desired_number]

        if candidate is None:
            resolved_number = desired_number
            if (
                resolved_number is None
                or resolved_number <= 0
                or resolved_number in used_numbers
            ):
                next_num = 1
                while next_num in used_numbers:
                    next_num += 1
                resolved_number = next_num

            candidate = Episode(season_id=season.id, episode_number=resolved_number)
            connection.add(candidate)
            connection.flush()
            season.episodes.append(candidate)
            existing_by_id[candidate.id] = candidate
        else:
            current_number = candidate.episode_number
            if (
                desired_number is not None
                and desired_number > 0
                and (
                    desired_number == current_number
                    or desired_number not in used_numbers
                )
            ):
                resolved_number = desired_number
                if (
                    current_number is not None
                    and current_number > 0
                    and current_number != resolved_number
                ):
                    used_numbers.discard(current_number)
                    if existing_by_number.get(current_number) is candidate:
                        existing_by_number.pop(current_number, None)
            elif current_number is not None and current_number > 0:
                resolved_number = current_number
            else:
                next_num = 1
                while next_num in used_numbers:
                    next_num += 1
                resolved_number = next_num

        if resolved_number is not None and resolved_number > 0:
            used_numbers.add(resolved_number)
            existing_by_number[resolved_number] = candidate
        if path:
            existing_by_path[path] = candidate

        processed_episode_ids.add(candidate.id)
        media_file_count += _apply_episode_fields(
            connection,
            candidate,
            episode_data,
            resolved_episode_number=resolved_number,
        )

    stale_episodes = [
        episode
        for episode_identifier, episode in existing_by_id.items()
        if episode_identifier not in processed_episode_ids
    ]
    for stale_episode in stale_episodes:
        connection.execute(
            delete(MediaFile).where(
                MediaFile.media_type == "episode",
                MediaFile.media_id == stale_episode.id,
            )
        )
        connection.delete(stale_episode)
        logger.info(
            "Removing stale episode %s from season %s",
            stale_episode.episode_number,
            season.season_number,
        )
    return len(episodes_data), media_file_count


def _merge_season_episodes(
    existing_episodes: list[dict[str, Any]],
    incoming_episodes: list[dict[str, Any]],
    preserve_watched: bool = False,
) -> list[dict[str, Any]]:
    """Merge episodes from multiple representations of the same season number."""
    merged_episodes: list[dict[str, Any]] = []
    episodes_by_number: dict[int, dict[str, Any]] = {}
    episodes_by_path: dict[str, dict[str, Any]] = {}

    def _add_or_merge(episode_item: dict[str, Any]) -> None:
        item_copy = dict(episode_item)
        number = item_copy.get("episode_number") or item_copy.get("tmdb_number")
        path = item_copy.get("path")
        target: dict[str, Any] | None = None

        if number is not None and number > 0 and number in episodes_by_number:
            target = episodes_by_number[number]
        elif path and path in episodes_by_path:
            target = episodes_by_path[path]

        if target is not None:
            target_last_played = target.get("last_played_at") or 0
            incoming_last_played = item_copy.get("last_played_at") or 0
            for key, val in item_copy.items():
                if val is None:
                    continue
                if preserve_watched and key == "watched":
                    if val or incoming_last_played > target_last_played:
                        target["watched"] = val
                elif preserve_watched and key in (
                    "last_played_at",
                    "last_played_position",
                ):
                    if (
                        target.get(key) is None
                        or incoming_last_played >= target_last_played
                    ):
                        target[key] = val
                elif target.get(key) is None or key in (
                    "watched",
                    "last_played_at",
                    "last_played_position",
                ):
                    target[key] = val
            existing_versions = target.get("versions") or []
            incoming_versions = item_copy.get("versions") or []
            existing_vpaths = {
                v.get("path") for v in existing_versions if v.get("path")
            }
            for v in incoming_versions:
                if v.get("path") and v["path"] not in existing_vpaths:
                    existing_versions.append(v)
                    existing_vpaths.add(v["path"])
            if existing_versions:
                target["versions"] = existing_versions
        else:
            merged_episodes.append(item_copy)
            if number is not None and number > 0:
                episodes_by_number[number] = item_copy
            if path:
                episodes_by_path[path] = item_copy
            for version in item_copy.get("versions") or []:
                if version.get("path"):
                    episodes_by_path[version["path"]] = item_copy

    for single_episode in existing_episodes:
        _add_or_merge(single_episode)
    for single_episode in incoming_episodes:
        _add_or_merge(single_episode)

    return merged_episodes


def _upsert_seasons(
    connection: Session,
    series: Series,
    seasons_data: dict[str, Any],
) -> tuple[int, int, int]:
    """Upsert all seasons of a series, removing stale rows.

    Returns ``(season_count, episode_count, media_file_count)``.
    """
    grouped_seasons: dict[int, dict[str, Any]] = {}
    for season_name, season_data in seasons_data.items():
        season_number = _derive_season_number(season_name)
        if season_number not in grouped_seasons:
            grouped_seasons[season_number] = {
                "name": season_name,
                "metadata": dict(season_data.get("metadata", {})),
                "episodes": list(season_data.get("episodes", [])),
            }
        else:
            existing_group = grouped_seasons[season_number]
            has_files = any(
                episode_item.get("path")
                for episode_item in season_data.get("episodes", [])
            )
            if has_files:
                existing_group["name"] = season_name
            existing_group["episodes"] = _merge_season_episodes(
                existing_group["episodes"], season_data.get("episodes", [])
            )
            existing_group["metadata"].update(season_data.get("metadata", {}))

    existing_seasons = {season.season_number: season for season in series.seasons}
    season_rows: dict[int, Season] = dict(existing_seasons)
    processed_numbers: set[int] = set()
    episode_count = 0
    media_file_count = 0
    for season_number, grouped_season in grouped_seasons.items():
        season = season_rows.get(season_number)
        if season is None:
            season = Season(series_id=series.id, season_number=season_number)
            connection.add(season)
            connection.flush()
            series.seasons.append(season)
            season_rows[season_number] = season
        processed_numbers.add(season_number)
        season_metadata = grouped_season.get("metadata", {})
        season.name = grouped_season["name"]
        season.overview = season_metadata.get("overview")
        season.poster_path = season_metadata.get("poster_path")
        season.tmdb_identifier = season_metadata.get("tmdb_identifier")
        if season_metadata.get("myanimelist_id") is not None:
            season.myanimelist_id = season_metadata.get("myanimelist_id")
        season.air_date = season_metadata.get("air_date")
        season_episode_count, season_media_file_count = _upsert_episodes(
            connection, season, grouped_season.get("episodes", [])
        )
        season.episode_count = season_episode_count
        season.watched_episode_count = sum(
            1 for episode in season.episodes if episode.watched
        )
        episode_count += season_episode_count
        media_file_count += season_media_file_count
    stale_seasons = [
        season
        for season_number, season in existing_seasons.items()
        if season_number not in processed_numbers
    ]
    for stale_season in stale_seasons:
        connection.delete(stale_season)
        logger.info(
            "Removing stale season %s from series %s",
            stale_season.season_number,
            series.folder_name,
        )
    return len(seasons_data), episode_count, media_file_count


def _apply_series_fields(series: Series, series_data: dict[str, Any]) -> None:
    """Copy scanner series fields onto a :class:`Series` row."""
    metadata = series_data.get("metadata", {})
    series.name = metadata.get("name") or series_data.get("name") or series.folder_name
    series.overview = metadata.get("overview")
    series.poster_path = metadata.get("poster_path")
    series.backdrop_path = metadata.get("backdrop_path")
    series.tmdb_identifier = metadata.get("tmdb_identifier") or series_data.get(
        "tmdb_identifier"
    )
    series.year = metadata.get("year")
    series.status = metadata.get("status")
    series.air_date_first = metadata.get("air_date_first") or metadata.get(
        "first_air_date"
    )
    series.air_date_last = metadata.get("air_date_last")
    series.locked_metadata = bool(metadata.get("locked_metadata"))
    series.path = series_data.get("path")
    series.last_modified = metadata.get("last_scanned_mtime")
    incoming_date_added = metadata.get("date_added")
    if not incoming_date_added:
        max_episode_date_added = 0.0
        for season_data in (series_data.get("seasons") or {}).values():
            if not isinstance(season_data, dict):
                continue
            for episode_entry in season_data.get("episodes", []) or []:
                if not isinstance(episode_entry, dict):
                    continue
                episode_added = float(episode_entry.get("date_added") or 0.0)
                max_episode_date_added = max(max_episode_date_added, episode_added)
        if max_episode_date_added > 0.0:
            incoming_date_added = max_episode_date_added
    if incoming_date_added:
        if series.date_added != incoming_date_added:
            logger.info(
                "Updating series date_added for '%s': %s -> %s",
                series.folder_name,
                series.date_added,
                incoming_date_added,
            )
        series.date_added = incoming_date_added


def _apply_movie_fields(
    connection: Session, movie: Movie, movie_data: dict[str, Any]
) -> int:
    """Copy scanner movie fields onto a :class:`Movie` row.

    Returns the number of media files written.
    """
    movie.name = movie_data.get("name") or movie.folder_name
    movie.overview = movie_data.get("overview")
    movie.poster_path = movie_data.get("poster_path")
    movie.backdrop_path = movie_data.get("backdrop_path")
    movie.tmdb_identifier = movie_data.get("tmdb_identifier")
    if movie_data.get("myanimelist_anime_id") is not None:
        movie.myanimelist_anime_id = movie_data.get("myanimelist_anime_id")
    if movie_data.get("jellyfin_id") is not None:
        movie.jellyfin_id = str(movie_data.get("jellyfin_id"))
    movie.year = movie_data.get("year")
    if "rating" in movie_data:
        movie.rating = str(movie_data.get("rating") or "") or None
    if "genre" in movie_data:
        movie.genre = str(movie_data.get("genre") or "") or None
    if "collection_identifier" in movie_data:
        movie.collection_identifier = movie_data.get("collection_identifier")
    if "collection_name" in movie_data:
        movie.collection_name = movie_data.get("collection_name") or None
    for string_field in (
        "imdb_identifier",
        "origin_country",
        "status",
        "content_rating",
    ):
        if string_field in movie_data:
            setattr(
                movie, string_field, str(movie_data.get(string_field) or "") or None
            )
    if "budget" in movie_data:
        movie.budget = int(movie_data.get("budget") or 0)
    if "revenue" in movie_data:
        movie.revenue = int(movie_data.get("revenue") or 0)
    if "recommendations" in movie_data and isinstance(
        movie_data["recommendations"], list
    ):
        movie.recommendations_json = json.dumps(movie_data["recommendations"])
    if "similar_movies" in movie_data and isinstance(
        movie_data["similar_movies"], list
    ):
        movie.similar_movies_json = json.dumps(movie_data["similar_movies"])
    movie.runtime_seconds = movie_data.get("runtime") or movie_data.get("file_runtime")
    movie_path = movie_data.get("path")
    movie.path = movie_path
    movie.locked_metadata = bool(movie_data.get("locked_metadata"))
    movie.last_modified = movie_data.get("last_scanned_mtime")
    movie.date_added = movie_data.get("date_added")
    movie.watched = bool(movie_data.get("watched"))
    movie.last_played_at = movie_data.get("last_played_at")
    movie.resume_position_seconds = movie_data.get("last_played_position")
    versions = movie_data.get("versions")
    if not versions:
        if not movie.media_files and movie_path:
            versions = [{"path": movie_path}]
        elif versions is None or movie_path:
            # Preserve existing media files when the scan did not provide a
            # non-empty versions list (multiple files can map to one movie).
            return len(movie.media_files)
    return _sync_media_files(connection, "movie", movie.id, versions)


def get_or_create_library(
    connection: Session,
    name: str,
    media_type: str,
    root_path: str,
) -> Library:
    """Return the :class:`Library` row for *name*, creating it when absent."""
    library = connection.scalars(select(Library).where(Library.name == name)).first()
    if library is None:
        library = Library(name=name, media_type=media_type, root_path=root_path)
        connection.add(library)
        connection.flush()
        logger.info("Created library '%s' (%s) at %s", name, media_type, root_path)
    else:
        library.media_type = media_type
        library.root_path = root_path
    return library


def get_library(connection: Session, library_identifier: str | int) -> Library | None:
    """Return a :class:`Library` by numeric id, by name, or by config identifier."""
    if isinstance(library_identifier, int) or str(library_identifier).isdigit():
        library = connection.get(Library, int(library_identifier))
        if library is not None:
            return library
    identifier_string = str(library_identifier)
    found_library = connection.scalars(
        select(Library).where(Library.name == identifier_string)
    ).first()
    if found_library is not None:
        return found_library

    try:
        from scan_agent.config import get_agent_config

        agent_configuration = get_agent_config()
        configured_library = agent_configuration.libraries.get(identifier_string)
        if configured_library and "name" in configured_library:
            configured_name = str(configured_library["name"])
            return connection.scalars(
                select(Library).where(Library.name == configured_name)
            ).first()
    except KeyError, AttributeError:
        return None
    return None


def upsert_library(connection: Session, library: dict[str, Any]) -> dict[str, Any]:
    """Upsert a full library scan result.

    Args:
        connection: SQLAlchemy session (the repository's unit of work).
        library: dict with ``name``, ``media_type``, ``root_path`` and
            ``items`` keys; ``items`` is the scanner ``LibraryDict`` mapping
            series/movie folder names to their data dicts.

    Returns:
        Stats dict with ``series``, ``seasons``, ``episodes``, ``movies`` and
        ``media_files`` counts.
    """
    library_name = str(library["name"])
    media_type = str(library["media_type"])
    root_path = str(library["root_path"])
    items = library.get("items", {})
    library_row = get_or_create_library(connection, library_name, media_type, root_path)
    stats: dict[str, int] = {
        "series": 0,
        "seasons": 0,
        "episodes": 0,
        "movies": 0,
        "media_files": 0,
    }
    if media_type == "movie":
        stats["movies"], stats["media_files"] = _upsert_movies(
            connection, library_row, items
        )
    else:
        stats["series"], stats["seasons"], stats["episodes"], stats["media_files"] = (
            _upsert_series(connection, library_row, items)
        )
    connection.flush()
    logger.info("Upserted library '%s': %s", library_name, json.dumps(stats))
    return stats


def _series_has_episode_files(series_data: dict[str, Any]) -> bool:
    """Return True if the series data dictionary contains at least one episode file."""
    if not isinstance(series_data, dict):
        return False
    seasons = series_data.get("seasons", {})
    if not isinstance(seasons, dict) or not seasons:
        return False
    for season_data in seasons.values():
        if not isinstance(season_data, dict):
            continue
        episodes = season_data.get("episodes", [])
        if not isinstance(episodes, list):
            continue
        for episode in episodes:
            if not isinstance(episode, dict):
                continue
            if episode.get("path"):
                return True
            for version in episode.get("versions", []):
                if isinstance(version, dict) and version.get("path"):
                    return True
    return False


def _consolidate_series_items_by_tmdb(
    items: dict[str, Any],
) -> dict[str, Any]:
    """Merge series entries in *items* that share the same non-empty TMDB identifier."""
    consolidated: dict[str, Any] = {}
    primary_by_tmdb: dict[str, str] = {}

    for folder_name, series_data in items.items():
        if not isinstance(series_data, dict) or not _series_has_episode_files(
            series_data
        ):
            consolidated[folder_name] = series_data
            continue

        metadata = series_data.get("metadata") or {}
        raw_tmdb_identifier = (
            metadata.get("tmdb_identifier")
            or metadata.get("tmdb_id")
            or series_data.get("tmdb_identifier")
            or series_data.get("tmdb_id")
        )
        tmdb_identifier = (
            str(raw_tmdb_identifier).strip() if raw_tmdb_identifier else ""
        )
        if not tmdb_identifier or tmdb_identifier not in primary_by_tmdb:
            if tmdb_identifier:
                primary_by_tmdb[tmdb_identifier] = folder_name
            copied_seasons = {
                season_name: (
                    {
                        **season_dict,
                        "episodes": list(season_dict.get("episodes", [])),
                    }
                    if isinstance(season_dict, dict)
                    else season_dict
                )
                for season_name, season_dict in (
                    series_data.get("seasons") or {}
                ).items()
            }
            consolidated[folder_name] = {**series_data, "seasons": copied_seasons}
            continue

        primary_folder = primary_by_tmdb[tmdb_identifier]
        target_series = consolidated[primary_folder]
        target_seasons = target_series.setdefault("seasons", {})
        for season_name, incoming_season in (series_data.get("seasons") or {}).items():
            if not isinstance(incoming_season, dict):
                continue
            if season_name not in target_seasons or not isinstance(
                target_seasons[season_name], dict
            ):
                target_seasons[season_name] = {
                    **incoming_season,
                    "episodes": list(incoming_season.get("episodes", [])),
                }
            else:
                target_seasons[season_name]["episodes"] = _merge_season_episodes(
                    target_seasons[season_name].get("episodes", []),
                    incoming_season.get("episodes", []),
                    preserve_watched=True,
                )

    return consolidated


def _upsert_series(
    connection: Session,
    library: Library,
    items: dict[str, Any],
) -> tuple[int, int, int, int]:
    """Upsert all series in *items* for *library*; returns aggregate counts."""
    consolidated_items = _consolidate_series_items_by_tmdb(items)
    existing_series = {series.folder_name: series for series in library.series}
    processed_folders: set[str] = set()
    series_count = 0
    season_count = 0
    episode_count = 0
    media_file_count = 0
    for folder_name, series_data in consolidated_items.items():
        if not _series_has_episode_files(series_data):
            series = existing_series.get(folder_name)
            if series is not None:
                connection.delete(series)
                logger.info(
                    "Pruning series '%s' with no episode files from library '%s'",
                    folder_name,
                    library.name,
                )
            continue
        try:
            with connection.begin_nested():
                series = existing_series.get(folder_name)
                if series is None:
                    series = Series(library_id=library.id, folder_name=folder_name)
                    connection.add(series)
                    connection.flush()
                processed_folders.add(folder_name)
                _apply_series_fields(series, series_data)
                season_count_delta, episode_count_delta, media_file_count_delta = (
                    _upsert_seasons(connection, series, series_data.get("seasons", {}))
                )
                if media_file_count_delta == 0:
                    logger.info(
                        "Pruning series '%s' with no episode files from library '%s'",
                        folder_name,
                        library.name,
                    )
                    connection.delete(series)
                    continue

                series.watched_count = sum(
                    1
                    for season in series.seasons
                    for episode in season.episodes
                    if episode.watched
                )
                series_count += 1
                season_count += season_count_delta
                episode_count += episode_count_delta
                media_file_count += media_file_count_delta
        except Exception:
            processed_folders.add(folder_name)
            logger.exception(
                "Failed to upsert series '%s' in library '%s'",
                folder_name,
                library.name,
            )
    stale_series = [
        series
        for folder_name, series in existing_series.items()
        if folder_name not in processed_folders
    ]
    for stale_series_row in stale_series:
        connection.delete(stale_series_row)
        logger.info("Removing stale series '%s'", stale_series_row.folder_name)
    return series_count, season_count, episode_count, media_file_count


def _movie_has_media_files(movie_data: dict[str, Any]) -> bool:
    """Return True if the movie data dictionary contains at least one media file."""
    if not isinstance(movie_data, dict):
        return False
    if movie_data.get("path"):
        return True
    for version in movie_data.get("versions", []):
        if isinstance(version, dict) and version.get("path"):
            return True
    return False


def _upsert_movies(
    connection: Session,
    library: Library,
    items: dict[str, Any],
) -> tuple[int, int]:
    """Upsert all movies in *items* for *library*; returns aggregate counts."""
    existing_movies = {movie.folder_name: movie for movie in library.movies}
    processed_folders: set[str] = set()
    movie_count = 0
    media_file_count = 0
    for folder_name, movie_data in items.items():
        if not _movie_has_media_files(movie_data):
            movie = existing_movies.get(folder_name)
            if movie is not None:
                connection.delete(movie)
                logger.info(
                    "Pruning movie '%s' with no media files from library '%s'",
                    folder_name,
                    library.name,
                )
            continue
        try:
            with connection.begin_nested():
                movie = existing_movies.get(folder_name)
                if movie is None:
                    movie = Movie(library_id=library.id, folder_name=folder_name)
                    connection.add(movie)
                    connection.flush()
                processed_folders.add(folder_name)
                media_file_count += _apply_movie_fields(connection, movie, movie_data)
                movie_count += 1
        except Exception:
            processed_folders.add(folder_name)
            logger.exception(
                "Failed to upsert movie '%s' in library '%s'",
                folder_name,
                library.name,
            )
    stale_movies = [
        movie
        for folder_name, movie in existing_movies.items()
        if folder_name not in processed_folders
    ]
    for stale_movie in stale_movies:
        connection.delete(stale_movie)
        logger.info("Removing stale movie '%s'", stale_movie.folder_name)
    return movie_count, media_file_count


def upsert_series_scan(
    connection: Session,
    library_identifier: str | int,
    series_name: str,
    series_dict: dict[str, Any],
) -> dict[str, int]:
    """Upsert a single series (or movie) into its library.

    Used for incremental writes and single-item refreshes.
    """
    library = get_library(connection, library_identifier)
    if library is None:
        raise ValueError(f"Unknown library identifier: {library_identifier}")
    if library.media_type == "movie":
        movie_count, media_file_count = _upsert_movies(
            connection, library, {series_name: series_dict}
        )
        return {"movies": movie_count, "media_files": media_file_count}
    series_count, season_count, episode_count, media_file_count = _upsert_series(
        connection, library, {series_name: series_dict}
    )
    return {
        "series": series_count,
        "seasons": season_count,
        "episodes": episode_count,
        "media_files": media_file_count,
    }


def _matches_series_watch_status(series: Series, watch_status: str) -> bool:
    """Return True when *series* satisfies the requested *watch_status* filter."""
    aired_episodes = [
        episode
        for season in series.seasons
        for episode in season.episodes
        if not _is_episode_unaired(episode)
    ]
    total_episodes = len(aired_episodes)
    watched_episodes = sum(1 for episode in aired_episodes if episode.watched)
    if watch_status == "watched":
        return total_episodes > 0 and watched_episodes >= total_episodes
    if watch_status == "in_progress":
        return 0 < watched_episodes < total_episodes
    if watch_status == "unwatched":
        return watched_episodes == 0
    return True


def list_series(
    connection: Session,
    library_identifier: str | int | None = None,
    library_type: str | None = None,
    query: str | None = None,
    sort: str | None = None,
    watch_status: str | None = None,
) -> list[dict[str, Any]]:
    """List series as plain dicts, optionally filtered and sorted.

    *sort* is one of ``"name"`` (default), ``"date_added"`` or ``"year"``.
    *watch_status* is one of ``"watched"``, ``"in_progress"``, or ``"unwatched"``.
    """
    statement = (
        select(Series)
        .options(selectinload(Series.seasons).selectinload(Season.episodes))
        .where(
            Series.seasons.any(
                Season.episodes.any(
                    or_(
                        and_(Episode.path.isnot(None), Episode.path != ""),
                        Episode.media_files.any(),
                    )
                )
            )
        )
    )
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        if library_type is not None and library.media_type != library_type:
            return []
        statement = statement.where(Series.library_id == library.id)
    elif library_type is not None:
        statement = statement.join(Series.library).where(
            Library.media_type == library_type
        )
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            or_(Series.name.ilike(pattern), Series.folder_name.ilike(pattern))
        )
    sort_column = {
        "name": Series.name,
        "date_added": Series.date_added,
        "year": Series.year,
    }.get(sort or "name", Series.name)
    statement = statement.order_by(sort_column)
    series_rows = connection.scalars(statement).all()
    if watch_status:
        series_rows = [
            series
            for series in series_rows
            if _matches_series_watch_status(series, watch_status)
        ]
    return [series_to_dict(series) for series in series_rows]


def get_series(connection: Session, series_identifier: int) -> dict[str, Any] | None:
    """Return a single series (with nested seasons/episodes) as a dict."""
    series = connection.scalars(
        select(Series)
        .where(Series.id == series_identifier)
        .options(
            selectinload(Series.seasons)
            .selectinload(Season.episodes)
            .selectinload(Episode.media_files)
        )
    ).first()
    return series_to_dict(series) if series is not None else None


def list_episodes(
    connection: Session,
    library_type: str | None = None,
    library_identifier: str | int | None = None,
    query: str | None = None,
    watched: bool | None = None,
    sort: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """List episodes, optionally filtered by library type, library ID, query, and watched state.

    Includes parent series, season, and library metadata.
    """
    statement = (
        select(Episode)
        .join(Episode.season)
        .join(Season.series)
        .join(Series.library)
        .options(
            joinedload(Episode.season)
            .joinedload(Season.series)
            .joinedload(Series.library),
            selectinload(Episode.media_files),
        )
    )
    if library_type is not None:
        statement = statement.where(Library.media_type == library_type)
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        statement = statement.where(Library.id == library.id)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            or_(
                Episode.name.ilike(pattern),
                Episode.path.ilike(pattern),
                Series.name.ilike(pattern),
                Series.folder_name.ilike(pattern),
            )
        )
    if watched is not None:
        statement = statement.where(Episode.watched == watched)

    if sort == "name_desc":
        statement = statement.order_by(
            Series.name.desc(),
            Season.season_number.desc(),
            Episode.episode_number.desc(),
        )
    elif sort in ("air_date_desc", "date_added_desc"):
        statement = statement.order_by(
            Episode.air_date.desc().nulls_last(),
            Series.name.asc(),
            Episode.episode_number.asc(),
        )
    else:
        statement = statement.order_by(
            Series.name.asc(),
            Season.season_number.asc(),
            Episode.episode_number.asc(),
        )

    statement = statement.limit(limit).offset(offset)
    episodes = connection.scalars(statement).all()

    results: list[dict[str, Any]] = []
    for episode in episodes:
        serialized_episode = episode_to_dict(episode)
        season = episode.season
        if season is not None:
            serialized_episode["season_number"] = season.season_number
            series = season.series
            if series is not None:
                serialized_episode["series_id"] = series.id
                serialized_episode["series_name"] = series.name or series.folder_name
                serialized_episode["poster_path"] = (
                    season.poster_path or series.poster_path
                )
                library = series.library
                if library is not None:
                    serialized_episode["library_id"] = library.id
                    serialized_episode["library_name"] = library.name
                    serialized_episode["library_type"] = library.media_type
        results.append(serialized_episode)
    return results


def list_movies(
    connection: Session,
    library_identifier: str | int | None = None,
    query: str | None = None,
    sort: str | None = None,
    watch_status: str | None = None,
) -> list[dict[str, Any]]:
    """List movies as plain dicts, optionally filtered and sorted."""
    statement = select(Movie)
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        statement = statement.where(Movie.library_id == library.id)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            or_(Movie.name.ilike(pattern), Movie.folder_name.ilike(pattern))
        )
    if watch_status == "watched":
        statement = statement.where(Movie.watched.is_(True))
    elif watch_status == "in_progress":
        statement = statement.where(
            and_(
                Movie.watched.is_(False),
                Movie.resume_position_seconds.isnot(None),
                Movie.resume_position_seconds > 0,
            )
        )
    elif watch_status == "unwatched":
        statement = statement.where(
            and_(
                Movie.watched.is_(False),
                or_(
                    Movie.resume_position_seconds.is_(None),
                    Movie.resume_position_seconds <= 0,
                ),
            )
        )
    sort_column = {
        "name": Movie.name,
        "date_added": Movie.date_added,
        "year": Movie.year,
    }.get(sort or "name", Movie.name)
    statement = statement.order_by(sort_column)
    movies = connection.scalars(statement).all()
    return [movie_to_dict(movie) for movie in movies]


def get_movie(connection: Session, movie_identifier: int) -> dict[str, Any] | None:
    """Return a single movie (with media files) as a dict."""
    movie = connection.scalars(
        select(Movie).where(Movie.id == movie_identifier)
    ).first()
    return movie_to_dict(movie) if movie is not None else None


def list_scan_jobs(
    connection: Session,
    library_identifier: str | int | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """List scan jobs newest-first as plain dicts."""
    statement = select(ScanJob).order_by(ScanJob.started_at.desc())
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        statement = statement.where(ScanJob.library_id == library.id)
    if limit is not None:
        statement = statement.limit(limit)
    return [scan_job_to_dict(job) for job in connection.scalars(statement).all()]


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


def load_library_dict(
    connection: Session,
    library_identifier: str | int,
) -> dict[str, Any]:
    """Load a library as the scanner's ``existing_library`` dictionary shape.

    Keys are series/movie folder names; values mirror the desktop
    ``orm_serialization`` dicts so the reused scanner can match existing
    records by path and preserve watched/version data across scans.
    """
    library = get_library(connection, library_identifier)
    if library is None:
        return {}
    if library.media_type == "movie":
        movies = connection.scalars(
            select(Movie)
            .where(Movie.library_id == library.id)
            .options(
                selectinload(Movie.media_files),
                selectinload(Movie.custom_collection_items).selectinload(
                    CustomCollectionItem.collection
                ),
                selectinload(Movie.media_cast).selectinload(MediaCast.person),
            )
        ).all()
        return {movie.folder_name: _movie_to_scanner_dict(movie) for movie in movies}
    series_rows = connection.scalars(
        select(Series)
        .where(Series.library_id == library.id)
        .options(
            selectinload(Series.seasons)
            .selectinload(Season.episodes)
            .selectinload(Episode.media_files),
            selectinload(Series.media_cast).selectinload(MediaCast.person),
        )
    ).all()
    from lan_streamer.scanner.core import merge_series_data

    exported_series: dict[str, Any] = {}
    for series in series_rows:
        series_dict = _series_to_scanner_dict(series)
        if series.folder_name in exported_series:
            exported_series[series.folder_name] = merge_series_data(
                exported_series[series.folder_name], series_dict
            )
        else:
            exported_series[series.folder_name] = series_dict
    return exported_series


def _serialize_media_cast(instance: Series | Movie) -> list[dict[str, Any]]:
    """Serialize loaded ``media_cast`` rows on a :class:`Series` or :class:`Movie`."""
    from sqlalchemy import inspect as sqlalchemy_inspect

    inspected_state = cast("Any", sqlalchemy_inspect(instance))
    if "media_cast" in inspected_state.unloaded:
        return []
    sorted_cast = sorted(
        instance.media_cast,
        key=lambda cast_row: (cast_row.sort_order or 0, cast_row.id),
    )
    serialized: list[dict[str, Any]] = []
    for cast_row in sorted_cast:
        person = cast_row.person
        if person is None:
            continue
        serialized.append(
            {
                "person_id": person.id,
                "tmdb_identifier": person.tmdb_identifier,
                "name": person.name,
                "profile_path": person.profile_path or "",
                "role": cast_row.role,
                "character": cast_row.character or "",
                "job": cast_row.job or "",
                "department": cast_row.department or "",
                "sort_order": cast_row.sort_order,
                "tmdb_credit_id": cast_row.tmdb_credit_id or "",
            }
        )
    return serialized


def _series_to_scanner_dict(series: Series) -> dict[str, Any]:
    """Convert a :class:`Series` row into the scanner's series dict shape."""
    seasons: dict[str, Any] = {}
    for season in series.seasons:
        season_name = season.name or _season_name_from_number(season.season_number)
        seasons[season_name] = {
            "metadata": {
                "jellyfin_id": None,
                "tmdb_identifier": season.tmdb_identifier,
                "poster_path": season.poster_path,
                "myanimelist_id": season.myanimelist_id,
                "season_directory_path": "",
                "last_scanned_mtime": None,
            },
            "episodes": [
                _episode_to_scanner_dict(episode) for episode in season.episodes
            ],
        }
    return {
        "id": series.id,
        "name": series.name or series.folder_name,
        "path": series.path,
        "metadata": {
            "id": series.id,
            "jellyfin_id": None,
            "tmdb_identifier": series.tmdb_identifier,
            "poster_path": series.poster_path,
            "backdrop_path": series.backdrop_path,
            "overview": series.overview,
            "tmdb_name": series.name,
            "locked_metadata": series.locked_metadata,
            "first_air_date": series.air_date_first,
            "tmdb_episode_group_id": None,
            "status": series.status,
            "year": series.year,
            "air_date_first": series.air_date_first,
            "air_date_last": series.air_date_last,
            "genre": None,
            "network": None,
            "rating": None,
            "runtime": None,
            "myanimelist_id": None,
            "date_added": series.date_added,
            "last_scanned_mtime": series.last_modified,
        },
        "seasons": seasons,
        "cast": _serialize_media_cast(series),
        "tmdb_identifier": series.tmdb_identifier,
        "jellyfin_id": None,
        "myanimelist_id": None,
    }


def _episode_to_scanner_dict(episode: Episode) -> dict[str, Any]:
    """Convert an :class:`Episode` row into the scanner's episode dict shape."""
    versions = [
        _media_file_to_version(media_file) for media_file in episode.media_files
    ]
    primary_path = episode.path or (versions[0]["path"] if versions else None)
    return {
        "name": episode.name,
        "overview": episode.overview,
        "path": primary_path,
        "episode_number": episode.episode_number,
        "jellyfin_id": episode.jellyfin_id,
        "tmdb_episode_identifier": episode.tmdb_episode_identifier,
        "tmdb_name": episode.name,
        "tmdb_number": episode.tmdb_number,
        "myanimelist_anime_id": episode.myanimelist_anime_id,
        "myanimelist_episode_number": episode.myanimelist_episode_number,
        "watched": episode.watched,
        "date_added": 0,
        "air_date": episode.air_date or "",
        "runtime": episode.runtime_seconds,
        "file_runtime": episode.runtime_seconds,
        "last_played_at": episode.last_played_at,
        "last_played_position": episode.resume_position_seconds,
        "video_codec": versions[0].get("video_codec") if versions else None,
        "resolution": versions[0].get("resolution") if versions else None,
        "audio_tracks": [],
        "subtitle_tracks": [],
        "bit_rate": None,
        "versions": versions,
        "default_path": episode.path or "",
    }


def _overlay_watch_fields(
    target_item: dict[str, Any], live_item: dict[str, Any]
) -> None:
    """Copy live watch/playback fields onto a scanned item's fields."""
    if "watched" in live_item:
        new_watched = bool(live_item.get("watched", False))
        old_watched = bool(target_item.get("watched", False))
        if old_watched != new_watched:
            logger.info(
                "preserve_live_watch_state overlaying watched %s -> %s for path=%s",
                old_watched,
                new_watched,
                target_item.get("path"),
            )
        target_item["watched"] = new_watched
    if "last_played_at" in live_item:
        target_item["last_played_at"] = live_item.get("last_played_at")
    if "last_played_position" in live_item:
        target_item["last_played_position"] = live_item.get("last_played_position")


def _find_live_episode(
    scanned_episode: dict[str, Any], live_episodes: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Locate the live DB episode matching a scanned episode.

    Matching prefers the primary file path, then falls back to the episode
    number (covering TMDB-only placeholders whose file is missing).
    """
    scanned_path = scanned_episode.get("path")
    for live_episode in live_episodes:
        if scanned_path and live_episode.get("path") == scanned_path:
            return live_episode
    scanned_number = scanned_episode.get("episode_number")
    if scanned_number is not None:
        for live_episode in live_episodes:
            if live_episode.get("episode_number") == scanned_number:
                return live_episode
    return None


def _index_live_episodes_by_path(
    live_items: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Index all live episode dicts by primary and version file paths."""
    by_path: dict[str, dict[str, Any]] = {}
    for live_item in live_items.values():
        if not isinstance(live_item, dict):
            continue
        for live_season in (live_item.get("seasons") or {}).values():
            if not isinstance(live_season, dict):
                continue
            for live_episode in live_season.get("episodes", []):
                if not isinstance(live_episode, dict):
                    continue
                primary_path = live_episode.get("path")
                if primary_path:
                    by_path[str(primary_path)] = live_episode
                for version in live_episode.get("versions", []) or []:
                    if isinstance(version, dict) and version.get("path"):
                        by_path[str(version["path"])] = live_episode
    return by_path


def _index_live_movies_by_path(
    live_items: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Index all live movie dicts by primary and version file paths."""
    by_path: dict[str, dict[str, Any]] = {}
    for live_item in live_items.values():
        if not isinstance(live_item, dict) or "seasons" in live_item:
            continue
        primary_path = live_item.get("path")
        if primary_path:
            by_path[str(primary_path)] = live_item
        for version in live_item.get("versions", []) or []:
            if isinstance(version, dict) and version.get("path"):
                by_path[str(version["path"])] = live_item
    return by_path


def _find_live_item_by_paths(
    scanned_item: dict[str, Any],
    by_path: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Locate a live item dict matching *scanned_item* by primary or version path."""
    scanned_path = scanned_item.get("path")
    if scanned_path and str(scanned_path) in by_path:
        return by_path[str(scanned_path)]
    for version in scanned_item.get("versions", []) or []:
        if isinstance(version, dict) and version.get("path"):
            version_path = str(version["path"])
            if version_path in by_path:
                return by_path[version_path]
    return None


def preserve_live_watch_state(
    connection: Session,
    library: Library,
    scan_result: dict[str, Any],
) -> None:
    """Overlay live watch/playback state onto a freshly scanned library.

    A scan can run for a long time; watched/playback fields may change between
    the baseline load and the upsert that follows.  This reloads the current
    database state and copies the volatile fields onto the scan result so they
    are never clobbered by (possibly stale) scan output.
    """
    live_items = load_library_dict(connection, library.id)
    live_episodes_by_path = _index_live_episodes_by_path(live_items)
    live_movies_by_path = _index_live_movies_by_path(live_items)

    for folder_name, item_data in scan_result.items():
        if not isinstance(item_data, dict):
            continue
        live_item = live_items.get(folder_name)
        if "seasons" in item_data:
            live_seasons = (
                live_item.get("seasons", {}) if isinstance(live_item, dict) else {}
            )
            for season_name, season_data in item_data.get("seasons", {}).items():
                if not isinstance(season_data, dict):
                    continue
                live_season = live_seasons.get(season_name)
                live_episodes = (
                    live_season.get("episodes", [])
                    if isinstance(live_season, dict)
                    else []
                )
                for scanned_episode in season_data.get("episodes", []):
                    if not isinstance(scanned_episode, dict):
                        continue
                    live_episode = (
                        _find_live_episode(scanned_episode, live_episodes)
                        if live_episodes
                        else None
                    )
                    if live_episode is None:
                        live_episode = _find_live_item_by_paths(
                            scanned_episode, live_episodes_by_path
                        )
                    if live_episode is not None:
                        _overlay_watch_fields(scanned_episode, live_episode)
        else:
            if not isinstance(live_item, dict):
                live_item = _find_live_item_by_paths(item_data, live_movies_by_path)
            if isinstance(live_item, dict):
                _overlay_watch_fields(item_data, live_item)


def _movie_to_scanner_dict(movie: Movie) -> dict[str, Any]:
    """Convert a :class:`Movie` row into the scanner's movie dict shape."""
    from sqlalchemy import inspect as sqlalchemy_inspect

    versions = [_media_file_to_version(media_file) for media_file in movie.media_files]
    custom_collections: list[dict[str, Any]] = []
    if "custom_collection_items" not in sqlalchemy_inspect(movie).unloaded:
        sorted_items = sorted(
            movie.custom_collection_items,
            key=lambda item: (item.sort_order or 0, item.id),
        )
        for item in sorted_items:
            if item.collection is not None:
                custom_collections.append(
                    {
                        "id": item.collection.id,
                        "name": item.collection.name,
                        "poster_path": item.collection.poster_path or "",
                        "sort_order": item.sort_order,
                    }
                )
    return {
        "id": movie.id,
        "name": movie.name or movie.folder_name,
        "path": movie.path or (versions[0]["path"] if versions else None),
        "jellyfin_id": movie.jellyfin_id,
        "tmdb_identifier": movie.tmdb_identifier,
        "poster_path": movie.poster_path,
        "overview": movie.overview,
        "tmdb_name": movie.name,
        "locked_metadata": movie.locked_metadata,
        "date_added": movie.date_added or 0,
        "myanimelist_anime_id": movie.myanimelist_anime_id,
        "runtime": movie.runtime_seconds,
        "file_runtime": movie.runtime_seconds,
        "rating": movie.rating or "",
        "genre": movie.genre or "",
        "year": movie.year,
        "collection_identifier": movie.collection_identifier,
        "collection_name": movie.collection_name or "",
        "imdb_identifier": movie.imdb_identifier or "",
        "origin_country": movie.origin_country or "",
        "status": movie.status or "",
        "budget": movie.budget or 0,
        "revenue": movie.revenue or 0,
        "content_rating": movie.content_rating or "",
        "recommendations": json.loads(movie.recommendations_json)
        if movie.recommendations_json
        else [],
        "similar_movies": json.loads(movie.similar_movies_json)
        if movie.similar_movies_json
        else [],
        "custom_collections": custom_collections,
        "cast": _serialize_media_cast(movie),
        "watched": movie.watched,
        "last_played_position": movie.resume_position_seconds,
        "last_played_at": movie.last_played_at,
        "video_codec": next(
            (v.get("video_codec") for v in versions if v.get("path") == movie.path),
            versions[0].get("video_codec") if versions else None,
        ),
        "resolution": next(
            (v.get("resolution") for v in versions if v.get("path") == movie.path),
            versions[0].get("resolution") if versions else None,
        ),
        "audio_tracks": [],
        "subtitle_tracks": [],
        "bit_rate": None,
        "versions": versions,
        "default_path": "",
    }


def count_library_items(connection: Session) -> dict[str, int]:
    """Return aggregate item counts per library for dashboard endpoints."""
    series_count = connection.scalar(select(func.count(Series.id))) or 0
    movie_count = connection.scalar(select(func.count(Movie.id))) or 0
    episode_count = connection.scalar(select(func.count(Episode.id))) or 0
    return {
        "series": int(series_count),
        "movies": int(movie_count),
        "episodes": int(episode_count),
    }


# ----------------------------------------------------------------------
# Watch events + subtitle records
# ----------------------------------------------------------------------


def count_items_per_library(connection: Session) -> dict[str, dict[str, int]]:
    """Return series/movie/episode/media_file counts grouped by library name."""
    series_rows = connection.execute(
        select(Library.name, func.count(Series.id))
        .outerjoin(Series, Series.library_id == Library.id)
        .group_by(Library.id)
    )
    movie_rows = connection.execute(
        select(Library.name, func.count(Movie.id))
        .outerjoin(Movie, Movie.library_id == Library.id)
        .group_by(Library.id)
    )
    episode_rows = connection.execute(
        select(Library.name, func.count(Episode.id))
        .select_from(Library)
        .outerjoin(Series, Series.library_id == Library.id)
        .outerjoin(Season, Season.series_id == Series.id)
        .outerjoin(Episode, Episode.season_id == Season.id)
        .group_by(Library.id)
    )
    movie_file_rows = connection.execute(
        select(Library.name, func.count(MediaFile.id))
        .select_from(Library)
        .outerjoin(Movie, Movie.library_id == Library.id)
        .outerjoin(
            MediaFile,
            and_(MediaFile.media_type == "movie", MediaFile.media_id == Movie.id),
        )
        .group_by(Library.id)
    )
    episode_file_rows = connection.execute(
        select(Library.name, func.count(MediaFile.id))
        .select_from(Library)
        .outerjoin(Series, Series.library_id == Library.id)
        .outerjoin(Season, Season.series_id == Series.id)
        .outerjoin(Episode, Episode.season_id == Season.id)
        .outerjoin(
            MediaFile,
            and_(MediaFile.media_type == "episode", MediaFile.media_id == Episode.id),
        )
        .group_by(Library.id)
    )
    series_counts = {name: int(count) for name, count in series_rows}
    movie_counts = {name: int(count) for name, count in movie_rows}
    episode_counts = {name: int(count) for name, count in episode_rows}
    movie_file_counts = {name: int(count) for name, count in movie_file_rows}
    episode_file_counts = {name: int(count) for name, count in episode_file_rows}
    library_names = (
        set(series_counts)
        | set(movie_counts)
        | set(episode_counts)
        | set(movie_file_counts)
        | set(episode_file_counts)
    )
    return {
        name: {
            "series": int(series_counts.get(name, 0)),
            "movies": int(movie_counts.get(name, 0)),
            "episodes": int(episode_counts.get(name, 0)),
            "media_files": int(movie_file_counts.get(name, 0))
            + int(episode_file_counts.get(name, 0)),
        }
        for name in sorted(library_names)
    }


def _apply_episode_watch_event(
    connection: Session,
    media_identifier: int | None,
    path: str | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Episode | None]:
    target_episode: Episode | None = None
    if media_identifier is not None and media_identifier > 0:
        target_episode = connection.get(Episode, media_identifier)
    if target_episode is None and path:
        target_episode = connection.scalars(
            select(Episode).where(Episode.path == path)
        ).first()
        if target_episode is None:
            media_file_row = connection.scalars(
                select(MediaFile).where(
                    MediaFile.path == path, MediaFile.media_type == "episode"
                )
            ).first()
            if media_file_row and media_file_row.media_id:
                target_episode = connection.get(Episode, media_file_row.media_id)
    if target_episode is not None:
        media_identifier = target_episode.id
        previous_watched = target_episode.watched
        if watched is not None:
            target_episode.watched = watched
        elif event == "complete":
            target_episode.watched = True
        elif event == "unwatched":
            target_episode.watched = False
        if previous_watched != target_episode.watched:
            logger.info(
                "Episode watch state changed: id=%s path=%s %s -> %s (event=%s)",
                target_episode.id,
                target_episode.path,
                previous_watched,
                target_episode.watched,
                event,
            )
        target_episode.last_played_at = timestamp
        if position_seconds is not None:
            target_episode.resume_position_seconds = position_seconds
        elif target_episode.watched is False or event in ("complete", "unwatched"):
            target_episode.resume_position_seconds = 0.0
        _recount_episode_watched(connection, target_episode)
    else:
        logger.warning(
            "Watch event did not match any episode (media_id=%s, path=%s, event=%s)",
            media_identifier,
            path,
            event,
        )
    return media_identifier, target_episode


def _apply_movie_watch_event(
    connection: Session,
    media_identifier: int | None,
    path: str | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Movie | None]:
    target_movie: Movie | None = None
    if media_identifier is not None and media_identifier > 0:
        target_movie = connection.get(Movie, media_identifier)
    if target_movie is None and path:
        target_movie = connection.scalars(
            select(Movie).where(Movie.path == path)
        ).first()
        if target_movie is None:
            media_file_row = connection.scalars(
                select(MediaFile).where(
                    MediaFile.path == path, MediaFile.media_type == "movie"
                )
            ).first()
            if media_file_row and media_file_row.media_id:
                target_movie = connection.get(Movie, media_file_row.media_id)
    if target_movie is not None:
        media_identifier = target_movie.id
        if watched is not None:
            target_movie.watched = watched
        elif event == "complete":
            target_movie.watched = True
        elif event == "unwatched":
            target_movie.watched = False
        target_movie.last_played_at = timestamp
        if position_seconds is not None:
            target_movie.resume_position_seconds = position_seconds
        elif target_movie.watched is False or event in ("complete", "unwatched"):
            target_movie.resume_position_seconds = 0.0
    else:
        logger.warning(
            "Watch event did not match any movie (media_id=%s, path=%s, event=%s)",
            media_identifier,
            path,
            event,
        )
    return media_identifier, target_movie


def _is_episode_unaired(episode: Episode, today_iso: str | None = None) -> bool:
    """Return True when an episode has a future air date or is an undated placeholder."""
    resolved_today = today_iso or datetime.now(UTC).date().isoformat()
    air_date = (episode.air_date or "").strip()
    if air_date and air_date > resolved_today:
        return True
    return not air_date and not episode.path and not episode.media_files


def _apply_season_watch_event(
    connection: Session,
    media_identifier: int | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Season | None, list[Episode]]:
    target_season: Season | None = None
    affected_episodes: list[Episode] = []
    if media_identifier is not None and media_identifier > 0:
        target_season = connection.get(Season, media_identifier)
    if target_season is not None:
        media_identifier = target_season.id
        season_watched = watched if watched is not None else (event == "complete")
        today_iso = datetime.now(UTC).date().isoformat()
        episodes_in_season = connection.scalars(
            select(Episode)
            .where(Episode.season_id == target_season.id)
            .options(selectinload(Episode.media_files))
        ).all()
        for episode_item in episodes_in_season:
            if season_watched and _is_episode_unaired(episode_item, today_iso):
                continue
            episode_item.watched = season_watched
            episode_item.last_played_at = timestamp
            if season_watched and position_seconds is not None:
                episode_item.resume_position_seconds = position_seconds
            else:
                episode_item.resume_position_seconds = 0.0
            affected_episodes.append(episode_item)
        target_season.watched_episode_count = len(
            [episode for episode in episodes_in_season if episode.watched]
        )
        series_total = (
            connection.scalar(
                select(func.count(Episode.id))
                .join(Season, Season.id == Episode.season_id)
                .where(
                    Season.series_id == target_season.series_id,
                    Episode.watched.is_(True),
                )
            )
            or 0
        )
        connection.execute(
            update(Series)
            .where(Series.id == target_season.series_id)
            .values(watched_count=series_total)
        )
    return media_identifier, target_season, affected_episodes


def _apply_series_watch_event(
    connection: Session,
    media_identifier: int | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Series | None, list[Episode]]:
    target_series: Series | None = None
    affected_episodes: list[Episode] = []
    if media_identifier is not None and media_identifier > 0:
        target_series = connection.get(Series, media_identifier)
    if target_series is not None:
        media_identifier = target_series.id
        series_watched = watched if watched is not None else (event == "complete")
        today_iso = datetime.now(UTC).date().isoformat()
        seasons_in_series = connection.scalars(
            select(Season).where(Season.series_id == target_series.id)
        ).all()
        all_series_episodes: list[Episode] = []
        for season_item in seasons_in_series:
            season_episodes = connection.scalars(
                select(Episode)
                .where(Episode.season_id == season_item.id)
                .options(selectinload(Episode.media_files))
            ).all()
            all_series_episodes.extend(season_episodes)
            for episode_item in season_episodes:
                if series_watched and _is_episode_unaired(episode_item, today_iso):
                    continue
                episode_item.watched = series_watched
                episode_item.last_played_at = timestamp
                if series_watched and position_seconds is not None:
                    episode_item.resume_position_seconds = position_seconds
                else:
                    episode_item.resume_position_seconds = 0.0
                affected_episodes.append(episode_item)
            season_item.watched_episode_count = len(
                [episode for episode in season_episodes if episode.watched]
            )
        target_series.watched_count = len(
            [episode for episode in all_series_episodes if episode.watched]
        )
    return media_identifier, target_series, affected_episodes


def record_watch_event(
    connection: Session,
    media_type: str,
    media_identifier: int | None = None,
    event: str = "complete",
    position_seconds: float | None = None,
    client_id: str | None = None,
    path: str | None = None,
    watched: bool | None = None,
) -> dict[str, Any]:
    """Persist a playback watch event and update the watched state.

    A ``complete`` event or ``watched=True`` marks the episode/movie watched.
    An ``unwatched`` event or ``watched=False`` marks it unwatched.
    ``play`` and ``stop`` update the resume position and last-played timestamp.
    Parent season/series watched counters are kept consistent.
    Supports locating items by either integer identifier or file path.
    """
    timestamp = time.time()
    target_episode: Episode | None = None
    target_movie: Movie | None = None
    target_season: Season | None = None
    target_series: Series | None = None
    affected_episodes: list[Episode] = []

    if media_type == "episode":
        media_identifier, target_episode = _apply_episode_watch_event(
            connection,
            media_identifier,
            path,
            watched,
            event,
            position_seconds,
            timestamp,
        )
    elif media_type == "movie":
        media_identifier, target_movie = _apply_movie_watch_event(
            connection,
            media_identifier,
            path,
            watched,
            event,
            position_seconds,
            timestamp,
        )
    elif media_type == "season":
        media_identifier, target_season, affected_episodes = _apply_season_watch_event(
            connection, media_identifier, watched, event, position_seconds, timestamp
        )
    elif media_type == "series":
        media_identifier, target_series, affected_episodes = _apply_series_watch_event(
            connection, media_identifier, watched, event, position_seconds, timestamp
        )

    matched = any(
        target is not None
        for target in (target_episode, target_movie, target_season, target_series)
    )
    if not matched:
        return {
            "id": 0,
            "media_type": media_type,
            "media_id": 0,
            "event": event,
            "position_seconds": position_seconds,
            "client_id": client_id,
            "timestamp": timestamp,
            "path": path,
            "watched": watched,
            "last_played_at": timestamp,
            "matched": False,
        }

    watch_event = WatchEvent(
        media_type=media_type,
        media_id=media_identifier or 0,
        event=event,
        position_seconds=position_seconds,
        client_id=client_id,
        timestamp=timestamp,
    )
    connection.add(watch_event)
    connection.flush()
    logger.info(
        "Recorded watch event media_type=%s media_id=%s event=%s path=%s watched=%s",
        media_type,
        media_identifier,
        event,
        path,
        watched,
    )
    result_dictionary = watch_event_to_dict(watch_event)
    result_dictionary["matched"] = True
    resolved_path: str | None = path
    resolved_watched: bool | None = watched
    resolved_last_played_at: float | None = timestamp
    resolved_position_seconds: float | None = position_seconds
    if target_episode is not None:
        if not resolved_path:
            resolved_path = target_episode.path
        resolved_watched = target_episode.watched
        resolved_last_played_at = target_episode.last_played_at
        resolved_position_seconds = target_episode.resume_position_seconds
    elif target_movie is not None:
        if not resolved_path:
            resolved_path = target_movie.path
        resolved_watched = target_movie.watched
        resolved_last_played_at = target_movie.last_played_at
        resolved_position_seconds = target_movie.resume_position_seconds
    elif target_season is not None:
        resolved_watched = len(
            affected_episodes
        ) > 0 and target_season.watched_episode_count >= len(affected_episodes)
        result_dictionary["watched_episode_count"] = target_season.watched_episode_count
        result_dictionary["episode_count"] = len(affected_episodes)
    elif target_series is not None:
        resolved_watched = len(
            affected_episodes
        ) > 0 and target_series.watched_count >= len(affected_episodes)
        result_dictionary["watched_count"] = target_series.watched_count
        result_dictionary["total_episodes"] = len(affected_episodes)

    result_dictionary["path"] = resolved_path
    result_dictionary["watched"] = resolved_watched
    result_dictionary["last_played_at"] = resolved_last_played_at
    result_dictionary["position_seconds"] = resolved_position_seconds
    if affected_episodes:
        result_dictionary["affected_episodes"] = [
            episode_to_dict(episode) for episode in affected_episodes
        ]
    mal_updates = _collect_mal_watch_updates(
        connection,
        target_episode=target_episode,
        target_movie=target_movie,
        affected_episodes=affected_episodes,
    )
    if mal_updates:
        result_dictionary["mal_updates"] = mal_updates
    jellyfin_updates = _collect_jellyfin_watch_updates(
        target_episode=target_episode,
        target_movie=target_movie,
        affected_episodes=affected_episodes,
        event=event,
        watched=watched,
    )
    if jellyfin_updates:
        result_dictionary["jellyfin_updates"] = jellyfin_updates
    return result_dictionary


def _collect_jellyfin_watch_updates(
    target_episode: Episode | None = None,
    target_movie: Movie | None = None,
    affected_episodes: list[Episode] | None = None,
    event: str = "complete",
    watched: bool | None = None,
) -> list[dict[str, Any]]:
    """Collect Jellyfin watched/unwatched updates for a watch event."""
    if watched is None and event not in ("complete", "unwatched"):
        return []

    updates: list[dict[str, Any]] = []
    if target_movie is not None:
        updates.append(
            {
                "media_type": "movie",
                "media_id": target_movie.id,
                "jellyfin_id": target_movie.jellyfin_id,
                "path": target_movie.path,
                "tmdb_episode_identifier": target_movie.tmdb_identifier,
                "movie_name": target_movie.name,
                "watched": bool(target_movie.watched),
            }
        )

    episodes_to_sync: list[Episode] = []
    if affected_episodes:
        episodes_to_sync.extend(affected_episodes)
    elif target_episode is not None:
        episodes_to_sync.append(target_episode)

    for episode in episodes_to_sync:
        series_name = (
            episode.season.series.name
            if episode.season is not None and episode.season.series is not None
            else None
        )
        updates.append(
            {
                "media_type": "episode",
                "media_id": episode.id,
                "jellyfin_id": episode.jellyfin_id,
                "path": episode.path,
                "tmdb_episode_identifier": episode.tmdb_episode_identifier,
                "series_name": series_name,
                "episode_name": episode.name,
                "watched": bool(episode.watched),
            }
        )

    if updates:
        logger.info("Collected %d Jellyfin watch update(s)", len(updates))
    return updates


def _collect_mal_watch_updates(
    connection: Session,
    target_episode: Episode | None = None,
    target_movie: Movie | None = None,
    affected_episodes: list[Episode] | None = None,
) -> dict[int, int]:
    """Compute MyAnimeList ``{anime_id: watched_episode_count}`` updates for watched items."""
    updates: dict[int, int] = {}

    if (
        target_movie is not None
        and target_movie.watched
        and target_movie.myanimelist_anime_id
    ):
        updates[int(target_movie.myanimelist_anime_id)] = 1

    anime_ids_to_check: set[int] = set()
    if target_episode is not None and target_episode.watched:
        anime_id = target_episode.myanimelist_anime_id or (
            target_episode.season.myanimelist_id if target_episode.season else None
        )
        if anime_id:
            anime_ids_to_check.add(int(anime_id))

    for episode in affected_episodes or []:
        if not episode.watched:
            continue
        anime_id = episode.myanimelist_anime_id or (
            episode.season.myanimelist_id if episode.season else None
        )
        if anime_id:
            anime_ids_to_check.add(int(anime_id))

    for anime_id in anime_ids_to_check:
        watched_episodes = connection.scalars(
            select(Episode)
            .join(Season, Season.id == Episode.season_id)
            .where(
                Episode.watched.is_(True),
                (Episode.myanimelist_anime_id == anime_id)
                | (
                    Episode.myanimelist_anime_id.is_(None)
                    & (Season.myanimelist_id == anime_id)
                ),
            )
        ).all()
        max_episode_number = 0
        for watched_episode in watched_episodes:
            episode_number = (
                watched_episode.myanimelist_episode_number
                or watched_episode.episode_number
                or 0
            )
            if episode_number > max_episode_number:
                max_episode_number = int(episode_number)
        if max_episode_number > 0:
            updates[anime_id] = max_episode_number

    if updates:
        logger.info("Collected MyAnimeList watch updates: %s", updates)
    elif (
        (target_episode is not None and target_episode.watched)
        or (target_movie is not None and target_movie.watched)
        or any(ep.watched for ep in (affected_episodes or []))
    ):
        logger.debug(
            "No MyAnimeList IDs mapped for watched item(s); skipping MAL update collection"
        )

    return updates


def _recount_episode_watched(connection: Session, episode: Episode) -> None:
    """Refresh a season's watched counter and the series watched count."""
    season = episode.season
    if season is None:
        return
    season.watched_episode_count = (
        connection.scalar(
            select(func.count(Episode.id)).where(
                Episode.season_id == season.id, Episode.watched.is_(True)
            )
        )
        or 0
    )
    series_total = (
        connection.scalar(
            select(func.count(Episode.id))
            .join(Season, Season.id == Episode.season_id)
            .where(Season.series_id == season.series_id, Episode.watched.is_(True))
        )
        or 0
    )
    connection.execute(
        update(Series)
        .where(Series.id == season.series_id)
        .values(watched_count=series_total)
    )


def list_watch_events(
    connection: Session,
    media_type: str,
    media_identifier: int,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Return recent watch events for a media item, newest first."""
    statement = (
        select(WatchEvent)
        .where(
            WatchEvent.media_type == media_type,
            WatchEvent.media_id == media_identifier,
        )
        .order_by(WatchEvent.timestamp.desc())
        .limit(limit)
    )
    return [watch_event_to_dict(event) for event in connection.scalars(statement).all()]


def get_watch_state(
    connection: Session, media_type: str, media_identifier: int
) -> dict[str, Any]:
    """Return the cumulative watch state for an episode, movie, season, or series."""
    watched = False
    position_seconds: float | None = None
    last_played_at: float | None = None
    if media_type == "episode":
        episode = connection.get(Episode, media_identifier)
        if episode is not None:
            watched = bool(episode.watched)
            position_seconds = episode.resume_position_seconds
            last_played_at = episode.last_played_at
    elif media_type == "movie":
        movie = connection.get(Movie, media_identifier)
        if movie is not None:
            watched = bool(movie.watched)
            position_seconds = movie.resume_position_seconds
            last_played_at = movie.last_played_at
    elif media_type == "season":
        season = connection.get(Season, media_identifier)
        if season is not None:
            today_iso = datetime.now(UTC).date().isoformat()
            episodes_in_season = connection.scalars(
                select(Episode)
                .where(Episode.season_id == season.id)
                .options(selectinload(Episode.media_files))
            ).all()
            aired_episodes = [
                episode
                for episode in episodes_in_season
                if not _is_episode_unaired(episode, today_iso)
            ]
            total_count = len(aired_episodes)
            watched_count = len(
                [episode for episode in aired_episodes if episode.watched]
            )
            watched = bool(total_count > 0 and watched_count >= total_count)
    elif media_type == "series":
        series = connection.get(Series, media_identifier)
        if series is not None:
            today_iso = datetime.now(UTC).date().isoformat()
            series_episodes = connection.scalars(
                select(Episode)
                .join(Season, Season.id == Episode.season_id)
                .where(Season.series_id == series.id)
                .options(selectinload(Episode.media_files))
            ).all()
            aired_episodes = [
                episode
                for episode in series_episodes
                if not _is_episode_unaired(episode, today_iso)
            ]
            total_episodes_count = len(aired_episodes)
            watched_count = len(
                [episode for episode in aired_episodes if episode.watched]
            )
            watched = bool(
                total_episodes_count > 0 and watched_count >= total_episodes_count
            )
    recent = list_watch_events(connection, media_type, media_identifier, limit=1)
    event_count = (
        connection.scalar(
            select(func.count(WatchEvent.id)).where(
                WatchEvent.media_type == media_type,
                WatchEvent.media_id == media_identifier,
            )
        )
        or 0
    )
    return {
        "media_type": media_type,
        "media_id": media_identifier,
        "watched": watched,
        "position_seconds": position_seconds,
        "last_played_at": last_played_at,
        "last_event": recent[0]["event"] if recent else None,
        "event_count": int(event_count),
    }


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


def _sync_series_tmdb_fallback(
    series_record: dict[str, Any],
    tmdb_identifier: str,
    tmdb_client: Any,
) -> dict[str, Any]:
    """Fallback in-memory synchronization matching episode dictionaries against TMDB.

    Used when the series directory cannot be resolved or the scanner pipeline fails.
    """
    import copy

    result_record = copy.deepcopy(series_record)
    seasons_dictionary: dict[str, Any] = result_record.get("seasons", {})

    for season_folder_name, season_data_dictionary in seasons_dictionary.items():
        if season_folder_name.lower() == "specials":
            target_season_number: int = 0
        else:
            parsed_season_match = re.search(r"\d+", season_folder_name)
            target_season_number = (
                int(parsed_season_match.group()) if parsed_season_match else -1
            )

        if target_season_number < 0:
            continue

        try:
            fetched_episodes_list = tmdb_client.get_episodes(
                tmdb_identifier, target_season_number
            )
            if not isinstance(fetched_episodes_list, list):
                fetched_episodes_list = []
        except Exception:
            logger.exception(
                "Failed to fetch TMDB episodes for season %s of series %s",
                target_season_number,
                tmdb_identifier,
            )
            fetched_episodes_list = []

        if not fetched_episodes_list:
            continue

        for episode_item_dictionary in season_data_dictionary.get("episodes", []):
            episode_filename: str = str(
                episode_item_dictionary.get("name")
                or Path(str(episode_item_dictionary.get("path", ""))).name
            )
            matched_tmdb_episode: dict[str, Any] | None = None

            episode_number_match = re.search(r"[Ss]\d+[Ee](\d+)", episode_filename)
            if episode_number_match:
                target_episode_number: int = int(episode_number_match.group(1))
                for candidate_episode in fetched_episodes_list:
                    if candidate_episode.get("episode_number") == target_episode_number:
                        matched_tmdb_episode = candidate_episode
                        break
            elif episode_item_dictionary.get("episode_number") is not None:
                target_episode_number = int(episode_item_dictionary["episode_number"])
                for candidate_episode in fetched_episodes_list:
                    if candidate_episode.get("episode_number") == target_episode_number:
                        matched_tmdb_episode = candidate_episode
                        break

            if matched_tmdb_episode is None:
                stem_lower: str = Path(episode_filename).stem.lower()
                for candidate_episode in fetched_episodes_list:
                    candidate_name: str = str(
                        candidate_episode.get("name") or ""
                    ).lower()
                    if candidate_name and candidate_name in stem_lower:
                        matched_tmdb_episode = candidate_episode
                        break

            if matched_tmdb_episode:
                matched_identifier_string: str = str(matched_tmdb_episode.get("id", ""))
                episode_item_dictionary["tmdb_identifier"] = matched_identifier_string
                episode_item_dictionary["tmdb_episode_identifier"] = (
                    matched_identifier_string
                )
                if matched_tmdb_episode.get("name"):
                    episode_item_dictionary["name"] = matched_tmdb_episode["name"]
                    episode_item_dictionary["tmdb_name"] = matched_tmdb_episode["name"]
                if matched_tmdb_episode.get("episode_number") is not None:
                    episode_item_dictionary["episode_number"] = matched_tmdb_episode[
                        "episode_number"
                    ]
                    episode_item_dictionary["tmdb_number"] = matched_tmdb_episode[
                        "episode_number"
                    ]
                if matched_tmdb_episode.get("air_date"):
                    episode_item_dictionary["air_date"] = matched_tmdb_episode[
                        "air_date"
                    ]
                if matched_tmdb_episode.get("runtime"):
                    episode_item_dictionary["runtime"] = matched_tmdb_episode["runtime"]
                if matched_tmdb_episode.get("overview") is not None:
                    episode_item_dictionary["overview"] = matched_tmdb_episode[
                        "overview"
                    ]

        try:
            from lan_streamer.scanner.pass2_metadata import (
                _create_tmdb_placeholder_episodes,
            )

            season_metadata = season_data_dictionary.get("metadata", {})
            placeholders = _create_tmdb_placeholder_episodes(
                fetched_episodes_list,
                season_data_dictionary.get("episodes", []),
                season_folder_name,
                season_metadata,
                show_future_episodes=True,
            )
            season_data_dictionary["episodes"].extend(placeholders)
        except ImportError, AttributeError, ValueError, KeyError, RuntimeError:
            logger.debug(
                "Could not create placeholder episodes in fallback sync for season %s",
                season_folder_name,
            )

    return result_record


def set_series_metadata_match(
    connection: Session,
    series_identifier: int,
    tmdb_identifier: str,
    enrichment: dict[str, Any],
    tmdb_client: Any = None,
    tmdb_details: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Apply a manual TMDB match to a series row and synchronize all episodes.

    Matches desktop behavior: stubs are re-discovered and matched against the
    fresh TMDB metadata so that correct episode names replace any previous names.
    The series metadata is locked upon completion.
    """
    series = connection.get(Series, series_identifier)
    if series is None:
        return None

    series.tmdb_identifier = tmdb_identifier
    series.name = enrichment.get("name", series.name)
    series.overview = enrichment.get("overview", series.overview)
    series.poster_path = enrichment.get("poster_path", series.poster_path)
    series.backdrop_path = enrichment.get("backdrop_path", series.backdrop_path)
    series.year = enrichment.get("year", series.year)
    series.status = enrichment.get("status", series.status) or series.status
    series.air_date_first = enrichment.get("air_date_first", series.air_date_first)
    series.air_date_last = enrichment.get("air_date_last", series.air_date_last)

    if tmdb_client is None:
        try:
            from lan_streamer.providers.tmdb import tmdb_client as default_tmdb_client

            tmdb_client = default_tmdb_client
        except ImportError, AttributeError:
            tmdb_client = None

    tmdb_series_data: dict[str, Any] | None = tmdb_details
    if tmdb_series_data is None and tmdb_client is not None:
        try:
            tmdb_series_data = tmdb_client.get_series_by_id(tmdb_identifier)
        except Exception:
            logger.exception(
                "Failed to fetch TMDB series data for series_id=%s tmdb_identifier=%s",
                series_identifier,
                tmdb_identifier,
            )
            tmdb_series_data = None

    series_record = _series_to_scanner_dict(series)
    target_metadata = series_record.get("metadata", series_record)
    target_metadata["locked_metadata"] = False
    target_metadata.pop("tmdb_episode_group_id", None)
    for _season_name, season_data in list(series_record.get("seasons", {}).items()):
        season_data.get("metadata", {}).pop("tmdb_identifier", None)
        filtered_episodes: list[dict[str, Any]] = []
        for single_episode in season_data.get("episodes", []):
            if single_episode.get("path"):
                for field_key in [
                    "tmdb_name",
                    "tmdb_identifier",
                    "tmdb_episode_identifier",
                    "tmdb_number",
                    "air_date",
                    "runtime",
                ]:
                    single_episode.pop(field_key, None)
                filtered_episodes.append(single_episode)
        season_data["episodes"] = filtered_episodes

    series_directory: Path | None = None
    if series.path and Path(series.path).is_dir():
        series_directory = Path(series.path)
    elif series.library and series.library.root_path:
        candidate_directory = Path(series.library.root_path) / series.folder_name
        if candidate_directory.is_dir():
            series_directory = candidate_directory

    synced_series_data: dict[str, Any] | None = None
    if series_directory is not None and tmdb_series_data is not None:
        try:
            from lan_streamer.scanner.pass1_file_discovery import scan_series_pass1
            from lan_streamer.scanner.pass2_metadata import scan_series_pass2
            from lan_streamer.services.metadata_updates import clean_series_data

            pass1_result = scan_series_pass1(
                series_directory,
                existing_series_data=series_record,
                force_refresh=True,
            )
            if pass1_result is not None:
                pass2_result = scan_series_pass2(
                    series_directory,
                    existing_series_data=pass1_result,
                    tmdb_series=tmdb_series_data,
                    force_refresh=True,
                    single_item_refresh=True,
                    show_future_episodes=True,
                )
                if pass2_result is not None:
                    synced_series_data = clean_series_data(pass2_result) or pass2_result
        except Exception:
            logger.exception(
                "Scanner pipeline execution failed for series %s; attempting fallback",
                series.folder_name,
            )
            synced_series_data = None

    if synced_series_data is None and tmdb_client is not None:
        synced_series_data = _sync_series_tmdb_fallback(
            series_record, tmdb_identifier, tmdb_client
        )

    if synced_series_data is not None:
        _upsert_seasons(connection, series, synced_series_data.get("seasons", {}))
        synced_metadata = synced_series_data.get("metadata", {})
        if synced_metadata.get("name") and not enrichment.get("name"):
            series.name = synced_metadata["name"]
        if synced_metadata.get("overview") and not enrichment.get("overview"):
            series.overview = synced_metadata["overview"]
        if synced_metadata.get("poster_path") and not enrichment.get("poster_path"):
            series.poster_path = synced_metadata["poster_path"]
        if synced_metadata.get("backdrop_path") and not enrichment.get("backdrop_path"):
            series.backdrop_path = synced_metadata["backdrop_path"]

    series.locked_metadata = True
    connection.flush()
    logger.info(
        "Applied series metadata match series_id=%s tmdb_identifier=%s",
        series_identifier,
        tmdb_identifier,
    )
    return series_to_dict(series)


def set_movie_metadata_match(
    connection: Session,
    movie_identifier: int,
    tmdb_identifier: str,
    enrichment: dict[str, Any],
) -> dict[str, Any] | None:
    """Apply a manual TMDB match to a movie row."""
    movie = connection.get(Movie, movie_identifier)
    if movie is None:
        return None
    movie.tmdb_identifier = tmdb_identifier
    movie.locked_metadata = True
    movie.name = enrichment.get("name", movie.name)
    movie.overview = enrichment.get("overview", movie.overview)
    movie.poster_path = enrichment.get("poster_path", movie.poster_path)
    movie.backdrop_path = enrichment.get("backdrop_path", movie.backdrop_path)
    movie.year = enrichment.get("year", movie.year)
    if enrichment.get("runtime_seconds"):
        movie.runtime_seconds = enrichment["runtime_seconds"]
    connection.flush()
    logger.info(
        "Applied movie metadata match movie_id=%s tmdb_identifier=%s",
        movie_identifier,
        tmdb_identifier,
    )
    return movie_to_dict(movie)


def find_series_entity(
    connection: Session,
    series_identifier: int | None = None,
    name: str | None = None,
    path: str | None = None,
) -> Series | None:
    """Find a :class:`Series` row by primary key, filesystem path, name, or folder_name."""
    if series_identifier is not None:
        series_entity = connection.get(Series, series_identifier)
        if series_entity is not None:
            return series_entity
    if path:
        series_entity = connection.scalars(
            select(Series).where(Series.path == path)
        ).first()
        if series_entity is not None:
            return series_entity
    if name:
        series_entity = connection.scalars(
            select(Series).where(or_(Series.name == name, Series.folder_name == name))
        ).first()
        if series_entity is not None:
            return series_entity
    return None


def find_movie_entity(
    connection: Session,
    movie_identifier: int | None = None,
    name: str | None = None,
    path: str | None = None,
) -> Movie | None:
    """Find a :class:`Movie` row by primary key, filesystem path, name, or folder_name."""
    if movie_identifier is not None:
        movie_entity = connection.get(Movie, movie_identifier)
        if movie_entity is not None:
            return movie_entity
    if path:
        movie_entity = connection.scalars(
            select(Movie).where(Movie.path == path)
        ).first()
        if movie_entity is not None:
            return movie_entity
    if name:
        movie_entity = connection.scalars(
            select(Movie).where(or_(Movie.name == name, Movie.folder_name == name))
        ).first()
        if movie_entity is not None:
            return movie_entity
    return None


def get_rename_source(
    connection: Session, media_type: str, media_identifier: int
) -> tuple[dict[str, Any], str] | None:
    """Return the rename source dict for a media item.

    For series the result mirrors the scanner-shaped dict the desktop
    renamer consumes: ``seasons`` keyed by season name, episodes as a list
    carrying ``versions``. The second tuple item is the display name used as
    the default rename template title.
    """
    if media_type == "series":
        detail = get_series(connection, media_identifier)
        if detail is None:
            return None
        seasons: dict[str, Any] = {}
        for season in detail["seasons"]:
            label = (
                str(season.get("name")) or f"Season {season.get('season_number', 0)}"
            )
            episodes = []
            for episode in season["episodes"]:
                episode["tmdb_number"] = episode.get("tmdb_number") or episode.get(
                    "episode_number"
                )
                episodes.append(episode)
            seasons[label] = {
                "season_number": season["season_number"],
                "episodes": episodes,
            }
        series_dict = {
            "metadata": {
                "tmdb_name": detail.get("name"),
                "name": detail.get("name"),
                "tmdb_identifier": detail.get("tmdb_identifier"),
            },
            "name": detail.get("name"),
            "folder_name": detail.get("folder_name"),
            "seasons": seasons,
        }
        return series_dict, str(detail.get("name") or "Unknown Series")
    return None


def get_episode_meta(
    connection: Session, episode_identifier: int
) -> tuple[str | None, int | None, int | None, str | None]:
    """Resolve TMDB subtitle-search context for an episode.

    Returns ``(series_tmdb_identifier, season_number, episode_number,
    display_name)`` using the series' resolved TMDB identifier.
    """
    episode = connection.get(Episode, episode_identifier)
    if episode is None or episode.season is None:
        return (None, None, None, None)
    season = episode.season
    series = season.series
    display_name = (
        str(episode.name)
        or f"{series.name} S{season.season_number}E{episode.episode_number}"
    )
    return (
        series.tmdb_identifier,
        season.season_number,
        episode.tmdb_number or episode.episode_number,
        display_name,
    )


def get_movie_meta(
    connection: Session, movie_identifier: int
) -> tuple[str | None, None, None, str | None]:
    """Resolve TMDB subtitle-search context for a movie."""
    movie = connection.get(Movie, movie_identifier)
    if movie is None:
        return (None, None, None, None)
    return (movie.tmdb_identifier, None, None, str(movie.name))


def get_episode_media_path(connection: Session, episode_identifier: int) -> Path | None:
    """Return the primary (preferred active) media file path for an episode."""
    media_file = connection.scalars(
        select(MediaFile)
        .where(
            MediaFile.media_type == "episode",
            MediaFile.media_id == episode_identifier,
            MediaFile.active.is_(True),
        )
        .order_by(MediaFile.id)
    ).first()
    if media_file is not None:
        return Path(media_file.path)
    episode = connection.get(Episode, episode_identifier)
    return Path(episode.path) if episode is not None and episode.path else None


def get_movie_media_path(connection: Session, movie_identifier: int) -> Path | None:
    """Return the primary (preferred active) media file path for a movie."""
    media_file = connection.scalars(
        select(MediaFile)
        .where(
            MediaFile.media_type == "movie",
            MediaFile.media_id == movie_identifier,
            MediaFile.active.is_(True),
        )
        .order_by(MediaFile.id)
    ).first()
    if media_file is not None:
        return Path(media_file.path)
    movie = connection.get(Movie, movie_identifier)
    return Path(movie.path) if movie is not None and movie.path else None


def apply_manual_metadata_mappings(
    connection: Session,
    series_identifier: int,
    episode_mappings: list[Any],
) -> dict[str, Any] | None:
    """Apply manual metadata mappings to episodes in a series and lock metadata.

    Matches desktop behavior: maps TMDB episode information onto local episode records
    by matching file path or episode identifier, locks the series metadata, and updates
    the series TMDB identifier if provided.
    """
    series = connection.get(Series, series_identifier)
    if series is None:
        return None

    episode_by_path: dict[str, Episode] = {}
    episode_by_identifier: dict[int, Episode] = {}
    for season in series.seasons:
        for episode in season.episodes:
            episode_by_identifier[episode.id] = episode
            if episode.path:
                episode_by_path[episode.path] = episode
            for media_file in episode.media_files:
                if media_file.path:
                    episode_by_path[media_file.path] = episode

    mapped_series_tmdb_identifier: str | None = None
    modified_count = 0

    for mapping_data in episode_mappings:
        mapping_dictionary = (
            mapping_data.model_dump()
            if hasattr(mapping_data, "model_dump")
            else dict(mapping_data)
        )
        target_path = mapping_dictionary.get("path")
        episode_identifier = mapping_dictionary.get("episode_identifier")

        target_episode: Episode | None = None
        if target_path and target_path in episode_by_path:
            target_episode = episode_by_path[target_path]
        elif episode_identifier and episode_identifier in episode_by_identifier:
            target_episode = episode_by_identifier[episode_identifier]

        if target_episode is None:
            continue

        if mapping_dictionary.get("name"):
            target_episode.name = mapping_dictionary["name"]
        if mapping_dictionary.get("episode_number") is not None:
            target_episode.episode_number = mapping_dictionary["episode_number"]
            target_episode.tmdb_number = mapping_dictionary["episode_number"]
        if mapping_dictionary.get("overview") is not None:
            target_episode.overview = mapping_dictionary["overview"]
        if mapping_dictionary.get("air_date") is not None:
            target_episode.air_date = mapping_dictionary["air_date"]
        if mapping_dictionary.get("runtime_seconds") is not None:
            target_episode.runtime_seconds = mapping_dictionary["runtime_seconds"]

        if mapping_dictionary.get("tmdb_episode_identifier") is not None:
            target_episode.tmdb_episode_identifier = str(
                mapping_dictionary["tmdb_episode_identifier"]
            )
        if mapping_dictionary.get("myanimelist_anime_id") is not None:
            target_episode.myanimelist_anime_id = mapping_dictionary[
                "myanimelist_anime_id"
            ]
        if mapping_dictionary.get("myanimelist_episode_number") is not None:
            target_episode.myanimelist_episode_number = mapping_dictionary[
                "myanimelist_episode_number"
            ]
        if mapping_dictionary.get("watched") is not None:
            target_episode.watched = bool(mapping_dictionary["watched"])
            _recount_episode_watched(connection, target_episode)
        if (
            mapping_dictionary.get("myanimelist_id") is not None
            and target_episode.season is not None
        ):
            target_episode.season.myanimelist_id = mapping_dictionary["myanimelist_id"]

        if mapping_dictionary.get("tmdb_identifier"):
            mapped_series_tmdb_identifier = str(mapping_dictionary["tmdb_identifier"])

        modified_count += 1

    if mapped_series_tmdb_identifier:
        series.tmdb_identifier = mapped_series_tmdb_identifier

    series.locked_metadata = True
    connection.flush()
    logger.info(
        "Applied manual metadata mappings for series %s (%d episodes updated)",
        series_identifier,
        modified_count,
    )
    return series_to_dict(series)


def apply_manual_episode_mappings(
    connection: Session,
    episode_mappings: list[Any],
) -> dict[str, int]:
    """Apply manual metadata and watch mappings across episodes by path or identifier.

    Locks series metadata for all affected parent series.
    Returns stats with count of modified episodes and affected series.
    """
    modified_count = 0
    affected_series_identifiers: set[int] = set()

    for mapping_data in episode_mappings:
        mapping_dictionary = (
            mapping_data.model_dump()
            if hasattr(mapping_data, "model_dump")
            else dict(mapping_data)
        )
        target_path = mapping_dictionary.get("path")
        episode_identifier = mapping_dictionary.get("episode_identifier")

        target_episode: Episode | None = None
        if target_path:
            target_episode = connection.scalars(
                select(Episode).where(Episode.path == target_path)
            ).first()
            if target_episode is None:
                media_file_row = connection.scalars(
                    select(MediaFile).where(
                        MediaFile.path == target_path, MediaFile.media_type == "episode"
                    )
                ).first()
                if media_file_row and media_file_row.media_id:
                    target_episode = connection.get(Episode, media_file_row.media_id)
        if target_episode is None and episode_identifier:
            target_episode = connection.get(Episode, episode_identifier)

        if target_episode is None:
            continue

        if mapping_dictionary.get("name"):
            target_episode.name = mapping_dictionary["name"]
        if mapping_dictionary.get("episode_number") is not None:
            target_episode.episode_number = mapping_dictionary["episode_number"]
            target_episode.tmdb_number = mapping_dictionary["episode_number"]
        if mapping_dictionary.get("overview") is not None:
            target_episode.overview = mapping_dictionary["overview"]
        if mapping_dictionary.get("air_date") is not None:
            target_episode.air_date = mapping_dictionary["air_date"]
        if mapping_dictionary.get("runtime_seconds") is not None:
            target_episode.runtime_seconds = mapping_dictionary["runtime_seconds"]

        if mapping_dictionary.get("tmdb_episode_identifier") is not None:
            target_episode.tmdb_episode_identifier = str(
                mapping_dictionary["tmdb_episode_identifier"]
            )
        if mapping_dictionary.get("myanimelist_anime_id") is not None:
            target_episode.myanimelist_anime_id = mapping_dictionary[
                "myanimelist_anime_id"
            ]
        if mapping_dictionary.get("myanimelist_episode_number") is not None:
            target_episode.myanimelist_episode_number = mapping_dictionary[
                "myanimelist_episode_number"
            ]
        if mapping_dictionary.get("watched") is not None:
            target_episode.watched = bool(mapping_dictionary["watched"])
            _recount_episode_watched(connection, target_episode)
        if (
            mapping_dictionary.get("myanimelist_id") is not None
            and target_episode.season is not None
        ):
            target_episode.season.myanimelist_id = mapping_dictionary["myanimelist_id"]

        if target_episode.season and target_episode.season.series:
            parent_series = target_episode.season.series
            parent_series.locked_metadata = True
            if mapping_dictionary.get("tmdb_identifier"):
                parent_series.tmdb_identifier = str(
                    mapping_dictionary["tmdb_identifier"]
                )
            affected_series_identifiers.add(parent_series.id)

        modified_count += 1

    connection.flush()
    logger.info(
        "Applied manual episode mappings: %d episodes updated across %d series",
        modified_count,
        len(affected_series_identifiers),
    )
    return {
        "modified_episodes": modified_count,
        "affected_series": len(affected_series_identifiers),
    }


def _delete_polymorphic_children(
    connection: Session,
    episode_identifiers: list[int],
    movie_identifiers: list[int],
) -> tuple[int, int]:
    """Delete MediaFile, Subtitle, and WatchEvent rows for deleted episodes/movies."""
    deleted_media_files = 0
    deleted_subtitles = 0
    if episode_identifiers:
        media_file_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(MediaFile).where(
                    MediaFile.media_type == "episode",
                    MediaFile.media_id.in_(episode_identifiers),
                )
            ),
        )
        deleted_media_files += int(media_file_result.rowcount or 0)
        subtitle_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(Subtitle).where(
                    Subtitle.media_type == "episode",
                    Subtitle.media_id.in_(episode_identifiers),
                )
            ),
        )
        deleted_subtitles += int(subtitle_result.rowcount or 0)
        connection.execute(
            delete(WatchEvent).where(
                WatchEvent.media_type == "episode",
                WatchEvent.media_id.in_(episode_identifiers),
            )
        )
    if movie_identifiers:
        media_file_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(MediaFile).where(
                    MediaFile.media_type == "movie",
                    MediaFile.media_id.in_(movie_identifiers),
                )
            ),
        )
        deleted_media_files += int(media_file_result.rowcount or 0)
        subtitle_result = cast(
            "CursorResult[Any]",
            connection.execute(
                delete(Subtitle).where(
                    Subtitle.media_type == "movie",
                    Subtitle.media_id.in_(movie_identifiers),
                )
            ),
        )
        deleted_subtitles += int(subtitle_result.rowcount or 0)
        connection.execute(
            delete(WatchEvent).where(
                WatchEvent.media_type == "movie",
                WatchEvent.media_id.in_(movie_identifiers),
            )
        )
    return deleted_media_files, deleted_subtitles


def _collect_library_child_identifiers(
    connection: Session, library_identifier: int
) -> tuple[list[int], list[int]]:
    """Return (episode_identifiers, movie_identifiers) belonging to a library."""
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


def list_custom_collections(connection: Session) -> list[dict[str, Any]]:
    """Return all custom collections with their member movie names."""
    collections = connection.scalars(
        select(CustomCollection)
        .options(
            selectinload(CustomCollection.items).selectinload(
                CustomCollectionItem.movie
            )
        )
        .order_by(CustomCollection.name)
    ).all()
    results: list[dict[str, Any]] = []
    for collection in collections:
        sorted_items = sorted(
            collection.items,
            key=lambda item: (item.sort_order or 0, item.id),
        )
        movie_names = [
            item.movie.name or item.movie.folder_name
            for item in sorted_items
            if item.movie is not None
        ]
        results.append(
            {
                "id": collection.id,
                "name": collection.name,
                "overview": collection.overview or "",
                "poster_path": collection.poster_path or "",
                "created_at": collection.created_at,
                "movie_names": movie_names,
            }
        )
    return results


def create_custom_collection(
    connection: Session, name: str, overview: str = ""
) -> dict[str, Any]:
    """Create a custom collection or return the existing one with matching name."""
    cleaned_name = name.strip()
    if not cleaned_name:
        raise ValueError("Collection name cannot be empty.")

    existing = connection.scalar(
        select(CustomCollection).where(
            func.lower(CustomCollection.name) == cleaned_name.lower()
        )
    )
    if existing is not None:
        return {
            "id": existing.id,
            "name": existing.name,
            "overview": existing.overview or "",
            "poster_path": existing.poster_path or "",
            "created_at": existing.created_at,
        }

    collection = CustomCollection(
        name=cleaned_name,
        overview=overview.strip() or None,
    )
    connection.add(collection)
    connection.commit()
    connection.refresh(collection)
    return {
        "id": collection.id,
        "name": collection.name,
        "overview": collection.overview or "",
        "poster_path": collection.poster_path or "",
        "created_at": collection.created_at,
    }


def delete_custom_collection(connection: Session, collection_id: int) -> bool:
    """Delete a custom collection by ID. Returns True if deleted."""
    collection = connection.get(CustomCollection, collection_id)
    if collection is None:
        return False
    connection.delete(collection)
    connection.commit()
    return True


def set_custom_collection_poster(
    connection: Session,
    poster_path: str,
    collection_id: int | None = None,
    collection_name: str | None = None,
) -> dict[str, Any] | None:
    """Update the ``poster_path`` on a custom collection matched by ID or name."""
    collection: CustomCollection | None = None
    if collection_id is not None:
        collection = connection.get(CustomCollection, collection_id)
    if collection is None and collection_name:
        cleaned_name = collection_name.strip()
        if cleaned_name:
            collection = connection.scalar(
                select(CustomCollection).where(
                    func.lower(CustomCollection.name) == cleaned_name.lower()
                )
            )
    if collection is None:
        return None
    collection.poster_path = poster_path.strip() or None
    connection.commit()
    connection.refresh(collection)
    return {
        "id": collection.id,
        "name": collection.name,
        "overview": collection.overview or "",
        "poster_path": collection.poster_path or "",
        "created_at": collection.created_at,
    }


def set_movie_custom_collections(
    connection: Session,
    collection_names: list[str],
    movie_id: int | None = None,
    movie_path: str | None = None,
    movie_name: str | None = None,
) -> dict[str, Any] | None:
    """Replace the custom collections assigned to a movie on the agent."""
    movie: Movie | None = None
    if movie_id is not None:
        movie = connection.scalar(
            select(Movie)
            .where(Movie.id == movie_id)
            .options(selectinload(Movie.custom_collection_items))
        )
    if movie is None and movie_path:
        movie = connection.scalar(
            select(Movie)
            .where(Movie.path == movie_path)
            .options(selectinload(Movie.custom_collection_items))
        )
    if movie is None and movie_name:
        movie = connection.scalar(
            select(Movie)
            .where((Movie.name == movie_name) | (Movie.folder_name == movie_name))
            .options(selectinload(Movie.custom_collection_items))
        )
    if movie is None:
        return None

    cleaned_names: list[str] = []
    seen_lower: set[str] = set()
    for raw_name in collection_names:
        trimmed = raw_name.strip()
        if trimmed and trimmed.lower() not in seen_lower:
            seen_lower.add(trimmed.lower())
            cleaned_names.append(trimmed)

    target_collections: list[CustomCollection] = []
    for target_name in cleaned_names:
        collection = connection.scalar(
            select(CustomCollection).where(
                func.lower(CustomCollection.name) == target_name.lower()
            )
        )
        if collection is None:
            collection = CustomCollection(name=target_name)
            connection.add(collection)
            connection.flush()
        target_collections.append(collection)

    target_ids = {collection.id for collection in target_collections}
    existing_by_id = {
        item.collection_id: item for item in movie.custom_collection_items
    }
    for existing_id, existing_item in list(existing_by_id.items()):
        if existing_id not in target_ids:
            connection.delete(existing_item)

    assigned: list[dict[str, Any]] = []
    for collection in target_collections:
        matched_item = existing_by_id.get(collection.id)
        if matched_item is None:
            max_order = connection.scalar(
                select(
                    func.coalesce(func.max(CustomCollectionItem.sort_order), -1)
                ).where(CustomCollectionItem.collection_id == collection.id)
            )
            next_order = int(max_order if max_order is not None else -1) + 1
            connection.add(
                CustomCollectionItem(
                    collection_id=collection.id,
                    movie_id=movie.id,
                    sort_order=next_order,
                )
            )
            assigned.append(
                {
                    "id": collection.id,
                    "name": collection.name,
                    "sort_order": next_order,
                }
            )
        else:
            assigned.append(
                {
                    "id": collection.id,
                    "name": collection.name,
                    "sort_order": matched_item.sort_order,
                }
            )

    connection.commit()
    return {
        "movie_id": movie.id,
        "library_id": movie.library_id,
        "custom_collections": assigned,
    }


_CAST_JOB_TO_ROLE: dict[str, str] = {
    "Director": "director",
    "Writer": "writer",
    "Screenplay": "writer",
    "Story": "writer",
    "Producer": "producer",
    "Executive Producer": "producer",
    "Creator": "creator",
}


def get_or_create_person(
    connection: Session,
    *,
    tmdb_identifier: int | None,
    name: str,
    profile_path: str | None = None,
) -> Person:
    """Return an existing :class:`Person` by TMDB ID or name, or create one."""
    person: Person | None = None
    if tmdb_identifier is not None:
        person = connection.scalar(
            select(Person).where(Person.tmdb_identifier == tmdb_identifier)
        )
    if person is None:
        person = connection.scalar(select(Person).where(Person.name == name))

    if person is not None:
        if profile_path and not person.profile_path:
            person.profile_path = profile_path
        if tmdb_identifier is not None and person.tmdb_identifier is None:
            person.tmdb_identifier = tmdb_identifier
        return person

    person = Person(
        tmdb_identifier=tmdb_identifier,
        name=name,
        profile_path=profile_path,
        updated_at=time.time(),
    )
    connection.add(person)
    connection.flush()
    return person


def sync_media_cast_from_tmdb_credits(
    connection: Session,
    credits_data: dict[str, Any],
    *,
    series_id: int | None = None,
    movie_id: int | None = None,
    profile_downloader: Any = None,
    max_cast: int = 20,
    max_crew: int = 10,
) -> int:
    """Replace and store TMDB credits in ``people`` and ``media_cast``."""
    if series_id is not None:
        connection.execute(delete(MediaCast).where(MediaCast.series_id == series_id))
    elif movie_id is not None:
        connection.execute(delete(MediaCast).where(MediaCast.movie_id == movie_id))
    else:
        return 0

    raw_entries: list[tuple[dict[str, Any], str, str | None, str | None, int]] = []
    for index, member in enumerate((credits_data.get("cast") or [])[:max_cast]):
        if isinstance(member, dict) and member.get("name"):
            raw_entries.append(
                (
                    member,
                    "actor",
                    member.get("character"),
                    None,
                    member.get("order", index),
                )
            )

    crew_index = 0
    for member in credits_data.get("crew") or []:
        if crew_index >= max_crew:
            break
        if not isinstance(member, dict) or not member.get("name"):
            continue
        job = str(member.get("job") or "")
        role = _CAST_JOB_TO_ROLE.get(job)
        if role is None:
            continue
        raw_entries.append((member, role, None, job, crew_index))
        crew_index += 1

    seen_keys: set[tuple[int, str, str]] = set()
    stored_count = 0
    for member, role, character, credit_job, sort_order in raw_entries:
        raw_tmdb_id = member.get("id")
        person_tmdb_id = int(raw_tmdb_id) if isinstance(raw_tmdb_id, int) else None
        raw_profile = str(member.get("profile_path") or "").strip()
        resolved_profile: str | None = raw_profile or None
        if raw_profile and callable(profile_downloader):
            downloaded = profile_downloader(raw_profile, person_tmdb_id)
            if downloaded:
                resolved_profile = str(downloaded)

        person = get_or_create_person(
            connection,
            tmdb_identifier=person_tmdb_id,
            name=str(member["name"]),
            profile_path=resolved_profile,
        )
        credit_id = str(member.get("credit_id") or "")
        dedup_key = (person.id, role, credit_id)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        connection.add(
            MediaCast(
                person_id=person.id,
                series_id=series_id,
                movie_id=movie_id,
                role=role,
                character=character,
                job=credit_job,
                department=member.get("department"),
                sort_order=int(sort_order) if isinstance(sort_order, int) else 0,
                tmdb_credit_id=credit_id or None,
            )
        )
        stored_count += 1

    connection.commit()
    return stored_count


def list_media_needing_cast(
    connection: Session, library_id: int, media_type: str
) -> list[tuple[int, int]]:
    """Return ``(db_id, tmdb_identifier)`` pairs for items without ``media_cast`` rows."""
    results: list[tuple[int, int]] = []
    if media_type == "movie":
        rows = connection.execute(
            select(Movie.id, Movie.tmdb_identifier).where(
                Movie.library_id == library_id,
                Movie.tmdb_identifier.is_not(None),
                ~Movie.id.in_(
                    select(MediaCast.movie_id).where(MediaCast.movie_id.is_not(None))
                ),
            )
        ).all()
        for row_id, raw_tmdb in rows:
            try:
                if raw_tmdb is not None:
                    results.append((row_id, int(raw_tmdb)))
            except TypeError, ValueError:
                continue
        return results

    rows = connection.execute(
        select(Series.id, Series.tmdb_identifier).where(
            Series.library_id == library_id,
            Series.tmdb_identifier.is_not(None),
            ~Series.id.in_(
                select(MediaCast.series_id).where(MediaCast.series_id.is_not(None))
            ),
        )
    ).all()
    for row_id, raw_tmdb in rows:
        try:
            if raw_tmdb is not None:
                results.append((row_id, int(raw_tmdb)))
        except TypeError, ValueError:
            continue
    return results
