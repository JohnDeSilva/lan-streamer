"""Remote library synchronization, freshness, and live-cache playback helpers."""

from __future__ import annotations

import logging
import time
import uuid
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer

from lan_streamer.backend import RemoteSyncWorker
from lan_streamer.services.path_mapping_service import resolve_playback_path

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller_types import ControllerMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)

REMOTE_LIBRARY_FRESHNESS_SECONDS: float = 300.0
"""How long a remote library snapshot is considered fresh."""


class ControllerRemoteSyncMixin(_Base):
    """Mixin managing remote library sync queueing, freshness, and live playback lookup."""

    def purge_stale_remote_database_records(self) -> None:
        """Remove leftover SQLite media records for pure remote libraries in the background."""
        if not hasattr(self._db, "delete_library_records"):
            return
        remote_library_names = [
            library_name
            for library_name, library_config in self._config.libraries.items()
            if isinstance(library_config, dict)
            and library_config.get("management_type") == "remote"
        ]
        if not remote_library_names:
            return

        def _run_cleanup() -> None:
            for library_name in remote_library_names:
                try:
                    stats = self._db.delete_library_records(library_name)
                    if isinstance(stats, dict) and any(stats.values()):
                        logger.info(
                            "Purged leftover local database records for remote library '%s': %s",
                            library_name,
                            stats,
                        )
                except Exception:
                    logger.exception(
                        "Failed purging leftover local database records for remote library '%s'",
                        library_name,
                    )

        async def _cleanup_task() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(_run_cleanup)

        self.async_task_manager.create_task(
            _cleanup_task(),
            name=f"remote_db_cleanup_{uuid.uuid4().hex}",
        )

    def _is_pure_remote_library(self, library_name: str | None) -> bool:
        """Return True when *library_name* is a pure remote scan-agent library."""
        if not library_name:
            return False
        library_config = self._config.libraries.get(library_name, {})
        return library_config.get("management_type") == "remote"

    def _apply_detected_mount_mappings(
        self, library_name: str, detected_mounts: dict[str, str]
    ) -> None:
        """Persist newly auto-detected mount mappings into library and agent config."""
        if not detected_mounts or library_name not in self._config.libraries:
            return
        from lan_streamer.system.config import get_library_sources

        library_config = self._config.libraries[library_name]
        updated = False
        lib_mounts = library_config.setdefault("mount_mappings", {})
        for remote_root, local_mount in detected_mounts.items():
            if lib_mounts.get(remote_root) != local_mount:
                lib_mounts[remote_root] = local_mount
                updated = True

        sources = get_library_sources(library_config)
        for source_entry in sources:
            if source_entry.get("type") == "agent":
                source_mounts = source_entry.setdefault("mount_mappings", {})
                for remote_root, local_mount in detected_mounts.items():
                    if source_mounts.get(remote_root) != local_mount:
                        source_mounts[remote_root] = local_mount
                        updated = True
                agent_url = str(source_entry.get("agent_url") or "")
                if agent_url and agent_url in getattr(self._config, "scan_agents", {}):
                    agent_mounts = self._config.scan_agents[agent_url].setdefault(
                        "mount_mappings", {}
                    )
                    for remote_root, local_mount in detected_mounts.items():
                        if agent_mounts.get(remote_root) != local_mount:
                            agent_mounts[remote_root] = local_mount
                            updated = True

        if updated:
            library_config["sources"] = sources
            save_callback = getattr(self._config, "save_config", None)
            if callable(save_callback):

                async def _persist_detected_mounts() -> None:
                    from lan_streamer.system.async_utils import run_in_executor

                    await run_in_executor(save_callback)

                self.async_task_manager.create_task(
                    _persist_detected_mounts(),
                    name=f"save_detected_mounts_{uuid.uuid4().hex}",
                )

    def sync_remote_library(self, library_name: str, emit_signal: bool = True) -> bool:
        """Queue a background synchronization of a remote library.

        Returns True when the sync was queued (or is already pending/running),
        and False when the library is not remote or has no agent URL.  The
        network and database work happens on a background worker; completion
        is reported through :meth:`_on_remote_sync_finished`.
        """
        library_configuration = self._config.libraries.get(library_name, {})
        if not self._agent_urls_for_library(library_configuration):
            return False
        self._queue_remote_sync(library_name, emit_signal=emit_signal)
        return True

    def _agent_urls_for_library(
        self, library_configuration: dict[str, Any]
    ) -> list[str]:
        """Return the distinct agent URLs backing a library configuration."""
        from lan_streamer.system.config import get_library_sources

        agent_urls: list[str] = []
        configured_agent_url = library_configuration.get("agent_url")
        if configured_agent_url:
            agent_urls.append(str(configured_agent_url))
        for source_entry in get_library_sources(library_configuration):
            source_agent_url = source_entry.get("agent_url")
            if source_entry.get("type") == "agent" and source_agent_url:
                agent_urls.append(str(source_agent_url))
        return list(dict.fromkeys(agent_urls))

    def _should_refresh_remote_library(
        self, library_name: str, now: float | None = None
    ) -> bool:
        """Return True when a remote-backed library should be synchronized.

        A library only qualifies when it has an actual agent URL; a
        ``management_type: hybrid`` entry without an agent source used to retry
        a guaranteed-to-fail sync on every tab selection. The last *attempt*
        (not just the last success) is used so failures back off instead of
        looping. Explicit sync requests bypass this helper.
        """
        library_configuration = self._config.libraries.get(library_name, {})
        if not self._agent_urls_for_library(library_configuration):
            return False
        current_time = time.time() if now is None else now
        last_activity = max(
            self._remote_library_last_synced.get(library_name, 0.0),
            self._remote_library_last_sync_attempt.get(library_name, 0.0),
        )
        return (current_time - last_activity) > REMOTE_LIBRARY_FRESHNESS_SECONDS

    def check_combined_view_freshness(self) -> None:
        """Queue background synchronization for remote libraries contributing to Combined View."""
        now = time.time()
        remote_libraries_to_sync: set[str] = set()

        enabled_rows = [
            row for row in self._config.combined_views if row.get("enabled", True)
        ]
        if not enabled_rows:
            return

        for row in enabled_rows:
            row_libraries = row.get("libraries", [])
            candidate_libraries = row_libraries or list(self._config.libraries.keys())
            for single_library_name in candidate_libraries:
                if self._should_refresh_remote_library(single_library_name, now):
                    remote_libraries_to_sync.add(single_library_name)

        for library_name in remote_libraries_to_sync:
            self._queue_remote_sync(library_name, emit_signal=False)

    def _queue_remote_sync(
        self,
        library_name: str,
        emit_signal: bool = True,
        success_message: str | None = None,
        failure_message: str | None = None,
        emit_scan_completed: bool = False,
    ) -> None:
        """Queue one remote library sync, deduplicating per library."""
        if library_name in self._remote_sync_scheduled:
            logger.info(
                "Remote sync for library '%s' already queued or running; "
                "skipping duplicate.",
                library_name,
            )
            return
        self._remote_sync_scheduled.add(library_name)
        self._remote_library_last_sync_attempt[library_name] = time.time()
        self._remote_sync_emit_signal[library_name] = emit_signal
        if success_message is not None:
            self._remote_sync_status_messages[library_name] = (
                success_message,
                failure_message or f"Failed to sync remote library '{library_name}'.",
            )
        if emit_scan_completed:
            self._remote_sync_scan_completed[library_name] = True
        self._remote_sync_queue.append(library_name)
        self._drain_remote_sync_queue()

    def _drain_remote_sync_queue(self) -> None:
        """Start the next queued remote sync when no sync is running."""
        while (
            not self.worker_manager.remote_sync.is_running and self._remote_sync_queue
        ):
            library_name = self._remote_sync_queue.popleft()
            library_configuration = self._config.libraries.get(library_name, {})
            logger.info(
                "Starting background sync of remote library '%s'.", library_name
            )

            def _build_remote_worker(
                name: str = library_name,
                library_configuration: dict[str, Any] = library_configuration,
            ) -> RemoteSyncWorker:
                return RemoteSyncWorker(
                    name,
                    library_configuration,
                    self._db,
                    async_task_manager=self.async_task_manager,
                    parent=self,
                    database_lock=self._watch_state_write_lock,
                )

            self.worker_manager.remote_sync.start(
                _build_remote_worker,
                finished=lambda result, name=library_name: (
                    self._on_remote_sync_finished(result, name)
                ),
            )

    def _on_remote_sync_finished(
        self, result: dict[str, Any], library_name: str
    ) -> None:
        """Handle completion of one remote library synchronization."""
        self._remote_sync_scheduled.discard(library_name)
        emit_signal = self._remote_sync_emit_signal.pop(library_name, True)
        emit_scan_completed = self._remote_sync_scan_completed.pop(library_name, False)
        success_message, failure_message = self._remote_sync_status_messages.pop(
            library_name, ("", "")
        )

        try:
            if result.get("success"):
                logger.info(
                    "Remote library '%s' synced successfully (%d items).",
                    library_name,
                    result.get("items", 0),
                )
                if isinstance(result.get("items_data"), dict):
                    self._remote_library_memory_cache[library_name] = result[
                        "items_data"
                    ]
                    if self._is_pure_remote_library(library_name):
                        # Re-apply recent in-memory watch events BEFORE reloading
                        # the UI tab so a stale agent snapshot cannot flash old
                        # unwatched state on screen.
                        self._reapply_recent_remote_watch_events(
                            library_name=library_name
                        )
                if isinstance(result.get("detected_mount_mappings"), dict):
                    self._apply_detected_mount_mappings(
                        library_name, result["detected_mount_mappings"]
                    )
                self._remote_library_last_synced[library_name] = time.time()
                if success_message:
                    self.status_changed.emit(success_message)
                if emit_signal:
                    self._reload_current_tab_data()
                is_pure_remote = self._is_pure_remote_library(library_name)
                self._finalize_remote_sync_in_background(
                    library_name,
                    bool(emit_signal and not is_pure_remote),
                    emit_scan_completed,
                )
            else:
                error_message = result.get("error") or "Unknown error"
                logger.warning(
                    "Remote library '%s' sync failed: %s", library_name, error_message
                )
                if failure_message:
                    self.status_changed.emit(failure_message)
                if emit_scan_completed:
                    self.scan_completed.emit()
        finally:
            # ``AsyncWorkerBase.is_running`` is already False while ``finished``
            # is emitted, but defer the next start so the current worker's task
            # can unwind. Always drain, even when finalization raises, otherwise
            # every later queued library stalls.
            QTimer.singleShot(0, self._drain_remote_sync_queue)

    def _finalize_remote_sync_in_background(
        self, library_name: str, emit_signal: bool, emit_scan_completed: bool
    ) -> None:
        """Reconcile watch state and rebuild smart rows off the UI thread."""

        def run_blocking_finalization() -> list[str]:
            self._reapply_recent_remote_watch_events(library_name=library_name)
            if self._smart_row_service is None:
                return []
            return self._smart_row_service.rebuild_for_libraries([library_name])

        async def run_finalization() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            changed_hashes = await run_in_executor(run_blocking_finalization)
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)
            if emit_signal:
                self._reload_current_tab_data()
            if emit_scan_completed:
                self.scan_completed.emit()

        task_name = f"remote_sync_finalize_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(run_finalization(), name=task_name)

    def resolve_playback_path(self, file_path: str) -> str:
        """Resolves a playback path, mapping remote agent paths to local mounts if applicable."""
        libraries_configuration: dict[str, dict[str, Any]] = getattr(
            self._config, "libraries", {}
        )
        return resolve_playback_path(
            file_path=file_path,
            libraries_configuration=libraries_configuration,
            current_library_name=self.current_library_name,
        )

    def _iter_in_memory_libraries(self) -> list[dict[str, Any]]:
        """Return active in-memory library dicts (current tab + live remote caches)."""
        libraries: list[dict[str, Any]] = []
        if self.cached_library_data:
            libraries.append(self.cached_library_data)
        for cached_dict in self._remote_library_memory_cache.values():
            if (
                isinstance(cached_dict, dict)
                and cached_dict is not self.cached_library_data
            ):
                libraries.append(cached_dict)
        return libraries

    def get_next_episode(self, current_path: str) -> dict[str, Any] | None:
        """Return metadata for the episode following *current_path*.

        Checks in-memory library snapshots first (for live remote libraries),
        then falls back to the local SQLite database for local libraries.
        """
        from lan_streamer.db.utils import natural_sort_key

        for library_dict in self._iter_in_memory_libraries():
            for series_data in library_dict.values():
                if not isinstance(series_data, dict) or "seasons" not in series_data:
                    continue
                seasons = series_data.get("seasons", {})
                ordered_episodes: list[tuple[dict[str, Any], str, int]] = []
                for season_name in sorted(seasons.keys(), key=natural_sort_key):
                    season_data = seasons[season_name]
                    if not isinstance(season_data, dict):
                        continue
                    episodes = list(season_data.get("episodes", []) or [])
                    episodes.sort(
                        key=lambda ep: (
                            ep.get("episode_number")
                            if ep.get("episode_number") is not None
                            else 999999,
                            str(ep.get("path") or ""),
                        )
                    )
                    for index, episode_record in enumerate(episodes, start=1):
                        if not isinstance(episode_record, dict):
                            continue
                        raw_episode_number = episode_record.get("tmdb_number")
                        if raw_episode_number is None:
                            raw_episode_number = episode_record.get("episode_number")
                        resolved_episode_number = (
                            int(raw_episode_number)
                            if isinstance(raw_episode_number, (int, float))
                            else index
                        )
                        ordered_episodes.append(
                            (episode_record, season_name, resolved_episode_number)
                        )

                for position, (episode_record, _season_name, _ep_num) in enumerate(
                    ordered_episodes
                ):
                    episode_path = episode_record.get("path")
                    version_paths = {
                        version.get("path")
                        for version in episode_record.get("versions", []) or []
                        if isinstance(version, dict) and version.get("path")
                    }
                    if self._matches_file_path(
                        current_path, episode_path, version_paths
                    ):
                        for next_ep, next_season, next_num in ordered_episodes[
                            position + 1 :
                        ]:
                            next_path = next_ep.get("path")
                            if not next_path:
                                versions = next_ep.get("versions", []) or []
                                if versions and isinstance(versions[0], dict):
                                    next_path = versions[0].get("path")
                            if next_path:
                                return {
                                    "path": str(next_path),
                                    "title": next_ep.get("tmdb_name")
                                    or next_ep.get("name")
                                    or "Unknown",
                                    "season": next_season,
                                    "episode_number": next_num,
                                    "poster_path": series_data.get("metadata", {}).get(
                                        "poster_path", ""
                                    ),
                                    "runtime": next_ep.get("runtime") or 0,
                                }
                        return None

        return self._db.get_next_episode(current_path)

    def get_playback_position(self, current_path: str) -> int:
        """Return saved resume position (seconds) from memory or local database."""
        for library_dict in self._iter_in_memory_libraries():
            for item_data in library_dict.values():
                if not isinstance(item_data, dict):
                    continue
                if item_data.get("type") == "movie" or "seasons" not in item_data:
                    movie_path = item_data.get("path")
                    version_paths = {
                        version.get("path")
                        for version in item_data.get("versions", []) or []
                        if isinstance(version, dict) and version.get("path")
                    }
                    if self._matches_file_path(current_path, movie_path, version_paths):
                        return int(item_data.get("last_played_position") or 0)
                else:
                    for season_data in (item_data.get("seasons") or {}).values():
                        if not isinstance(season_data, dict):
                            continue
                        for episode_record in season_data.get("episodes", []) or []:
                            if not isinstance(episode_record, dict):
                                continue
                            ep_path = episode_record.get("path")
                            version_paths = {
                                version.get("path")
                                for version in episode_record.get("versions", []) or []
                                if isinstance(version, dict) and version.get("path")
                            }
                            if self._matches_file_path(
                                current_path, ep_path, version_paths
                            ):
                                return int(
                                    episode_record.get("last_played_position") or 0
                                )

        raw_position = self._db.get_episode_playback_position(current_path)
        return int(raw_position) if isinstance(raw_position, (int, float)) else 0
