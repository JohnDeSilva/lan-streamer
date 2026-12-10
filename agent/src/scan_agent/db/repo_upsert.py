"""Library, series, season, episode, and movie upsert operations."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, select

from scan_agent.db.models import Episode, Library, MediaFile, Movie, Season, Series
from scan_agent.db.repo_media_files import _derive_season_number, _sync_media_files

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _resolve_versions_to_sync(
    existing_media_files: list[MediaFile],
    item_path: str | None,
    versions: list[dict[str, Any]] | None,
) -> tuple[bool, list[dict[str, Any]] | None]:
    """Determine whether MediaFile rows should be synced and which versions to write.

    Multiple video files may map to one episode or movie. When *versions* is
    missing or empty and existing media files are present, preserve them rather
    than collapsing or clearing them.
    """
    if not versions:
        if not existing_media_files and item_path:
            return True, [{"path": item_path}]
        if versions is None or item_path:
            return False, None
    return True, versions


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

    should_sync, versions_to_sync = _resolve_versions_to_sync(
        episode.media_files, episode_path, episode_data.get("versions")
    )
    if not should_sync:
        return len(episode.media_files)
    return _sync_media_files(connection, "episode", episode.id, versions_to_sync)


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
    should_sync, versions_to_sync = _resolve_versions_to_sync(
        movie.media_files, movie_path, movie_data.get("versions")
    )
    if not should_sync:
        return len(movie.media_files)
    return _sync_media_files(connection, "movie", movie.id, versions_to_sync)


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
