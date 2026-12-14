"""SQLite-backed outbox repository for remote scan-agent watch-state updates."""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, delete, select
from sqlalchemy.exc import IntegrityError

from lan_streamer.db.models import WatchSyncOutbox

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger("lan_streamer.db.watch_outbox")

MAX_BACKOFF_SECONDS = 300.0
_ENQUEUE_LOCK = threading.Lock()
_MAX_ENQUEUE_RETRIES = 3


def _default_get_session() -> Any:
    """Return the default database session context manager."""
    import lan_streamer.db.connection

    return lan_streamer.db.connection.get_session()


def _serialize_outbox_row(row: WatchSyncOutbox) -> dict[str, Any]:
    """Convert a :class:`WatchSyncOutbox` ORM row into a plain dictionary."""
    return {
        "id": row.id,
        "agent_url": row.agent_url,
        "media_type": row.media_type,
        "remote_path": row.remote_path,
        "local_path": row.local_path,
        "event": row.event,
        "watched": row.watched,
        "position_seconds": row.position_seconds,
        "created_at": row.created_at,
        "attempts": row.attempts,
        "next_retry_at": row.next_retry_at,
        "last_error": row.last_error,
    }


def enqueue_watch_sync_events(
    events: list[dict[str, Any]],
    session_factory: Any | None = None,
) -> int:
    """Insert or coalesce outbound watch-sync events in the outbox table.

    Events are keyed by ``(agent_url, remote_path)``. When an entry already
    exists for the same target, the newer event replaces the pending payload
    and resets retry state so it is drained immediately.
    """
    if not events:
        return 0

    open_session = session_factory or _default_get_session
    now = time.time()

    with _ENQUEUE_LOCK:
        for attempt in range(_MAX_ENQUEUE_RETRIES):
            enqueued_count = 0
            try:
                with open_session() as session:
                    session_typed: Session = session
                    pending_by_key: dict[tuple[str, str], WatchSyncOutbox] = {}
                    for event_payload in events:
                        agent_url = str(event_payload.get("agent_url") or "").strip()
                        remote_path = str(
                            event_payload.get("remote_path") or ""
                        ).strip()
                        if not agent_url or not remote_path:
                            continue

                        event_name = str(event_payload.get("event") or "complete")
                        media_type = str(event_payload.get("media_type") or "episode")
                        local_path_raw = event_payload.get("local_path")
                        local_path = str(local_path_raw) if local_path_raw else None
                        watched = event_payload.get("watched")
                        position_seconds_raw = event_payload.get("position_seconds")
                        position_seconds = (
                            float(position_seconds_raw)
                            if position_seconds_raw is not None
                            else None
                        )
                        created_at = float(event_payload.get("created_at") or now)

                        target_key = (agent_url, remote_path)
                        existing_row = pending_by_key.get(target_key)
                        if existing_row is None:
                            existing_row = session_typed.scalars(
                                select(WatchSyncOutbox).where(
                                    WatchSyncOutbox.agent_url == agent_url,
                                    WatchSyncOutbox.remote_path == remote_path,
                                )
                            ).first()
                            if existing_row is not None:
                                pending_by_key[target_key] = existing_row

                        if existing_row is not None:
                            if created_at < existing_row.created_at:
                                if (
                                    watched is not None
                                    and event_name in ("complete", "unwatched")
                                    and existing_row.event == "stop"
                                    and existing_row.watched is None
                                ):
                                    # An out-of-order position-only 'stop' arrived before this
                                    # explicit watched toggle; merge the watched flag and bump
                                    # created_at so an in-flight 'stop' drain cannot delete it.
                                    existing_row.media_type = media_type
                                    existing_row.local_path = (
                                        local_path or existing_row.local_path
                                    )
                                    existing_row.event = event_name
                                    existing_row.watched = watched
                                    existing_row.created_at = max(
                                        existing_row.created_at + 0.001, now
                                    )
                                    existing_row.attempts = 0
                                    existing_row.next_retry_at = 0.0
                                    existing_row.last_error = None
                                    enqueued_count += 1
                                continue
                            # Preserve an unsent explicit watched toggle if a position-only
                            # 'stop' checkpoint arrives without a watched flag.
                            if (
                                watched is None
                                and event_name == "stop"
                                and existing_row.event in ("complete", "unwatched")
                                and existing_row.watched is not None
                            ):
                                watched = existing_row.watched
                                event_name = existing_row.event

                            existing_row.media_type = media_type
                            existing_row.local_path = (
                                local_path or existing_row.local_path
                            )
                            existing_row.event = event_name
                            existing_row.watched = watched
                            existing_row.position_seconds = position_seconds
                            existing_row.created_at = created_at
                            existing_row.attempts = 0
                            existing_row.next_retry_at = 0.0
                            existing_row.last_error = None
                        else:
                            new_row = WatchSyncOutbox(
                                agent_url=agent_url,
                                media_type=media_type,
                                remote_path=remote_path,
                                local_path=local_path,
                                event=event_name,
                                watched=watched,
                                position_seconds=position_seconds,
                                created_at=created_at,
                                attempts=0,
                                next_retry_at=0.0,
                                last_error=None,
                            )
                            session_typed.add(new_row)
                            pending_by_key[target_key] = new_row
                        enqueued_count += 1

                    session_typed.commit()
                break
            except IntegrityError:
                if attempt + 1 >= _MAX_ENQUEUE_RETRIES:
                    raise
                logger.debug(
                    "Watch outbox enqueue hit unique constraint race; retrying (%d/%d)",
                    attempt + 1,
                    _MAX_ENQUEUE_RETRIES,
                )
    logger.debug("Enqueued %d watch-sync outbox events", enqueued_count)
    return enqueued_count


def list_due_agent_urls(
    now: float | None = None,
    session_factory: Any | None = None,
) -> list[str]:
    """Return distinct ``agent_url`` values that have due outbox events."""
    current_time = now if now is not None else time.time()
    open_session = session_factory or _default_get_session
    with open_session() as session:
        rows = session.scalars(
            select(WatchSyncOutbox.agent_url)
            .where(WatchSyncOutbox.next_retry_at <= current_time)
            .distinct()
        ).all()
        return [str(agent_url) for agent_url in rows if agent_url]


def get_due_watch_sync_events(
    agent_url: str,
    now: float | None = None,
    limit: int = 100,
    session_factory: Any | None = None,
) -> list[dict[str, Any]]:
    """Fetch up to *limit* due outbox events for *agent_url* ordered FIFO."""
    current_time = now if now is not None else time.time()
    open_session = session_factory or _default_get_session
    with open_session() as session:
        rows = session.scalars(
            select(WatchSyncOutbox)
            .where(
                WatchSyncOutbox.agent_url == agent_url,
                WatchSyncOutbox.next_retry_at <= current_time,
            )
            .order_by(WatchSyncOutbox.created_at.asc())
            .limit(limit)
        ).all()
        return [_serialize_outbox_row(row) for row in rows]


def get_pending_watch_sync_snapshot(
    session_factory: Any | None = None,
) -> list[dict[str, Any]]:
    """Return all pending outbox events for post-sync UI reconciliation."""
    open_session = session_factory or _default_get_session
    with open_session() as session:
        rows = session.scalars(
            select(WatchSyncOutbox).order_by(WatchSyncOutbox.created_at.asc())
        ).all()
        return [_serialize_outbox_row(row) for row in rows]


def mark_watch_sync_events_succeeded(
    event_identifiers: list[str],
    expected_timestamps: dict[str, float] | None = None,
    session_factory: Any | None = None,
) -> int:
    """Remove successfully delivered outbox rows unless superseded mid-flight."""
    if not event_identifiers:
        return 0
    open_session = session_factory or _default_get_session
    deleted_count = 0
    with open_session() as session:
        if expected_timestamps:
            for event_identifier in event_identifiers:
                expected_created_at = expected_timestamps.get(event_identifier)
                if expected_created_at is None:
                    result = session.execute(
                        delete(WatchSyncOutbox).where(
                            WatchSyncOutbox.id == event_identifier
                        )
                    )
                else:
                    result = session.execute(
                        delete(WatchSyncOutbox).where(
                            and_(
                                WatchSyncOutbox.id == event_identifier,
                                WatchSyncOutbox.created_at <= expected_created_at,
                            )
                        )
                    )
                deleted_count += int(result.rowcount or 0)
        else:
            result = session.execute(
                delete(WatchSyncOutbox).where(WatchSyncOutbox.id.in_(event_identifiers))
            )
            deleted_count = int(result.rowcount or 0)
        session.commit()
    return deleted_count


def mark_watch_sync_events_failed(
    event_identifiers: list[str],
    error_message: str,
    now: float | None = None,
    expected_timestamps: dict[str, float] | None = None,
    session_factory: Any | None = None,
) -> int:
    """Record a delivery failure and schedule exponential backoff with jitter."""
    if not event_identifiers:
        return 0
    current_time = now if now is not None else time.time()
    open_session = session_factory or _default_get_session
    updated_count = 0
    truncated_error = error_message[:500]
    with open_session() as session:
        rows = session.scalars(
            select(WatchSyncOutbox).where(WatchSyncOutbox.id.in_(event_identifiers))
        ).all()
        for row in rows:
            if expected_timestamps is not None:
                expected_created_at = expected_timestamps.get(row.id)
                if (
                    expected_created_at is not None
                    and row.created_at > expected_created_at
                ):
                    continue
            next_attempt = row.attempts + 1
            base_delay = min(MAX_BACKOFF_SECONDS, float(2 ** min(next_attempt, 8)))
            jitter = random.uniform(0.0, min(5.0, base_delay * 0.25))
            row.attempts = next_attempt
            row.next_retry_at = current_time + base_delay + jitter
            row.last_error = truncated_error
            updated_count += 1
        session.commit()
    return updated_count
