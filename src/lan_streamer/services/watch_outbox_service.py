"""Serialized per-agent outbox service for reliable remote watch synchronization."""

from __future__ import annotations

import logging
import threading
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)


class WatchSyncOutboxService:
    """Coalescing, persistent FIFO outbox drainer for remote scan-agent watch writes."""

    def __init__(self, session_factory: Any | None = None) -> None:
        self._session_factory = session_factory
        self._locks_guard = threading.Lock()
        self._agent_locks: dict[str, threading.Lock] = {}

    def _get_agent_lock(self, agent_url: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._agent_locks.get(agent_url)
            if lock is None:
                lock = threading.Lock()
                self._agent_locks[agent_url] = lock
            return lock

    def enqueue_and_drain(
        self,
        events: list[dict[str, Any]],
        async_task_manager: Any | None = None,
    ) -> None:
        """Persist *events* to the outbox and drain due items off the UI thread."""
        if not events:
            return

        def _run_blocking() -> None:
            from lan_streamer.db.watch_outbox import enqueue_watch_sync_events

            enqueue_watch_sync_events(events, session_factory=self._session_factory)
            self.drain_all_due()

        self._dispatch_background(
            _run_blocking, async_task_manager, "watch_outbox_push"
        )

    def trigger_drain_all(self, async_task_manager: Any | None = None) -> None:
        """Schedule a background drain of all due outbox events across all agents."""
        self._dispatch_background(
            self.drain_all_due, async_task_manager, "watch_outbox_drain"
        )

    @staticmethod
    def _dispatch_background(
        work_callable: Callable[[], Any],
        async_task_manager: Any | None,
        task_prefix: str,
    ) -> None:
        if async_task_manager is not None:

            async def _run_async() -> None:
                from lan_streamer.system.async_utils import run_in_executor

                await run_in_executor(work_callable)

            async_task_manager.create_task(
                _run_async(),
                name=f"{task_prefix}_{uuid.uuid4().hex}",
            )
            return

        worker_thread = threading.Thread(
            target=work_callable,
            name=f"{task_prefix}_{uuid.uuid4().hex[:8]}",
            daemon=True,
        )
        worker_thread.start()

    def drain_all_due(self, now: float | None = None) -> dict[str, dict[str, int]]:
        """Synchronously drain all due events grouped by agent URL."""
        from lan_streamer.db.watch_outbox import list_due_agent_urls

        due_agent_urls = list_due_agent_urls(
            now=now, session_factory=self._session_factory
        )
        summary: dict[str, dict[str, int]] = {}
        for agent_url in due_agent_urls:
            summary[agent_url] = self.drain_agent(agent_url, now=now)
        return summary

    def drain_agent(
        self,
        agent_url: str,
        now: float | None = None,
        batch_size: int = 100,
    ) -> dict[str, int]:
        """Serialize and drain all due outbox batches for a single *agent_url*."""
        import requests

        from lan_streamer.db.watch_outbox import (
            get_due_watch_sync_events,
            mark_watch_sync_events_failed,
            mark_watch_sync_events_succeeded,
        )
        from lan_streamer.services.scan_agent_client import (
            ScanAgentConnectionError,
            scan_agent_client,
        )

        agent_lock = self._get_agent_lock(agent_url)
        total_sent = 0
        total_failed = 0

        with agent_lock:
            while True:
                due_events = get_due_watch_sync_events(
                    agent_url=agent_url,
                    now=now,
                    limit=batch_size,
                    session_factory=self._session_factory,
                )
                if not due_events:
                    break

                event_identifiers = [str(row["id"]) for row in due_events]
                expected_timestamps = {
                    str(row["id"]): float(row["created_at"]) for row in due_events
                }
                payload_events: list[dict[str, Any]] = []
                for row in due_events:
                    payload_item: dict[str, Any] = {
                        "media_type": row["media_type"],
                        "path": row["remote_path"],
                        "event": row["event"],
                    }
                    if row["watched"] is not None:
                        payload_item["watched"] = bool(row["watched"])
                    if row["position_seconds"] is not None:
                        payload_item["position_seconds"] = float(
                            row["position_seconds"]
                        )
                    payload_events.append(payload_item)

                try:
                    if len(due_events) == 1:
                        single_row = due_events[0]
                        single_kwargs: dict[str, Any] = {
                            "agent_url": agent_url,
                            "media_type": single_row["media_type"],
                            "path": single_row["remote_path"],
                            "event": single_row["event"],
                        }
                        if single_row["watched"] is not None:
                            single_kwargs["watched"] = bool(single_row["watched"])
                        if single_row["position_seconds"] is not None:
                            single_kwargs["position_seconds"] = float(
                                single_row["position_seconds"]
                            )
                        response_data = scan_agent_client.record_watch_event(
                            **single_kwargs
                        )
                        if (
                            isinstance(response_data, dict)
                            and response_data.get("matched") is False
                        ):
                            logger.warning(
                                "Agent '%s' could not match watch-sync path: %s",
                                agent_url,
                                single_row["remote_path"],
                            )
                    else:
                        response_data = scan_agent_client.sync_watch_events(
                            agent_url, payload_events
                        )
                        unmatched_paths = (
                            response_data.get("unmatched_paths")
                            if isinstance(response_data, dict)
                            else None
                        )
                        if unmatched_paths:
                            logger.warning(
                                "Agent '%s' could not match %d watch-sync path(s): %s",
                                agent_url,
                                len(unmatched_paths),
                                unmatched_paths,
                            )
                    mark_watch_sync_events_succeeded(
                        event_identifiers,
                        expected_timestamps=expected_timestamps,
                        session_factory=self._session_factory,
                    )
                    total_sent += len(due_events)
                    logger.info(
                        "Watch outbox delivered %d event(s) to agent '%s'",
                        len(due_events),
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
                        "Failed draining %d watch-sync event(s) to agent '%s'; "
                        "scheduling retry: %s",
                        len(due_events),
                        agent_url,
                        sync_error,
                    )
                    mark_watch_sync_events_failed(
                        event_identifiers,
                        error_message=str(sync_error),
                        now=now,
                        expected_timestamps=expected_timestamps,
                        session_factory=self._session_factory,
                    )
                    total_failed += len(due_events)
                    break

        return {"sent": total_sent, "failed": total_failed}


watch_outbox_service = WatchSyncOutboxService()
