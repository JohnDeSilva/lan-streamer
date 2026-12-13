"""Real-time SSE agent event listeners and coalesced watch-update handling."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any, cast

from lan_streamer.services.scan_agent_client import DESKTOP_CLIENT_IDENTIFIER

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller_types import ControllerMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)


class ControllerAgentEventsMixin(_Base):
    """Mixin managing SSE agent listeners and real-time watch/scan/metadata events."""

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
                    parent=cast("Any", self),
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
                cached_ts = float(cached_last_played_at)
                event_ts = float(newest_event["last_played_at"])
                same_truncated_second = int(cached_ts) == int(event_ts) and (
                    cached_ts.is_integer() or event_ts.is_integer()
                )
                if not same_truncated_second and cached_ts > event_ts:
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
        current_time = self._current_time()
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
                    "last_played_at": event.get("timestamp", self._current_time()),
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
