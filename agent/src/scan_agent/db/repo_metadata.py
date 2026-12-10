"""Metadata matching, manual mapping, rename-source, and entity lookup helpers."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import or_, select

from scan_agent.db.models import Episode, MediaFile, Movie, Series
from scan_agent.db.repo_queries import _series_to_scanner_dict, get_series
from scan_agent.db.repo_upsert import _upsert_seasons
from scan_agent.db.repo_watch import _recount_episode_watched
from scan_agent.db.serializers import movie_to_dict, series_to_dict

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _sync_series_tmdb_fallback(
    series_record: dict[str, Any],
    tmdb_identifier: str,
    tmdb_client: Any,
) -> dict[str, Any]:
    """Fallback in-memory synchronization matching episode dictionaries against TMDB."""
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
    """Apply a manual TMDB match to a series row and synchronize all episodes."""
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


def _find_media_entity(
    connection: Session,
    model_cls: type[Series | Movie],
    identifier: int | None = None,
    name: str | None = None,
    path: str | None = None,
) -> Any:
    """Find a :class:`Series` or :class:`Movie` row by ID, path, name, or folder_name."""
    if identifier is not None:
        entity = connection.get(model_cls, identifier)
        if entity is not None:
            return entity
    if path:
        entity = connection.scalars(
            select(model_cls).where(model_cls.path == path)
        ).first()
        if entity is not None:
            return entity
    if name:
        entity = connection.scalars(
            select(model_cls).where(
                or_(model_cls.name == name, model_cls.folder_name == name)
            )
        ).first()
        if entity is not None:
            return entity
    return None


def find_series_entity(
    connection: Session,
    series_identifier: int | None = None,
    name: str | None = None,
    path: str | None = None,
) -> Series | None:
    """Find a :class:`Series` row by primary key, filesystem path, name, or folder_name."""
    entity: Series | None = _find_media_entity(
        connection, Series, identifier=series_identifier, name=name, path=path
    )
    return entity


def find_movie_entity(
    connection: Session,
    movie_identifier: int | None = None,
    name: str | None = None,
    path: str | None = None,
) -> Movie | None:
    """Find a :class:`Movie` row by primary key, filesystem path, name, or folder_name."""
    entity: Movie | None = _find_media_entity(
        connection, Movie, identifier=movie_identifier, name=name, path=path
    )
    return entity


def get_rename_source(
    connection: Session, media_type: str, media_identifier: int
) -> tuple[dict[str, Any], str] | None:
    """Return the rename source dict for a media item."""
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
    """Resolve TMDB subtitle-search context for an episode."""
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


def _get_media_path(
    connection: Session,
    model_cls: type[Episode | Movie],
    media_type: str,
    media_identifier: int,
) -> Path | None:
    """Return the primary (preferred active) media file path for an episode or movie."""
    media_file = connection.scalars(
        select(MediaFile)
        .where(
            MediaFile.media_type == media_type,
            MediaFile.media_id == media_identifier,
            MediaFile.active.is_(True),
        )
        .order_by(MediaFile.id)
    ).first()
    if media_file is not None:
        return Path(media_file.path)
    entity = cast("Episode | Movie | None", connection.get(model_cls, media_identifier))
    return Path(entity.path) if entity is not None and entity.path else None


def get_episode_media_path(connection: Session, episode_identifier: int) -> Path | None:
    """Return the primary (preferred active) media file path for an episode."""
    return _get_media_path(connection, Episode, "episode", episode_identifier)


def get_movie_media_path(connection: Session, movie_identifier: int) -> Path | None:
    """Return the primary (preferred active) media file path for a movie."""
    return _get_media_path(connection, Movie, "movie", movie_identifier)


def _apply_episode_mapping_fields(
    connection: Session,
    target_episode: Episode,
    mapping_dictionary: dict[str, Any],
) -> None:
    """Copy manual mapping fields onto *target_episode* and its season if provided."""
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
        target_episode.myanimelist_anime_id = mapping_dictionary["myanimelist_anime_id"]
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


def apply_manual_metadata_mappings(
    connection: Session,
    series_identifier: int,
    episode_mappings: list[Any],
) -> dict[str, Any] | None:
    """Apply manual metadata mappings to episodes in a series and lock metadata."""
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

        _apply_episode_mapping_fields(connection, target_episode, mapping_dictionary)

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
    """Apply manual metadata and watch mappings across episodes by path or identifier."""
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

        _apply_episode_mapping_fields(connection, target_episode, mapping_dictionary)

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
