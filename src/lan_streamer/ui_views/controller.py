import asyncio
import contextlib
import logging
import re
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Protocol,
)

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from lan_streamer import db as _db_default
from lan_streamer.services.path_mapping_service import resolve_playback_path
from lan_streamer.services.scan_agent_client import DESKTOP_CLIENT_IDENTIFIER
from lan_streamer.services.smart_row_service import SmartRowService
from lan_streamer.system.async_task_manager import AsyncTaskManager
from lan_streamer.system.config import config as _config_default
from lan_streamer.system.scheduled_scan_service import ScheduledScanService
from lan_streamer.system.threading_manager import WorkerManager

if TYPE_CHECKING:
    from lan_streamer.backend import (
        AsyncScanWorker,
        CleanupWorker,
        FilePropertyExtractionWorker,
        JellyfinPullWorker,
        JellyfinPushWorker,
        MetadataApplyWorker,
        RemoteSyncWorker,
        ScanAllLibrariesWorker,
    )
    from lan_streamer.providers.jellyfin import (
        jellyfin_client as _jellyfin_default,
    )
    from lan_streamer.providers.tmdb import tmdb_client as _tmdb_default
else:
    from lan_streamer.backend import AsyncScanWorker, RemoteSyncWorker
    from lan_streamer.ui_views.proxy import (
        CleanupWorker,
        FilePropertyExtractionWorker,
        JellyfinPullWorker,
        JellyfinPushWorker,
        MetadataApplyWorker,
        ScanAllLibrariesWorker,
    )
    from lan_streamer.ui_views.proxy import (
        jellyfin_client as _jellyfin_default,
    )
    from lan_streamer.ui_views.proxy import (
        tmdb_client as _tmdb_default,
    )

logger = logging.getLogger(__name__)

REMOTE_LIBRARY_FRESHNESS_SECONDS: float = 300.0
"""How long a remote library snapshot is considered fresh."""

# ------------------------------------------------------------------
# Protocols for dependency injection interfaces
# ------------------------------------------------------------------


class JellyfinClientProtocol(Protocol):
    """Interface abstracting methods of JellyfinClient used by Controller."""

    def is_configured(self) -> bool: ...


class TMDBClientProtocol(Protocol):
    """Interface abstracting methods of TMDBClient used by Controller."""

    def download_image(self, poster_path: str, cache_key: str) -> str | None: ...
    def get_episode_group_details(self, group_id: str) -> dict | None: ...
    def get_season_based_episode_group(
        self, tmdb_identifier: str | int
    ) -> dict | None: ...
    def get_episodes(self, tmdb_identifier: str | int, season_num: int) -> list: ...
    def get_season_details(
        self, tmdb_identifier: str | int, season_num: int
    ) -> dict | None: ...


# Backward-compatible aliases for tests that patch module-level names
jellyfin_client: JellyfinClientProtocol = _jellyfin_default
tmdb_client: TMDBClientProtocol = _tmdb_default


class Controller(QObject):
    """
    Core Application Logic Controller managing native UI synchronization and persistence layer interactions.
    Enforces strict zero-abbreviation variable naming standard.
    """

    library_loaded = Signal()
    series_selected = Signal(str)
    movie_selected = Signal(str)
    status_changed = Signal(str)
    playback_requested = Signal(str)
    metadata_dialog_requested = Signal(str)
    rename_dialog_requested = Signal(str)
    jellyfin_dialog_requested = Signal(str)
    series_details_requested = Signal(str)
    episode_details_requested = Signal(str, str)
    movie_details_requested = Signal(str, str)
    episode_metadata_dialog_requested = Signal(str, str)
    global_progress_updated = Signal(str, int, int)
    detail_progress_updated = Signal(str, dict)
    scan_completed = Signal()
    smart_rows_updated = Signal(list)
    cast_member_selected = Signal(str)  # person_id
    season_detail_requested = Signal(str, str)  # series_name, season_name
    poster_selector_requested = Signal(str)  # series_name or movie_name

    file_system_watcher: QFileSystemWatcher

    def __init__(
        self,
        parent: QObject | None = None,
        config: Any = None,
        db: Any = None,
        jellyfin_client: JellyfinClientProtocol | None = None,
        tmdb_client: TMDBClientProtocol | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config if config is not None else _config_default
        self._db = db if db is not None else _db_default
        self._jellyfin_client = (
            jellyfin_client if jellyfin_client is not None else _jellyfin_default
        )
        self._tmdb_client = tmdb_client if tmdb_client is not None else _tmdb_default
        self.current_library_name: str = ""
        self.current_tab_name: str = ""
        self.cached_library_data: dict[str, Any] = {}
        self.selected_series_name: str = ""
        self.sort_mode: str = self._config.sort_mode
        self.sort_descending: bool = self._config.sort_descending
        self.filter_out_watched: bool = self._config.filter_out_watched
        self.is_video_playing: bool = False
        self._running_pass3_after_scan: bool = False
        self._running_cleanup_after_scan: bool = False
        self._doing_scan_and_update: bool = False
        self._cleanup_queue: list[str] = []
        self._scan_had_unavailable_directories: bool = False
        # Strong reference to keep PostScanWorker alive until _on_post_scan_finished
        # completes. Without this, CPython's reference-counting GC can destroy the
        # worker (and its QThread) immediately after _on_scan_finished returns because
        # parent=self provides only a Qt object-tree reference, not a Python reference.
        self._post_scan_workers: list[Any] = []

        # Remote-library sync queue processed by RemoteSyncWorker on background
        # threads so the UI thread never performs blocking HTTP/DB work.
        self._remote_sync_queue: deque[str] = deque()
        self._remote_sync_scheduled: set[str] = set()
        self._remote_sync_emit_signal: dict[str, bool] = {}
        self._remote_sync_scan_completed: dict[str, bool] = {}
        self._remote_sync_status_messages: dict[str, tuple[str, str]] = {}
        self._remote_library_last_synced: dict[str, float] = {}
        self._remote_library_last_sync_attempt: dict[str, float] = {}
        self._remote_library_memory_cache: dict[str, dict[str, Any]] = {}
        self._remote_db_cleanup_done: bool = False
        self._pending_position_sync_tasks: dict[str, Any] = {}
        # Serializes playback-state writes with RemoteSyncWorker's library save
        # so a sync started before a watch event cannot clobber it afterwards.
        self._watch_state_write_lock = threading.Lock()
        # Separate, short-held lock for the in-memory recent-event map. It must
        # never alias ``_watch_state_write_lock``: recording an event happens
        # on the UI thread and must not block behind a full library save.
        self._recent_remote_watch_events_lock = threading.Lock()
        self._recent_remote_watch_events: dict[str, dict[str, Any]] = {}
        # Bulk watch events are coalesced for a short fixed window so a burst of
        # remote updates results in one cached-library pass, one DB write batch,
        # and one smart-row rebuild instead of one of each per event.
        self._pending_remote_watch_events: dict[str, dict[str, Any]] = {}
        # Monotonic guard per resolved local path: an out-of-order (older)
        # event must never overwrite newer in-memory or DB playback state.
        self._remote_watch_event_timestamps: dict[str, float] = {}
        self._remote_watch_apply_lock = asyncio.Lock()
        self._remote_watch_apply_lock_loop: asyncio.AbstractEventLoop | None = None
        self._remote_watch_flush_timer = QTimer(self)
        self._remote_watch_flush_timer.setSingleShot(True)
        self._remote_watch_flush_timer.setInterval(150)
        self._remote_watch_flush_timer.timeout.connect(
            self._flush_pending_remote_watch_events
        )
        # Manual metadata matches for local/hybrid libraries are only forwarded
        # to agents after the local MetadataApplyWorker succeeds.
        self._pending_agent_metadata_matches: dict[
            str, tuple[dict[str, Any], bool]
        ] = {}

        self.file_system_watcher = QFileSystemWatcher(self)

        self.worker_manager = WorkerManager(parent=self)
        logger.info("Initializing AsyncTaskManager for background coroutine lifecycle.")
        self.async_task_manager = AsyncTaskManager(parent=self)
        logger.info("Initializing SmartRowService for combined view caching.")
        self._smart_row_service = SmartRowService()

        logger.info("Initializing ScheduledScanService for periodic background scans.")
        self.scheduled_scan_service = ScheduledScanService(
            controller=self,
            interval_seconds=float(self._config.scan_interval_hours) * 3600.0,
            parent=self,
        )

        self.agent_event_listeners: dict[str, Any] = {}

        self.file_system_watcher.directoryChanged.connect(self._on_directory_changed)

    @property
    def task_manager(self) -> AsyncTaskManager:
        """Expose the async task manager for use by UI components and main.py."""
        return self.async_task_manager

    def start_scheduled_scans(self) -> None:
        """Start the periodic background scan service."""
        if self._config.auto_scan_enabled:
            self.scheduled_scan_service.start()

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

    def start_agent_event_listeners(self) -> None:
        """Discover configured scan agents and launch background SSE event listeners."""
        if not self._remote_db_cleanup_done:
            self._remote_db_cleanup_done = True
            self.purge_stale_remote_database_records()
        from lan_streamer.services.scan_agent_client import normalize_agent_url
        from lan_streamer.system.config import get_library_sources

        configured_agent_urls: set[str] = set()

        def add_configured_agent_url(raw_agent_url: Any) -> None:
            if not raw_agent_url:
                return
            try:
                configured_agent_urls.add(normalize_agent_url(str(raw_agent_url)))
            except ValueError as url_error:
                logger.warning(
                    "Ignoring invalid scan agent URL '%s': %s",
                    raw_agent_url,
                    url_error,
                )

        for agent_url, agent_data in getattr(self._config, "scan_agents", {}).items():
            if (
                isinstance(agent_data, dict) and agent_data.get("enabled", True)
            ) or not isinstance(agent_data, dict):
                add_configured_agent_url(agent_url)

        for library_configuration in self._config.libraries.values():
            add_configured_agent_url(library_configuration.get("agent_url"))
            for source_entry in get_library_sources(library_configuration):
                if source_entry.get("type") == "agent":
                    add_configured_agent_url(source_entry.get("agent_url"))

        # Stop workers for agents that are no longer configured. Keys are
        # normalized so 'http://host:8000' and 'http://host:8000/' cannot
        # register two listeners for the same agent.
        for active_url in list(self.agent_event_listeners.keys()):
            if active_url not in configured_agent_urls:
                worker_to_stop = self.agent_event_listeners.pop(active_url)
                worker_to_stop.stop()
                worker_to_stop.deleteLater()

        # Start workers for newly configured agents
        from lan_streamer.backend.agent_event_worker import (
            AgentEventListenerWorker,
        )

        for agent_url in configured_agent_urls:
            if agent_url not in self.agent_event_listeners:
                worker = AgentEventListenerWorker(
                    agent_url=agent_url,
                    async_task_manager=self.async_task_manager,
                    parent=self,
                )
                worker.watch_updated.connect(
                    lambda payload, url=agent_url: self._on_agent_watch_updated(
                        payload, url
                    )
                )
                worker.metadata_updated.connect(
                    lambda payload, url=agent_url: self._on_agent_metadata_updated(
                        payload, url
                    )
                )
                worker.scan_finished.connect(
                    lambda payload, url=agent_url: self._on_agent_scan_finished(
                        payload, url
                    )
                )
                worker.stream_gap.connect(
                    lambda payload, url=agent_url: self._on_agent_stream_gap(
                        payload, url
                    )
                )
                worker.connection_status_changed.connect(
                    self._on_agent_connection_status_changed
                )
                self.agent_event_listeners[agent_url] = worker
                worker.start()

        from lan_streamer.services.watch_outbox_service import watch_outbox_service

        watch_outbox_service.trigger_drain_all(self.async_task_manager)

    def _on_agent_connection_status_changed(
        self, agent_url: str, connected: bool
    ) -> None:
        """Drain pending watch-sync outbox events when an agent reconnects."""
        if not connected:
            return
        from lan_streamer.services.watch_outbox_service import watch_outbox_service

        logger.debug(
            "Agent '%s' SSE connected; draining pending watch-sync outbox", agent_url
        )
        watch_outbox_service.trigger_drain_all(self.async_task_manager)

    def stop_agent_event_listeners(self) -> None:
        """Stop all background SSE event listeners."""
        for worker in self.agent_event_listeners.values():
            worker.stop()
            worker.deleteLater()
        self.agent_event_listeners.clear()

    def select_tab(self, tab_name: str, reset_selection: bool = True) -> None:
        logger.info("Controller loading tab: %s", tab_name)
        self._config.load()
        self.current_tab_name = tab_name
        self.status_changed.emit(f"Loading tab: {tab_name}...")

        library_names: list[str] = []
        if hasattr(self._config, "get_tab_libraries"):
            configured_tab_libraries = self._config.get_tab_libraries(tab_name)
            if isinstance(configured_tab_libraries, list) and configured_tab_libraries:
                library_names = [
                    name for name in configured_tab_libraries if isinstance(name, str)
                ]
        if not library_names:
            library_names = [tab_name]

        self.current_library_name = library_names[0] if library_names else tab_name

        self._update_file_system_watcher(library_names)

        self.cached_library_data = self._load_tab_library_data(
            library_names, trigger_remote_sync=True
        )
        self._cache_series_metrics()

        if reset_selection:
            self.selected_series_name = ""

        self.status_changed.emit("Library loaded successfully.")
        self.library_loaded.emit()

    def _resolve_movie_collection_targets(
        self, movie_name: str
    ) -> tuple[str, list[str], dict[str, Any]]:
        """Return (owning_library_name, agent_urls, movie_record) for a movie."""
        from lan_streamer.system.config import get_library_sources

        movie_record = self.cached_library_data.get(movie_name, {})
        origin_libraries = (
            movie_record.get("_origin_libraries")
            if isinstance(movie_record, dict)
            else None
        ) or []
        owning_library = (
            str(origin_libraries[0]) if origin_libraries else self.current_library_name
        )
        agent_urls: list[str] = []
        library_config = self._config.libraries.get(owning_library, {})
        for source_entry in get_library_sources(library_config):
            if source_entry.get("type") == "agent" and source_entry.get("agent_url"):
                agent_url = str(source_entry["agent_url"]).strip()
                if agent_url and agent_url not in agent_urls:
                    agent_urls.append(agent_url)
        return (
            owning_library,
            agent_urls,
            (movie_record if isinstance(movie_record, dict) else {}),
        )

    def load_collections_for_movie_async(
        self,
        movie_name: str,
        on_loaded: Any,
        on_error: Any,
    ) -> None:
        """Load all custom collections and current memberships for *movie_name*."""
        owning_library, agent_urls, movie_record = (
            self._resolve_movie_collection_targets(movie_name)
        )
        assigned_names = [
            str(entry.get("name") or "").strip()
            for entry in (movie_record.get("custom_collections") or [])
            if isinstance(entry, dict) and entry.get("name")
        ]

        def _fetch() -> tuple[list[dict[str, Any]], list[str]]:
            from lan_streamer.db.queries_collections import get_all_custom_collections
            from lan_streamer.services.scan_agent_client import scan_agent_client

            collections_by_lower: dict[str, dict[str, Any]] = {}
            if not self._is_pure_remote_library(owning_library):
                for entry in get_all_custom_collections():
                    key = str(entry.get("name") or "").strip().lower()
                    if key:
                        collections_by_lower[key] = entry
            for agent_url in agent_urls:
                try:
                    for entry in scan_agent_client.fetch_custom_collections(agent_url):
                        key = str(entry.get("name") or "").strip().lower()
                        if key and key not in collections_by_lower:
                            collections_by_lower[key] = entry
                except (OSError, RuntimeError, ValueError) as error:
                    logger.warning(
                        "Failed fetching custom collections from '%s': %s",
                        agent_url,
                        error,
                    )
            sorted_collections = sorted(
                collections_by_lower.values(),
                key=lambda entry: str(entry.get("name") or "").lower(),
            )
            return sorted_collections, assigned_names

        self._run_collection_task(_fetch, on_loaded, on_error, "load_collections")

    def save_movie_custom_collections_async(
        self,
        movie_name: str,
        collection_names: list[str],
        on_saved: Any,
        on_error: Any,
    ) -> None:
        """Persist updated custom collection memberships for *movie_name*."""
        owning_library, agent_urls, movie_record = (
            self._resolve_movie_collection_targets(movie_name)
        )
        movie_path = str(movie_record.get("path") or "")
        movie_id = movie_record.get("id")
        is_pure_remote = self._is_pure_remote_library(owning_library)

        def _save() -> list[dict[str, Any]]:
            from lan_streamer.db.queries_collections import (
                set_movie_custom_collections,
            )
            from lan_streamer.services.scan_agent_client import scan_agent_client

            updated: list[dict[str, Any]] = []
            if not is_pure_remote and owning_library:
                updated = set_movie_custom_collections(
                    movie_name, owning_library, collection_names
                )
            for agent_url in agent_urls:
                response = scan_agent_client.set_movie_custom_collections(
                    agent_url,
                    collection_names=collection_names,
                    movie_id=int(movie_id) if isinstance(movie_id, int) else None,
                    movie_path=movie_path or None,
                    movie_name=movie_name,
                )
                agent_assigned = response.get("custom_collections")
                if isinstance(agent_assigned, list):
                    updated = agent_assigned
            if not updated and collection_names:
                updated = [
                    {"id": name, "name": name, "sort_order": index}
                    for index, name in enumerate(collection_names)
                ]
            return updated

        def _after_save(updated_collections: list[dict[str, Any]]) -> None:
            if movie_name in self.cached_library_data and isinstance(
                self.cached_library_data[movie_name], dict
            ):
                self.cached_library_data[movie_name]["custom_collections"] = list(
                    updated_collections
                )
            if owning_library in self._remote_library_memory_cache:
                remote_entry = self._remote_library_memory_cache[owning_library].get(
                    movie_name
                )
                if isinstance(remote_entry, dict):
                    remote_entry["custom_collections"] = list(updated_collections)
            self.library_loaded.emit()
            on_saved(updated_collections)

        self._run_collection_task(_save, _after_save, on_error, "save_collections")

    def _get_movie_agent_urls(self) -> list[str]:
        """Return deduplicated agent URLs configured across all movie libraries."""
        from lan_streamer.system.config import get_library_sources

        agent_urls: list[str] = []
        for library_info in self._config.libraries.values():
            if (
                not isinstance(library_info, dict)
                or library_info.get("type") != "movie"
            ):
                continue
            for source_entry in get_library_sources(library_info):
                if source_entry.get("type") == "agent" and source_entry.get(
                    "agent_url"
                ):
                    url = str(source_entry["agent_url"]).strip()
                    if url and url not in agent_urls:
                        agent_urls.append(url)
        return agent_urls

    def delete_custom_collection_async(
        self,
        collection_name: str,
        on_deleted: Any = None,
        on_error: Any = None,
    ) -> None:
        """Delete a custom collection locally and on any configured movie agents."""
        agent_urls = self._get_movie_agent_urls()

        def _delete() -> bool:
            from lan_streamer.db.queries_collections import delete_custom_collection
            from lan_streamer.services.scan_agent_client import scan_agent_client

            deleted = delete_custom_collection(collection_name)
            for agent_url in agent_urls:
                try:
                    for entry in scan_agent_client.fetch_custom_collections(agent_url):
                        if (
                            str(entry.get("name") or "").strip().lower()
                            == collection_name.strip().lower()
                            and entry.get("id") is not None
                        ):
                            scan_agent_client.delete_custom_collection(
                                agent_url, int(entry["id"])
                            )
                            deleted = True
                except (OSError, RuntimeError, ValueError) as error:
                    logger.warning(
                        "Failed deleting custom collection '%s' on '%s': %s",
                        collection_name,
                        agent_url,
                        error,
                    )
            return deleted

        def _after_delete(deleted: bool) -> None:
            for movie_record in self.cached_library_data.values():
                if isinstance(movie_record, dict) and isinstance(
                    movie_record.get("custom_collections"), list
                ):
                    movie_record["custom_collections"] = [
                        entry
                        for entry in movie_record["custom_collections"]
                        if str(entry.get("name") or "").strip().lower()
                        != collection_name.strip().lower()
                    ]
            for remote_library in self._remote_library_memory_cache.values():
                for movie_record in remote_library.values():
                    if isinstance(movie_record, dict) and isinstance(
                        movie_record.get("custom_collections"), list
                    ):
                        movie_record["custom_collections"] = [
                            entry
                            for entry in movie_record["custom_collections"]
                            if str(entry.get("name") or "").strip().lower()
                            != collection_name.strip().lower()
                        ]
            self.library_loaded.emit()
            if callable(on_deleted):
                on_deleted(deleted)

        self._run_collection_task(
            _delete,
            _after_delete,
            on_error or self.status_changed.emit,
            "delete_collection",
        )

    def set_collection_poster_async(
        self,
        collection_name: str,
        collection_kind: str,
        poster_path: str,
        on_saved: Any = None,
        on_error: Any = None,
    ) -> None:
        """Persist a custom poster image for a TMDB or custom collection."""
        cleaned_name = collection_name.strip()
        if not cleaned_name:
            return
        agent_urls = self._get_movie_agent_urls() if collection_kind == "custom" else []

        def _save() -> str:
            if collection_kind == "tmdb":
                from lan_streamer.db.queries_config import set_app_config

                posters_map = dict(
                    getattr(self._config, "collection_posters", {}) or {}
                )
                posters_map[cleaned_name.lower()] = poster_path
                self._config.collection_posters = posters_map
                set_app_config("collection_posters", posters_map)
                return poster_path

            from lan_streamer.db.queries_collections import (
                set_custom_collection_poster,
            )
            from lan_streamer.services.scan_agent_client import scan_agent_client

            set_custom_collection_poster(cleaned_name, poster_path)
            for agent_url in agent_urls:
                try:
                    scan_agent_client.upload_custom_collection_poster(
                        agent_url, cleaned_name, poster_path
                    )
                except (OSError, RuntimeError, ValueError) as error:
                    logger.warning(
                        "Failed uploading custom collection poster for '%s' to '%s': %s",
                        cleaned_name,
                        agent_url,
                        error,
                    )
            return poster_path

        def _after_save(saved_path: str) -> None:
            if collection_kind == "custom":
                target_lower = cleaned_name.lower()
                for cache_dict in (
                    self.cached_library_data,
                    *self._remote_library_memory_cache.values(),
                ):
                    for movie_record in cache_dict.values():
                        if not isinstance(movie_record, dict):
                            continue
                        for entry in movie_record.get("custom_collections") or []:
                            if (
                                isinstance(entry, dict)
                                and str(entry.get("name") or "").strip().lower()
                                == target_lower
                            ):
                                entry["poster_path"] = saved_path
            self.library_loaded.emit()
            if callable(on_saved):
                on_saved(saved_path)

        self._run_collection_task(
            _save,
            _after_save,
            on_error or self.status_changed.emit,
            "set_collection_poster",
        )

    def _run_collection_task(
        self,
        worker_fn: Any,
        on_success: Any,
        on_error: Any,
        task_name: str,
    ) -> None:
        """Run a blocking collection DB/agent call off the Qt main thread."""
        try:
            asyncio.get_running_loop()
            has_loop = True
        except RuntimeError:
            has_loop = False

        if not has_loop:
            try:
                result = worker_fn()
            except (OSError, RuntimeError, ValueError) as error:
                on_error(str(error))
                return
            if isinstance(result, tuple):
                on_success(*result)
            else:
                on_success(result)
            return

        async def _execute() -> None:
            try:
                result = await asyncio.to_thread(worker_fn)
            except (OSError, RuntimeError, ValueError) as error:
                on_error(str(error))
                return
            if isinstance(result, tuple):
                on_success(*result)
            else:
                on_success(result)

        self.async_task_manager.create_task(_execute(), name=task_name)

    def _is_pure_remote_library(self, library_name: str | None) -> bool:
        """Return True when *library_name* is a pure remote scan-agent library."""
        if not library_name:
            return False
        library_config = self._config.libraries.get(library_name, {})
        return library_config.get("management_type") == "remote"

    def get_smart_row_items(
        self, library_names: list[str], sort_by: str, filter_mode: str
    ) -> list[dict[str, Any]]:
        """Return smart row items, serving remote libraries live from memory."""
        from lan_streamer.services.smart_row_service import (
            get_combined_smart_row_with_remote,
        )

        return get_combined_smart_row_with_remote(
            library_names=library_names,
            sort_by=sort_by,
            filter_mode=filter_mode,
            remote_library_data=self._remote_library_memory_cache,
            library_configs=self._config.libraries,
        )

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

    def _load_tab_library_data(
        self, library_names: list[str], trigger_remote_sync: bool = True
    ) -> dict[str, Any]:
        """Load and consolidate the libraries backing the current tab.

        Pure remote libraries are served live from the agent API (via
        ``_remote_library_memory_cache``) without reading or writing the local
        SQLite database.  Local and hybrid libraries continue to read from the
        local database.
        """
        loaded_libraries: list[tuple[str, dict[str, Any]]] = []
        for single_library_name in library_names:
            single_library_config = self._config.libraries.get(single_library_name, {})
            if single_library_config.get("management_type") == "remote":
                single_library_data = self._remote_library_memory_cache.get(
                    single_library_name, {}
                )
                if trigger_remote_sync:
                    if single_library_name in self._remote_sync_scheduled:
                        # A sync is already in flight (e.g. started with
                        # emit_signal=False by Combined View); upgrade it so
                        # the active tab reloads as soon as it finishes.
                        self._remote_sync_emit_signal[single_library_name] = True
                    elif self._should_refresh_remote_library(single_library_name):
                        self._queue_remote_sync(single_library_name, emit_signal=True)
                        single_library_data = self._remote_library_memory_cache.get(
                            single_library_name, single_library_data
                        )
            else:
                if single_library_config.get("type", "tv") == "movie":
                    single_library_data = self._db.load_movie_library(
                        single_library_name
                    )
                else:
                    single_library_data = self._db.load_library(single_library_name)

                if trigger_remote_sync:
                    if single_library_name in self._remote_sync_scheduled:
                        self._remote_sync_emit_signal[single_library_name] = True
                    elif self._should_refresh_remote_library(single_library_name):
                        self._queue_remote_sync(single_library_name, emit_signal=True)
                        single_library_data = self._remote_library_memory_cache.get(
                            single_library_name, single_library_data
                        )

            loaded_libraries.append((single_library_name, single_library_data))

        from lan_streamer.services.tab_consolidation_service import (
            consolidate_library_data,
        )

        return consolidate_library_data(loaded_libraries)

    def select_library(self, library_name: str, reset_selection: bool = True) -> None:
        self.select_tab(library_name, reset_selection=reset_selection)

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
                self._finalize_remote_sync_in_background(
                    library_name, False, emit_scan_completed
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

    def _resolve_tab_library_names(self, tab_name: str) -> list[str]:
        """Resolve the libraries backing *tab_name*, including Combined View."""
        if tab_name == "Combined View":
            combined_library_names: list[str] = []
            for combined_row in self._config.combined_views:
                if not combined_row.get("enabled", True):
                    continue
                row_libraries = combined_row.get("libraries", [])
                if row_libraries:
                    combined_library_names.extend(row_libraries)
                else:
                    combined_library_names.extend(self._config.libraries.keys())
            return list(dict.fromkeys(combined_library_names))

        library_names: list[str] = []
        if hasattr(self._config, "get_tab_libraries"):
            configured_tab_libraries = self._config.get_tab_libraries(tab_name)
            if isinstance(configured_tab_libraries, list) and configured_tab_libraries:
                library_names = [
                    name for name in configured_tab_libraries if isinstance(name, str)
                ]
        if not library_names:
            library_names = [tab_name]
        return library_names

    def _reload_current_tab_data(self) -> None:
        """Reload the current tab's data after a remote library sync."""
        if not self.current_tab_name:
            return
        self._config.load()
        library_names = self._resolve_tab_library_names(self.current_tab_name)
        if not library_names:
            # Never wipe the in-memory cache when a synthetic tab (e.g.
            # Combined View with no configured rows) has no backing library.
            self._cache_series_metrics()
            self.library_loaded.emit()
            return
        reloaded_library_data = self._load_tab_library_data(
            library_names, trigger_remote_sync=False
        )
        if reloaded_library_data or self.current_tab_name != "Combined View":
            self.cached_library_data = reloaded_library_data
        if (
            self.selected_series_name
            and self.selected_series_name not in self.cached_library_data
        ):
            self.selected_series_name = ""
        self._cache_series_metrics()
        self.library_loaded.emit()

    def _update_file_system_watcher(self, library_names: list[str]) -> None:
        """Update file system watcher for the specified libraries.

        When an asyncio event loop is running, the blocking filesystem existence
        checks are executed in the dedicated filesystem thread pool to prevent
        UI thread hangs on slow or network filesystems. When no loop is active,
        checks fall back to running inline.
        """
        directories_to_check: list[str] = []
        for single_library_name in library_names:
            single_library_config = self._config.libraries.get(single_library_name, {})
            root_directories: list[str] = single_library_config.get("paths", [])
            for directory_path in root_directories:
                if directory_path:
                    directories_to_check.append(directory_path)

        existing_directories = self.file_system_watcher.directories()
        if existing_directories:
            self.file_system_watcher.removePaths(existing_directories)

        if not directories_to_check:
            return

        def _filter_existing_directories(
            directory_path_list: list[str],
        ) -> list[str]:
            valid_directory_paths: list[str] = []
            for path_string in directory_path_list:
                try:
                    if Path(path_string).is_dir():
                        valid_directory_paths.append(path_string)
                except OSError, PermissionError:
                    continue
            return valid_directory_paths

        has_running_loop: bool = False
        try:
            asyncio.get_running_loop()
            has_running_loop = True
        except RuntimeError:
            has_running_loop = False

        if (
            has_running_loop
            and hasattr(self, "async_task_manager")
            and self.async_task_manager is not None
        ):

            async def _async_watcher_task() -> None:
                from lan_streamer.system.async_utils import run_in_fs_executor

                valid_directories = await run_in_fs_executor(
                    _filter_existing_directories, directories_to_check
                )
                if valid_directories:
                    self.file_system_watcher.addPaths(valid_directories)

            self.async_task_manager.create_task(
                _async_watcher_task(), name="update_file_system_watcher"
            )
        else:
            valid_directories = _filter_existing_directories(directories_to_check)
            if valid_directories:
                self.file_system_watcher.addPaths(valid_directories)

    def _on_directory_changed(self, path_string: str) -> None:
        logger.info(
            f"Directory modification detected on '{path_string}'. Automated background scanning disabled."
        )

    def _cache_series_metrics(self) -> None:
        for _series_name, series_data in self.cached_library_data.items():
            if "seasons" not in series_data:
                is_watched = bool(series_data.get("watched"))
                series_data["metrics"] = {
                    "total_episodes": 1,
                    "watched_episodes": 1 if is_watched else 0,
                    "max_date_added": series_data.get("date_added") or 0,
                    "max_air_date": str(series_data.get("year") or ""),
                    "last_played_at": series_data.get("last_played_at") or 0,
                }
            else:
                total_episodes: int = 0
                watched_episodes: int = 0
                max_date_added: int = 0
                max_air_date: str = ""
                last_played_at: int = 0

                for season_data in series_data.get("seasons", {}).values():
                    for episode_record in season_data.get("episodes", []):
                        # Only count episodes that have a local/remote file path or version.
                        # Placeholder/missing episodes (path=None, no versions) are stored in
                        # the DB for display purposes but do not contribute to progress.
                        if not (
                            episode_record.get("path") or episode_record.get("versions")
                        ):
                            continue
                        total_episodes += 1
                        if episode_record.get("watched"):
                            watched_episodes += 1
                        added_timestamp: int = episode_record.get("date_added") or 0
                        max_date_added = max(max_date_added, added_timestamp)
                        air_date_string: str = episode_record.get("air_date") or ""
                        max_air_date = max(max_air_date, air_date_string)
                        lp: int = episode_record.get("last_played_at") or 0
                        last_played_at = max(last_played_at, lp)

                series_data["metrics"] = {
                    "total_episodes": total_episodes,
                    "watched_episodes": watched_episodes,
                    "max_date_added": max_date_added,
                    "max_air_date": max_air_date,
                    "last_played_at": last_played_at,
                }

    def select_series(self, series_name: str) -> None:
        if series_name in self.cached_library_data:
            self.selected_series_name = series_name
            self.series_selected.emit(series_name)

    def select_movie(self, movie_name: str) -> None:
        if movie_name in self.cached_library_data:
            self.selected_series_name = movie_name
            self.movie_selected.emit(movie_name)

    def select_cast_member(self, person_id: str) -> None:
        """Navigate to cast detail page.

        Args:
            person_id: The UUID of the person to display.
        """
        logger.info("Controller selecting cast member: %s", person_id)
        self.cast_member_selected.emit(person_id)

    def select_season_detail(self, series_name: str, season_name: str) -> None:
        """Navigate to season detail page.

        Args:
            series_name: Name of the parent series.
            season_name: Name of the season to display.
        """
        logger.info(
            "Controller selecting season detail: '%s' - '%s'",
            series_name,
            season_name,
        )
        self.season_detail_requested.emit(series_name, season_name)

    def search_media(
        self,
        query_text: str,
        library_names: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Search series and movies by name across local DB and remote cache.

        Queries ``db.search_media_names`` for local/hybrid libraries and
        searches ``_remote_library_memory_cache`` for live remote libraries.

        Args:
            query_text: The search query string.
            library_names: Optional list of library names to scope the
                search.  ``None`` means all libraries.

        Returns:
            A list of result dicts with keys ``name``, ``library_name``,
            ``poster_path``, and ``type``.
        """
        logger.info(
            "Controller search_media called: query='%s', libraries=%s",
            query_text,
            library_names,
        )
        db_results: list[dict[str, Any]] = []
        try:
            db_results = self._db.search_media_names(query_text, library_names)
        except Exception:
            logger.exception(
                "Controller.search_media failed for query='%s' libraries=%s",
                query_text,
                library_names,
            )

        clean_query = (query_text or "").strip()
        if len(clean_query) < 2:
            return db_results

        remote_results = self._search_remote_memory_cache(clean_query, library_names)
        if not remote_results:
            return db_results

        seen_keys: set[tuple[str, str, str]] = set()
        merged_results: list[dict[str, Any]] = []
        for entry in db_results + remote_results:
            dedup_key = (
                str(entry.get("name") or "").lower(),
                str(entry.get("library_name") or ""),
                str(entry.get("type") or ""),
            )
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            merged_results.append(entry)

        query_lower = clean_query.lower()

        def sort_key(item: dict[str, Any]) -> tuple[int, str]:
            name_lower = str(item.get("name") or "").lower()
            if name_lower == query_lower:
                return (0, name_lower)
            if name_lower.startswith(query_lower):
                return (1, name_lower)
            return (2, name_lower)

        merged_results.sort(key=sort_key)
        return merged_results[:50]

    def _search_remote_memory_cache(
        self,
        clean_query: str,
        library_names: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Search in-memory remote library snapshots by series or movie name."""
        if not self._remote_library_memory_cache:
            return []

        query_lower = clean_query.lower()
        target_libraries = (
            list(library_names)
            if library_names
            else list(self._remote_library_memory_cache.keys())
        )
        results: list[dict[str, Any]] = []
        for library_name in target_libraries:
            items_dict = self._remote_library_memory_cache.get(library_name)
            if not isinstance(items_dict, dict):
                continue
            library_config = self._config.libraries.get(library_name, {})
            is_movie_library = library_config.get("type", "tv") == "movie"
            for item_name, item_data in items_dict.items():
                if not isinstance(item_data, dict):
                    continue
                if query_lower not in item_name.lower():
                    continue
                is_movie = is_movie_library or (
                    item_data.get("type") == "movie" or "seasons" not in item_data
                )
                metadata = item_data.get("metadata")
                poster_path = (
                    item_data.get("poster_path")
                    or (
                        metadata.get("poster_path")
                        if isinstance(metadata, dict)
                        else None
                    )
                    or ""
                )
                results.append(
                    {
                        "name": item_name,
                        "library_name": library_name,
                        "poster_path": poster_path,
                        "type": "movie" if is_movie else "series",
                    }
                )
        return results

    def set_sort_mode(self, mode: str) -> None:
        if self.sort_mode != mode:
            logger.info(f"Sort mode changed from '{self.sort_mode}' to '{mode}'")
            self.sort_mode = mode
            self._config.sort_mode = mode
            self._config.save_to_db()
            self.library_loaded.emit()

    def set_sort_descending(self, descending: bool) -> None:
        if self.sort_descending != descending:
            logger.info(
                f"Sort direction changed to {'descending' if descending else 'ascending'}"
            )
            self.sort_descending = descending
            self._config.sort_descending = descending
            self._config.save_to_db()
            self.library_loaded.emit()

    def set_filter_out_watched(self, enabled: bool) -> None:
        if self.filter_out_watched != enabled:
            self.filter_out_watched = enabled
            self._config.filter_out_watched = enabled
            self._config.save_to_db()
            self.library_loaded.emit()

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

    def _on_agent_watch_updated(self, payload: dict[str, Any], agent_url: str) -> None:
        """Handle watch.updated event received from a remote scan agent.

        This runs on the Qt/asyncio thread for every SSE event, so it only does
        cheap validation and coalescing. The cached-library pass, DB writes,
        metrics recompute, and smart-row rebuild are deferred to the flush
        timer (see :meth:`_flush_pending_remote_watch_events`).
        """
        logger.info(
            "Controller received watch.updated from agent '%s': %s",
            agent_url,
            payload,
        )
        remote_path = payload.get("path")
        watched = payload.get("watched")
        position_seconds = payload.get("position_seconds")

        if not remote_path:
            return

        if payload.get("client_id") == DESKTOP_CLIENT_IDENTIFIER:
            # This event is the echo of a write this desktop just sent to the
            # agent (watch toggle, bulk sync, or 30 s playback checkpoint).
            # Re-applying it causes redundant DB writes, smart-row rebuilds,
            # and MyAnimeList pushes.
            logger.debug(
                "Ignoring echoed watch.updated event originated by this desktop"
            )
            return

        resolved_local_path = self._resolve_remote_watch_local_path(
            str(remote_path), agent_url
        )
        event_timestamp = self._resolve_remote_watch_event_timestamp(payload)

        with self._recent_remote_watch_events_lock:
            previous_timestamp = self._remote_watch_event_timestamps.get(
                resolved_local_path
            )
            if previous_timestamp is not None and previous_timestamp > event_timestamp:
                logger.debug(
                    "Ignoring out-of-order watch.updated for '%s' "
                    "(event=%s, latest=%s)",
                    resolved_local_path,
                    event_timestamp,
                    previous_timestamp,
                )
                return
            self._remote_watch_event_timestamps[resolved_local_path] = event_timestamp

        self._pending_remote_watch_events[resolved_local_path] = {
            "remote_path": str(remote_path),
            "resolved_local_path": resolved_local_path,
            "watched": watched,
            "position_seconds": position_seconds,
            "last_played_at": event_timestamp,
        }

        # Record immediately so a remote sync that snapshotted the library
        # before this event landed cannot clobber it afterwards.
        self._record_recent_remote_watch_event(resolved_local_path, payload)

        # Fixed-window coalescing: only start the timer when idle. Calling
        # start() on an active timer would restart the 150 ms window and a
        # continuous stream could starve flushing forever.
        if not self._remote_watch_flush_timer.isActive():
            self._remote_watch_flush_timer.start()

    def _resolve_remote_watch_local_path(self, remote_path: str, agent_url: str) -> str:
        """Resolve an agent-side path to the desktop-side mount path."""
        from lan_streamer.services.path_mapping_service import (
            map_remote_path_to_local,
        )
        from lan_streamer.system.config import get_library_sources

        resolved_local_path = remote_path
        for library_configuration in self._config.libraries.values():
            sources = get_library_sources(library_configuration)
            uses_agent = (
                any(
                    source.get("type") == "agent"
                    and source.get("agent_url") == agent_url
                    for source in sources
                )
                or library_configuration.get("agent_url") == agent_url
            )
            if not uses_agent:
                continue
            mount_mappings = dict(library_configuration.get("mount_mappings", {}))
            for source_entry in sources:
                if "mount_mappings" in source_entry:
                    mount_mappings.update(source_entry.get("mount_mappings", {}))
            mapped_candidate = map_remote_path_to_local(remote_path, mount_mappings)
            if mapped_candidate != remote_path:
                resolved_local_path = mapped_candidate
                break
        return resolved_local_path

    @staticmethod
    def _resolve_remote_watch_event_timestamp(payload: dict[str, Any]) -> float:
        """Return the event timestamp as epoch seconds, falling back to now."""
        raw_timestamp = payload.get("last_played_at")
        if raw_timestamp is None:
            raw_timestamp = payload.get("timestamp")
        if raw_timestamp is None:
            return time.time()
        try:
            return float(raw_timestamp)
        except TypeError, ValueError:
            logger.debug(
                "Could not parse watch.updated timestamp '%s'; using current time",
                raw_timestamp,
            )
            return time.time()

    def _flush_pending_remote_watch_events(self) -> None:
        """Apply coalesced remote watch events in one batch.

        Performs a single cached-library pass, then schedules a single
        background task that writes all unique paths to the database and
        rebuilds the affected smart-row configs. This keeps a bulk update of
        N events from causing N grid reloads and N full-library scans.
        """
        pending_events = self._pending_remote_watch_events
        self._pending_remote_watch_events = {}
        if not pending_events:
            return

        event_lookup = self._build_remote_watch_event_lookup(pending_events)
        updated_in_memory = self._apply_remote_watch_events_to_cached_library(
            event_lookup
        )

        if updated_in_memory:
            self._cache_series_metrics()
            if not self.is_video_playing:
                self.library_loaded.emit()

        ordered_events = list(pending_events.values())

        async def run_batch_watch_update() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            apply_lock = self._get_remote_watch_apply_lock()
            async with apply_lock:
                await run_in_executor(
                    self._apply_remote_watch_events_batch_to_database,
                    ordered_events,
                )
                changed_hashes = await run_in_executor(
                    self._apply_remote_watch_events_batch_to_smart_rows,
                    ordered_events,
                )
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)

        task_name = f"agent_watch_batch_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(
            run_batch_watch_update(),
            name=task_name,
        )

    def _get_remote_watch_apply_lock(self) -> asyncio.Lock:
        """Return the apply lock bound to the currently running event loop.

        The synchronous test fallback of :class:`AsyncTaskManager` creates a
        fresh event loop per task. Re-binding keeps the serialization guarantee
        in production while avoiding "bound to a different loop" failures when
        tests flush multiple batches.
        """
        running_loop = asyncio.get_running_loop()
        if self._remote_watch_apply_lock_loop is not running_loop:
            self._remote_watch_apply_lock = asyncio.Lock()
            self._remote_watch_apply_lock_loop = running_loop
        return self._remote_watch_apply_lock

    def _build_remote_watch_event_lookup(
        self, pending_events: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Map every known path variant to its newest pending event.

        Replicates the mount-mapping fallback used by
        :meth:`_matches_file_path` by expanding each event path through every
        configured library's mappings and matching by exact set intersection.
        """
        from lan_streamer.services.path_mapping_service import (
            map_local_path_to_remote,
            map_remote_path_to_local,
        )
        from lan_streamer.system.config import get_library_sources

        mount_mappings_by_library: list[dict[str, str]] = []
        for library_configuration in self._config.libraries.values():
            mount_mappings = dict(library_configuration.get("mount_mappings", {}))
            for source_entry in get_library_sources(library_configuration):
                if "mount_mappings" in source_entry:
                    mount_mappings.update(source_entry.get("mount_mappings", {}))
            if mount_mappings:
                mount_mappings_by_library.append(mount_mappings)

        event_lookup: dict[str, dict[str, Any]] = {}
        for pending_event in pending_events.values():
            resolved_local_path = str(pending_event["resolved_local_path"])
            remote_path = str(pending_event["remote_path"])
            path_variants = {resolved_local_path, remote_path}
            for mount_mappings in mount_mappings_by_library:
                for base_path in (resolved_local_path, remote_path):
                    path_variants.add(
                        map_local_path_to_remote(base_path, mount_mappings)
                    )
                    path_variants.add(
                        map_remote_path_to_local(base_path, mount_mappings)
                    )

            for path_variant in path_variants:
                if not path_variant:
                    continue
                existing_event = event_lookup.get(path_variant)
                if existing_event is None or float(
                    pending_event["last_played_at"]
                ) >= float(existing_event["last_played_at"]):
                    event_lookup[path_variant] = pending_event
        return event_lookup

    def _apply_remote_watch_events_to_cached_library(
        self, event_lookup: dict[str, dict[str, Any]]
    ) -> bool:
        """Apply matching events to ``cached_library_data`` and ``_remote_library_memory_cache``."""
        updated_in_memory = False
        for series_data in self.cached_library_data.values():
            is_movie_record = (
                series_data.get("type") == "movie" or "seasons" not in series_data
            )
            if is_movie_record:
                if self._apply_remote_watch_event_to_cached_item(
                    series_data, event_lookup
                ):
                    updated_in_memory = True
                continue

            for season_data in series_data.get("seasons", {}).values():
                for episode_record in season_data.get("episodes", []):
                    if self._apply_remote_watch_event_to_cached_item(
                        episode_record, event_lookup
                    ):
                        updated_in_memory = True

        for library_items in self._remote_library_memory_cache.values():
            if not isinstance(library_items, dict):
                continue
            for item_data in library_items.values():
                if not isinstance(item_data, dict):
                    continue
                is_movie_record = (
                    item_data.get("type") == "movie" or "seasons" not in item_data
                )
                if is_movie_record:
                    self._apply_remote_watch_event_to_cached_item(
                        item_data, event_lookup
                    )
                    continue
                for season_data in item_data.get("seasons", {}).values():
                    for episode_record in season_data.get("episodes", []):
                        self._apply_remote_watch_event_to_cached_item(
                            episode_record, event_lookup
                        )
        return updated_in_memory

    @staticmethod
    def _apply_remote_watch_event_to_cached_item(
        cached_item: dict[str, Any], event_lookup: dict[str, dict[str, Any]]
    ) -> bool:
        """Apply the newest matching event to one cached movie/episode record."""
        candidate_paths: set[str] = set()
        cached_path = cached_item.get("path")
        if cached_path:
            candidate_paths.add(str(cached_path))
        for version in cached_item.get("versions", []) or []:
            if isinstance(version, dict) and version.get("path"):
                candidate_paths.add(str(version["path"]))
        if not candidate_paths:
            return False

        matching_events = [
            event_lookup[candidate_path]
            for candidate_path in candidate_paths
            if candidate_path in event_lookup
        ]
        if not matching_events:
            return False
        newest_event = max(
            matching_events, key=lambda event: float(event["last_played_at"])
        )

        cached_last_played_at = cached_item.get("last_played_at")
        if cached_last_played_at is not None:
            try:
                if float(cached_last_played_at) > float(newest_event["last_played_at"]):
                    return False
            except TypeError, ValueError:
                logger.debug(
                    "Ignoring unparseable cached last_played_at '%s'",
                    cached_last_played_at,
                )

        watched = newest_event.get("watched")
        if watched is not None:
            previous_watched = bool(cached_item.get("watched"))
            new_watched = bool(watched)
            if previous_watched != new_watched:
                logger.info(
                    "Applying remote watch event to cached item '%s': watched %s -> %s "
                    "(last_played_at=%s)",
                    cached_path or next(iter(candidate_paths)),
                    previous_watched,
                    new_watched,
                    newest_event["last_played_at"],
                )
            cached_item["watched"] = new_watched
        position_seconds = newest_event.get("position_seconds")
        if position_seconds is not None:
            cached_item["last_played_position"] = int(position_seconds)
        cached_item["last_played_at"] = newest_event["last_played_at"]
        return True

    def _apply_remote_watch_events_batch_to_database(
        self, events: list[dict[str, Any]]
    ) -> None:
        """Persist a batch of watch events to SQLite only when local/hybrid libraries exist."""
        has_local_or_hybrid = any(
            library_config.get("management_type", "local") != "remote"
            for library_config in getattr(self._config, "libraries", {}).values()
        )
        if not has_local_or_hybrid:
            return
        with self._watch_state_write_lock:
            processed_paths: set[str] = set()
            for event in events:
                media_path = event.get("resolved_local_path") or event.get(
                    "remote_path"
                )
                if not media_path or media_path in processed_paths:
                    continue
                processed_paths.add(str(media_path))
                watched = event.get("watched")
                position_seconds = event.get("position_seconds")
                try:
                    if watched is not None:
                        self._db.update_episode_watched_status(
                            str(media_path), bool(watched)
                        )
                    if position_seconds is not None:
                        self._db.update_episode_playback_position(
                            str(media_path), int(position_seconds)
                        )
                except Exception:
                    logger.exception(
                        "Could not update local database from remote watch "
                        "event for '%s'",
                        media_path,
                    )

    def _apply_remote_watch_events_batch_to_smart_rows(
        self, events: list[dict[str, Any]]
    ) -> list[str]:
        """Rebuild smart-row configs for a batch, returning unique hashes."""
        changed_hashes: list[str] = []
        seen_hashes: set[str] = set()
        processed_paths: set[str] = set()
        for event in events:
            resolved_local_path = event.get("resolved_local_path")
            if not resolved_local_path or resolved_local_path in processed_paths:
                continue
            processed_paths.add(str(resolved_local_path))

            event_hashes = self._smart_row_service.on_episode_watched(
                str(resolved_local_path)
            )
            remote_path = event.get("remote_path")
            if not event_hashes and remote_path and remote_path != resolved_local_path:
                event_hashes = self._smart_row_service.on_episode_watched(
                    str(remote_path)
                )
            for config_hash in event_hashes:
                if config_hash not in seen_hashes:
                    seen_hashes.add(config_hash)
                    changed_hashes.append(config_hash)

        if self._remote_library_memory_cache:
            affected_remote_libraries = [
                library_name
                for library_name in self._remote_library_memory_cache
                if self._is_pure_remote_library(library_name)
            ]
            if affected_remote_libraries:
                from lan_streamer import db

                for config_hash in db.get_affected_config_hashes_for_libraries(
                    affected_remote_libraries
                ):
                    if config_hash not in seen_hashes:
                        seen_hashes.add(config_hash)
                        changed_hashes.append(config_hash)
        return changed_hashes

    def _record_recent_remote_watch_event(
        self, media_path: str, payload: dict[str, Any]
    ) -> None:
        """Store the latest remote watch event for post-sync reconciliation."""
        current_time = time.time()
        with self._recent_remote_watch_events_lock:
            self._recent_remote_watch_events[media_path] = {
                **payload,
                "received_at": current_time,
            }
            expiration_cutoff = current_time - 300.0
            expired_paths = [
                path
                for path, event in self._recent_remote_watch_events.items()
                if float(event.get("received_at", 0.0)) < expiration_cutoff
            ]
            for expired_path in expired_paths:
                self._recent_remote_watch_events.pop(expired_path, None)
                self._remote_watch_event_timestamps.pop(expired_path, None)

    def _apply_remote_watch_event_to_database(
        self,
        media_path: str,
        watched: Any,
        position_seconds: Any,
    ) -> None:
        """Persist one remote watch event via the batch database writer."""
        self._apply_remote_watch_events_batch_to_database(
            [
                {
                    "resolved_local_path": media_path,
                    "watched": watched,
                    "position_seconds": position_seconds,
                }
            ]
        )

    def _reapply_recent_remote_watch_events(
        self, library_name: str | None = None
    ) -> None:
        """Re-apply recent watch events after a remote sync snapshot completes."""
        with self._recent_remote_watch_events_lock:
            recent_events = list(self._recent_remote_watch_events.items())
        if not recent_events:
            return

        if library_name and self._is_pure_remote_library(library_name):
            library_items = self._remote_library_memory_cache.get(library_name)
            if not isinstance(library_items, dict):
                return
            pending_map = {
                media_path: {
                    "resolved_local_path": media_path,
                    "remote_path": media_path,
                    "watched": event.get("watched"),
                    "position_seconds": event.get("position_seconds"),
                    "last_played_at": event.get("timestamp", time.time()),
                }
                for media_path, event in recent_events
            }
            event_lookup = self._build_remote_watch_event_lookup(pending_map)
            for item_data in library_items.values():
                if not isinstance(item_data, dict):
                    continue
                if item_data.get("type") == "movie" or "seasons" not in item_data:
                    self._apply_remote_watch_event_to_cached_item(
                        item_data, event_lookup
                    )
                    continue
                for season_data in (item_data.get("seasons") or {}).values():
                    for episode_record in season_data.get("episodes", []):
                        self._apply_remote_watch_event_to_cached_item(
                            episode_record, event_lookup
                        )
            return

        for media_path, event in recent_events:
            self._apply_remote_watch_event_to_database(
                media_path,
                event.get("watched"),
                event.get("position_seconds"),
            )

    def _on_agent_stream_gap(self, payload: dict[str, Any], agent_url: str) -> None:
        """Resynchronize libraries after the agent dropped buffered events.

        The agent emits ``stream.gap`` when a reconnect resumes from a sequence
        that predates its bounded event history. Watch and metadata events may
        have been lost, so every library sourced from that agent must be fully
        synchronized before it is trusted again.
        """
        logger.warning(
            "Agent '%s' reported a dropped SSE event history (%s); "
            "queuing remote library resynchronization.",
            agent_url,
            payload,
        )
        from lan_streamer.system.config import get_library_sources

        current_tab_libraries = (
            set(self._resolve_tab_library_names(self.current_tab_name))
            if self.current_tab_name
            else set()
        )
        resynchronized_libraries: list[str] = []
        for library_name, library_configuration in self._config.libraries.items():
            sources = get_library_sources(library_configuration)
            uses_agent = (
                any(
                    source.get("type") == "agent"
                    and source.get("agent_url") == agent_url
                    for source in sources
                )
                or library_configuration.get("agent_url") == agent_url
            )
            if not uses_agent:
                continue

            # Clear both freshness markers so a tab selection cannot keep
            # serving the incomplete snapshot while a resync is pending.
            self._remote_library_last_synced.pop(library_name, None)
            self._remote_library_last_sync_attempt.pop(library_name, None)
            self._queue_remote_sync(
                library_name,
                emit_signal=library_name in current_tab_libraries,
            )
            resynchronized_libraries.append(library_name)

        if resynchronized_libraries:
            self.status_changed.emit(
                "Remote agent event history was truncated; "
                "resynchronizing remote libraries."
            )

    def _on_agent_scan_finished(self, payload: dict[str, Any], agent_url: str) -> None:
        """Handle scan.finished event received from a remote scan agent."""
        logger.info(
            "Controller received scan.finished from agent '%s': %s",
            agent_url,
            payload,
        )
        raw_library_ids = payload.get("source_ids") or payload.get("library_ids", [])
        if not isinstance(raw_library_ids, list):
            raw_library_ids = []
        scanned_library_ids = {
            str(identifier) for identifier in raw_library_ids if identifier is not None
        }
        raw_library_names = (
            payload.get("source_names")
            or payload.get("sources")
            or payload.get("library_names")
            or payload.get("libraries", [])
        )
        if isinstance(raw_library_names, str):
            raw_library_names = [raw_library_names]
        elif not isinstance(raw_library_names, list):
            raw_library_names = []
        scanned_library_names = [str(name) for name in raw_library_names if name]
        from lan_streamer.system.config import get_library_sources

        for library_name, library_configuration in self._config.libraries.items():
            sources = get_library_sources(library_configuration)
            uses_agent = (
                any(
                    source.get("type") == "agent"
                    and source.get("agent_url") == agent_url
                    for source in sources
                )
                or library_configuration.get("agent_url") == agent_url
            )

            if not uses_agent:
                continue

            configured_identifiers = {
                str(library_configuration.get("remote_library_id", "")),
                *(
                    str(source.get("source_id", ""))
                    for source in sources
                    if source.get("source_id") is not None
                ),
                *(
                    str(source.get("source_identifier", ""))
                    for source in sources
                    if source.get("source_identifier") is not None
                ),
            }
            matched_by_identifier = bool(scanned_library_ids & configured_identifiers)
            matched_by_name = any(
                scanned_name.lower()
                in (
                    library_name.lower(),
                    str(library_configuration.get("remote_library_id", "")).lower(),
                )
                or any(
                    scanned_name.lower()
                    in (
                        str(source.get("source_id", "")).lower(),
                        str(source.get("source_identifier", "")).lower(),
                        str(source.get("name", "")).lower(),
                    )
                    for source in sources
                )
                for scanned_name in scanned_library_names
            )
            if scanned_library_ids or scanned_library_names:
                should_sync = matched_by_identifier or matched_by_name
            else:
                # Older agents publish no target metadata; preserve the
                # previous "sync every library on this agent" behaviour.
                should_sync = True

            if should_sync:
                logger.info(
                    "Triggering remote sync for library '%s' following agent scan completion",
                    library_name,
                )
                self._queue_remote_sync(library_name, emit_signal=True)

    def _on_agent_metadata_updated(
        self, payload: dict[str, Any], agent_url: str
    ) -> None:
        """Handle metadata.updated event received from a remote scan agent."""
        logger.info(
            "Controller received metadata.updated from agent '%s': %s",
            agent_url,
            payload,
        )
        media_type = payload.get("media_type", "item")
        self.status_changed.emit(f"Metadata updated on remote agent for {media_type}")
        affected_library_identifier = payload.get("library_id")

        from lan_streamer.system.config import get_library_sources

        agent_library_names: list[str] = []
        scoped_library_names: list[str] = []
        for library_name, library_configuration in self._config.libraries.items():
            sources = get_library_sources(library_configuration)
            matches_agent = library_configuration.get("agent_url") == agent_url or any(
                source.get("agent_url") == agent_url for source in sources
            )
            if not matches_agent:
                continue
            agent_library_names.append(library_name)
            if affected_library_identifier is None:
                continue
            configured_identifiers = {
                str(library_configuration.get("remote_library_id", "")),
                *(
                    str(source.get("source_id", ""))
                    for source in sources
                    if source.get("source_id") is not None
                ),
            }
            if str(affected_library_identifier) in configured_identifiers:
                scoped_library_names.append(library_name)

        # When the agent reports a library id we can match, only refresh that
        # library; otherwise fall back to every library served by the agent so
        # an update is never silently dropped.
        target_library_names = scoped_library_names or agent_library_names
        for library_name in target_library_names:
            logger.info(
                "Queueing remote sync for library '%s' following agent metadata update",
                library_name,
            )
            self._queue_remote_sync(library_name, emit_signal=True)

    def _dispatch_metadata_match_to_agents(
        self, series_name: str, match_dictionary: dict[str, Any], is_movie: bool
    ) -> None:
        """Blocking dispatch of a manual metadata match to agents for this library."""
        from lan_streamer.system.config import get_library_sources

        library_config = self._config.libraries.get(self.current_library_name, {})
        sources = get_library_sources(library_config)
        agent_urls = [
            source_entry["agent_url"]
            for source_entry in sources
            if source_entry.get("type") == "agent" and source_entry.get("agent_url")
        ]
        if not agent_urls and library_config.get("agent_url"):
            agent_urls = [library_config["agent_url"]]

        if not agent_urls:
            return

        series_record = self.cached_library_data.get(series_name, {})
        target_dict = series_record if is_movie else series_record.get("metadata", {})
        target_tmdb_identifier = (
            target_dict.get("tmdb_identifier")
            or match_dictionary.get("id")
            or match_dictionary.get("tmdb_id")
        )
        if not target_tmdb_identifier:
            return

        # Never forward a local database row id: the agent's ids belong to a
        # different database and could resolve to an unrelated item. Use the
        # unscoped endpoint, which resolves by remote path first, then name.
        mount_mappings = library_config.get("mount_mappings", {})
        raw_path = series_record.get("path")
        if not raw_path and not is_movie:
            for season_data in series_record.get("seasons", {}).values():
                for episode_record in season_data.get("episodes", []):
                    episode_path = episode_record.get("path")
                    if episode_path:
                        # Series.path on the agent is the show directory, i.e.
                        # two levels above the episode file.
                        raw_path = str(Path(episode_path).parent.parent)
                        break
                if raw_path:
                    break
        media_type = "movie" if is_movie else "series"

        def run_agent_match() -> None:
            import requests

            from lan_streamer.services.path_mapping_service import (
                map_local_path_to_remote,
            )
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
                remote_path = (
                    map_local_path_to_remote(raw_path, source_mount_mappings)
                    if raw_path
                    else None
                )
                try:
                    scan_agent_client.match_metadata(
                        agent_url=agent_url,
                        media_type=media_type,
                        tmdb_identifier=str(target_tmdb_identifier),
                        name=series_name,
                        path=remote_path,
                    )
                    logger.info(
                        "Synchronized metadata match for '%s' to agent '%s'",
                        series_name,
                        agent_url,
                    )
                except (
                    ScanAgentConnectionError,
                    requests.RequestException,
                    OSError,
                    ValueError,
                    KeyError,
                ) as sync_error:
                    logger.warning(
                        "Failed synchronizing metadata match for '%s' to agent '%s': %s",
                        series_name,
                        agent_url,
                        sync_error,
                    )

        run_agent_match()

    def _sync_metadata_match_to_agents(
        self, series_name: str, match_dictionary: dict[str, Any], is_movie: bool
    ) -> None:
        """Propagate a manual metadata match to agents on a background task."""

        async def run_async_task() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(
                self._dispatch_metadata_match_to_agents,
                series_name,
                match_dictionary,
                is_movie,
            )

        task_name = f"metadata_match_sync_{uuid.uuid4().hex}"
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

    def trigger_scan(
        self,
        force_refresh: bool = False,
        scan_archive_roots: bool = True,
        run_pass1: bool = True,
        run_pass2: bool = True,
        run_pass3: bool = False,
        chain_pass3: bool = True,
        chain_cleanup: bool = False,
        library_name: str | None = None,
    ) -> None:
        target_library_name = library_name or self.current_library_name
        if not target_library_name:
            self.status_changed.emit("Select a library first.")
            return

        if self.worker_manager.scan.is_running:
            logger.info(
                "AsyncScanWorker is already actively running. Skipping redundant automatic scan trigger."
            )
            return

        self._config.load()
        library_config = self._config.libraries.get(target_library_name, {})
        from lan_streamer.system.config import get_library_sources

        sources = get_library_sources(library_config)
        agent_sources = [
            source
            for source in sources
            if source.get("type") == "agent" and source.get("agent_url")
        ]
        local_sources = [source for source in sources if source.get("type") == "local"]

        if agent_sources:
            self.status_changed.emit(
                f"Syncing remote library '{target_library_name}' from scan agent..."
            )
            self._queue_remote_sync(
                target_library_name,
                emit_signal=True,
                success_message=(
                    f"Remote library '{target_library_name}' synced successfully."
                ),
                failure_message=(
                    f"Failed to sync remote library '{target_library_name}'."
                ),
                emit_scan_completed=not local_sources,
            )
            if not local_sources:
                return

        root_directories: list[str] = library_config.get("paths", [])

        if not scan_archive_roots:
            archive_root_directories: set[str] = set(
                library_config.get("archive_paths", [])
            )
            root_directories = [
                path
                for path in root_directories
                if path not in archive_root_directories
            ]
        library_type: str = library_config.get("type", "tv")
        self.status_changed.emit(
            f"Scanning library '{target_library_name}' (force={force_refresh})...."
        )

        if library_type == "movie":
            existing_library = self._db.load_movie_library(target_library_name)
        else:
            existing_library = self._db.load_library(target_library_name)

        self._running_pass3_after_scan = chain_pass3
        self._running_cleanup_after_scan = chain_cleanup
        self._doing_scan_and_update = False

        self.worker_manager.scan.start(
            lambda: AsyncScanWorker(
                root_directories=root_directories,
                library_type=library_type,
                existing_library=existing_library,
                async_task_manager=self.async_task_manager,
                force_refresh=force_refresh,
                cleanup=False,
                library_name=target_library_name,
                scan_archive_roots=scan_archive_roots,
                run_pass1=run_pass1,
                run_pass2=run_pass2,
                run_pass3=run_pass3,
            ),
            finished=self._on_scan_finished,
            partial_result=self._on_scan_partial,
            error=self._on_worker_error,
            detail_progress_batch=self._on_detail_progress_batch,
        )

    def _on_scan_partial(self, partial_library: dict[str, Any]) -> None:
        if self.current_library_name:
            # We create a shallow copy/update of cached data to not lose references while UI re-renders
            self.cached_library_data = partial_library
            self._cache_series_metrics()
            if not self.is_video_playing:
                self.library_loaded.emit()

    def _on_scan_finished(
        self,
        updated_library: dict[str, Any],
        *,
        _skip_scan_completed: bool = False,
    ) -> tuple[set[str] | None, set[str] | None]:
        scan_worker = self.worker_manager.scan.instance
        changed_season_ids = getattr(scan_worker, "changed_season_ids", None)
        changed_movie_ids = getattr(scan_worker, "changed_movie_ids", None)
        unavailable_directories = getattr(scan_worker, "unavailable_directories", [])
        scanned_library_name = (
            getattr(scan_worker, "library_name", "") or self.current_library_name
        )

        # Update cached data on the main thread
        if scanned_library_name:
            active_tab_libraries: list[str] = []
            if self.current_tab_name and hasattr(self._config, "get_tab_libraries"):
                tab_libraries_result = self._config.get_tab_libraries(
                    self.current_tab_name
                )
                if isinstance(tab_libraries_result, list):
                    active_tab_libraries = [
                        library_item
                        for library_item in tab_libraries_result
                        if isinstance(library_item, str)
                    ]
            if not active_tab_libraries:
                active_tab_libraries = [self.current_library_name]

            if scanned_library_name in active_tab_libraries:
                if len(active_tab_libraries) > 1:
                    self.select_library(self.current_tab_name, reset_selection=False)
                elif self.current_library_name == scanned_library_name:
                    self.cached_library_data = updated_library
                    self._cache_series_metrics()

            if unavailable_directories:
                for directory_name in unavailable_directories:
                    self.status_changed.emit(
                        f"root directory {directory_name} is unavailable "
                        f"check connection to {directory_name}"
                    )
            else:
                self.status_changed.emit(
                    f"Library scan for '{scanned_library_name}' completed successfully."
                )

            if (
                scanned_library_name in active_tab_libraries
                and not self.is_video_playing
            ):
                self.library_loaded.emit()

        # Offload DB save + cache rebuild to background thread
        if scanned_library_name:
            library_config = self._config.libraries.get(scanned_library_name, {})
            from lan_streamer.backend.post_scan_worker import PostScanWorker

            logger.info(
                "Controller: starting PostScanWorker for library '%s'.",
                scanned_library_name,
            )
            worker = PostScanWorker(
                library_name=scanned_library_name,
                library_data=updated_library,
                library_type=library_config.get("type", "tv"),
                smart_row_service=self._smart_row_service,
                async_task_manager=self.async_task_manager,
                parent=self,
            )
            self._post_scan_workers.append(worker)

            def _on_post_scan_done(result: dict[str, Any]) -> None:
                if _skip_scan_completed:
                    changed_hashes: list[str] = result.get("changed_hashes", [])
                    if changed_hashes:
                        self.smart_rows_updated.emit(changed_hashes)
                else:
                    self._on_post_scan_finished(
                        result,
                        changed_season_ids,
                        changed_movie_ids,
                    )
                self._post_scan_workers = [
                    w for w in self._post_scan_workers if w is not worker
                ]

            def _on_post_scan_error(error_msg: str) -> None:
                logger.error("PostScanWorker failed: %s", error_msg)
                self._post_scan_workers = [
                    w for w in self._post_scan_workers if w is not worker
                ]
                if not _skip_scan_completed and not self._doing_scan_and_update:
                    self.scan_completed.emit()

            worker.finished.connect(_on_post_scan_done)
            worker.error.connect(_on_post_scan_error)
            worker.start()
        elif self._running_pass3_after_scan and not self._doing_scan_and_update:
            self.trigger_runtime_extraction(changed_season_ids, changed_movie_ids)
        elif not self._doing_scan_and_update:
            self.scan_completed.emit()

        return changed_season_ids, changed_movie_ids

    def _on_post_scan_finished(
        self,
        result: dict[str, Any],
        changed_season_ids: set[str] | None,
        changed_movie_ids: set[str] | None,
    ) -> None:
        """Handle completion of post-scan DB save and cache rebuild."""
        changed_hashes: list[str] = result.get("changed_hashes", [])
        if changed_hashes:
            self.smart_rows_updated.emit(changed_hashes)

        if self._running_pass3_after_scan and not self._doing_scan_and_update:
            self.trigger_runtime_extraction(changed_season_ids, changed_movie_ids)
        elif not self._doing_scan_and_update:
            self.scan_completed.emit()

        # Release the Python reference so the PostScanWorker can be garbage-collected.
        # NOTE: This is now handled in the signal callbacks (_on_post_scan_done/_on_post_scan_error).
        # Leaving this log for traceability.
        logger.info("Controller: PostScanWorker for finished scan released.")

    def _on_cleanup_finished(self, statistics: dict[str, Any]) -> None:
        self.select_library(
            self.current_tab_name or self.current_library_name, reset_selection=False
        )
        series_removed: int = statistics.get("series", 0)
        seasons_removed: int = statistics.get("seasons", 0)
        episodes_removed: int = statistics.get("episodes", 0)
        self.status_changed.emit(
            f"Cleanup finished: removed {series_removed} series, {seasons_removed} seasons, {episodes_removed} episodes."
        )
        self.scan_completed.emit()

    def trigger_cleanup(self, library_name: str | None = None) -> None:
        target_library_name = library_name or self.current_library_name
        if not target_library_name:
            self.trigger_global_cleanup()
            return

        self._config.load()
        library_config = self._config.libraries.get(target_library_name, {})
        root_directories: list[str] = library_config.get("paths", [])
        self.status_changed.emit(
            f"Cleaning up missing files in '{target_library_name}'..."
        )

        self.worker_manager.cleanup_global.start(
            lambda: CleanupWorker(
                library_name=target_library_name,
                root_directories=root_directories,
                async_task_manager=self.async_task_manager,
            ),
            finished=self._on_cleanup_finished,
            error=self._on_worker_error,
        )

    def trigger_global_cleanup(self) -> None:
        self._config.load()
        self._cleanup_queue = list(self._config.libraries.keys())
        self.status_changed.emit("Starting global library cleanup...")
        self._run_next_global_cleanup()

    def _run_next_global_cleanup(self) -> None:
        if not self._cleanup_queue:
            self.status_changed.emit("Global library cleanup completed.")
            self.scan_completed.emit()
            return

        lib_name = self._cleanup_queue.pop(0)
        library_config = self._config.libraries.get(lib_name, {})
        root_directories: list[str] = library_config.get("paths", [])
        self.status_changed.emit(f"Cleaning up missing files in '{lib_name}'...")

        self.worker_manager.cleanup_global.start(
            lambda: CleanupWorker(
                library_name=lib_name,
                root_directories=root_directories,
                async_task_manager=self.async_task_manager,
            ),
            finished=self._on_global_cleanup_step_finished,
            error=self._on_global_cleanup_step_error,
        )

    def _on_global_cleanup_step_finished(self, statistics: dict[str, Any]) -> None:
        if self.current_library_name:
            self.select_library(self.current_library_name, reset_selection=False)
        series_removed: int = statistics.get("series", 0)
        seasons_removed: int = statistics.get("seasons", 0)
        episodes_removed: int = statistics.get("episodes", 0)
        logger.info(
            f"Cleanup finished for library step: removed {series_removed} series, {seasons_removed} seasons, {episodes_removed} episodes."
        )
        QTimer.singleShot(0, self, self._run_next_global_cleanup)

    def _on_global_cleanup_step_error(self, error_message: str) -> None:
        logger.error(f"Global cleanup step worker error: {error_message}")
        QTimer.singleShot(0, self, self._run_next_global_cleanup)

    def trigger_scan_and_update(
        self,
        force_refresh: bool = False,
        scan_archive_roots: bool = False,
        library_name: str | None = None,
    ) -> None:
        """
        Combines a library scan (discovers new files, updates paths) with a
        cleanup pass (nulls paths for files that have gone missing).
        The cleanup runs automatically once the scan has completed.
        """
        target_library_name = library_name or self.current_library_name
        if not target_library_name:
            self.status_changed.emit("Select a library first.")
            return

        if self.worker_manager.scan.is_running:
            logger.info(
                "AsyncScanWorker is already actively running. Skipping redundant scan trigger."
            )
            return

        self._config.load()
        library_config = self._config.libraries.get(target_library_name, {})
        from lan_streamer.system.config import get_library_sources

        sources = get_library_sources(library_config)
        agent_sources = [
            source
            for source in sources
            if source.get("type") == "agent" and source.get("agent_url")
        ]
        local_sources = [source for source in sources if source.get("type") == "local"]

        if agent_sources:
            self.status_changed.emit(
                f"Syncing remote library '{target_library_name}' from scan agent..."
            )
            self._queue_remote_sync(
                target_library_name,
                emit_signal=True,
                success_message=(
                    f"Remote library '{target_library_name}' synced successfully."
                ),
                failure_message=(
                    f"Failed to sync remote library '{target_library_name}'."
                ),
                emit_scan_completed=not local_sources,
            )
            if not local_sources:
                return

        root_directories: list[str] = library_config.get("paths", [])
        if not scan_archive_roots:
            archive_root_directories: set[str] = set(
                library_config.get("archive_paths", [])
            )
            root_directories = [
                path
                for path in root_directories
                if path not in archive_root_directories
            ]
        library_type: str = library_config.get("type", "tv")
        self.status_changed.emit(
            f"Scanning & updating library '{target_library_name}'..."
        )

        if library_type == "movie":
            existing_library = self._db.load_movie_library(target_library_name)
        else:
            existing_library = self._db.load_library(target_library_name)

        self._running_pass3_after_scan = True
        self._doing_scan_and_update = True

        self.worker_manager.scan.start(
            lambda: AsyncScanWorker(
                root_directories=root_directories,
                library_type=library_type,
                existing_library=existing_library,
                async_task_manager=self.async_task_manager,
                force_refresh=force_refresh,
                cleanup=False,
                library_name=target_library_name,
                scan_archive_roots=scan_archive_roots,
            ),
            finished=self._on_scan_and_update_scan_finished,
            partial_result=self._on_scan_partial,
            error=self._on_worker_error,
            detail_progress_batch=self._on_detail_progress_batch,
        )

    def _on_scan_and_update_scan_finished(
        self, updated_library: dict[str, Any]
    ) -> None:
        """Called when the scan phase of scan_and_update completes. Saves results then runs cleanup."""
        changed_season_ids, changed_movie_ids = self._on_scan_finished(
            updated_library, _skip_scan_completed=True
        )

        scan_worker = self.worker_manager.scan.instance
        target_library_name = (
            getattr(scan_worker, "library_name", "") or self.current_library_name
        )
        if not target_library_name:
            return

        unavailable_directories = getattr(
            updated_library, "unavailable_directories", []
        )
        if unavailable_directories:
            logger.warning(
                "Skipping cleanup for library '%s' because root directories are unavailable: %s",
                target_library_name,
                unavailable_directories,
            )
            self.status_changed.emit(
                "Scan complete. Cleanup skipped because root directories are unavailable."
            )
            self.select_library(
                self.current_tab_name or self.current_library_name,
                reset_selection=False,
            )
            self._doing_scan_and_update = False
            if self._running_pass3_after_scan:
                self.trigger_runtime_extraction(changed_season_ids, changed_movie_ids)
            else:
                self.scan_completed.emit()
            return

        library_config = self._config.libraries.get(target_library_name, {})
        root_directories: list[str] = library_config.get("paths", [])
        self.status_changed.emit(
            f"Scan complete. Updating paths in '{target_library_name}'..."
        )
        self.worker_manager.cleanup_scan_update.start(
            lambda: CleanupWorker(
                library_name=target_library_name,
                root_directories=root_directories,
                async_task_manager=self.async_task_manager,
            ),
            finished=lambda statistics: self._on_scan_and_update_cleanup_finished(
                statistics, changed_season_ids, changed_movie_ids
            ),
            error=self._on_worker_error,
        )

    def _on_scan_and_update_cleanup_finished(
        self,
        statistics: dict[str, Any],
        changed_season_ids: set[str] | None = None,
        changed_movie_ids: set[str] | None = None,
    ) -> None:
        """Called when the cleanup phase of scan_and_update completes."""
        self.select_library(
            self.current_tab_name or self.current_library_name, reset_selection=False
        )
        series_removed: int = statistics.get("series", 0)
        episodes_nulled: int = statistics.get("episodes", 0)
        self.status_changed.emit(
            f"Scan Library complete. "
            f"{series_removed} series removed, {episodes_nulled} episode paths updated."
        )
        self._doing_scan_and_update = False
        if self._running_pass3_after_scan:
            self.trigger_runtime_extraction(changed_season_ids, changed_movie_ids)
        else:
            self.scan_completed.emit()

    def trigger_jellyfin_pull(self) -> None:
        if not self._jellyfin_client.is_configured():
            self.status_changed.emit("Jellyfin is not configured.")
            return

        if self.worker_manager.jellyfin_pull.is_running:
            logger.info("JellyfinPullWorker is already running. Skipping.")
            return

        self.status_changed.emit("Pulling watch history from Jellyfin...")
        self.worker_manager.jellyfin_pull.start(
            lambda: JellyfinPullWorker(async_task_manager=self.async_task_manager),
            finished=self._on_pull_finished,
            error=self._on_worker_error,
        )

    def _on_pull_finished(self, updated_count: int) -> None:
        if self.current_library_name:
            self.select_library(self.current_library_name, reset_selection=False)
            changed_hashes = self._smart_row_service.rebuild_for_libraries(
                [self.current_library_name]
            )
            if changed_hashes:
                self.smart_rows_updated.emit(changed_hashes)
        self.status_changed.emit(
            f"Watch history pulled successfully: updated {updated_count} episodes."
        )

    def trigger_jellyfin_push(self) -> None:
        if not self._jellyfin_client.is_configured():
            self.status_changed.emit("Jellyfin is not configured.")
            return

        if self.worker_manager.jellyfin_push.is_running:
            logger.info("JellyfinPushWorker is already running. Skipping.")
            return

        self.status_changed.emit("Pushing local watch history to Jellyfin...")
        self.worker_manager.jellyfin_push.start(
            lambda: JellyfinPushWorker(async_task_manager=self.async_task_manager),
            finished=self._on_push_finished,
            error=self._on_worker_error,
        )

    def _on_push_finished(self, pushed_count: int) -> None:
        self.status_changed.emit(
            f"Watch history pushed successfully: synchronized {pushed_count} episodes."
        )

    def trigger_scan_all(
        self,
        force_refresh: bool = False,
        run_pass1: bool = True,
        run_pass2: bool = True,
        chain_pass3: bool = True,
        chain_cleanup: bool = False,
        scan_archive_roots: bool = True,
    ) -> None:
        if self.worker_manager.scan_all.is_running:
            logger.info("ScanAllLibrariesWorker is already running.")
            return

        self._config.load()
        self.status_changed.emit("Scanning all libraries...")
        self._running_pass3_after_scan = chain_pass3
        self._running_cleanup_after_scan = chain_cleanup
        self.worker_manager.scan_all.start(
            lambda: ScanAllLibrariesWorker(
                async_task_manager=self.async_task_manager,
                force_refresh=force_refresh,
                run_pass1=run_pass1,
                run_pass2=run_pass2,
                scan_archive_roots=scan_archive_roots,
            ),
            library_progress=self.global_progress_updated.emit,
            detail_progress_batch=self._on_scan_all_detail_progress_batch,
            finished=self._on_scan_all_finished,
            error=self._on_worker_error,
        )

    def _on_detail_progress_batch(self, events: list[dict[str, Any]]) -> None:
        for event_dict in events:
            self.detail_progress_updated.emit(
                event_dict.get("event", ""), event_dict.get("payload", {})
            )

    def _on_scan_all_detail_progress_batch(self, events: list[dict[str, Any]]) -> None:
        for event_dict in events:
            event = event_dict.get("event", "")
            payload = event_dict.get("payload", {})
            self.detail_progress_updated.emit(event, payload)

            if event == "finish_root":
                scanned_library = payload.get("library")
                if scanned_library and (
                    self.current_library_name in {scanned_library, "Combined View"}
                ):
                    if self.current_library_name == "Combined View":
                        self.library_loaded.emit()
                    else:
                        library_config = self._config.libraries.get(
                            self.current_library_name, {}
                        )
                        if library_config.get("management_type") == "remote":
                            self._reload_current_tab_data()
                        else:
                            if library_config.get("type", "tv") == "movie":
                                self.cached_library_data = self._db.load_movie_library(
                                    self.current_library_name
                                )
                            else:
                                self.cached_library_data = self._db.load_library(
                                    self.current_library_name
                                )
                            self._cache_series_metrics()
                            self.library_loaded.emit()

    def _on_scan_all_finished(self) -> None:
        scan_all_worker = self.worker_manager.scan_all.instance
        unavailable_directories = getattr(
            scan_all_worker, "unavailable_directories", []
        )
        self._scan_had_unavailable_directories = bool(unavailable_directories)
        if unavailable_directories:
            for directory_name in unavailable_directories:
                self.status_changed.emit(
                    f"root directory {directory_name} is unavailable check connection to {directory_name}"
                )
        else:
            self.status_changed.emit(
                "Global multi-library scan completed successfully."
            )
        if self.current_library_name:
            if self.current_library_name == "Combined View":
                self.library_loaded.emit()
            else:
                self.select_library(self.current_library_name, reset_selection=False)

        # Snapshot mutable state before scheduling the async task so the
        # closure reads a consistent view even if controller flags change
        # between scheduling and execution.
        affected_libraries = list(
            getattr(scan_all_worker, "changed_libraries", None)
            or self._config.libraries.keys()
        )
        running_pass3 = self._running_pass3_after_scan
        running_cleanup = self._running_cleanup_after_scan
        had_unavailable = self._scan_had_unavailable_directories
        changed_seasons = getattr(scan_all_worker, "changed_season_ids", None)
        changed_movies = getattr(scan_all_worker, "changed_movie_ids", None)
        from lan_streamer.system.async_utils import run_in_executor

        async def run_rebuild_and_finalize() -> None:
            try:
                changed_hashes = await run_in_executor(
                    self._smart_row_service.rebuild_for_libraries,
                    affected_libraries,
                )
                if changed_hashes:
                    self.smart_rows_updated.emit(changed_hashes)

                if running_pass3:
                    self.trigger_runtime_extraction(changed_seasons, changed_movies)
                elif running_cleanup:
                    if had_unavailable:
                        logger.warning(
                            "Skipping global library cleanup because some root directories were unavailable during scan."
                        )
                        self.scan_completed.emit()
                    else:
                        self.trigger_global_cleanup()
                else:
                    self.scan_completed.emit()
            except Exception:
                logger.exception("Cache rebuild failed after scan-all")
                self.scan_completed.emit()

        task_name = f"global_scan_rebuild_cache_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(
            run_rebuild_and_finalize(),
            name=task_name,
        )

    def trigger_runtime_extraction(
        self,
        changed_season_ids: set[str] | None = None,
        changed_movie_ids: set[str] | None = None,
        force_refresh: bool = False,
    ) -> None:
        if self.worker_manager.file_property.is_running:
            logger.info("FilePropertyExtractionWorker is already running.")
            return

        status_message = (
            "Extracting runtimes for all files..."
            if force_refresh
            else "Extracting missing video runtimes in background..."
        )
        self.status_changed.emit(status_message)
        self.worker_manager.file_property.start(
            lambda: FilePropertyExtractionWorker(
                async_task_manager=self.async_task_manager,
                changed_season_ids=changed_season_ids,
                changed_movie_ids=changed_movie_ids,
                force_refresh=force_refresh,
            ),
            progress_updated=self._on_runtime_progress,
            finished=self._on_runtime_finished,
            error=self._on_worker_error,
        )

    def _on_runtime_progress(self, completed_count: int, total_count: int) -> None:
        self.global_progress_updated.emit(
            "Extracting Runtimes", completed_count, total_count
        )
        self.detail_progress_updated.emit(
            "runtime_extraction_progress",
            {"completed": completed_count, "total": total_count},
        )

    def _on_runtime_finished(self, updated_count: int) -> None:
        self.status_changed.emit(
            f"Runtime extraction completed: updated {updated_count} videos."
        )
        if self.current_library_name:
            self.select_library(self.current_library_name, reset_selection=False)
        self._running_pass3_after_scan = False
        self._doing_scan_and_update = False

        # Show green (Pass 3 = 100%) before hiding, even if no items were processed.
        self.detail_progress_updated.emit(
            "runtime_extraction_progress",
            {"completed": 0, "total": 0},
        )

        if self._running_cleanup_after_scan:
            self._running_cleanup_after_scan = False
            if getattr(self, "_scan_had_unavailable_directories", False):
                logger.warning(
                    "Skipping global library cleanup because some root directories were unavailable during scan."
                )
                self.scan_completed.emit()
            else:
                self.trigger_global_cleanup()
        else:
            self.scan_completed.emit()

    def _on_worker_error(self, error_message: str) -> None:
        self.status_changed.emit(f"Worker Error: {error_message}")
        logger.error(f"Background execution fault: {error_message}")
        self.scan_completed.emit()

    def _download_provider_artwork(
        self,
        target_dict: dict[str, Any],
        match_dictionary: dict[str, Any],
        is_movie: bool,
    ) -> None:
        if match_dictionary.get("poster_path"):
            raw_poster_path: str = match_dictionary.get("poster_path", "")
            tmdb_identifier_value: str = target_dict.get("tmdb_identifier", "")
            if raw_poster_path and tmdb_identifier_value:
                prefix = "tmdb_movie_" if is_movie else "tmdb_series_"
                cached_image_path: str | None = self._tmdb_client.download_image(
                    raw_poster_path, f"{prefix}{tmdb_identifier_value}"
                )
                target_dict["poster_path"] = cached_image_path or raw_poster_path
            else:
                target_dict["poster_path"] = raw_poster_path

    def apply_metadata_match(
        self, series_name: str, match_dictionary: dict[str, Any]
    ) -> None:
        logger.info(
            f"Controller applying metadata match for '{series_name}': {match_dictionary}"
        )
        if series_name not in self.cached_library_data:
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        target_dict: dict[str, Any] = (
            series_record if is_movie else series_record.get("metadata", {})
        )

        provider_name: str = match_dictionary.get("provider", "TMDB")
        target_identifier: str = match_dictionary.get("id", "")

        if provider_name == "Jellyfin":
            target_dict["jellyfin_id"] = target_identifier
            tmdb_id_mapped: str = match_dictionary.get("tmdb_id", "")
            if tmdb_id_mapped:
                target_dict["tmdb_identifier"] = tmdb_id_mapped
        else:
            target_dict["tmdb_identifier"] = target_identifier

        if match_dictionary.get("name"):
            target_dict["tmdb_name"] = match_dictionary.get("name", "")
        if match_dictionary.get("overview"):
            target_dict["overview"] = match_dictionary.get("overview", "")

        if not is_movie and match_dictionary.get("first_air_date"):
            target_dict["first_air_date"] = match_dictionary.get("first_air_date", "")
        elif is_movie and match_dictionary.get("first_air_date"):
            air_date_str = match_dictionary.get("first_air_date", "")
            if air_date_str:
                with contextlib.suppress(ValueError):
                    target_dict["year"] = int(air_date_str.split("-")[0])

        # For movies, save immediately (no episode sync needed). Artwork
        # downloads are network-bound, so finalize them off the UI thread.
        if is_movie:
            target_dict["locked_metadata"] = True
            self._finalize_metadata_match_async(
                series_name,
                target_dict,
                match_dictionary,
                is_movie,
                sync_to_agents=True,
            )
            return

        # TV series: clear old metadata and sync TMDB episodes in background.
        series_record["metadata"] = target_dict
        new_tmdb_identifier: str = target_dict.get("tmdb_identifier", "")
        if not new_tmdb_identifier:
            self._finalize_metadata_match_async(
                series_name,
                target_dict,
                match_dictionary,
                is_movie,
                sync_to_agents=False,
            )
            return

        # Clear old TMDB fields from series/season metadata and episodes
        target_dict["locked_metadata"] = False
        target_dict.pop("tmdb_episode_group_id", None)
        for _season_name, season_data in list(series_record.get("seasons", {}).items()):
            season_data.get("metadata", {}).pop("tmdb_identifier", None)
            filtered_episodes = []
            for episode in season_data.get("episodes", []):
                if episode.get("path"):
                    for key in [
                        "tmdb_name",
                        "tmdb_identifier",
                        "tmdb_episode_identifier",
                        "tmdb_number",
                        "air_date",
                        "runtime",
                    ]:
                        episode.pop(key, None)
                    filtered_episodes.append(episode)
            season_data["episodes"] = filtered_episodes

        saved_group_id = None
        poster_path = match_dictionary.get("poster_path")

        # Resolve the series directory from the library root paths
        from lan_streamer.system.config import get_library_sources

        sources = get_library_sources(library_config)
        agent_urls = [
            source_entry["agent_url"]
            for source_entry in sources
            if source_entry.get("type") == "agent" and source_entry.get("agent_url")
        ]
        if not agent_urls and library_config.get("agent_url"):
            agent_urls = [library_config["agent_url"]]

        root_paths: list[str] = library_config.get("paths", [])
        series_directory: Path | None = None
        for root_path in root_paths:
            potential_dir = Path(root_path) / series_name
            if potential_dir.is_dir():
                series_directory = potential_dir
                break

        is_remote = library_config.get("management_type") == "remote" or (
            bool(agent_urls) and series_directory is None
        )
        if is_remote:
            target_dict["locked_metadata"] = True
            self._finalize_metadata_match_async(
                series_name,
                target_dict,
                match_dictionary,
                is_movie,
                sync_to_agents=True,
            )
            return

        if self.worker_manager.metadata_apply.is_running:
            logger.info("MetadataApplyWorker is already running. Skipping.")
            return

        # Do not dispatch to the agent until the local apply succeeds: both
        # writers touch the same library, and a concurrent remote sync could
        # otherwise overwrite the local match with a stale snapshot.
        self._pending_agent_metadata_matches[series_name] = (
            dict(match_dictionary),
            is_movie,
        )

        self.worker_manager.metadata_apply.start(
            lambda: MetadataApplyWorker(
                series_record=series_record,
                tmdb_identifier=new_tmdb_identifier,
                saved_group_id=saved_group_id,
                series_directory=series_directory,
                async_task_manager=self.async_task_manager,
                poster_path=poster_path,
                is_movie=False,
                show_future_episodes=library_config.get("show_future_episodes", True),
                tmdb_client=self._tmdb_client,
            ),
            finished=lambda synced_data, cached_poster: (
                self._on_metadata_apply_finished(
                    series_name, synced_data, cached_poster
                )
            ),
            error=lambda error_message: self._on_metadata_apply_error(
                series_name, error_message
            ),
        )

    def _on_metadata_apply_finished(
        self, series_name: str, synced_data: dict[str, Any], poster_path: str
    ) -> None:
        """Handle successful metadata apply — apply synced data and save."""
        logger.info(
            f"Metadata apply finished for '{series_name}', saving to database..."
        )
        self.cached_library_data[series_name] = synced_data
        # Lock metadata to prevent auto-discovery from overwriting the manual match
        target_dict = synced_data.get("metadata", synced_data)
        target_dict["locked_metadata"] = True
        if poster_path:
            target_dict["poster_path"] = poster_path

        self._finish_metadata_match(series_name)
        pending_agent_match = self._pending_agent_metadata_matches.pop(
            series_name, None
        )
        if pending_agent_match is not None:
            pending_match_dictionary, pending_is_movie = pending_agent_match
            self._sync_metadata_match_to_agents(
                series_name, pending_match_dictionary, pending_is_movie
            )

    def _on_metadata_apply_error(self, series_name: str, error_message: str) -> None:
        """Handle metadata apply failure — save what we have and warn."""
        logger.error(f"Metadata apply failed for '{series_name}': {error_message}")
        # The local apply failed, so do not let the agent overwrite the local
        # library with a match the desktop could not persist.
        self._pending_agent_metadata_matches.pop(series_name, None)
        self._finish_metadata_match(series_name)

    def _finalize_metadata_match_async(
        self,
        series_name: str,
        target_dict: dict[str, Any],
        match_dictionary: dict[str, Any],
        is_movie: bool,
        sync_to_agents: bool,
    ) -> None:
        """Download artwork and persist a match without blocking the UI thread.

        Poster/backdrop downloads are synchronous HTTP requests with long
        timeouts. The database save and signal emission must stay on the UI
        thread, so only the artwork fetch runs in the executor.
        """

        def download_artwork() -> None:
            self._download_provider_artwork(target_dict, match_dictionary, is_movie)

        async def run_finalization() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(download_artwork)
            self._finish_metadata_match(series_name)
            if sync_to_agents:
                # Await the dispatch in this task instead of spawning a nested
                # task, which would be orphaned by the no-event-loop fallback.
                await run_in_executor(
                    self._dispatch_metadata_match_to_agents,
                    series_name,
                    match_dictionary,
                    is_movie,
                )

        task_name = f"metadata_finalize_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(run_finalization(), name=task_name)

    def _finish_metadata_match(self, series_name: str) -> None:
        """Finalize metadata match: save to DB and emit signals."""
        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        if self.current_library_name and not self._is_pure_remote_library(
            self.current_library_name
        ):
            if is_movie:
                self._db.save_movie_library(
                    self.current_library_name, self.cached_library_data
                )
            else:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
            self._schedule_cast_and_images_refresh(
                self.current_library_name, series_name, is_movie
            )

        self.status_changed.emit(
            f"Successfully applied metadata match to '{series_name}'."
        )
        self.library_loaded.emit()
        if self.selected_series_name == series_name:
            if is_movie:
                self.movie_selected.emit(series_name)
            else:
                self.series_selected.emit(series_name)

    def _schedule_cast_and_images_refresh(
        self, library_name: str, item_name: str, is_movie: bool
    ) -> None:
        """Fetch and store TMDB credits and images off-thread after a local metadata match."""

        def _refresh() -> None:
            from sqlalchemy import select

            from lan_streamer.db.connection import get_session
            from lan_streamer.db.models import (
                Movie,
                MovieLibrary,
                Series,
                SeriesLibrary,
            )
            from lan_streamer.services import metadata_cast, metadata_images

            record: Movie | Series | None = None
            with get_session() as session:
                if is_movie:
                    record = session.scalars(
                        select(Movie)
                        .join(Movie.libraries, isouter=True)
                        .where(
                            (Movie.library_name == library_name)
                            | (MovieLibrary.library_name == library_name),
                            Movie.name == item_name,
                        )
                    ).first()
                else:
                    record = session.scalars(
                        select(Series)
                        .join(Series.libraries, isouter=True)
                        .where(
                            (Series.library_name == library_name)
                            | (SeriesLibrary.library_name == library_name),
                            Series.name == item_name,
                        )
                    ).first()
                if record is None or not record.tmdb_identifier:
                    return
                try:
                    tmdb_id = int(record.tmdb_identifier)
                except TypeError, ValueError:
                    return
                record_id = record.id

            if is_movie:
                metadata_cast.fetch_and_store_movie_credits(record_id, tmdb_id)
                metadata_images.fetch_and_store_movie_images(record_id, tmdb_id)
            else:
                metadata_cast.fetch_and_store_series_credits(record_id, tmdb_id)
                metadata_images.fetch_and_store_series_images(record_id, tmdb_id)

        async def _run_refresh() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(_refresh)

        try:
            asyncio.get_running_loop()
            self.async_task_manager.create_task(
                _run_refresh(),
                name=f"refresh_cast_{uuid.uuid4().hex}",
            )
        except RuntimeError:
            pass

    def apply_jellyfin_watch_match(
        self, series_name: str, match_dictionary: dict[str, Any]
    ) -> None:
        logger.info(
            f"Controller applying Jellyfin watch history match for '{series_name}': {match_dictionary}"
        )
        if series_name not in self.cached_library_data:
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        target_dict: dict[str, Any] = (
            series_record if is_movie else series_record.get("metadata", {})
        )

        target_identifier: str = match_dictionary.get("id", "")
        target_dict["jellyfin_id"] = target_identifier

        if self.current_library_name and not self._is_pure_remote_library(
            self.current_library_name
        ):
            if is_movie:
                self._db.save_movie_library(
                    self.current_library_name, self.cached_library_data
                )
            else:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )

        self.status_changed.emit(
            f"Successfully linked Jellyfin watch history for '{series_name}'."
        )
        self.library_loaded.emit()
        if self.selected_series_name == series_name:
            if is_movie:
                self.movie_selected.emit(series_name)
            else:
                self.series_selected.emit(series_name)

    def apply_episode_metadata_match(
        self, series_name: str, episode_path: str, match_dictionary: dict[str, Any]
    ) -> None:
        logger.info(
            f"Controller applying episode metadata match for '{series_name}' at '{episode_path}': {match_dictionary}"
        )
        if series_name not in self.cached_library_data:
            return

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        episode_found: bool = False

        for season_data in series_record.get("seasons", {}).values():
            for episode_record in season_data.get("episodes", []):
                if episode_record.get("path") == episode_path:
                    target_identifier: str = str(match_dictionary.get("id", ""))
                    episode_record["tmdb_identifier"] = target_identifier
                    episode_record["tmdb_episode_identifier"] = target_identifier
                    if match_dictionary.get("name"):
                        episode_record["tmdb_name"] = match_dictionary.get("name", "")
                    if match_dictionary.get("episode_number") is not None:
                        episode_record["tmdb_number"] = match_dictionary.get(
                            "episode_number"
                        )
                    if match_dictionary.get("air_date"):
                        episode_record["air_date"] = match_dictionary.get(
                            "air_date", ""
                        )
                    if match_dictionary.get("runtime"):
                        episode_record["runtime"] = match_dictionary.get("runtime", 0)
                    episode_found = True
                    break
            if episode_found:
                break

        if episode_found:
            if self.current_library_name:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )

            self.status_changed.emit(
                f"Successfully applied episode metadata match to '{series_name}'."
            )
            self.library_loaded.emit()
            if self.selected_series_name == series_name:
                self.series_selected.emit(series_name)

    def update_episode_metadata(
        self, series_name: str, episode_path: str, metadata_dictionary: dict[str, Any]
    ) -> None:
        """Persists manual metadata overrides for a specific episode."""
        logger.info(
            f"Controller updating episode metadata for '{series_name}' at '{episode_path}'"
        )
        if series_name not in self.cached_library_data:
            return

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        episode_found: bool = False

        for season_data in series_record.get("seasons", {}).values():
            for episode_record in season_data.get("episodes", []):
                if episode_record.get("path") == episode_path:
                    for key, value in metadata_dictionary.items():
                        episode_record[key] = value
                    episode_found = True
                    break
            if episode_found:
                break

        if episode_found:
            if self.current_library_name:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
            self.library_loaded.emit()
            if self.selected_series_name == series_name:
                self.series_selected.emit(series_name)

    def toggle_series_lock(self, series_name: str, locked: bool) -> None:
        """
        Updates the locked_metadata flag for a series or movie and persists it to the database.
        """
        logger.info(f"Controller toggling lock for '{series_name}' to {locked}")
        if series_name not in self.cached_library_data:
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        if is_movie:
            series_record["locked_metadata"] = locked
            if self.current_library_name:
                self._db.save_movie_library(
                    self.current_library_name, self.cached_library_data
                )
            self.movie_selected.emit(series_name)
        else:
            if "metadata" not in series_record:
                series_record["metadata"] = {}
            series_record["metadata"]["locked_metadata"] = locked
            if self.current_library_name:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
            self.series_selected.emit(series_name)

        self.library_loaded.emit()

    def trigger_series_refresh(self, series_name: str) -> None:
        """Triggers a background RefreshSeriesWorker for the specified series or movie."""
        if not self.current_library_name:
            self.status_changed.emit("Select a library first.")
            return

        if self.worker_manager.scan.is_running:
            self.status_changed.emit("A scan is already in progress.")
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        library_type = library_config.get("type", "tv")
        is_movie = library_type == "movie"
        root_directories = library_config.get("paths", [])

        self.status_changed.emit(f"Refreshing metadata for '{series_name}'...")

        if self._is_pure_remote_library(self.current_library_name):
            self._trigger_remote_item_refresh(
                self.current_library_name, series_name, library_config, is_movie
            )
            return

        from lan_streamer.system.config import get_library_sources

        has_agent_sources = any(
            source_entry.get("type") == "agent" and source_entry.get("agent_url")
            for source_entry in get_library_sources(library_config)
        )
        if has_agent_sources:
            self._trigger_remote_item_refresh(
                self.current_library_name, series_name, library_config, is_movie
            )

        from lan_streamer.backend import RefreshSeriesWorker

        self.worker_manager.refresh.start(
            lambda: RefreshSeriesWorker(
                library_name=self.current_library_name,
                item_name=series_name,
                library_type=library_type,
                root_directories=root_directories,
                existing_library=self.cached_library_data,
                async_task_manager=self.async_task_manager,
            ),
            finished=self._on_refresh_finished,
            error=self._on_worker_error,
        )

    def _trigger_remote_item_refresh(
        self,
        library_name: str,
        item_name: str,
        library_config: dict[str, Any],
        is_movie: bool,
    ) -> None:
        """Dispatch a single-item TMDB refresh (or fallback scan) to remote agents."""
        item_record = self.cached_library_data.get(item_name, {})
        target_dict = item_record if is_movie else item_record.get("metadata", {})
        has_tmdb_id = bool(
            isinstance(target_dict, dict) and target_dict.get("tmdb_identifier")
        )

        def _dispatch() -> None:
            if has_tmdb_id:
                self._dispatch_metadata_match_to_agents(item_name, {}, is_movie)
                return

            from lan_streamer.services.scan_agent_client import scan_agent_client
            from lan_streamer.system.config import get_library_sources

            for source_entry in get_library_sources(library_config):
                if source_entry.get("type") != "agent":
                    continue
                agent_url = str(source_entry.get("agent_url") or "").strip()
                source_id = str(
                    source_entry.get("source_identifier")
                    or source_entry.get("source_id")
                    or library_name
                ).strip()
                if agent_url and source_id:
                    scan_agent_client.trigger_agent_scan(
                        agent_url, library_identifier=source_id, force_refresh=True
                    )

        async def _run_remote_refresh() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(_dispatch)
            self.status_changed.emit(
                f"Remote metadata refresh triggered for '{item_name}'."
            )
            self._queue_remote_sync(library_name)

        try:
            asyncio.get_running_loop()
            self.async_task_manager.create_task(
                _run_remote_refresh(),
                name=f"remote_refresh_{uuid.uuid4().hex}",
            )
        except RuntimeError:
            _dispatch()
            self._queue_remote_sync(library_name)

    def _on_refresh_finished(self, updated_library: dict[str, Any]) -> None:
        refresh_worker = self.worker_manager.refresh.instance
        scanned_library_name = (
            getattr(refresh_worker, "library_name", None) or self.current_library_name
        )
        if scanned_library_name:
            if self.current_library_name == scanned_library_name:
                self.cached_library_data = updated_library
                self._cache_series_metrics()
                self.status_changed.emit("Metadata refresh completed successfully.")
                if not self.is_video_playing:
                    self.library_loaded.emit()
            else:
                item_name = getattr(refresh_worker, "item_name", None) or "item"
                self.status_changed.emit(
                    f"Background refresh for '{item_name}' completed successfully."
                )

    def trigger_series_scan(self, series_name: str) -> None:
        """Triggers a background ScanSingleSeriesWorker for the specified series or movie."""
        if not self.current_library_name:
            self.status_changed.emit("Select a library first.")
            return

        if self.worker_manager.scan.is_running:
            self.status_changed.emit("A scan is already in progress.")
            return

        if self.worker_manager.scan_series.is_running:
            self.status_changed.emit("A series scan is already in progress.")
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        library_type = library_config.get("type", "tv")
        root_directories = library_config.get("paths", [])

        self.status_changed.emit(f"Scanning folders for '{series_name}'...")

        from lan_streamer.backend import ScanSingleSeriesWorker

        self.worker_manager.scan_series.start(
            lambda: ScanSingleSeriesWorker(
                library_name=self.current_library_name,
                series_name=series_name,
                library_type=library_type,
                root_directories=root_directories,
                existing_library=self.cached_library_data,
                async_task_manager=self.async_task_manager,
            ),
            finished=self._on_series_scan_finished,
            error=self._on_worker_error,
        )

    def _on_series_scan_finished(self, updated_library: dict[str, Any]) -> None:
        scan_series_worker = self.worker_manager.scan_series.instance
        scanned_library_name = (
            getattr(scan_series_worker, "library_name", None)
            or self.current_library_name
        )
        if scanned_library_name:
            if self.current_library_name == scanned_library_name:
                self.cached_library_data = updated_library
                self._cache_series_metrics()
                self.status_changed.emit("Series scan completed successfully.")
                if not self.is_video_playing:
                    self.library_loaded.emit()
            else:
                series_name = (
                    getattr(scan_series_worker, "series_name", None) or "series"
                )
                self.status_changed.emit(
                    f"Background scan for '{series_name}' completed successfully."
                )

    def refresh_episode_metadata(self, series_name: str, episode_path: str) -> None:
        """
        Queries TMDB directly for the specific episode's metadata and updates it,
        bypassing lock status (since targeted).
        """
        logger.info(
            f"Controller refreshing episode metadata for '{series_name}' at '{episode_path}'"
        )
        if series_name not in self.cached_library_data:
            return

        series_record = self.cached_library_data[series_name]
        series_tmdb_id = series_record.get("metadata", {}).get("tmdb_identifier")
        if not series_tmdb_id:
            logger.warning(
                "Cannot refresh episode metadata because series has no TMDB identifier"
            )
            return

        target_episode: dict[str, Any] | None = None
        target_season_name: str | None = None
        for season_name, season_data in series_record.get("seasons", {}).items():
            for ep in season_data.get("episodes", []):
                if ep.get("path") == episode_path:
                    target_episode = ep
                    target_season_name = season_name
                    break
            if target_episode:
                break

        if not target_episode or target_season_name is None:
            logger.warning("Episode not found in cache")
            return

        if target_season_name.lower() == "specials":
            season_index = 0
        else:
            m = re.search(r"\d+", target_season_name)
            season_index = int(m.group()) if m else 1

        episode_num = target_episode.get("episode_number") or target_episode.get(
            "tmdb_number"
        )
        if episode_num is None:
            logger.warning("Episode has no episode number")
            return

        try:
            tmdb_episodes = self._tmdb_client.get_episodes(series_tmdb_id, season_index)
            matched_ep = None
            for ep in tmdb_episodes:
                if ep.get("episode_number") == episode_num:
                    matched_ep = ep
                    break

            if matched_ep:
                target_episode["tmdb_name"] = matched_ep.get("name", "")
                target_episode["name"] = matched_ep.get("name", "")
                target_episode["overview"] = matched_ep.get("overview", "")
                target_episode["air_date"] = matched_ep.get("air_date", "")
                target_episode["runtime"] = matched_ep.get("runtime", 0)

                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
                self.library_loaded.emit()
                if self.selected_series_name == series_name:
                    self.series_selected.emit(series_name)
                logger.info("Successfully refreshed episode metadata from TMDB")
            else:
                logger.warning(
                    f"Could not find episode {episode_num} in TMDB season {season_index}"
                )
        except Exception:
            logger.exception("Failed to refresh episode metadata from TMDB")

    def update_movie_metadata(
        self, movie_name: str, movie_path: str, metadata: dict[str, Any]
    ) -> None:
        """
        Updates movie metadata in the database and refreshes local cache.
        Strictly typed with no abbreviations.
        """
        if movie_name not in self.cached_library_data:
            return

        movie_data = self.cached_library_data[movie_name]
        movie_data.update(metadata)

        owning_library = movie_data.get("library_name") or self.current_library_name
        if self._is_pure_remote_library(owning_library):
            if owning_library in self._remote_library_memory_cache:
                remote_entry = self._remote_library_memory_cache[owning_library].get(
                    movie_name
                )
                if isinstance(remote_entry, dict):
                    remote_entry.update(metadata)
        elif owning_library and owning_library != "__combined__":
            self._db.save_library(owning_library, self.cached_library_data)
        self._cache_series_metrics()
        self.library_loaded.emit()

    def merge_subtitles(self, video_path: str, subtitle_paths: list[str]) -> None:
        """Triggers background ffmpeg worker to merge external subtitles into video file."""
        if self.worker_manager.subtitle_merge.is_running:
            self.status_changed.emit("Subtitle merge already in progress.")
            return

        from lan_streamer.backend import SubtitleMergeWorker

        self.status_changed.emit("Merging external subtitles into video file...")
        self.worker_manager.subtitle_merge.start(
            lambda: SubtitleMergeWorker(
                video_path, subtitle_paths, async_task_manager=self.async_task_manager
            ),
            finished=self._on_subtitle_merge_finished,
            error=self._on_worker_error,
        )

    def _on_subtitle_merge_finished(self, final_path: str) -> None:
        self.status_changed.emit("Subtitles merged successfully.")
        # Trigger scan to update metadata/details if needed
        self.trigger_scan(force_refresh=False)

    def reencode_video_colorspace(self, video_path: str) -> None:
        """Trigger background ffmpeg worker to re-encode video to BT.709 SDR."""
        if self.worker_manager.video_reencode.is_running:
            self.status_changed.emit("Video color-space re-encode already in progress.")
            return

        from lan_streamer.backend import VideoColorSpaceWorker

        self.status_changed.emit(
            "Re-encoding video to standard BT.709 SDR color space..."
        )
        self.worker_manager.video_reencode.start(
            lambda: VideoColorSpaceWorker(
                video_path, async_task_manager=self.async_task_manager
            ),
            finished=self._on_video_colorspace_reencode_finished,
            error=self._on_worker_error,
        )

    def _on_video_colorspace_reencode_finished(self, final_path: str) -> None:
        self.status_changed.emit(
            f"Video color space re-encoded successfully: {Path(final_path).name}"
        )
        self.trigger_scan(force_refresh=False)

    def embed_metadata(self, video_path: str, metadata: dict[str, str]) -> None:
        """Triggers background ffmpeg worker to embed metadata into video file."""
        if self.worker_manager.metadata_embed.is_running:
            self.status_changed.emit("Metadata embedding already in progress.")
            return

        from lan_streamer.backend import MetadataEmbedWorker

        self.status_changed.emit("Embedding metadata into video file...")
        self.worker_manager.metadata_embed.start(
            lambda: MetadataEmbedWorker(
                video_path, metadata, async_task_manager=self.async_task_manager
            ),
            finished=self._on_metadata_embed_finished,
            error=self._on_worker_error,
        )

    def _on_metadata_embed_finished(self, final_path: str) -> None:
        self.status_changed.emit("Metadata embedded successfully.")
        self.trigger_scan(force_refresh=False)

    def embed_metadata_series(self, series_name: str) -> None:
        """Triggers background worker to embed metadata for all episodes in a series."""
        if self.worker_manager.metadata_embed.is_running:
            self.status_changed.emit("Metadata embedding already in progress.")
            return

        if series_name not in self.cached_library_data:
            return

        series_record = self.cached_library_data[series_name]
        all_episodes = []
        for season in series_record.get("seasons", {}).values():
            for ep in season.get("episodes", []):
                all_episodes.append(ep)

        if not all_episodes:
            self.status_changed.emit("No episodes found in series.")
            return

        from lan_streamer.backend import SeriesMetadataEmbedWorker

        self.status_changed.emit(f"Embedding metadata for series '{series_name}'...")
        self.worker_manager.metadata_embed.start(
            lambda: SeriesMetadataEmbedWorker(
                series_name, all_episodes, async_task_manager=self.async_task_manager
            ),
            progress_updated=self.global_progress_updated.emit,
            finished=lambda: self.status_changed.emit(
                "Series metadata embedding finished."
            ),
            error=self._on_worker_error,
        )

    def update_series_name(self, old_name: str, new_name: str) -> None:
        """Renames a series in the database and updates cache."""
        if old_name not in self.cached_library_data or not new_name:
            return

        series_data = self.cached_library_data.pop(old_name)
        self.cached_library_data[new_name] = series_data

        self._db.save_library(self.current_library_name, self.cached_library_data)
        self._cache_series_metrics()
        self.library_loaded.emit()
        # Trigger re-selection to update UI
        self.selected_series_name = new_name
        self.series_selected.emit(new_name)

    def apply_rename_batch(self, preview_results: list[dict[str, Any]]) -> None:
        logger.info(
            f"Controller executing batch renames for {len(preview_results)} files."
        )
        from lan_streamer.scanner.renamer import perform_rename

        def on_rename_success(old_path_string: str, new_path_string: str) -> None:
            self._db.update_episode_path(old_path_string, new_path_string)
            for series_dictionary in self.cached_library_data.values():
                for season_dictionary in series_dictionary.get("seasons", {}).values():
                    for episode_dictionary in season_dictionary.get("episodes", []):
                        if episode_dictionary.get("default_path") == old_path_string:
                            episode_dictionary["default_path"] = new_path_string
                        if episode_dictionary.get("path") == old_path_string:
                            episode_dictionary["path"] = new_path_string
                        versions = episode_dictionary.get("versions") or []
                        for v in versions:
                            if v.get("path") == old_path_string:
                                v["path"] = new_path_string

        perform_rename(preview_results, on_rename_success)

        if self.current_library_name:
            self._db.save_library(self.current_library_name, self.cached_library_data)

        self.status_changed.emit("Batch renaming completed successfully.")
        self.library_loaded.emit()
        if self.selected_series_name:
            self.series_selected.emit(self.selected_series_name)

    def set_video_playing(self, is_playing: bool) -> None:
        logger.info(f"Controller setting video playing state: {is_playing}")
        self.is_video_playing = is_playing
        if not is_playing:
            self.library_loaded.emit()
            if self.selected_series_name:
                library_config = self._config.libraries.get(
                    self.current_library_name, {}
                )
                if library_config.get("type", "tv") == "movie":
                    self.movie_selected.emit(self.selected_series_name)
                else:
                    self.series_selected.emit(self.selected_series_name)

    def delete_series(self, series_name: str) -> None:
        """Deletes a series record from database."""
        logger.info(f"Controller deleting series: {series_name}")
        if not self.current_library_name:
            return

        try:
            self._db.delete_series_record(self.current_library_name, series_name)
        except Exception:
            logger.exception(f"Failed to delete series record for {series_name}")

        self.select_library(self.current_library_name, reset_selection=True)

    def delete_episode(self, absolute_path: str) -> None:
        """Deletes an episode record from database."""
        logger.info(f"Controller deleting episode: {absolute_path}")
        try:
            self._db.delete_episode_record(absolute_path)
        except Exception:
            logger.exception(f"Failed to delete episode record for {absolute_path}")

        if self.current_library_name:
            self.select_library(self.current_library_name, reset_selection=False)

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
