"""Background worker that synchronizes remote scan-agent libraries.

Remote library synchronization performs blocking network requests (fetching
the scanner items dictionary from the agent and downloading posters) and a
database write.  Those operations must never run on the Qt UI thread, so the
sync is executed from an :class:`AsyncWorkerBase` worker inside a thread-pool
executor.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from lan_streamer.backend.async_worker_base import AsyncWorkerBase
from lan_streamer.system.async_utils import run_in_executor

logger = logging.getLogger(__name__)


def _download_posters_for_items(
    items_dict: dict[str, Any], library_type: str, agent_url: str
) -> None:
    from lan_streamer.services.scan_agent_client import scan_agent_client

    targets_by_remote_path: dict[str, list[tuple[dict[str, Any], str]]] = {}

    def _register_target(
        target_dict: dict[str, Any], key: str, remote_path: Any
    ) -> None:
        if (
            isinstance(remote_path, str)
            and remote_path
            and not Path(remote_path).is_file()
        ):
            targets_by_remote_path.setdefault(remote_path, []).append(
                (target_dict, key)
            )

    for item_dictionary in items_dict.values():
        if not isinstance(item_dictionary, dict):
            continue
        if library_type == "movie":
            _register_target(
                item_dictionary, "poster_path", item_dictionary.get("poster_path")
            )
            for custom_entry in item_dictionary.get("custom_collections") or []:
                if isinstance(custom_entry, dict):
                    _register_target(
                        custom_entry,
                        "poster_path",
                        custom_entry.get("poster_path"),
                    )
        else:
            series_metadata_dict = item_dictionary.get("metadata", {})
            if isinstance(series_metadata_dict, dict):
                _register_target(
                    series_metadata_dict,
                    "poster_path",
                    series_metadata_dict.get("poster_path"),
                )
            for season_dictionary in item_dictionary.get("seasons", {}).values():
                if not isinstance(season_dictionary, dict):
                    continue
                season_metadata_dict = season_dictionary.get("metadata", {})
                if isinstance(season_metadata_dict, dict):
                    _register_target(
                        season_metadata_dict,
                        "poster_path",
                        season_metadata_dict.get("poster_path"),
                    )

        for cast_entry in item_dictionary.get("cast") or []:
            if isinstance(cast_entry, dict):
                _register_target(
                    cast_entry, "profile_path", cast_entry.get("profile_path")
                )

    if not targets_by_remote_path:
        return

    unique_remote_paths = list(targets_by_remote_path.keys())
    resolved_paths: dict[str, str] = {}
    worker_count = min(8, len(unique_remote_paths))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = {
            executor.submit(
                scan_agent_client.download_poster, agent_url, remote_path
            ): remote_path
            for remote_path in unique_remote_paths
        }
        for future, remote_path in futures.items():
            try:
                local_path = future.result()
            except Exception:
                logger.debug(
                    "Poster download failed for '%s'", remote_path, exc_info=True
                )
                local_path = ""
            if local_path:
                resolved_paths[remote_path] = local_path

    for remote_path, local_path in resolved_paths.items():
        for target_dict, key in targets_by_remote_path[remote_path]:
            target_dict[key] = local_path


def _sync_remote_cast_to_desktop_db(
    items_dict: dict[str, Any],
    library_name: str,
    library_type: str,
) -> None:
    """Persist cast entries received from a remote scan agent into desktop ``people`` / ``media_cast``."""
    from sqlalchemy import delete
    from sqlalchemy.exc import SQLAlchemyError

    from lan_streamer.db.connection import get_session
    from lan_streamer.db.models_cast import MediaCast
    from lan_streamer.db.queries_cast import get_or_create_person

    stored_media_type = "movie" if library_type == "movie" else "series"
    items_with_cast: list[tuple[str, str, str, list[dict[str, Any]]]] = []
    for folder_name, item_data in items_dict.items():
        if not isinstance(item_data, dict):
            continue
        cast_entries = item_data.get("cast")
        if not isinstance(cast_entries, list) or not cast_entries:
            continue
        metadata = (
            item_data.get("metadata", {})
            if isinstance(item_data.get("metadata"), dict)
            else {}
        )
        media_title = str(item_data.get("name") or folder_name).strip()
        if not media_title:
            continue
        tmdb_identifier = str(
            metadata.get("tmdb_identifier") or item_data.get("tmdb_identifier") or ""
        ).strip()
        poster_path = str(
            metadata.get("poster_path") or item_data.get("poster_path") or ""
        ).strip()
        items_with_cast.append(
            (
                media_title,
                tmdb_identifier,
                poster_path,
                [
                    entry
                    for entry in cast_entries
                    if isinstance(entry, dict) and entry.get("name")
                ],
            )
        )

    if not items_with_cast:
        return

    try:
        for media_title, tmdb_identifier, poster_path, cast_entries in items_with_cast:
            person_rows: list[tuple[str, dict[str, Any]]] = []
            for entry in cast_entries:
                raw_tmdb = entry.get("tmdb_identifier")
                if not isinstance(raw_tmdb, int):
                    continue
                profile_path = str(entry.get("profile_path") or "").strip() or None
                person = get_or_create_person(
                    tmdb_identifier=raw_tmdb,
                    name=str(entry["name"]),
                    profile_path=profile_path,
                )
                person_rows.append((person.id, entry))

            with get_session() as session:
                session.execute(
                    delete(MediaCast).where(
                        MediaCast.library_name == library_name,
                        MediaCast.media_type == stored_media_type,
                        MediaCast.media_title == media_title,
                    )
                )
                for index, (person_id, entry) in enumerate(person_rows):
                    session.add(
                        MediaCast(
                            person_id=person_id,
                            library_name=library_name,
                            media_type=stored_media_type,
                            media_title=media_title,
                            media_tmdb_identifier=tmdb_identifier or None,
                            poster_path=poster_path or None,
                            role=str(entry.get("role") or "actor"),
                            character=str(entry.get("character") or "") or None,
                            job=str(entry.get("job") or "") or None,
                            department=str(entry.get("department") or "") or None,
                            sort_order=int(entry.get("sort_order") or index),
                            tmdb_credit_id=str(entry.get("tmdb_credit_id") or "")
                            or None,
                        )
                    )
                session.commit()
    except SQLAlchemyError as error:
        logger.warning(
            "Failed syncing remote cast for library '%s': %s", library_name, error
        )


def _collect_movie_deltas_for_agent(
    combined_items: dict[str, Any],
    raw_agent_items: dict[str, Any] | None,
    mount_mappings: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect watch and metadata deltas for movie libraries to avoid redundant agent sync."""
    from lan_streamer.services.path_mapping_service import map_local_path_to_remote
    from lan_streamer.services.tab_consolidation_service import _extract_movie_merge_key

    watch_events_to_sync: list[dict[str, Any]] = []
    metadata_mappings_to_sync: list[dict[str, Any]] = []

    raw_agent_by_dedup: dict[str, dict[str, Any]] = {}
    if raw_agent_items is not None:
        for raw_name, raw_data in raw_agent_items.items():
            if isinstance(raw_data, dict):
                raw_key = _extract_movie_merge_key(raw_name, raw_data)
                raw_agent_by_dedup[raw_key] = raw_data

    for movie_name, movie_data in combined_items.items():
        if not isinstance(movie_data, dict):
            continue
        movie_dedup_key = _extract_movie_merge_key(movie_name, movie_data)
        remote_movie = (
            (
                raw_agent_items.get(movie_name)
                or raw_agent_by_dedup.get(movie_dedup_key)
                or {}
            )
            if raw_agent_items is not None
            else {}
        )
        if raw_agent_items is not None and not remote_movie:
            continue
        movie_path = remote_movie.get("path") or movie_data.get("path")
        if not movie_path:
            continue

        desktop_watched = bool(movie_data.get("watched"))
        remote_watched = bool(remote_movie.get("watched"))
        desktop_last_played = movie_data.get("last_played_at") or 0
        remote_last_played = remote_movie.get("last_played_at") or 0
        desktop_position = movie_data.get("last_played_position") or 0
        remote_position = remote_movie.get("last_played_position") or 0

        needs_watch_sync = (
            desktop_watched
            and (not remote_watched or desktop_last_played > remote_last_played)
            and not (remote_last_played > desktop_last_played)
        )
        if raw_agent_items is None and desktop_watched:
            needs_watch_sync = True

        needs_position_sync = (
            not desktop_watched
            and not remote_watched
            and desktop_position > 0
            and (
                desktop_last_played > remote_last_played
                or (remote_last_played == 0 and remote_position == 0)
            )
        )
        if raw_agent_items is None and not desktop_watched and desktop_position > 0:
            needs_position_sync = True

        needs_unwatched_sync = (
            not desktop_watched
            and remote_watched
            and desktop_last_played > remote_last_played
        )

        if needs_watch_sync:
            remote_path = map_local_path_to_remote(movie_path, mount_mappings)
            watch_events_to_sync.append(
                {
                    "media_type": "movie",
                    "path": remote_path,
                    "event": "complete",
                    "watched": True,
                    "position_seconds": movie_data.get("last_played_position"),
                }
            )
        elif needs_position_sync:
            remote_path = map_local_path_to_remote(movie_path, mount_mappings)
            watch_events_to_sync.append(
                {
                    "media_type": "movie",
                    "path": remote_path,
                    "event": "stop",
                    "watched": False,
                    "position_seconds": float(desktop_position),
                }
            )
        elif needs_unwatched_sync:
            remote_path = map_local_path_to_remote(movie_path, mount_mappings)
            watch_events_to_sync.append(
                {
                    "media_type": "movie",
                    "path": remote_path,
                    "event": "unwatched",
                    "watched": False,
                    "position_seconds": 0,
                }
            )

        desktop_mal_id = movie_data.get("myanimelist_anime_id")
        remote_mal_id = remote_movie.get("myanimelist_anime_id")
        needs_metadata_sync = bool(
            desktop_mal_id
            and (raw_agent_items is None or desktop_mal_id != remote_mal_id)
        )
        if needs_metadata_sync:
            remote_path = map_local_path_to_remote(movie_path, mount_mappings)
            metadata_mappings_to_sync.append(
                {
                    "path": remote_path,
                    "myanimelist_anime_id": desktop_mal_id,
                    "watched": movie_data.get("watched"),
                }
            )

    return watch_events_to_sync, metadata_mappings_to_sync


def _find_matching_remote_episode(
    episode_data: dict[str, Any],
    remote_episodes_by_number: dict[int, dict[str, Any]],
    remote_episodes_by_path: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Find the matching remote episode by episode number, version path, or primary path."""
    episode_number = episode_data.get("episode_number")
    if episode_number is not None and episode_number in remote_episodes_by_number:
        return remote_episodes_by_number[episode_number]

    for version in episode_data.get("versions", []):
        version_path = version.get("path") if isinstance(version, dict) else None
        if version_path and version_path in remote_episodes_by_path:
            return remote_episodes_by_path[version_path]

    episode_path = episode_data.get("path")
    if episode_path and episode_path in remote_episodes_by_path:
        return remote_episodes_by_path[episode_path]

    return None


def _collect_tv_deltas_for_agent(
    combined_items: dict[str, Any],
    raw_agent_items: dict[str, Any] | None,
    mount_mappings: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect watch and metadata deltas for TV libraries to avoid redundant agent sync."""
    from lan_streamer.services.path_mapping_service import map_local_path_to_remote
    from lan_streamer.services.tab_consolidation_service import (
        _extract_series_merge_key,
    )

    watch_events_to_sync: list[dict[str, Any]] = []
    metadata_mappings_to_sync: list[dict[str, Any]] = []

    raw_agent_by_deduplication: dict[str, dict[str, Any]] = {}
    if raw_agent_items is not None:
        for raw_name, raw_data in raw_agent_items.items():
            if isinstance(raw_data, dict):
                raw_key = _extract_series_merge_key(raw_name, raw_data)
                raw_agent_by_deduplication[raw_key] = raw_data

    for series_name, series_data in combined_items.items():
        if not isinstance(series_data, dict):
            continue
        series_deduplication_key = _extract_series_merge_key(series_name, series_data)
        remote_series = (
            (
                raw_agent_items.get(series_name)
                or raw_agent_by_deduplication.get(series_deduplication_key)
                or {}
            )
            if raw_agent_items is not None
            else {}
        )
        if raw_agent_items is not None and not remote_series:
            continue
        remote_seasons = remote_series.get("seasons", {})

        for season_name, season_data in series_data.get("seasons", {}).items():
            season_mal_identifier = season_data.get("metadata", {}).get(
                "myanimelist_id"
            )
            remote_season = remote_seasons.get(season_name, {})
            remote_season_metadata = (
                remote_season.get("metadata", {})
                if isinstance(remote_season, dict)
                else {}
            )
            remote_season_mal_identifier = remote_season_metadata.get("myanimelist_id")

            remote_episodes_by_number: dict[int, dict[str, Any]] = {}
            remote_episodes_by_path: dict[str, dict[str, Any]] = {}
            if isinstance(remote_season, dict):
                for remote_episode in remote_season.get("episodes", []):
                    episode_number = remote_episode.get("episode_number")
                    if episode_number is not None:
                        remote_episodes_by_number[episode_number] = remote_episode
                    if remote_episode.get("path"):
                        remote_episodes_by_path[remote_episode["path"]] = remote_episode

            for episode_data in season_data.get("episodes", []):
                remote_episode = _find_matching_remote_episode(
                    episode_data,
                    remote_episodes_by_number,
                    remote_episodes_by_path,
                )

                if raw_agent_items is not None and remote_episode is None:
                    continue

                remote_episode_data = remote_episode or {}
                episode_path = remote_episode_data.get("path") or episode_data.get(
                    "path"
                )
                if not episode_path:
                    continue
                desktop_watched = bool(episode_data.get("watched"))
                remote_watched = bool(remote_episode_data.get("watched"))
                desktop_last_played = episode_data.get("last_played_at") or 0
                remote_last_played = remote_episode_data.get("last_played_at") or 0
                desktop_position = episode_data.get("last_played_position") or 0
                remote_position = remote_episode_data.get("last_played_position") or 0

                needs_watch_sync = (
                    desktop_watched
                    and (not remote_watched or desktop_last_played > remote_last_played)
                    and not (remote_last_played > desktop_last_played)
                )
                if raw_agent_items is None and desktop_watched:
                    needs_watch_sync = True

                needs_position_sync = (
                    not desktop_watched
                    and not remote_watched
                    and desktop_position > 0
                    and (
                        desktop_last_played > remote_last_played
                        or (remote_last_played == 0 and remote_position == 0)
                    )
                )
                if (
                    raw_agent_items is None
                    and not desktop_watched
                    and desktop_position > 0
                ):
                    needs_position_sync = True

                needs_unwatched_sync = (
                    not desktop_watched
                    and remote_watched
                    and desktop_last_played > remote_last_played
                )

                if needs_watch_sync:
                    remote_path = map_local_path_to_remote(episode_path, mount_mappings)
                    watch_events_to_sync.append(
                        {
                            "media_type": "episode",
                            "path": remote_path,
                            "event": "complete",
                            "watched": True,
                            "position_seconds": episode_data.get(
                                "last_played_position"
                            ),
                        }
                    )
                elif needs_position_sync:
                    remote_path = map_local_path_to_remote(episode_path, mount_mappings)
                    watch_events_to_sync.append(
                        {
                            "media_type": "episode",
                            "path": remote_path,
                            "event": "stop",
                            "watched": False,
                            "position_seconds": float(desktop_position),
                        }
                    )
                elif needs_unwatched_sync:
                    remote_path = map_local_path_to_remote(episode_path, mount_mappings)
                    watch_events_to_sync.append(
                        {
                            "media_type": "episode",
                            "path": remote_path,
                            "event": "unwatched",
                            "watched": False,
                            "position_seconds": 0,
                        }
                    )

                desktop_tmdb_identifier = episode_data.get("tmdb_episode_identifier")
                remote_tmdb_identifier = remote_episode_data.get(
                    "tmdb_episode_identifier"
                )
                desktop_mal_anime_identifier = episode_data.get("myanimelist_anime_id")
                remote_mal_anime_identifier = remote_episode_data.get(
                    "myanimelist_anime_id"
                )
                desktop_mal_episode_number = episode_data.get(
                    "myanimelist_episode_number"
                )
                remote_mal_episode_number = remote_episode_data.get(
                    "myanimelist_episode_number"
                )

                if raw_agent_items is None:
                    needs_metadata_sync = bool(
                        desktop_tmdb_identifier
                        or desktop_mal_anime_identifier
                        or season_mal_identifier
                    )
                else:
                    needs_metadata_sync = False
                    if (
                        desktop_tmdb_identifier
                        and desktop_tmdb_identifier != remote_tmdb_identifier
                    ):
                        needs_metadata_sync = True
                    if (
                        desktop_mal_anime_identifier
                        and desktop_mal_anime_identifier != remote_mal_anime_identifier
                    ):
                        needs_metadata_sync = True
                    if (
                        desktop_mal_episode_number
                        and desktop_mal_episode_number != remote_mal_episode_number
                    ):
                        needs_metadata_sync = True
                    if (
                        season_mal_identifier
                        and season_mal_identifier != remote_season_mal_identifier
                    ):
                        needs_metadata_sync = True

                if needs_metadata_sync:
                    remote_path = map_local_path_to_remote(episode_path, mount_mappings)
                    metadata_mappings_to_sync.append(
                        {
                            "path": remote_path,
                            "tmdb_episode_identifier": desktop_tmdb_identifier,
                            "myanimelist_id": season_mal_identifier,
                            "myanimelist_anime_id": desktop_mal_anime_identifier,
                            "myanimelist_episode_number": desktop_mal_episode_number,
                            "watched": episode_data.get("watched"),
                        }
                    )

    return watch_events_to_sync, metadata_mappings_to_sync


def _back_sync_to_agents(
    agent_sources: list[dict[str, Any]],
    library_configuration: dict[str, Any],
    library_type: str,
    combined_items: dict[str, Any],
    agent_source_items: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Synchronize local watch states and manual metadata mappings back to agent sources."""
    import requests

    from lan_streamer.services.scan_agent_client import (
        ScanAgentConnectionError,
        scan_agent_client,
    )

    for agent_source in agent_sources:
        agent_url = agent_source.get("agent_url", "")
        if not agent_url:
            continue
        mount_mappings = dict(library_configuration.get("mount_mappings", {}))
        if "mount_mappings" in agent_source:
            mount_mappings.update(agent_source.get("mount_mappings", {}))

        raw_agent_items = (
            agent_source_items.get(agent_url) if agent_source_items else None
        )

        if library_type == "movie":
            watch_events_to_sync, metadata_mappings_to_sync = (
                _collect_movie_deltas_for_agent(
                    combined_items, raw_agent_items, mount_mappings
                )
            )
        else:
            watch_events_to_sync, metadata_mappings_to_sync = (
                _collect_tv_deltas_for_agent(
                    combined_items, raw_agent_items, mount_mappings
                )
            )

        if watch_events_to_sync:
            try:
                scan_agent_client.sync_watch_events(agent_url, watch_events_to_sync)
            except (
                ScanAgentConnectionError,
                requests.RequestException,
                OSError,
                ValueError,
                KeyError,
            ) as sync_watch_error:
                logger.debug(
                    "Failed back-syncing watch events to agent '%s': %s",
                    agent_url,
                    sync_watch_error,
                )

        if metadata_mappings_to_sync:
            try:
                scan_agent_client.apply_manual_metadata_mappings(
                    agent_url, metadata_mappings_to_sync
                )
            except (
                ScanAgentConnectionError,
                requests.RequestException,
                OSError,
                ValueError,
                KeyError,
            ) as sync_metadata_error:
                logger.debug(
                    "Failed back-syncing metadata mappings to agent '%s': %s",
                    agent_url,
                    sync_metadata_error,
                )


def _is_definitely_remote_item(
    item_data: dict[str, Any],
    local_roots: list[str],
    library_type: str,
) -> bool:
    """Check if an item is remote: has media files where none reside under local roots, or no local roots."""
    if not local_roots:
        return True
    resolved_roots: list[str] = []
    for root in local_roots:
        try:
            resolved_roots.append(str(Path(root).resolve()))
        except ValueError, OSError:
            continue

    def _is_under_local_roots(path_string: str | None) -> bool:
        if not path_string:
            return False
        try:
            resolved = str(Path(path_string).resolve())
            return any(
                resolved == root or resolved.startswith(root + "/")
                for root in resolved_roots
            )
        except ValueError, OSError:
            return False

    all_paths: list[str] = []
    if library_type == "movie":
        if item_data.get("path"):
            all_paths.append(str(item_data["path"]))
        for version in item_data.get("versions", []):
            if isinstance(version, dict) and version.get("path"):
                all_paths.append(str(version["path"]))
    else:
        for season_data in item_data.get("seasons", {}).values():
            if not isinstance(season_data, dict):
                continue
            for episode in season_data.get("episodes", []):
                if not isinstance(episode, dict):
                    continue
                if episode.get("path"):
                    all_paths.append(str(episode["path"]))
                for version in episode.get("versions", []):
                    if isinstance(version, dict) and version.get("path"):
                        all_paths.append(str(version["path"]))

    if not all_paths:
        return False
    return not any(_is_under_local_roots(path) for path in all_paths)


def _merge_incoming_agent_items(
    combined_items: dict[str, Any],
    remote_items: dict[str, Any],
    merge_key_to_name: dict[str, str],
    library_type: str,
) -> None:
    """Merge items fetched from an agent source into combined_items with deduplication."""
    from lan_streamer.scanner.core import merge_series_data
    from lan_streamer.services.tab_consolidation_service import (
        _extract_movie_merge_key,
        _extract_series_merge_key,
        _merge_movie_records,
    )

    for item_name, item_data in remote_items.items():
        if not isinstance(item_data, dict):
            combined_items[item_name] = item_data
            continue

        if library_type == "movie":
            deduplication_key = _extract_movie_merge_key(item_name, item_data)
        else:
            deduplication_key = _extract_series_merge_key(item_name, item_data)

        target_name = merge_key_to_name.get(deduplication_key)
        if target_name and target_name in combined_items:
            if library_type == "movie":
                combined_items[target_name] = _merge_movie_records(
                    combined_items[target_name], item_data
                )
            else:
                combined_items[target_name] = merge_series_data(
                    combined_items[target_name], item_data
                )
        elif item_name in combined_items:
            if library_type == "movie":
                combined_items[item_name] = _merge_movie_records(
                    combined_items[item_name], item_data
                )
            else:
                combined_items[item_name] = merge_series_data(
                    combined_items[item_name], item_data
                )
            merge_key_to_name[deduplication_key] = item_name
        else:
            combined_items[item_name] = item_data
            merge_key_to_name[deduplication_key] = item_name


def _merge_existing_database_items(
    database: Any,
    library_name: str,
    library_type: str,
    combined_items: dict[str, Any],
    merge_key_to_name: dict[str, str],
    local_roots: list[str],
) -> None:
    """Merge existing database items into combined_items, preserving local items in hybrid libraries."""
    from sqlalchemy.exc import SQLAlchemyError

    from lan_streamer.scanner.core import merge_series_data
    from lan_streamer.services.tab_consolidation_service import (
        _extract_movie_merge_key,
        _extract_series_merge_key,
        _merge_movie_records,
    )

    try:
        if library_type == "movie":
            existing_items = database.load_movie_library(library_name)
        else:
            existing_items = database.load_library(library_name)
        if not existing_items or not isinstance(existing_items, dict):
            return

        for existing_name, existing_data in existing_items.items():
            if not isinstance(existing_data, dict):
                continue

            if library_type == "movie":
                existing_deduplication_key = _extract_movie_merge_key(
                    existing_name, existing_data
                )
            else:
                existing_deduplication_key = _extract_series_merge_key(
                    existing_name, existing_data
                )

            target_name = merge_key_to_name.get(existing_deduplication_key)
            if target_name and target_name in combined_items:
                if library_type == "movie":
                    combined_items[target_name] = _merge_movie_records(
                        combined_items[target_name], existing_data
                    )
                else:
                    combined_items[target_name] = merge_series_data(
                        existing_data, combined_items[target_name]
                    )
            elif existing_name in combined_items:
                if library_type == "movie":
                    combined_items[existing_name] = _merge_movie_records(
                        combined_items[existing_name], existing_data
                    )
                else:
                    combined_items[existing_name] = merge_series_data(
                        existing_data, combined_items[existing_name]
                    )
                merge_key_to_name[existing_deduplication_key] = existing_name
            # Only preserve items that are not remote (i.e. local items in hybrid libraries).
            # Remote items missing from agent fetch were removed on the agent and must not be resurrected.
            elif not _is_definitely_remote_item(
                existing_data, local_roots, library_type
            ):
                combined_items[existing_name] = existing_data
                merge_key_to_name[existing_deduplication_key] = existing_name
    except (
        KeyError,
        ValueError,
        TypeError,
        OSError,
        RuntimeError,
        SQLAlchemyError,
    ) as load_error:
        logger.debug(
            "Could not load existing items for library '%s' before sync: %s",
            library_name,
            load_error,
        )


def _overlay_pending_outbox_watch_events(
    combined_items: dict[str, Any],
    library_type: str,
) -> None:
    """Overlay un-delivered local outbox watch updates onto a fetched agent snapshot."""
    try:
        from lan_streamer.db.watch_outbox import get_pending_watch_sync_snapshot

        pending_events = get_pending_watch_sync_snapshot()
    except Exception:
        logger.debug("Skipping outbox overlay during remote sync", exc_info=True)
        return

    if not pending_events:
        return

    events_by_path: dict[str, dict[str, Any]] = {}
    for pending_event in pending_events:
        created_at = float(pending_event.get("created_at") or 0.0)
        for path_key in (
            pending_event.get("remote_path"),
            pending_event.get("local_path"),
        ):
            if not path_key:
                continue
            existing_event = events_by_path.get(str(path_key))
            if existing_event is None or created_at >= float(
                existing_event.get("created_at") or 0.0
            ):
                events_by_path[str(path_key)] = pending_event

    if not events_by_path:
        return

    def _apply_to_record(record: dict[str, Any]) -> None:
        candidate_paths: list[str] = []
        if record.get("path"):
            candidate_paths.append(str(record["path"]))
        for version in record.get("versions", []) or []:
            if isinstance(version, dict) and version.get("path"):
                candidate_paths.append(str(version["path"]))
        for candidate_path in candidate_paths:
            matching_event = events_by_path.get(candidate_path)
            if matching_event is None:
                continue
            if matching_event.get("watched") is not None:
                record["watched"] = bool(matching_event["watched"])
            if matching_event.get("position_seconds") is not None:
                record["last_played_position"] = int(matching_event["position_seconds"])
            record["last_played_at"] = float(matching_event.get("created_at") or 0.0)
            break

    for item_data in combined_items.values():
        if not isinstance(item_data, dict):
            continue
        if library_type == "movie" or "seasons" not in item_data:
            _apply_to_record(item_data)
            continue
        for season_data in (item_data.get("seasons") or {}).values():
            if not isinstance(season_data, dict):
                continue
            for episode_record in season_data.get("episodes", []):
                if isinstance(episode_record, dict):
                    _apply_to_record(episode_record)


def _save_synced_library_items(
    database: Any,
    library_name: str,
    library_type: str,
    combined_items: dict[str, Any],
    database_lock: Any | None = None,
) -> None:
    """Save the synced library snapshot and remove deleted items under lock if provided."""

    def _execute_save() -> None:
        if library_type == "movie":
            database.save_movie_library(library_name, combined_items)
        else:
            database.save_library(library_name, combined_items)
        if hasattr(database, "cleanup_removed_library_items"):
            database.cleanup_removed_library_items(
                library_name, library_type, set(combined_items.keys())
            )

    if database_lock is not None:
        with database_lock:
            _execute_save()
    else:
        _execute_save()


def sync_remote_library_from_agent(
    library_name: str,
    library_configuration: dict[str, Any],
    database: Any,
    database_lock: Any | None = None,
) -> dict[str, Any]:
    """Fetch items for remote media sources from scan agents and persist them.

    This function performs all blocking work (network requests, poster
    downloads, database writes) and is designed to run on a background thread.
    Supports multi-source libraries with multiple scan agents and preserves
    existing local items in hybrid libraries.

    Arguments:
        library_name: Name of the library in the local configuration.
        library_configuration: Local configuration entry for the library.
        database: The ``lan_streamer.db`` module used to persist the library.

    Returns:
        A result dictionary with ``library_name``, ``success`` (bool),
        ``items`` (count of persisted items), and ``error`` (message on
        failure).
    """
    from lan_streamer.system.config import get_library_sources

    sources = get_library_sources(library_configuration)
    agent_sources = [
        source_entry
        for source_entry in sources
        if source_entry.get("type") == "agent" and source_entry.get("agent_url")
    ]
    if not agent_sources and library_configuration.get("agent_url"):
        agent_sources = [
            {
                "type": "agent",
                "agent_url": library_configuration["agent_url"],
                "source_id": library_configuration.get("remote_library_id")
                or library_name,
            }
        ]

    result: dict[str, Any] = {
        "library_name": library_name,
        "success": False,
        "items": 0,
        "items_data": {},
        "detected_mount_mappings": {},
        "error": "",
    }
    if not agent_sources:
        result["error"] = "No agent URL configured"
        logger.warning(
            "Remote sync for library '%s' skipped: no agent media sources",
            library_name,
        )
        return result

    try:
        import requests
        from sqlalchemy.exc import SQLAlchemyError

        from lan_streamer.services.mount_discovery_service import (
            auto_detect_mount_mappings_for_items,
        )
        from lan_streamer.services.scan_agent_client import (
            ScanAgentConnectionError,
            scan_agent_client,
        )

        library_type = library_configuration.get("type", "tv")
        is_pure_remote = library_configuration.get("management_type") == "remote"
        combined_items: dict[str, Any] = {}
        merge_key_to_name: dict[str, str] = {}
        agent_source_items: dict[str, dict[str, Any]] = {}
        detected_mount_mappings: dict[str, str] = {}

        for agent_source in agent_sources:
            agent_url = agent_source.get("agent_url", "")
            source_identifier = (
                agent_source.get("source_id")
                or agent_source.get("source_identifier")
                or agent_source.get("remote_library_id")
                or library_name
            )

            remote_items = scan_agent_client.fetch_library_items(
                agent_url, str(source_identifier)
            )
            if agent_url not in agent_source_items:
                agent_source_items[agent_url] = {}
            agent_source_items[agent_url].update(remote_items)

            remote_roots: list[str] = []
            for root_value in agent_source.get("remote_root_paths", []) or []:
                if root_value:
                    remote_roots.append(str(root_value))
            if not remote_roots and library_configuration.get("remote_root_path"):
                remote_roots.append(str(library_configuration["remote_root_path"]))
            existing_mounts = dict(library_configuration.get("mount_mappings", {}))
            existing_mounts.update(agent_source.get("mount_mappings", {}) or {})
            if not remote_roots and existing_mounts:
                remote_roots = list(existing_mounts.keys())
            if remote_roots:
                from lan_streamer.system.config import config as app_config

                auto_mounts = auto_detect_mount_mappings_for_items(
                    remote_roots=remote_roots,
                    items_dictionary=remote_items,
                    library_type=library_type,
                    existing_mappings=existing_mounts,
                    max_depth=int(getattr(app_config, "mount_discovery_max_depth", 5)),
                )
                if auto_mounts:
                    detected_mount_mappings.update(auto_mounts)

            _download_posters_for_items(remote_items, library_type, agent_url)
            _merge_incoming_agent_items(
                combined_items, remote_items, merge_key_to_name, library_type
            )

        _overlay_pending_outbox_watch_events(combined_items, library_type)
        _sync_remote_cast_to_desktop_db(combined_items, library_name, library_type)

        if is_pure_remote:
            # Pure remote libraries display what the agent knows directly without
            # persisting media records into the local SQLite database or
            # overwriting the agent with stale local state.
            result["success"] = True
            result["items"] = len(combined_items)
            result["items_data"] = combined_items
            result["detected_mount_mappings"] = detected_mount_mappings
            logger.info(
                "Fetched live snapshot for remote library '%s' (%d total items)",
                library_name,
                len(combined_items),
            )
            return result

        # Determine whether this library contains local media sources (hybrid library)
        local_sources = [
            source_entry
            for source_entry in sources
            if source_entry.get("type") == "local" and source_entry.get("path")
        ]
        has_local_sources = bool(
            local_sources
            or (
                library_configuration.get("paths")
                and library_configuration.get("management_type") != "remote"
            )
        )
        local_roots = (
            [
                str(source_entry["path"])
                for source_entry in local_sources
                if source_entry.get("path")
            ]
            + [
                str(configured_path)
                for configured_path in library_configuration.get("paths", [])
                if configured_path
            ]
            if has_local_sources
            else []
        )

        _merge_existing_database_items(
            database=database,
            library_name=library_name,
            library_type=library_type,
            combined_items=combined_items,
            merge_key_to_name=merge_key_to_name,
            local_roots=local_roots,
        )

        # Serialize the snapshot write with desktop watch-state writes. The
        # controller re-applies events that arrived during the fetch after the
        # save, but holding the lock prevents them from interleaving mid-save.
        _save_synced_library_items(
            database=database,
            library_name=library_name,
            library_type=library_type,
            combined_items=combined_items,
            database_lock=database_lock,
        )

        # Synchronize watch state and metadata maps back to agents
        _back_sync_to_agents(
            agent_sources=agent_sources,
            library_configuration=library_configuration,
            library_type=library_type,
            combined_items=combined_items,
            agent_source_items=agent_source_items,
        )

        result["success"] = True
        result["items"] = len(combined_items)
        result["items_data"] = combined_items
        result["detected_mount_mappings"] = detected_mount_mappings
        logger.info(
            "Successfully synchronized remote sources for library '%s' (%d total items)",
            library_name,
            len(combined_items),
        )
    except (
        requests.RequestException,
        SQLAlchemyError,
        ScanAgentConnectionError,
        KeyError,
        ValueError,
        TypeError,
        OSError,
    ) as error_instance:
        result["error"] = str(error_instance)
        logger.warning(
            "Could not synchronize remote library '%s': %s",
            library_name,
            error_instance,
        )
    return result


class RemoteSyncWorker(AsyncWorkerBase):
    """Async worker that syncs one remote library off the UI thread.

    Signals
    -------
    finished : Signal(object)
        Emitted with the result dict from
        :func:`sync_remote_library_from_agent`.
    """

    def __init__(
        self,
        library_name: str,
        library_configuration: dict[str, Any],
        database: Any,
        async_task_manager: Any | None = None,
        parent: Any | None = None,
        database_lock: Any | None = None,
    ) -> None:
        super().__init__(async_task_manager=async_task_manager, parent=parent)
        self.library_name: str = library_name
        self._library_configuration: dict[str, Any] = dict(library_configuration)
        self._database: Any = database
        self._database_lock: Any | None = database_lock

    async def run_async(self) -> dict[str, Any]:
        """Run the blocking sync inside the thread-pool executor."""
        return await run_in_executor(
            sync_remote_library_from_agent,
            self.library_name,
            self._library_configuration,
            self._database,
            database_lock=self._database_lock,
        )
