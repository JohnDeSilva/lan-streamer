"""Watch-state and playback-position synchronization (local DB + remote outbox)."""

from __future__ import annotations

import logging
import time
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller_types import ControllerMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)


class ControllerWatchSyncMixin(_Base):
    """Mixin handling episode/season/series/movie watch toggles and position sync."""

    def _matches_file_path(
        self,
        query_path: str,
        candidate_path: str | None,
        version_paths: set[Any],
    ) -> bool:
        """Check if query_path matches candidate_path or any version_paths with mount mapping fallback."""
        if not candidate_path:
            return False
        if query_path == candidate_path or query_path in version_paths:
            return True

        from lan_streamer.services.path_mapping_service import (
            map_local_path_to_remote,
            map_remote_path_to_local,
        )
        from lan_streamer.system.config import get_library_sources

        for library_configuration in self._config.libraries.values():
            mount_mappings = dict(library_configuration.get("mount_mappings", {}))
            for source_entry in get_library_sources(library_configuration):
                if "mount_mappings" in source_entry:
                    mount_mappings.update(source_entry.get("mount_mappings", {}))
            if not mount_mappings:
                continue
            remote_candidate = map_local_path_to_remote(query_path, mount_mappings)
            if remote_candidate == candidate_path or remote_candidate in version_paths:
                return True
            local_candidate = map_remote_path_to_local(query_path, mount_mappings)
            if local_candidate == candidate_path or local_candidate in version_paths:
                return True

        return False

    def mark_episode_watched(self, absolute_path: str, watched: bool) -> None:
        logger.info(
            f"Controller marking episode watched={watched} for path: {absolute_path}"
        )
        if not self._is_pure_remote_library(self.current_library_name):
            self._db.update_episode_watched_status(absolute_path, watched)

        media_type = "episode"
        current_time_epoch = int(time.time())

        # Update cached state in memory
        for series_data in self.cached_library_data.values():
            if series_data.get("type") == "movie" or "seasons" not in series_data:
                movie_path = series_data.get("path")
                version_paths = {
                    version.get("path")
                    for version in series_data.get("versions", [])
                    if isinstance(version, dict) and version.get("path")
                }
                if self._matches_file_path(absolute_path, movie_path, version_paths):
                    series_data["watched"] = watched
                    series_data["last_played_at"] = current_time_epoch
                    if not watched:
                        series_data["last_played_position"] = 0
                    media_type = "movie"
                    break
            else:
                found_match = False
                for season_data in series_data.get("seasons", {}).values():
                    for episode_record in season_data.get("episodes", []):
                        episode_file_path = episode_record.get("path")
                        version_paths = {
                            version.get("path")
                            for version in episode_record.get("versions", [])
                            if isinstance(version, dict) and version.get("path")
                        }
                        if self._matches_file_path(
                            absolute_path, episode_file_path, version_paths
                        ):
                            episode_record["watched"] = watched
                            episode_record["last_played_at"] = current_time_epoch
                            if not watched:
                                episode_record["last_played_position"] = 0
                            found_match = True
                            break
                    if found_match:
                        break
                if found_match:
                    break

        self._cache_series_metrics()

        # Update smart row cache regardless of video playback state
        async def run_watched_update() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            changed_hashes = await run_in_executor(
                self._smart_row_service.on_episode_watched,
                absolute_path,
            )
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)

        task_name = f"watched_update_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(
            run_watched_update(),
            name=task_name,
        )

        # Synchronize watched status to remote scan agents
        if media_type == "movie":
            self._sync_watched_to_agents([absolute_path], watched, media_type="movie")
        else:
            self._sync_watched_to_agents([absolute_path], watched)

        if not self.is_video_playing:
            self.library_loaded.emit()

    def update_playback_position(
        self, absolute_path: str, position_seconds: int
    ) -> None:
        """Update local cached playback position and dispatch to remote agents."""
        logger.info(
            "Controller updating playback position for '%s' to %ds",
            absolute_path,
            position_seconds,
        )
        media_type = "episode"
        current_time_epoch = int(time.time())

        for series_data in self.cached_library_data.values():
            if series_data.get("type") == "movie" or "seasons" not in series_data:
                movie_path = series_data.get("path")
                version_paths = {
                    version.get("path")
                    for version in series_data.get("versions", [])
                    if isinstance(version, dict) and version.get("path")
                }
                if self._matches_file_path(absolute_path, movie_path, version_paths):
                    series_data["last_played_position"] = position_seconds
                    series_data["last_played_at"] = current_time_epoch
                    media_type = "movie"
                    break
            else:
                found_episode = False
                for season_dictionary in series_data.get("seasons", {}).values():
                    for episode_record in season_dictionary.get("episodes", []):
                        episode_file_path = episode_record.get("path")
                        version_paths = {
                            version.get("path")
                            for version in episode_record.get("versions", [])
                            if isinstance(version, dict) and version.get("path")
                        }
                        if self._matches_file_path(
                            absolute_path, episode_file_path, version_paths
                        ):
                            episode_record["last_played_position"] = position_seconds
                            episode_record["last_played_at"] = current_time_epoch
                            found_episode = True
                            break
                    if found_episode:
                        break
                if found_episode:
                    break

        self._sync_playback_position_to_agents(
            absolute_path, position_seconds, media_type=media_type
        )

    def _sync_playback_position_to_agents(
        self,
        file_path: str,
        position_seconds: int,
        target_libraries: list[str] | None = None,
        media_type: str = "episode",
    ) -> None:
        """Asynchronously enqueue and dispatch playback position update to remote scan agents."""
        if file_path in self._pending_position_sync_tasks:
            previous_task = self._pending_position_sync_tasks.pop(file_path)
            if hasattr(previous_task, "done") and not previous_task.done():
                previous_task.cancel()

        current_timestamp = time.time()

        def run_sync() -> None:
            from lan_streamer.db.watch_outbox import enqueue_watch_sync_events
            from lan_streamer.services.watch_outbox_service import watch_outbox_service

            agent_targets = self._find_agent_sources_and_remotes_for_path(
                file_path, target_libraries
            )
            if not agent_targets:
                return
            outbox_events = [
                {
                    "agent_url": agent_url,
                    "media_type": media_type,
                    "remote_path": remote_path,
                    "local_path": file_path,
                    "event": "stop",
                    "position_seconds": float(position_seconds),
                    "created_at": current_timestamp,
                }
                for agent_url, remote_path in agent_targets
            ]
            enqueue_watch_sync_events(outbox_events)
            watch_outbox_service.drain_all_due()

        async def run_async_task() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            try:
                await run_in_executor(run_sync)
            finally:
                self._pending_position_sync_tasks.pop(file_path, None)

        task_name = f"sync_position_{uuid.uuid4().hex}"
        created_task = self.async_task_manager.create_task(
            run_async_task(), name=task_name
        )
        self._pending_position_sync_tasks[file_path] = created_task

    def _find_agent_sources_and_remotes_for_path(
        self, file_path: str, target_libraries: list[str] | None = None
    ) -> list[tuple[str, str]]:
        """Find (agent_url, remote_path) pairs for a local or remote media file path."""
        import os

        from lan_streamer.services.path_mapping_service import (
            map_local_path_to_remote,
        )
        from lan_streamer.system.config import get_library_sources

        results: list[tuple[str, str]] = []
        libraries_to_check = (
            {
                library_name: self._config.libraries[library_name]
                for library_name in target_libraries
                if library_name in self._config.libraries
            }
            if target_libraries
            else self._config.libraries
        )

        normalized_file_path = os.path.normpath(file_path).replace("\\", "/")

        for library_configuration in libraries_to_check.values():
            sources = get_library_sources(library_configuration)
            mount_mappings = library_configuration.get("mount_mappings", {})
            for source_entry in sources:
                if source_entry.get("type") == "agent" and source_entry.get(
                    "agent_url"
                ):
                    agent_url = source_entry["agent_url"]
                    source_mount_mappings = dict(mount_mappings)
                    if "mount_mappings" in source_entry:
                        source_mount_mappings.update(
                            source_entry.get("mount_mappings", {})
                        )

                    if source_mount_mappings:
                        matched = False
                        remote_path = file_path
                        for remote_root, local_mount in source_mount_mappings.items():
                            normalized_mount = (
                                os.path.normpath(local_mount)
                                .replace("\\", "/")
                                .rstrip("/")
                            )
                            normalized_root = remote_root.replace("\\", "/").rstrip("/")
                            if (
                                normalized_file_path == normalized_mount
                                or normalized_file_path.startswith(
                                    normalized_mount + "/"
                                )
                            ):
                                remote_path = map_local_path_to_remote(
                                    file_path, source_mount_mappings
                                )
                                matched = True
                                break
                            if (
                                normalized_file_path == normalized_root
                                or normalized_file_path.startswith(
                                    normalized_root + "/"
                                )
                            ):
                                remote_path = file_path
                                matched = True
                                break
                        if matched:
                            results.append((agent_url, remote_path))
                        elif not self._is_local_only_source_path(normalized_file_path):
                            logger.debug(
                                "Path '%s' did not match configured mount_mappings for agent '%s'; "
                                "falling back to raw path",
                                file_path,
                                agent_url,
                            )
                            results.append((agent_url, file_path))
                    elif not self._is_local_only_source_path(normalized_file_path):
                        results.append((agent_url, file_path))

        return results

    def _is_local_only_source_path(self, normalized_file_path: str) -> bool:
        """Return True if *normalized_file_path* resides under a configured local source."""
        import os

        from lan_streamer.system.config import get_library_sources

        for candidate_library in self._config.libraries.values():
            candidate_sources = get_library_sources(candidate_library)
            for candidate_source in candidate_sources:
                if candidate_source.get("type") == "local" and candidate_source.get(
                    "path"
                ):
                    norm_local_source = (
                        os.path.normpath(candidate_source["path"])
                        .replace("\\", "/")
                        .rstrip("/")
                    )
                    if (
                        normalized_file_path == norm_local_source
                        or normalized_file_path.startswith(norm_local_source + "/")
                    ):
                        return True
        return False

    def _sync_watched_to_agents(
        self,
        file_paths: list[str],
        watched: bool,
        target_libraries: list[str] | None = None,
        media_type: str = "episode",
    ) -> None:
        """Asynchronously dispatch watched status synchronization to relevant remote scan agents."""
        if not file_paths:
            return

        current_timestamp = time.time()
        pending_memory_events: dict[str, dict[str, Any]] = {}
        for file_path in file_paths:
            event_payload: dict[str, Any] = {
                "path": file_path,
                "watched": watched,
                "position_seconds": 0.0 if not watched else None,
                "timestamp": current_timestamp,
            }
            self._record_recent_remote_watch_event(file_path, event_payload)
            with self._recent_remote_watch_events_lock:
                self._remote_watch_event_timestamps[file_path] = current_timestamp
            pending_memory_events[file_path] = {
                "remote_path": file_path,
                "resolved_local_path": file_path,
                "watched": watched,
                "position_seconds": 0.0 if not watched else None,
                "last_played_at": current_timestamp,
            }

        event_lookup = self._build_remote_watch_event_lookup(pending_memory_events)
        self._apply_remote_watch_events_to_cached_library(event_lookup)

        def run_sync() -> None:
            from lan_streamer.db.watch_outbox import enqueue_watch_sync_events
            from lan_streamer.services.watch_outbox_service import watch_outbox_service

            outbox_events: list[dict[str, Any]] = []
            seen_targets: set[tuple[str, str]] = set()
            for file_path in file_paths:
                agent_targets = self._find_agent_sources_and_remotes_for_path(
                    file_path, target_libraries
                )
                for agent_url, remote_path in agent_targets:
                    target_key = (agent_url, remote_path)
                    if target_key in seen_targets:
                        continue
                    seen_targets.add(target_key)
                    outbox_events.append(
                        {
                            "agent_url": agent_url,
                            "media_type": media_type,
                            "remote_path": remote_path,
                            "local_path": file_path,
                            "event": "complete" if watched else "unwatched",
                            "watched": watched,
                            "created_at": current_timestamp,
                        }
                    )

            if outbox_events:
                logger.info(
                    "Enqueuing %d watch-sync outbox event(s) (watched=%s)",
                    len(outbox_events),
                    watched,
                )
                enqueue_watch_sync_events(outbox_events)
                watch_outbox_service.drain_all_due()
            else:
                logger.debug(
                    "No remote agent targets resolved for %d path(s) (watched=%s)",
                    len(file_paths),
                    watched,
                )

        async def run_async_task() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(run_sync)

        task_name = f"agent_watch_sync_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(run_async_task(), name=task_name)

    def sync_episode_metadata_mappings_to_agents(
        self,
        library_name: str,
        episode_mappings: list[dict[str, Any]],
    ) -> None:
        """Asynchronously sync manual episode metadata mappings to all agent sources configured for a library."""
        if not episode_mappings:
            return

        library_configuration = self._config.libraries.get(library_name, {})
        from lan_streamer.services.path_mapping_service import (
            map_local_path_to_remote,
        )
        from lan_streamer.system.config import get_library_sources

        sources = get_library_sources(library_configuration)
        agent_urls = [
            source_entry["agent_url"]
            for source_entry in sources
            if source_entry.get("type") == "agent" and source_entry.get("agent_url")
        ]
        if not agent_urls and library_configuration.get("agent_url"):
            agent_urls = [library_configuration["agent_url"]]

        if not agent_urls:
            return

        mount_mappings = library_configuration.get("mount_mappings", {})

        def run_sync() -> None:
            import requests

            from lan_streamer.services.scan_agent_client import (
                ScanAgentConnectionError,
                scan_agent_client,
            )

            for agent_url in agent_urls:
                source_mount_mappings = dict(mount_mappings)
                for source_entry in sources:
                    if (
                        source_entry.get("agent_url") == agent_url
                        and "mount_mappings" in source_entry
                    ):
                        source_mount_mappings.update(
                            source_entry.get("mount_mappings", {})
                        )
                remote_mappings: list[dict[str, Any]] = []
                for mapping in episode_mappings:
                    mapping_copy = dict(mapping)
                    if mapping_copy.get("path"):
                        mapping_copy["path"] = map_local_path_to_remote(
                            mapping_copy["path"], source_mount_mappings
                        )
                    remote_mappings.append(mapping_copy)

                try:
                    scan_agent_client.apply_manual_metadata_mappings(
                        agent_url=agent_url,
                        episode_mappings=remote_mappings,
                    )
                    logger.info(
                        "Synchronized %d episode metadata mappings to agent '%s' for library '%s'",
                        len(remote_mappings),
                        agent_url,
                        library_name,
                    )
                except (
                    ScanAgentConnectionError,
                    requests.RequestException,
                    OSError,
                    ValueError,
                    KeyError,
                ) as sync_error:
                    logger.warning(
                        "Failed synchronizing episode metadata mappings to agent '%s': %s",
                        agent_url,
                        sync_error,
                    )

        async def run_async_task() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(run_sync)

        task_name = f"metadata_map_sync_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(run_async_task(), name=task_name)

    def mark_season_watched(
        self, series_name: str, season_name: str, watched: bool = True
    ) -> None:
        logger.info(
            f"Controller marking season watched={watched} for series '{series_name}', season '{season_name}'"
        )
        series_data: dict[str, Any] = self.cached_library_data.get(series_name, {})
        target_libraries: list[str] = series_data.get("_origin_libraries") or (
            [self.current_library_name] if self.current_library_name else []
        )
        for target_library_name in target_libraries:
            if not self._is_pure_remote_library(target_library_name):
                self._db.update_season_watched_status(
                    target_library_name, series_name, season_name, watched
                )

        season_data: dict[str, Any] = series_data.get("seasons", {}).get(
            season_name, {}
        )
        affected_paths: list[str] = []
        seen_paths: set[str] = set()
        for episode_record in season_data.get("episodes", []):
            if episode_record.get("path"):
                episode_record["watched"] = watched
                if not watched:
                    episode_record["last_played_position"] = 0
                episode_path = str(episode_record["path"])
                if episode_path not in seen_paths:
                    seen_paths.add(episode_path)
                    affected_paths.append(episode_path)
            for version in episode_record.get("versions", []) or []:
                version_path = (
                    version.get("path") if isinstance(version, dict) else None
                )
                if version_path and str(version_path) not in seen_paths:
                    seen_paths.add(str(version_path))
                    affected_paths.append(str(version_path))

        self._cache_series_metrics()

        if target_libraries:
            changed_hashes = self._smart_row_service.rebuild_for_libraries(
                target_libraries
            )
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)

        # Synchronize watched status to remote scan agents
        self._sync_watched_to_agents(affected_paths, watched, target_libraries)

        if not self.is_video_playing:
            self.library_loaded.emit()

    def mark_series_watched(self, series_name: str, watched: bool = True) -> None:
        status_action = "watched" if watched else "unwatched"
        logger.info(
            f"Controller marking entire series {status_action}: '{series_name}'"
        )
        series_data: dict[str, Any] = self.cached_library_data.get(series_name, {})
        target_libraries: list[str] = series_data.get("_origin_libraries") or (
            [self.current_library_name] if self.current_library_name else []
        )
        for target_library_name in target_libraries:
            if not self._is_pure_remote_library(target_library_name):
                self._db.update_series_watched_status(
                    target_library_name, series_name, watched
                )

        affected_paths: list[str] = []
        seen_paths: set[str] = set()
        for season_data in series_data.get("seasons", {}).values():
            for episode_record in season_data.get("episodes", []):
                if episode_record.get("path"):
                    episode_record["watched"] = watched
                    if not watched:
                        episode_record["last_played_position"] = 0
                    episode_path = str(episode_record["path"])
                    if episode_path not in seen_paths:
                        seen_paths.add(episode_path)
                        affected_paths.append(episode_path)
                for version in episode_record.get("versions", []) or []:
                    version_path = (
                        version.get("path") if isinstance(version, dict) else None
                    )
                    if version_path and str(version_path) not in seen_paths:
                        seen_paths.add(str(version_path))
                        affected_paths.append(str(version_path))

        self._cache_series_metrics()

        if target_libraries:
            changed_hashes = self._smart_row_service.rebuild_for_libraries(
                target_libraries
            )
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)

        # Synchronize watched status to remote scan agents
        self._sync_watched_to_agents(affected_paths, watched, target_libraries)

        if not self.is_video_playing:
            self.library_loaded.emit()

    def mark_movie_watched(self, movie_name: str, watched: bool = True) -> None:
        status_action = "watched" if watched else "unwatched"
        logger.info(f"Controller marking movie {status_action}: '{movie_name}'")
        movie_record: dict[str, Any] = self.cached_library_data.get(movie_name, {})
        target_libraries: list[str] = movie_record.get("_origin_libraries") or (
            [self.current_library_name] if self.current_library_name else []
        )
        for target_library_name in target_libraries:
            if not self._is_pure_remote_library(target_library_name):
                self._db.update_movie_watched_status(
                    target_library_name, movie_name, watched
                )

        is_current_pure_remote = self._is_pure_remote_library(self.current_library_name)
        affected_paths: list[str] = []
        primary_file_path = movie_record.get("path")
        if primary_file_path:
            affected_paths.append(primary_file_path)
            if not is_current_pure_remote:
                self._db.update_episode_watched_status(primary_file_path, watched)

        versions_list = movie_record.get("versions", [])
        for version_entry in versions_list:
            if isinstance(version_entry, dict) and version_entry.get("path"):
                version_path = version_entry["path"]
                if version_path not in affected_paths:
                    affected_paths.append(version_path)
                    if not is_current_pure_remote:
                        self._db.update_episode_watched_status(version_path, watched)

        movie_record["watched"] = watched
        current_time_epoch = int(time.time())
        if watched:
            movie_record["last_played_at"] = current_time_epoch
        else:
            movie_record["last_played_position"] = 0

        self._cache_series_metrics()

        if target_libraries:
            changed_hashes = self._smart_row_service.rebuild_for_libraries(
                target_libraries
            )
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)

        # Synchronize watched status to remote scan agents
        self._sync_watched_to_agents(
            affected_paths, watched, target_libraries, media_type="movie"
        )

        if not self.is_video_playing:
            self.library_loaded.emit()
