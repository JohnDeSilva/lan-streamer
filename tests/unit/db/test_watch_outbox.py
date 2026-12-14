"""Unit tests for the persistent watch-sync outbox table, migration, and service."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from lan_streamer.db.models import Base
from lan_streamer.db.watch_outbox import (
    enqueue_watch_sync_events,
    get_due_watch_sync_events,
    get_pending_watch_sync_snapshot,
    list_due_agent_urls,
    mark_watch_sync_events_failed,
    mark_watch_sync_events_succeeded,
)
from lan_streamer.services.scan_agent_client import ScanAgentConnectionError
from lan_streamer.services.watch_outbox_service import WatchSyncOutboxService

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def _build_session_factory(database_path: Path) -> Any:
    engine = create_engine(f"sqlite:///{database_path}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def _session_scope() -> Generator[Any]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    return _session_scope


def test_watch_sync_outbox_migration_upgrade_and_downgrade(tmp_path: Path) -> None:
    database_path = tmp_path / "migration_test.db"
    alembic_configuration = Config("alembic.ini")
    alembic_configuration.set_main_option(
        "sqlalchemy.url", f"sqlite:///{database_path}"
    )

    command.upgrade(alembic_configuration, "75eb11852329")
    engine = create_engine(f"sqlite:///{database_path}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO scanned_directories (path, last_scanned_mtime) "
                "VALUES ('/media/tv', 1234.5)"
            )
        )

    command.upgrade(alembic_configuration, "07b371bb950f")
    inspector = inspect(engine)
    assert "watch_sync_outbox" in inspector.get_table_names()
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT path, last_scanned_mtime FROM scanned_directories")
        ).first()
        assert row == ("/media/tv", 1234.5)

    command.downgrade(alembic_configuration, "75eb11852329")
    inspector_after_downgrade = inspect(engine)
    assert "watch_sync_outbox" not in inspector_after_downgrade.get_table_names()


def test_outbox_coalesces_by_agent_and_path(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox.db")
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e01.mkv",
                "local_path": "/Volumes/tv/show/s01e01.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            },
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e01.mkv",
                "event": "unwatched",
                "watched": False,
                "position_seconds": 0.0,
                "created_at": 105.0,
            },
            # Stale event with older timestamp must not overwrite 105.0
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e01.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 90.0,
            },
        ],
        session_factory=session_factory,
    )

    due = get_due_watch_sync_events(
        "http://example.invalid:8080", now=200.0, session_factory=session_factory
    )
    assert len(due) == 1
    assert due[0]["event"] == "unwatched"
    assert due[0]["watched"] is False
    assert due[0]["local_path"] == "/Volumes/tv/show/s01e01.mkv"


def test_outbox_stop_preserves_unsent_watched_flag(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox_stop.db")
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e02.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            },
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e02.mkv",
                "event": "stop",
                "watched": None,
                "position_seconds": 42.0,
                "created_at": 102.0,
            },
        ],
        session_factory=session_factory,
    )

    due = get_due_watch_sync_events(
        "http://example.invalid:8080", now=200.0, session_factory=session_factory
    )
    assert len(due) == 1
    assert due[0]["event"] == "complete"
    assert due[0]["watched"] is True
    assert due[0]["position_seconds"] == 42.0


def test_outbox_out_of_order_complete_after_stop_preserves_watched(
    tmp_path: Path,
) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox_ooo_complete.db")
    # Simulate 'stop' (position=0, watched=None) winning the executor race
    # against 'complete' (watched=True, slightly earlier timestamp).
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e02.mkv",
                "event": "stop",
                "watched": None,
                "position_seconds": 0.0,
                "created_at": 102.0,
            },
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e02.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            },
        ],
        session_factory=session_factory,
    )

    due = get_due_watch_sync_events(
        "http://example.invalid:8080",
        now=9999999999.0,
        session_factory=session_factory,
    )
    assert len(due) == 1
    assert due[0]["event"] == "complete"
    assert due[0]["watched"] is True
    assert due[0]["position_seconds"] == 0.0

    # If the 'stop' request was already in flight with expected_timestamps={id: 102.0},
    # marking it succeeded must NOT delete the newly merged 'complete' row.
    row_identifier = due[0]["id"]
    deleted = mark_watch_sync_events_succeeded(
        [row_identifier],
        expected_timestamps={row_identifier: 102.0},
        session_factory=session_factory,
    )
    assert deleted == 0
    remaining = get_pending_watch_sync_snapshot(session_factory=session_factory)
    assert len(remaining) == 1
    assert remaining[0]["event"] == "complete"
    assert remaining[0]["watched"] is True


def test_outbox_midflight_supersede_prevents_deletion(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox_midflight.db")
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e03.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            }
        ],
        session_factory=session_factory,
    )
    due = get_due_watch_sync_events(
        "http://example.invalid:8080", now=200.0, session_factory=session_factory
    )
    row_identifier = due[0]["id"]

    # Simulate user toggling unwatched while the first HTTP request is in flight.
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e03.mkv",
                "event": "unwatched",
                "watched": False,
                "created_at": 110.0,
            }
        ],
        session_factory=session_factory,
    )

    deleted = mark_watch_sync_events_succeeded(
        [row_identifier],
        expected_timestamps={row_identifier: 100.0},
        session_factory=session_factory,
    )
    assert deleted == 0
    remaining = get_pending_watch_sync_snapshot(session_factory=session_factory)
    assert len(remaining) == 1
    assert remaining[0]["watched"] is False


def test_outbox_service_retries_with_backoff_then_succeeds(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox_service.db")
    service = WatchSyncOutboxService(session_factory=session_factory)
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/tv/show/s01e04.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            }
        ],
        session_factory=session_factory,
    )

    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event",
        side_effect=ScanAgentConnectionError("offline"),
    ):
        failed_summary = service.drain_all_due(now=100.0)

    assert failed_summary == {"http://example.invalid:8080": {"sent": 0, "failed": 1}}
    assert list_due_agent_urls(now=101.0, session_factory=session_factory) == []

    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event",
        return_value={"status": "recorded", "matched": True},
    ) as mock_record:
        recovered_summary = service.drain_all_due(now=200.0)

    assert recovered_summary == {
        "http://example.invalid:8080": {"sent": 1, "failed": 0}
    }
    mock_record.assert_called_once()
    assert get_pending_watch_sync_snapshot(session_factory=session_factory) == []


def test_mark_watch_sync_events_failed_records_error_and_attempts(
    tmp_path: Path,
) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox_fail.db")
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "movie",
                "remote_path": "/movies/Film.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 50.0,
            }
        ],
        session_factory=session_factory,
    )
    due = get_due_watch_sync_events(
        "http://example.invalid:8080", now=60.0, session_factory=session_factory
    )
    updated = mark_watch_sync_events_failed(
        [due[0]["id"]],
        "connection timed out",
        now=60.0,
        session_factory=session_factory,
    )
    assert updated == 1
    snapshot = get_pending_watch_sync_snapshot(session_factory=session_factory)
    assert snapshot[0]["attempts"] == 1
    assert snapshot[0]["last_error"] == "connection timed out"
    assert snapshot[0]["next_retry_at"] >= 62.0


def test_enqueue_watch_sync_events_coalesces_duplicates_within_same_batch(
    tmp_path: Path,
) -> None:
    session_factory = _build_session_factory(tmp_path / "outbox_dup_batch.db")
    enqueue_watch_sync_events(
        [
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/media/tv/South Park/Season 29/S29E04.mkv",
                "local_path": "/media/tv/South Park/Season 29/S29E04.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            },
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/media/tv/South Park/Season 29/S29E04.mkv",
                "local_path": "/media/tv/South Park/Season 29/S29E04.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            },
            {
                "agent_url": "http://example.invalid:8080",
                "media_type": "episode",
                "remote_path": "/media/tv/South Park/Season 29/S29E04.mkv",
                "local_path": "/media/tv/South Park/Season 29/S29E04.mkv",
                "event": "unwatched",
                "watched": False,
                "created_at": 105.0,
            },
        ],
        session_factory=session_factory,
    )
    due = get_due_watch_sync_events(
        "http://example.invalid:8080", now=200.0, session_factory=session_factory
    )
    assert len(due) == 1
    assert due[0]["event"] == "unwatched"
    assert due[0]["watched"] is False
    assert due[0]["created_at"] == 105.0


def test_watch_outbox_service_enqueue_and_trigger_and_drain(tmp_path: Path) -> None:
    from unittest.mock import patch

    from lan_streamer.services.watch_outbox_service import WatchSyncOutboxService

    session_factory = _build_session_factory(tmp_path / "outbox_service.db")
    service = WatchSyncOutboxService(session_factory=session_factory)

    # Empty events list is a no-op
    service.enqueue_and_drain([])

    with patch.object(service, "drain_all_due", return_value={}) as mock_drain:
        service.enqueue_and_drain(
            [
                {
                    "agent_url": "http://example.invalid:8080",
                    "media_type": "episode",
                    "remote_path": "/tv/Show/S01E01.mkv",
                    "event": "complete",
                    "watched": True,
                }
            ]
        )
        # Wait briefly for background thread to run
        import time

        deadline = time.monotonic() + 2.0
        while not mock_drain.called and time.monotonic() < deadline:
            time.sleep(0.02)
        assert mock_drain.called

        mock_drain.reset_mock()
        service.trigger_drain_all()
        deadline = time.monotonic() + 2.0
        while not mock_drain.called and time.monotonic() < deadline:
            time.sleep(0.02)
        assert mock_drain.called


def test_concurrent_enqueue_complete_and_stop_preserves_watched(
    tmp_path: Path,
) -> None:
    import concurrent.futures

    session_factory = _build_session_factory(tmp_path / "outbox_concurrent.db")
    for iteration in range(10):
        remote_path = f"/tv/Show/S01E{iteration:02d}.mkv"
        complete_event = {
            "agent_url": "http://example.invalid:8080",
            "media_type": "episode",
            "remote_path": remote_path,
            "event": "complete",
            "watched": True,
            "created_at": 100.0,
        }
        stop_event = {
            "agent_url": "http://example.invalid:8080",
            "media_type": "episode",
            "remote_path": remote_path,
            "event": "stop",
            "position_seconds": 0.0,
            "created_at": 100.01,
        }
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            future_complete = pool.submit(
                enqueue_watch_sync_events,
                [complete_event],
                session_factory=session_factory,
            )
            future_stop = pool.submit(
                enqueue_watch_sync_events,
                [stop_event],
                session_factory=session_factory,
            )
            future_complete.result()
            future_stop.result()

    due = get_due_watch_sync_events(
        "http://example.invalid:8080",
        now=9999999999.0,
        session_factory=session_factory,
    )
    assert len(due) == 10
    assert all(row["event"] == "complete" and row["watched"] is True for row in due)
