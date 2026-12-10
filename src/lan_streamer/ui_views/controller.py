import asyncio
import logging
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
from lan_streamer.services.smart_row_service import SmartRowService
from lan_streamer.system.async_task_manager import AsyncTaskManager
from lan_streamer.system.config import config as _config_default
from lan_streamer.system.scheduled_scan_service import ScheduledScanService
from lan_streamer.system.threading_manager import WorkerManager
from lan_streamer.ui_views.controller_agent_events import ControllerAgentEventsMixin
from lan_streamer.ui_views.controller_metadata import ControllerMetadataMixin
from lan_streamer.ui_views.controller_remote_sync import ControllerRemoteSyncMixin
from lan_streamer.ui_views.controller_watch_sync import ControllerWatchSyncMixin

if TYPE_CHECKING:
    from lan_streamer.backend import (
        AsyncScanWorker,
        CleanupWorker,
        FilePropertyExtractionWorker,
        JellyfinPullWorker,
        JellyfinPushWorker,
        MetadataApplyWorker,
        ScanAllLibrariesWorker,
    )
    from lan_streamer.providers.jellyfin import (
        jellyfin_client as _jellyfin_default,
    )
    from lan_streamer.providers.tmdb import tmdb_client as _tmdb_default
else:
    from lan_streamer.backend import AsyncScanWorker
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


class Controller(
    ControllerRemoteSyncMixin,
    ControllerAgentEventsMixin,
    ControllerWatchSyncMixin,
    ControllerMetadataMixin,
    QObject,
):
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

    @staticmethod
    def _current_time() -> float:
        return time.time()

    @staticmethod
    def _schedule_single_shot(delay_ms: int, callback: Any) -> None:
        QTimer.singleShot(delay_ms, callback)

    @staticmethod
    def _get_tmdb_client() -> TMDBClientProtocol:
        return tmdb_client

    @staticmethod
    def _build_metadata_apply_worker(*args: Any, **kwargs: Any) -> Any:
        return MetadataApplyWorker(*args, **kwargs)
