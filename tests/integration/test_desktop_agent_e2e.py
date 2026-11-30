"""End-to-end integration tests running a live remote scan-agent subprocess and desktop Controller."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import requests
from alembic import command
from alembic.config import Config

from lan_streamer.services.watch_outbox_service import watch_outbox_service
from lan_streamer.system.config import Config as DesktopConfig
from lan_streamer.ui_views.controller import Controller

if TYPE_CHECKING:
    from collections.abc import Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
AGENT_PYTHON = PROJECT_ROOT / "agent" / ".venv" / "bin" / "python"

pytestmark = [
    pytest.mark.skipif(
        not AGENT_PYTHON.exists(),
        reason="agent/.venv/bin/python is required for live remote agent subprocess tests",
    ),
    pytest.mark.timeout(20),
]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_agent_ready(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            response = requests.get(f"{base_url}/api/v1/health", timeout=1.0)
            if response.status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.1)
    raise AssertionError(f"Scan agent at {base_url} did not become ready in time")


def _wait_for_agent_scan_idle(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = requests.get(f"{base_url}/api/v1/scan/status", timeout=2.0)
        if response.status_code == 200 and response.json().get("running") is None:
            return
        time.sleep(0.05)
    raise AssertionError("Scan agent scan did not finish within timeout")


class _LiveAgentProcess:
    """Manages a live uvicorn scan-agent subprocess for E2E integration tests."""

    def __init__(self, tmp_path: Path, media_root: Path, port: int) -> None:
        self.tmp_path = tmp_path
        self.media_root = media_root
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.agent_home = tmp_path / "agent_home"
        self.agent_home.mkdir(parents=True, exist_ok=True)
        self.config_path = tmp_path / "agent_config.json"
        self.database_path = tmp_path / "agent.db"
        self.cache_dir = tmp_path / "agent_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = tmp_path / "agent.log"
        self._log_handle: Any = None
        self.process: subprocess.Popen[str] | None = None

        agent_config = {
            "host": "127.0.0.1",
            "port": port,
            "database_path": str(self.database_path),
            "cache_directory": str(self.cache_dir),
            "tmdb_api_key": "",
            "filesystem_watching_enabled": False,
            "scheduled_scan_enabled": False,
            "libraries": {
                "tv": {
                    "name": "TV Shows",
                    "media_type": "tv",
                    "root_path": str(media_root / "Shows"),
                    "root_paths": [str(media_root / "Shows")],
                    "enabled": True,
                }
            },
        }
        self.config_path.write_text(json.dumps(agent_config), encoding="utf-8")

    def start(self) -> None:
        env = dict(os.environ)
        env["HOME"] = str(self.agent_home)
        env["SCAN_AGENT_CONFIG"] = str(self.config_path)
        env["PYTHONPATH"] = f"{PROJECT_ROOT / 'src'}:{PROJECT_ROOT / 'agent' / 'src'}"
        env.pop("LAN_STREAMER_DB", None)
        self._log_handle = self.log_path.open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            [
                str(AGENT_PYTHON),
                "-m",
                "uvicorn",
                "scan_agent.api.main:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--timeout-graceful-shutdown",
                "1",
                "--log-level",
                "warning",
            ],
            cwd=str(PROJECT_ROOT / "agent"),
            env=env,
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            _wait_for_agent_ready(self.base_url)
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=3)
            self.process = None
        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None


@pytest.fixture
def e2e_media_tree(tmp_path: Path) -> Path:
    """Create a realistic temporary media tree with past file modification times."""
    media_root = tmp_path / "media"
    season_dir = media_root / "Shows" / "Yellowjackets" / "Season 01"
    season_dir.mkdir(parents=True)
    past_mtime = 1700000000.0
    for filename in ("Yellowjackets.S01E01.mkv", "Yellowjackets.S01E02.mkv"):
        file_path = season_dir / filename
        file_path.write_bytes(b"fake video payload")
        os.utime(file_path, (past_mtime, past_mtime))
    return media_root


@pytest.fixture
def live_agent(tmp_path: Path, e2e_media_tree: Path) -> Iterator[_LiveAgentProcess]:
    port = _find_free_port()
    agent = _LiveAgentProcess(tmp_path=tmp_path, media_root=e2e_media_tree, port=port)
    agent.start()
    try:
        yield agent
    finally:
        agent.stop()


@pytest.fixture
def desktop_controller(
    tmp_path: Path,
    live_agent: _LiveAgentProcess,
    e2e_media_tree: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Controller]:
    """Build a real desktop Controller wired to a fresh SQLite DB and the live agent."""
    desktop_home = tmp_path / "desktop_home"
    desktop_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(desktop_home))

    desktop_db_path = tmp_path / "desktop.db"
    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{desktop_db_path}")
    command.upgrade(alembic_cfg, "head")

    import lan_streamer.db as desktop_db
    import lan_streamer.db.connection as db_connection

    if getattr(desktop_db, "_engine", None) is not None:
        desktop_db._engine.dispose()
    desktop_db._engine = None
    desktop_db._SessionLocal = None
    monkeypatch.setenv("LAN_STREAMER_DB", str(desktop_db_path))
    monkeypatch.setattr(desktop_db, "DB_FILE", str(desktop_db_path))
    db_connection.init_db()

    shows_root = str((e2e_media_tree / "Shows").absolute())
    desktop_config = DesktopConfig()
    desktop_config.libraries = {
        "Remote TV": {
            "type": "tv",
            "management_type": "remote",
            "agent_url": live_agent.base_url,
            "remote_library_id": "tv",
            "mount_mappings": {shows_root: shows_root},
            "sources": [
                {
                    "type": "agent",
                    "agent_url": live_agent.base_url,
                    "source_id": "tv",
                    "mount_mappings": {shows_root: shows_root},
                }
            ],
        }
    }
    desktop_config.scan_agents = {live_agent.base_url: {"enabled": True}}
    monkeypatch.setattr(desktop_config, "load", lambda *args, **kwargs: None)

    controller = Controller(config=desktop_config, db=desktop_db)
    try:
        yield controller
    finally:
        controller.stop_agent_event_listeners()
        with contextlib.suppress(RuntimeError):
            controller.async_task_manager.stop_all()
        if getattr(desktop_db, "_engine", None) is not None:
            desktop_db._engine.dispose()
            desktop_db._engine = None
            desktop_db._SessionLocal = None


def _get_agent_episodes(base_url: str) -> list[dict[str, Any]]:
    response = requests.get(f"{base_url}/api/v1/library/series", timeout=5.0)
    assert response.status_code == 200
    series_list = response.json()
    assert len(series_list) == 1
    return list(series_list[0]["seasons"][0]["episodes"])


def test_e2e_scan_sync_and_watch_roundtrip(
    live_agent: _LiveAgentProcess,
    desktop_controller: Controller,
    qtbot: Any,
) -> None:
    """Full desktop Controller + live agent: scan, sync, mark watched/unwatched, and re-sync."""
    scan_response = requests.post(
        f"{live_agent.base_url}/api/v1/scan",
        json={"library_id": "tv", "pass_number": 1},
        timeout=5.0,
    )
    assert scan_response.status_code == 202
    _wait_for_agent_scan_idle(live_agent.base_url)

    desktop_controller.select_tab("Remote TV")
    qtbot.waitUntil(
        lambda: "Yellowjackets" in desktop_controller.cached_library_data,
        timeout=10000,
    )

    episodes = desktop_controller.cached_library_data["Yellowjackets"]["seasons"][
        "Season 01"
    ]["episodes"]
    episode_one_path = str(episodes[0]["path"])

    desktop_controller.mark_episode_watched(episode_one_path, True)

    def _agent_is_watched() -> bool:
        agent_episodes = _get_agent_episodes(live_agent.base_url)
        target = next(ep for ep in agent_episodes if ep["path"] == episode_one_path)
        return bool(target["watched"])

    qtbot.waitUntil(_agent_is_watched, timeout=10000)

    desktop_controller.mark_episode_watched(episode_one_path, False)

    def _agent_is_unwatched() -> bool:
        agent_episodes = _get_agent_episodes(live_agent.base_url)
        target = next(ep for ep in agent_episodes if ep["path"] == episode_one_path)
        return not bool(target["watched"])

    qtbot.waitUntil(_agent_is_unwatched, timeout=10000)

    desktop_controller.sync_remote_library("Remote TV", emit_signal=True)
    qtbot.waitUntil(
        lambda: not desktop_controller.worker_manager.remote_sync.is_running,
        timeout=10000,
    )
    reloaded_episodes = desktop_controller.cached_library_data["Yellowjackets"][
        "seasons"
    ]["Season 01"]["episodes"]
    reloaded_ep1 = next(
        ep for ep in reloaded_episodes if ep["path"] == episode_one_path
    )
    assert reloaded_ep1["watched"] is False


def test_e2e_agent_sse_watch_update_pushes_to_desktop_controller(
    live_agent: _LiveAgentProcess,
    desktop_controller: Controller,
    qtbot: Any,
) -> None:
    """Watch update posted to live agent propagates to desktop Controller via real SSE stream."""
    import asyncio

    from PySide6.QtWidgets import QApplication

    requests.post(
        f"{live_agent.base_url}/api/v1/scan",
        json={"library_id": "tv", "pass_number": 1},
        timeout=5.0,
    )
    _wait_for_agent_scan_idle(live_agent.base_url)

    desktop_controller.select_tab("Remote TV")
    qtbot.waitUntil(
        lambda: "Yellowjackets" in desktop_controller.cached_library_data,
        timeout=10000,
    )

    episodes = desktop_controller.cached_library_data["Yellowjackets"]["seasons"][
        "Season 01"
    ]["episodes"]
    episode_two_path = str(episodes[1]["path"])

    async def _exercise_sse() -> None:
        desktop_controller.start_agent_event_listeners()
        worker = desktop_controller.agent_event_listeners[live_agent.base_url]
        connected = {"value": False}
        worker.connection_status_changed.connect(
            lambda _url, status: connected.__setitem__("value", status)
        )

        deadline = time.monotonic() + 5.0
        while not connected["value"] and time.monotonic() < deadline:
            QApplication.processEvents()
            await asyncio.sleep(0.05)
        assert connected["value"] is True

        event_response = await asyncio.to_thread(
            requests.post,
            f"{live_agent.base_url}/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": episode_two_path,
                "event": "complete",
                "watched": True,
                "client_id": "agent-web-ui",
            },
            timeout=5.0,
        )
        assert event_response.status_code == 201

        wait_deadline = time.monotonic() + 5.0
        while time.monotonic() < wait_deadline:
            QApplication.processEvents()
            current_episodes = desktop_controller.cached_library_data["Yellowjackets"][
                "seasons"
            ]["Season 01"]["episodes"]
            target = next(
                ep for ep in current_episodes if ep["path"] == episode_two_path
            )
            if target.get("watched"):
                break
            await asyncio.sleep(0.05)

        desktop_controller.stop_agent_event_listeners()
        await asyncio.sleep(0.05)

    asyncio.run(_exercise_sse())

    current_episodes = desktop_controller.cached_library_data["Yellowjackets"][
        "seasons"
    ]["Season 01"]["episodes"]
    target = next(ep for ep in current_episodes if ep["path"] == episode_two_path)
    assert target.get("watched") is True


def test_e2e_outbox_recovers_when_agent_restarts(
    live_agent: _LiveAgentProcess,
    desktop_controller: Controller,
    qtbot: Any,
) -> None:
    """Watch update queued while agent is down is delivered after agent restarts."""
    requests.post(
        f"{live_agent.base_url}/api/v1/scan",
        json={"library_id": "tv", "pass_number": 1},
        timeout=5.0,
    )
    _wait_for_agent_scan_idle(live_agent.base_url)

    desktop_controller.select_tab("Remote TV")
    qtbot.waitUntil(
        lambda: "Yellowjackets" in desktop_controller.cached_library_data,
        timeout=10000,
    )
    episodes = desktop_controller.cached_library_data["Yellowjackets"]["seasons"][
        "Season 01"
    ]["episodes"]
    episode_one_path = str(episodes[0]["path"])

    # Simulate agent going offline before the user marks the episode watched.
    live_agent.stop()
    desktop_controller.mark_episode_watched(episode_one_path, True)
    time.sleep(0.3)

    # Restart the agent on the same port and database, then drain the outbox.
    live_agent.start()
    watch_outbox_service.drain_all_due(now=time.time() + 600.0)

    agent_episodes = _get_agent_episodes(live_agent.base_url)
    target = next(ep for ep in agent_episodes if ep["path"] == episode_one_path)
    assert target["watched"] is True


def test_e2e_date_added_mtime_preserved_across_rescan_and_sync(
    live_agent: _LiveAgentProcess,
    desktop_controller: Controller,
    qtbot: Any,
) -> None:
    """File st_mtime is preserved as date_added across forced agent rescans and desktop sync."""
    expected_mtime = 1700000000.0
    requests.post(
        f"{live_agent.base_url}/api/v1/scan",
        json={"library_id": "tv", "pass_number": 1},
        timeout=5.0,
    )
    _wait_for_agent_scan_idle(live_agent.base_url)

    desktop_controller.select_tab("Remote TV")
    qtbot.waitUntil(
        lambda: "Yellowjackets" in desktop_controller.cached_library_data,
        timeout=10000,
    )
    assert (
        desktop_controller.cached_library_data["Yellowjackets"]["metadata"][
            "date_added"
        ]
        == expected_mtime
    )

    requests.post(
        f"{live_agent.base_url}/api/v1/scan",
        json={"library_id": "tv", "pass_number": 1, "force_refresh": True},
        timeout=5.0,
    )
    _wait_for_agent_scan_idle(live_agent.base_url)

    desktop_controller.sync_remote_library("Remote TV", emit_signal=True)
    qtbot.waitUntil(
        lambda: not desktop_controller.worker_manager.remote_sync.is_running,
        timeout=10000,
    )
    assert (
        desktop_controller.cached_library_data["Yellowjackets"]["metadata"][
            "date_added"
        ]
        == expected_mtime
    )
