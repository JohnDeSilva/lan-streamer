"""Type-checking base protocol/stub for Controller mixins."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import asyncio
    import threading
    from collections import deque

    from PySide6.QtCore import QTimer, SignalInstance

    from lan_streamer.services.smart_row_service import SmartRowService
    from lan_streamer.system.async_task_manager import AsyncTaskManager
    from lan_streamer.system.threading_manager import WorkerManager


class ControllerMixinBase:
    """Type-only base class declaring attributes and signals shared across Controller mixins."""

    if TYPE_CHECKING:
        _config: Any
        _db: Any
        _smart_row_service: SmartRowService
        async_task_manager: AsyncTaskManager
        worker_manager: WorkerManager
        current_tab_name: str
        current_library_name: str
        selected_series_name: str | None
        is_video_playing: bool
        cached_library_data: dict[str, Any]
        _remote_library_memory_cache: dict[str, dict[str, Any]]
        _remote_library_last_synced: dict[str, float]
        _remote_library_last_sync_attempt: dict[str, float]
        _remote_sync_queue: deque[str]
        _remote_sync_scheduled: set[str]
        _remote_sync_emit_signal: dict[str, bool]
        _remote_sync_status_messages: dict[str, tuple[str, str]]
        _remote_sync_scan_completed: dict[str, bool]
        _watch_state_write_lock: threading.Lock
        _recent_remote_watch_events_lock: threading.Lock
        _recent_remote_watch_events: dict[str, dict[str, Any]]
        _remote_watch_event_timestamps: dict[str, float]
        _pending_remote_watch_events: dict[str, dict[str, Any]]
        _remote_watch_flush_timer: QTimer
        _remote_watch_apply_lock: asyncio.Lock | None
        _remote_watch_apply_lock_loop: asyncio.AbstractEventLoop | None
        _pending_position_sync_tasks: dict[str, Any]
        _agent_event_workers: dict[str, Any]
        _agent_connection_states: dict[str, bool]
        _remote_db_cleanup_done: bool
        agent_event_listeners: dict[str, Any]
        _pending_agent_metadata_matches: dict[str, tuple[dict[str, Any], bool]]
        _tmdb_client: Any
        _current_metadata_apply_series_name: str | None
        _current_metadata_apply_tmdb_id: str | None
        _current_metadata_apply_tmdb_name: str | None
        _current_metadata_apply_tmdb_details: dict[str, Any] | None
        _current_refresh_series_name: str | None
        _current_series_scan_name: str | None
        _current_colorspace_reencode_path: str | None

        library_loaded: SignalInstance
        series_selected: SignalInstance
        movie_selected: SignalInstance
        status_changed: SignalInstance
        scan_completed: SignalInstance
        smart_rows_updated: SignalInstance
        global_progress_updated: SignalInstance

        def purge_stale_remote_database_records(self) -> None: ...
        def trigger_scan(
            self,
            force_refresh: bool = False,
            scan_archive_roots: bool = False,
            run_pass1: bool = True,
            run_pass2: bool = True,
            run_pass3: bool = True,
            chain_pass3: bool = False,
            chain_cleanup: bool = False,
            library_name: str | None = None,
        ) -> None: ...
        def _current_time(self) -> float: ...
        def _schedule_single_shot(self, delay_ms: int, callback: Any) -> None: ...
        def _get_tmdb_client(self) -> Any: ...
        def _build_metadata_apply_worker(self, *args: Any, **kwargs: Any) -> Any: ...
        def _resolve_tab_library_names(self, tab_name: str) -> list[str]: ...
        def _reload_current_tab_data(self) -> None: ...
        def _cache_series_metrics(self) -> None: ...
        def select_library(
            self, library_name: str, reset_selection: bool = True
        ) -> None: ...
        def select_tab(self, tab_name: str, reset_selection: bool = True) -> None: ...
        def _on_worker_error(self, error_message: str) -> None: ...
        def _is_pure_remote_library(self, library_name: str | None) -> bool: ...
        def _queue_remote_sync(
            self,
            library_name: str,
            emit_signal: bool = True,
            success_message: str | None = None,
            failure_message: str | None = None,
            emit_scan_completed: bool = False,
        ) -> None: ...
        def _drain_remote_sync_queue(self) -> None: ...
        def _on_remote_sync_finished(
            self, result: dict[str, Any], library_name: str
        ) -> None: ...
        def _finalize_remote_sync_in_background(
            self, library_name: str, emit_signal: bool, emit_scan_completed: bool
        ) -> None: ...
        def _apply_detected_mount_mappings(
            self, library_name: str, detected_mappings: dict[str, str]
        ) -> None: ...
        def _reapply_recent_remote_watch_events(
            self, library_name: str | None = None
        ) -> None: ...
        def _record_recent_remote_watch_event(
            self, media_path: str, payload: dict[str, Any]
        ) -> None: ...
        def _build_remote_watch_event_lookup(
            self, pending_events: dict[str, dict[str, Any]]
        ) -> dict[str, dict[str, Any]]: ...
        def _apply_remote_watch_events_to_cached_library(
            self, event_lookup: dict[str, dict[str, Any]]
        ) -> bool: ...
        def _sync_watched_to_agents(
            self,
            file_paths: list[str],
            watched: bool,
            target_libraries: list[str] | None = None,
            media_type: str = "episode",
        ) -> None: ...
        def _sync_playback_position_to_agents(
            self,
            file_path: str,
            position_seconds: int,
            target_libraries: list[str] | None = None,
            media_type: str = "episode",
        ) -> None: ...
        def _matches_file_path(
            self,
            target_path: str,
            primary_path: Any,
            version_paths: set[Any],
        ) -> bool: ...
        def _find_agent_sources_and_remotes_for_path(
            self, file_path: str, target_libraries: list[str] | None = None
        ) -> list[tuple[str, str]]: ...
        def _dispatch_metadata_match_to_agents(
            self,
            series_name: str,
            match_dictionary: dict[str, Any],
            is_movie: bool,
        ) -> None: ...
        def _sync_metadata_match_to_agents(
            self,
            series_name: str,
            match_dictionary: dict[str, Any],
            is_movie: bool,
        ) -> None: ...
