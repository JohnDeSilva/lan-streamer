"""Integration tests exercising desktop <-> remote scan-agent interactions."""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import time
import types
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from scan_agent.db.connection import (
    create_engine_for_database,
    init_database,
)
from scan_agent.db.connection import (
    get_session as agent_get_session,
)
from scan_agent.db.models import Series, WatchEvent

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator
    from pathlib import Path

    from fastapi import FastAPI

    from scan_agent.config import AgentConfig

AGENT_URL = "http://example.invalid:8000"


@pytest.fixture(autouse=True)
def _stub_desktop_optional_deps() -> Iterator[None]:
    """Temporarily stub desktop-only packages when running inside the agent venv."""
    added_modules: list[str] = []
    if importlib.util.find_spec("PySide6") is None and "PySide6" not in sys.modules:
        pyside6 = types.ModuleType("PySide6")
        qtcore = types.ModuleType("PySide6.QtCore")

        class _DummyQObject:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

        class _DummySignal:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

        qtcore.QObject = _DummyQObject  # type: ignore[attr-defined]
        qtcore.Signal = _DummySignal  # type: ignore[attr-defined]
        qtcore.Slot = lambda *args, **kwargs: lambda fn: fn  # type: ignore[attr-defined]
        pyside6.QtCore = qtcore  # type: ignore[attr-defined]
        sys.modules["PySide6"] = pyside6
        sys.modules["PySide6.QtCore"] = qtcore
        added_modules.extend(["PySide6", "PySide6.QtCore"])

    if (
        importlib.util.find_spec("cryptography") is None
        and "cryptography" not in sys.modules
    ):
        cryptography = types.ModuleType("cryptography")
        fernet_mod = types.ModuleType("cryptography.fernet")

        class _DummyFernet:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

        fernet_mod.Fernet = _DummyFernet  # type: ignore[attr-defined]
        fernet_mod.InvalidToken = Exception  # type: ignore[attr-defined]
        cryptography.fernet = fernet_mod  # type: ignore[attr-defined]
        sys.modules["cryptography"] = cryptography
        sys.modules["cryptography.fernet"] = fernet_mod
        added_modules.extend(["cryptography", "cryptography.fernet"])

    try:
        yield
    finally:
        for module_name in list(sys.modules):
            if (
                module_name.startswith("lan_streamer.backend")
                or module_name in added_modules
            ):
                sys.modules.pop(module_name, None)


@pytest.fixture
def api_app(
    agent_config: AgentConfig,
    tmdb_mock: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[FastAPI]:
    """Build a FastAPI app bound to a fresh tmp database with TMDB mocked."""
    init_database(create_engine_for_database(agent_config.database_path))
    from tests.conftest import _install_and_patch_tmdb

    _install_and_patch_tmdb(agent_config, tmdb_mock, monkeypatch)
    from scan_agent.api.main import create_app

    application = create_app(agent_config=agent_config)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def api_client(api_app: FastAPI) -> Iterator[TestClient]:
    """Yield a TestClient wrapping the API app."""
    with TestClient(api_app) as client:
        yield client


def _wait_for_idle(app: FastAPI, timeout: float = 10.0) -> None:
    orchestrator = app.state.orchestrator
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if orchestrator.status()["running"] is None:
            return
        time.sleep(0.02)
    raise AssertionError("Scan did not finish within timeout")


def _build_desktop_session_factory(database_path: Path) -> Any:
    from lan_streamer.db.models import Base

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


@contextmanager
def _bridge_requests_to_test_client(api_client: TestClient) -> Generator[None]:
    """Route ``requests.get`` / ``requests.post`` calls for AGENT_URL to TestClient."""

    def _to_path(url: str) -> str:
        return url.removeprefix(AGENT_URL)

    def _fake_get(url: str, **kwargs: Any) -> Any:
        return api_client.get(
            _to_path(url),
            headers=kwargs.get("headers"),
            params=kwargs.get("params"),
        )

    def _fake_post(url: str, **kwargs: Any) -> Any:
        return api_client.post(
            _to_path(url),
            json=kwargs.get("json"),
            headers=kwargs.get("headers"),
        )

    with (
        patch("lan_streamer.services.scan_agent_client.requests.get", _fake_get),
        patch("lan_streamer.services.scan_agent_client.requests.post", _fake_post),
    ):
        yield


def _remote_tv_library_config(media_tree: Path) -> dict[str, Any]:
    shows_root = str((media_tree / "Shows").absolute())
    return {
        "type": "tv",
        "management_type": "remote",
        "agent_url": AGENT_URL,
        "remote_library_id": "tv",
        "mount_mappings": {shows_root: shows_root},
        "sources": [
            {
                "type": "agent",
                "agent_url": AGENT_URL,
                "source_id": "tv",
                "mount_mappings": {shows_root: shows_root},
            }
        ],
    }


def test_desktop_outbox_single_watch_persists_on_agent_and_syncs_back(
    api_app: FastAPI,
    api_client: TestClient,
    media_tree: Path,
    tmp_path: Path,
) -> None:
    """Single watch event drained via outbox updates the agent DB and round-trips on sync."""
    from lan_streamer.backend.remote_sync_worker import sync_remote_library_from_agent
    from lan_streamer.db.watch_outbox import (
        enqueue_watch_sync_events,
        get_pending_watch_sync_snapshot,
    )
    from lan_streamer.services.watch_outbox_service import WatchSyncOutboxService

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    episodes = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ]
    episode_path = episodes[0]["path"]

    desktop_sessions = _build_desktop_session_factory(tmp_path / "desktop.db")
    outbox_service = WatchSyncOutboxService(session_factory=desktop_sessions)
    enqueue_watch_sync_events(
        [
            {
                "agent_url": AGENT_URL,
                "media_type": "episode",
                "remote_path": episode_path,
                "local_path": episode_path,
                "event": "complete",
                "watched": True,
                "created_at": time.time(),
            }
        ],
        session_factory=desktop_sessions,
    )

    with _bridge_requests_to_test_client(api_client):
        summary = outbox_service.drain_all_due()
        sync_result = sync_remote_library_from_agent(
            "TV Shows",
            _remote_tv_library_config(media_tree),
            database=None,
        )

    assert summary == {AGENT_URL: {"sent": 1, "failed": 0}}
    assert get_pending_watch_sync_snapshot(session_factory=desktop_sessions) == []
    assert sync_result["success"] is True

    synced_episodes = sync_result["items_data"]["Test Show"]["seasons"]["Season 01"][
        "episodes"
    ]
    matched_episode = next(
        episode for episode in synced_episodes if episode["path"] == episode_path
    )
    assert matched_episode["watched"] is True


def test_desktop_outbox_coalesces_and_recovers_after_agent_outage(
    api_app: FastAPI,
    api_client: TestClient,
    media_tree: Path,
    tmp_path: Path,
) -> None:
    """Outbox coalesces rapid toggles, backs off while offline, and syncs batch on recovery."""
    from lan_streamer.backend.remote_sync_worker import sync_remote_library_from_agent
    from lan_streamer.db.watch_outbox import (
        enqueue_watch_sync_events,
        get_pending_watch_sync_snapshot,
        list_due_agent_urls,
    )
    from lan_streamer.services.scan_agent_client import (
        ScanAgentConnectionError,
        scan_agent_client,
    )
    from lan_streamer.services.watch_outbox_service import WatchSyncOutboxService

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    episodes = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ]
    first_path = episodes[0]["path"]
    second_path = episodes[1]["path"]

    desktop_sessions = _build_desktop_session_factory(tmp_path / "desktop_retry.db")
    outbox_service = WatchSyncOutboxService(session_factory=desktop_sessions)

    enqueue_watch_sync_events(
        [
            {
                "agent_url": AGENT_URL,
                "media_type": "episode",
                "remote_path": first_path,
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            },
            {
                "agent_url": AGENT_URL,
                "media_type": "episode",
                "remote_path": first_path,
                "event": "unwatched",
                "watched": False,
                "created_at": 105.0,
            },
            {
                "agent_url": AGENT_URL,
                "media_type": "episode",
                "remote_path": second_path,
                "event": "complete",
                "watched": True,
                "created_at": 106.0,
            },
        ],
        session_factory=desktop_sessions,
    )

    with patch.object(
        scan_agent_client,
        "sync_watch_events",
        side_effect=ScanAgentConnectionError("agent down"),
    ):
        failed_summary = outbox_service.drain_all_due(now=110.0)

    assert failed_summary == {AGENT_URL: {"sent": 0, "failed": 2}}
    assert list_due_agent_urls(now=111.0, session_factory=desktop_sessions) == []

    with _bridge_requests_to_test_client(api_client):
        recovered_summary = outbox_service.drain_all_due(now=200.0)
        sync_result = sync_remote_library_from_agent(
            "TV Shows",
            _remote_tv_library_config(media_tree),
            database=None,
        )

    assert recovered_summary == {AGENT_URL: {"sent": 2, "failed": 0}}
    assert get_pending_watch_sync_snapshot(session_factory=desktop_sessions) == []
    synced_episodes = sync_result["items_data"]["Test Show"]["seasons"]["Season 01"][
        "episodes"
    ]
    by_path = {episode["path"]: episode for episode in synced_episodes}
    assert by_path[first_path]["watched"] is False
    assert by_path[second_path]["watched"] is True


def test_remote_sync_preserves_pending_outbox_watch_state(
    api_app: FastAPI,
    api_client: TestClient,
    media_tree: Path,
    tmp_path: Path,
) -> None:
    """In-flight agent snapshot with watched=False must not clobber pending outbox watched=True."""
    from lan_streamer.backend.remote_sync_worker import sync_remote_library_from_agent
    from lan_streamer.db.watch_outbox import (
        enqueue_watch_sync_events,
        get_pending_watch_sync_snapshot,
    )

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    episodes = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ]
    episode_path = episodes[0]["path"]

    desktop_sessions = _build_desktop_session_factory(tmp_path / "desktop_overlay.db")
    enqueue_watch_sync_events(
        [
            {
                "agent_url": AGENT_URL,
                "media_type": "episode",
                "remote_path": episode_path,
                "local_path": episode_path,
                "event": "complete",
                "watched": True,
                "created_at": 500.0,
            }
        ],
        session_factory=desktop_sessions,
    )

    with (
        _bridge_requests_to_test_client(api_client),
        patch(
            "lan_streamer.db.watch_outbox.get_pending_watch_sync_snapshot",
            side_effect=lambda: get_pending_watch_sync_snapshot(
                session_factory=desktop_sessions
            ),
        ),
    ):
        sync_result = sync_remote_library_from_agent(
            "TV Shows",
            _remote_tv_library_config(media_tree),
            database=None,
        )

    synced_episodes = sync_result["items_data"]["Test Show"]["seasons"]["Season 01"][
        "episodes"
    ]
    matched = next(
        episode for episode in synced_episodes if episode["path"] == episode_path
    )
    assert matched["watched"] is True


def test_desktop_outbox_unmatched_path_logs_warning_without_agent_watch_row(
    api_app: FastAPI,
    api_client: TestClient,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unmatched path is reported by agent, logged by desktop, and writes no WatchEvent(media_id=0)."""
    from lan_streamer.db.watch_outbox import enqueue_watch_sync_events
    from lan_streamer.services.watch_outbox_service import WatchSyncOutboxService

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    desktop_sessions = _build_desktop_session_factory(tmp_path / "desktop_unmatched.db")
    outbox_service = WatchSyncOutboxService(session_factory=desktop_sessions)
    enqueue_watch_sync_events(
        [
            {
                "agent_url": AGENT_URL,
                "media_type": "episode",
                "remote_path": "/missing/show/S01E99.mkv",
                "event": "complete",
                "watched": True,
                "created_at": 100.0,
            }
        ],
        session_factory=desktop_sessions,
    )

    with (
        caplog.at_level(logging.WARNING),
        _bridge_requests_to_test_client(api_client),
    ):
        summary = outbox_service.drain_all_due()

    assert summary == {AGENT_URL: {"sent": 1, "failed": 0}}
    assert "could not match watch-sync path" in caplog.text
    with agent_get_session(api_app.state.engine) as agent_session:
        bogus_rows = agent_session.scalars(
            select(WatchEvent).where(WatchEvent.media_id == 0)
        ).all()
        assert bogus_rows == []


def test_agent_preserves_mtime_date_added_across_rescans_for_desktop_sync(
    api_app: FastAPI,
    api_client: TestClient,
    media_tree: Path,
) -> None:
    """Series.date_added uses file st_mtime and does not advance on subsequent rescans."""
    from lan_streamer.backend.remote_sync_worker import sync_remote_library_from_agent

    old_mtime = 1700000000.0
    season_directory = media_tree / "Shows" / "Test Show" / "Season 01"
    for media_file in season_directory.iterdir():
        os.utime(media_file, (old_mtime, old_mtime))

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    with agent_get_session(api_app.state.engine) as agent_session:
        series_row = agent_session.scalars(select(Series)).first()
        assert series_row is not None
        assert series_row.date_added == old_mtime

    api_client.post(
        "/api/v1/scan",
        json={"library_id": "tv", "pass_number": 1, "force_refresh": True},
    )
    _wait_for_idle(api_app)

    with _bridge_requests_to_test_client(api_client):
        sync_result = sync_remote_library_from_agent(
            "TV Shows",
            _remote_tv_library_config(media_tree),
            database=None,
        )

    assert sync_result["success"] is True
    assert sync_result["items_data"]["Test Show"]["metadata"]["date_added"] == old_mtime
