"""End-to-end REST API tests for the scan agent."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from scan_agent.db.connection import (
    create_engine_for_database,
    get_session,
    init_database,
)
from scan_agent.db.models import Library

if TYPE_CHECKING:
    from collections.abc import Iterator
    from unittest.mock import MagicMock

    from fastapi import FastAPI

    from scan_agent.config import AgentConfig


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


def _start_scan_and_wait(api_app: FastAPI, **payload: Any) -> None:
    """Start a scan and poll until the orchestrator reports idle."""
    orchestrator = api_app.state.orchestrator
    orchestrator.start_scan(**payload)
    _wait_for_idle(api_app)


def _wait_for_idle(api_app: FastAPI) -> None:
    """Poll the orchestrator until no scan is running."""
    orchestrator = api_app.state.orchestrator
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if orchestrator.status()["running"] is None:
            return
        time.sleep(0.05)
    raise AssertionError("Scan did not finish within timeout")


def test_health_reports_providers(api_client: TestClient) -> None:
    from scan_agent import __version__

    response = api_client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["tmdb_configured"] is True
    assert isinstance(body["libraries"], int)


def test_static_assets_send_no_cache_headers(api_client: TestClient) -> None:
    index_response = api_client.get("/")
    assert index_response.status_code == 200
    assert (
        index_response.headers.get("cache-control")
        == "no-store, no-cache, must-revalidate"
    )
    assert index_response.headers.get("pragma") == "no-cache"

    script_response = api_client.get("/static/app.js")
    assert script_response.status_code == 200
    assert (
        script_response.headers.get("cache-control")
        == "no-store, no-cache, must-revalidate"
    )
    assert script_response.headers.get("pragma") == "no-cache"


def test_config_get_masks_password(api_app: FastAPI, api_client: TestClient) -> None:
    api_app.state.agent_config.opensubtitles_password = "hunter2"
    body = api_client.get("/api/v1/config").json()
    assert body["opensubtitles_password"] == "*****"


def test_config_put_keeps_password_when_blank_or_masked(
    api_app: FastAPI, api_client: TestClient
) -> None:
    config = api_app.state.agent_config
    config.opensubtitles_password = "old-secret"
    for blank_value in ("", "*****"):
        response = api_client.put(
            "/api/v1/config", json={"opensubtitles_password": blank_value}
        )
        assert response.status_code == 200
        assert config.opensubtitles_password == "old-secret"
    response = api_client.put(
        "/api/v1/config", json={"opensubtitles_password": "new-secret"}
    )
    assert response.json()["opensubtitles_password"] == "*****"
    assert config.opensubtitles_password == "new-secret"


def test_config_put_clears_password_when_flag_set(
    api_app: FastAPI, api_client: TestClient
) -> None:
    config = api_app.state.agent_config
    config.opensubtitles_password = "existing-secret"
    response = api_client.put(
        "/api/v1/config", json={"clear_opensubtitles_password": True}
    )
    assert response.status_code == 200
    assert response.json()["opensubtitles_password"] == ""
    assert config.opensubtitles_password == ""


def test_config_put_updates_other_keys(api_client: TestClient) -> None:
    response = api_client.put(
        "/api/v1/config", json={"scan_concurrency": 4, "tmdb_api_key": "abc123"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["scan_concurrency"] == 4
    assert body["tmdb_api_key"] == "abc123"


def test_config_get_and_put_log_level(api_client: TestClient) -> None:
    initial_config = api_client.get("/api/v1/config").json()
    assert initial_config["log_level"] == "INFO"

    response = api_client.put("/api/v1/config", json={"log_level": "DEBUG"})
    assert response.status_code == 200
    assert response.json()["log_level"] == "DEBUG"

    updated_config = api_client.get("/api/v1/config").json()
    assert updated_config["log_level"] == "DEBUG"


def test_config_get_and_put_scheduled_scan_and_watcher(
    api_client: TestClient,
) -> None:
    initial_config = api_client.get("/api/v1/config").json()
    assert initial_config["scheduled_scan_enabled"] is True
    assert initial_config["scheduled_scan_interval_hours"] == 4
    assert initial_config["filesystem_watching_enabled"] is True
    assert initial_config["filesystem_watching_debounce_seconds"] == 30

    response = api_client.put(
        "/api/v1/config",
        json={
            "scheduled_scan_enabled": False,
            "scheduled_scan_interval_hours": 8,
            "filesystem_watching_enabled": False,
            "filesystem_watching_debounce_seconds": 45,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["scheduled_scan_enabled"] is False
    assert body["scheduled_scan_interval_hours"] == 8
    assert body["filesystem_watching_enabled"] is False
    assert body["filesystem_watching_debounce_seconds"] == 45

    updated_config = api_client.get("/api/v1/config").json()
    assert updated_config["scheduled_scan_enabled"] is False
    assert updated_config["scheduled_scan_interval_hours"] == 8
    assert updated_config["filesystem_watching_enabled"] is False
    assert updated_config["filesystem_watching_debounce_seconds"] == 45


def test_libraries_crud(api_client: TestClient) -> None:
    listing = api_client.get("/api/v1/libraries").json()
    assert {entry["id"] for entry in listing} == {"tv", "movie"}

    created = api_client.post(
        "/api/v1/libraries",
        json={
            "name": "Anime",
            "media_type": "anime",
            "root_path": "/srv/anime",
            "enabled": True,
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["id"] == "anime"
    assert body["media_type"] == "anime"
    assert body["counts"]["series"] == 0

    patched = api_client.patch(
        "/api/v1/libraries/anime", json={"root_path": "/srv/renamed-anime"}
    )
    assert patched.status_code == 200
    assert patched.json()["root_path"] == "/srv/renamed-anime"

    response = api_client.delete("/api/v1/libraries/anime")
    assert response.status_code == 204
    detail = api_client.patch("/api/v1/libraries/anime", json={"name": "gone"})
    assert detail.status_code == 404


def test_sources_crud(api_client: TestClient) -> None:
    listing = api_client.get("/api/v1/sources").json()
    assert {entry["id"] for entry in listing} == {"tv", "movie"}

    created = api_client.post(
        "/api/v1/sources",
        json={
            "name": "Anime Source",
            "media_type": "anime",
            "root_path": "/srv/anime",
            "enabled": True,
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["id"] == "anime_source"
    assert body["media_type"] == "anime"
    assert body["counts"]["series"] == 0

    patched = api_client.patch(
        "/api/v1/sources/anime_source", json={"root_path": "/srv/renamed-anime"}
    )
    assert patched.status_code == 200
    assert patched.json()["root_path"] == "/srv/renamed-anime"

    items_response = api_client.get("/api/v1/sources/anime_source/items")
    assert items_response.status_code == 200
    assert items_response.json() == {}

    response = api_client.delete("/api/v1/sources/anime_source")
    assert response.status_code == 204
    detail = api_client.patch("/api/v1/sources/anime_source", json={"name": "gone"})
    assert detail.status_code == 404


def test_scan_unknown_library_returns_404(
    api_client: TestClient, api_app: FastAPI
) -> None:
    response = api_client.post("/api/v1/scan", json={"library_id": "does-not-exist"})
    assert response.status_code == 404


def test_scan_with_source_id(api_client: TestClient, api_app: FastAPI) -> None:
    response = api_client.post("/api/v1/scan", json={"source_id": "does-not-exist"})
    assert response.status_code == 404


def test_scan_conflict_when_already_running(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_app.state.orchestrator._running_job_id = 999
    response = api_client.post("/api/v1/scan", json={"library_id": "tv"})
    assert response.status_code == 409


def test_scan_cancel_returns_accepted(api_app: FastAPI, api_client: TestClient) -> None:
    response = api_client.post("/api/v1/scan/cancel")
    assert response.status_code == 202
    assert response.json()["status"] == "cancellation_requested"


def test_scan_jobs_and_browse_after_scan(
    api_app: FastAPI, api_client: TestClient
) -> None:
    job_id = api_client.post(
        "/api/v1/scan", json={"library_id": "tv", "pass_number": 1}
    ).json()["job"]["id"]
    _wait_for_idle(api_app)

    jobs = api_client.get("/api/v1/scan/jobs").json()
    assert len(jobs) == 1
    assert jobs[0]["id"] == job_id

    series = api_client.get("/api/v1/library/series").json()
    assert len(series) == 1
    assert series[0]["folder_name"] == "Test Show"

    tv_series = api_client.get(
        "/api/v1/library/series", params={"library_type": "tv"}
    ).json()
    assert len(tv_series) == 1
    assert tv_series[0]["folder_name"] == "Test Show"

    anime_series = api_client.get(
        "/api/v1/library/series", params={"library_type": "anime"}
    ).json()
    assert len(anime_series) == 0

    series_identifier = series[0]["id"]
    detail = api_client.get(f"/api/v1/library/series/{series_identifier}").json()
    assert len(detail["seasons"]) == 1

    episodes = detail["seasons"][0]["episodes"]
    assert len(episodes) == 2
    assert len(episodes[0]["versions"]) == 2

    flattened = api_client.get(
        f"/api/v1/library/series/{series_identifier}/episodes"
    ).json()
    assert len(flattened) == 2
    assert flattened[0]["season_number"] == 1
    assert len(flattened[0]["versions"]) == 2


def test_browse_series_excludes_folders_with_no_episode_files(
    api_app: FastAPI, api_client: TestClient, agent_config: AgentConfig
) -> None:
    from pathlib import Path

    tv_root_path = Path(agent_config.libraries["tv"]["root_path"])
    empty_show_folder = tv_root_path / "Empty Show Folder"
    empty_show_folder.mkdir(parents=True)
    empty_season_folder = tv_root_path / "Empty Season Show" / "Season 01"
    empty_season_folder.mkdir(parents=True)

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    series_items = api_client.get("/api/v1/library/series").json()
    folder_names = [series_item["folder_name"] for series_item in series_items]
    assert "Test Show" in folder_names
    assert "Empty Show Folder" not in folder_names
    assert "Empty Season Show" not in folder_names
    assert len(series_items) == 1


def test_browse_library_id_filtering(api_app: FastAPI, api_client: TestClient) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    api_client.post("/api/v1/scan", json={"library_id": "movie", "pass_number": 1})
    _wait_for_idle(api_app)

    # Filter series by config key "tv"
    series_results = api_client.get(
        "/api/v1/library/series", params={"library_id": "tv"}
    ).json()
    assert len(series_results) == 1
    assert series_results[0]["name"] == "Test Show"

    # Filter series by non-matching library_id (e.g. "movie")
    empty_series_results = api_client.get(
        "/api/v1/library/series", params={"library_id": "movie"}
    ).json()
    assert len(empty_series_results) == 0

    # Filter movies by config key "movie"
    movie_results = api_client.get(
        "/api/v1/library/movies", params={"library_id": "movie"}
    ).json()
    assert len(movie_results) == 1
    assert movie_results[0]["name"] == "Some Movie (2020)"

    # Filter movies by non-matching library_id (e.g. "tv")
    empty_movie_results = api_client.get(
        "/api/v1/library/movies", params={"library_id": "tv"}
    ).json()
    assert len(empty_movie_results) == 0

    # Filter episodes by config key "tv"
    episode_results = api_client.get(
        "/api/v1/library/episodes", params={"library_id": "tv"}
    ).json()
    assert len(episode_results) >= 2

    # Filter episodes by non-matching library_id (e.g. "movie")
    empty_episode_results = api_client.get(
        "/api/v1/library/episodes", params={"library_id": "movie"}
    ).json()
    assert len(empty_episode_results) == 0


def test_browse_episodes_filter_and_scan_logs(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    all_episodes = api_client.get("/api/v1/library/episodes").json()
    assert len(all_episodes) == 2
    assert all_episodes[0]["series_name"] == "Test Show"

    tv_episodes = api_client.get(
        "/api/v1/library/episodes", params={"library_type": "tv"}
    ).json()
    assert len(tv_episodes) == 2

    anime_episodes = api_client.get(
        "/api/v1/library/episodes", params={"library_type": "anime"}
    ).json()
    assert len(anime_episodes) == 0

    query_episodes = api_client.get(
        "/api/v1/library/episodes", params={"query": "S01E01"}
    ).json()
    assert len(query_episodes) == 1
    assert query_episodes[0]["episode_number"] == 1

    unwatched_episodes = api_client.get(
        "/api/v1/library/episodes", params={"watched": False}
    ).json()
    assert len(unwatched_episodes) == 2

    broker = api_app.state.progress_broker
    broker.publish_log("Test runner log message", level="INFO")

    logs = api_client.get("/api/v1/scan/logs").json()
    assert len(logs) >= 1
    assert any("Test runner log message" in log["message"] for log in logs)


def test_scan_logs_level_filtering(api_app: FastAPI, api_client: TestClient) -> None:
    broker = api_app.state.progress_broker
    broker.publish_log("Debug detail line", level="DEBUG")
    broker.publish_log("Standard info line", level="INFO")
    broker.publish_log("Warning notice line", level="WARNING")
    broker.publish_log("Error critical failure line", level="ERROR")

    all_logs = api_client.get("/api/v1/scan/logs", params={"level": "ALL"}).json()
    all_messages = [log["message"] for log in all_logs]
    assert "Debug detail line" in all_messages
    assert "Standard info line" in all_messages
    assert "Warning notice line" in all_messages
    assert "Error critical failure line" in all_messages

    debug_logs = api_client.get("/api/v1/scan/logs", params={"level": "DEBUG"}).json()
    debug_messages = [log["message"] for log in debug_logs]
    assert "Debug detail line" in debug_messages
    assert "Standard info line" in debug_messages

    info_logs = api_client.get("/api/v1/scan/logs", params={"level": "INFO"}).json()
    info_messages = [log["message"] for log in info_logs]
    assert "Debug detail line" not in info_messages
    assert "Standard info line" in info_messages
    assert "Warning notice line" in info_messages
    assert "Error critical failure line" in info_messages

    warning_logs = api_client.get(
        "/api/v1/scan/logs", params={"level": "WARNING"}
    ).json()
    warning_messages = [log["message"] for log in warning_logs]
    assert "Debug detail line" not in warning_messages
    assert "Standard info line" not in warning_messages
    assert "Warning notice line" in warning_messages
    assert "Error critical failure line" in warning_messages

    error_logs = api_client.get("/api/v1/scan/logs", params={"level": "ERROR"}).json()
    error_messages = [log["message"] for log in error_logs]
    assert "Debug detail line" not in error_messages
    assert "Standard info line" not in error_messages
    assert "Warning notice line" not in error_messages
    assert "Error critical failure line" in error_messages


def test_library_items_export_endpoint(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    items_response = api_client.get("/api/v1/libraries/tv/items")
    assert items_response.status_code == 200
    items = items_response.json()
    assert "Test Show" in items
    assert "seasons" in items["Test Show"]

    not_found = api_client.get("/api/v1/libraries/nonexistent_lib/items")
    assert not_found.status_code == 404


def test_http_request_logging_middleware(
    api_app: FastAPI, api_client: TestClient
) -> None:
    health_response = api_client.get(
        "/api/v1/health", headers={"X-Forwarded-Proto": "https"}
    )
    assert health_response.status_code == 200

    logs = api_client.get("/api/v1/scan/logs", params={"level": "ALL"}).json()
    log_messages = [log["message"] for log in logs]
    assert any("GET /api/v1/health HTTPS" in message for message in log_messages)


def test_desktop_sync_library_items_emits_log(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    items_response = api_client.get("/api/v1/libraries/tv/items")
    assert items_response.status_code == 200

    logs = api_client.get("/api/v1/scan/logs", params={"level": "INFO"}).json()
    log_messages = [log["message"] for log in logs]
    assert any(
        "Desktop sync" in message and "tv" in message for message in log_messages
    )


def test_logger_forwards_to_broker_outside_scan(
    api_app: FastAPI, api_client: TestClient
) -> None:
    import logging

    agent_logger = logging.getLogger("scan_agent.test")
    agent_logger.info("Out of band agent event message")

    logs = api_client.get("/api/v1/scan/logs", params={"level": "INFO"}).json()
    log_messages = [log["message"] for log in logs]
    assert any("Out of band agent event message" in message for message in log_messages)

    # Configured but unscanned library should return empty dict rather than 404
    empty_response = api_client.get("/api/v1/libraries/movie/items")
    assert empty_response.status_code == 200
    assert empty_response.json() == {}


def test_browse_movies_and_query_filter(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "movie", "pass_number": 1})
    _wait_for_idle(api_app)

    movies = api_client.get("/api/v1/library/movies").json()
    assert len(movies) == 1
    assert movies[0]["folder_name"] == "Some Movie (2020)"

    movies_identifier = movies[0]["id"]
    detail = api_client.get(f"/api/v1/library/movie/{movies_identifier}").json()
    assert len(detail["versions"]) == 1
    detail_plural = api_client.get(f"/api/v1/library/movies/{movies_identifier}").json()
    assert len(detail_plural["versions"]) == 1

    filtered = api_client.get(
        "/api/v1/library/movies", params={"query": "Some Movie"}
    ).json()
    assert len(filtered) == 1
    filtered = api_client.get("/api/v1/library/movies", params={"query": "Nope"}).json()
    assert filtered == []


def test_watch_state_and_events(api_app: FastAPI, api_client: TestClient) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episode_identifier = api_client.get("/api/v1/library/series").json()[0]["seasons"][
        0
    ]["episodes"][0]["id"]

    created = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "media_id": episode_identifier,
            "event": "complete",
            "position_seconds": 1234.5,
        },
    )
    assert created.status_code == 201
    assert created.json()["event"] == "complete"

    state = api_client.get(f"/api/v1/watch/episode/{episode_identifier}/state").json()
    assert state["watched"] is True
    assert state["position_seconds"] == 1234.5

    events = api_client.get(f"/api/v1/watch/episode/{episode_identifier}/events").json()
    assert events[0]["event"] == "complete"


def test_watch_event_updates_movie_watched_flag(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "movie", "pass_number": 1})
    _wait_for_idle(api_app)
    movie_identifier = api_client.get("/api/v1/library/movies").json()[0]["id"]
    created = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "movie",
            "media_id": movie_identifier,
            "event": "complete",
        },
    )
    assert created.status_code == 201
    state = api_client.get(f"/api/v1/watch/movie/{movie_identifier}/state").json()
    assert state["watched"] is True


def test_watch_event_by_path_and_unwatched(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episode = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ][0]
    episode_path = episode["path"]
    episode_identifier = episode["id"]

    # Mark watched via path
    created = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "path": episode_path,
            "event": "complete",
            "watched": True,
        },
    )
    assert created.status_code == 201
    state = api_client.get(f"/api/v1/watch/episode/{episode_identifier}/state").json()
    assert state["watched"] is True

    # Mark unwatched via path
    unwatched_response = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "path": episode_path,
            "event": "unwatched",
            "watched": False,
        },
    )
    assert unwatched_response.status_code == 201
    state_after = api_client.get(
        f"/api/v1/watch/episode/{episode_identifier}/state"
    ).json()
    assert state_after["watched"] is False


def test_watch_events_bulk_sync(api_app: FastAPI, api_client: TestClient) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episodes = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ]
    episode_path = episodes[0]["path"]
    episode_id = episodes[0]["id"]

    sync_response = api_client.post(
        "/api/v1/watch/sync",
        json=[
            {
                "media_type": "episode",
                "path": episode_path,
                "event": "complete",
                "watched": True,
                "position_seconds": 500.0,
            }
        ],
    )
    assert sync_response.status_code == 200
    assert sync_response.json()["updated_count"] == 1
    assert sync_response.json()["unmatched_paths"] == []
    state = api_client.get(f"/api/v1/watch/episode/{episode_id}/state").json()
    assert state["watched"] is True
    assert state["position_seconds"] == 500.0


def test_watch_event_and_sync_report_unmatched_paths_without_publishing(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    published_events: list[tuple[str, dict[str, Any]]] = []
    original_publish = api_app.state.progress_broker.publish

    def capture_publish(event_name: str, data: dict[str, Any]) -> None:
        published_events.append((event_name, data))
        original_publish(event_name, data)

    api_app.state.progress_broker.publish = capture_publish  # type: ignore[method-assign]
    try:
        single_response = api_client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/nonexistent/path/episode.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert single_response.status_code == 201
        assert single_response.json()["matched"] is False
        assert single_response.json()["media_id"] == 0

        sync_response = api_client.post(
            "/api/v1/watch/sync",
            json=[
                {
                    "media_type": "episode",
                    "path": "/nonexistent/path/episode.mkv",
                    "event": "complete",
                    "watched": True,
                }
            ],
        )
        assert sync_response.status_code == 200
        assert sync_response.json()["updated_count"] == 0
        assert sync_response.json()["unmatched_paths"] == [
            "/nonexistent/path/episode.mkv"
        ]
        assert not [event for event in published_events if event[0] == "watch.updated"]
    finally:
        api_app.state.progress_broker.publish = original_publish  # type: ignore[method-assign]


def test_watch_event_publishes_sse_after_database_commit(
    api_app: FastAPI, api_client: TestClient
) -> None:
    from scan_agent.db.connection import get_session
    from scan_agent.db.repository import get_watch_state

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episode = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ][0]
    episode_id = episode["id"]
    observed_watched_on_publish: list[bool] = []
    original_publish = api_app.state.progress_broker.publish

    def verify_committed_publish(event_name: str, data: dict[str, Any]) -> None:
        if event_name == "watch.updated":
            with get_session(api_app.state.engine) as check_session:
                observed_watched_on_publish.append(
                    bool(
                        get_watch_state(check_session, "episode", episode_id)["watched"]
                    )
                )
        original_publish(event_name, data)

    api_app.state.progress_broker.publish = verify_committed_publish  # type: ignore[method-assign]
    try:
        response = api_client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "media_id": episode_id,
                "event": "complete",
                "watched": True,
            },
        )
        assert response.status_code == 201
        assert observed_watched_on_publish == [True]
    finally:
        api_app.state.progress_broker.publish = original_publish  # type: ignore[method-assign]


def test_watch_event_clears_resume_position_on_unwatched_and_complete(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episode = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ][0]
    episode_path = episode["path"]
    episode_identifier = episode["id"]

    # Set position to 500.0
    api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "path": episode_path,
            "event": "stop",
            "position_seconds": 500.0,
        },
    )
    state = api_client.get(f"/api/v1/watch/episode/{episode_identifier}/state").json()
    assert state["position_seconds"] == 500.0

    # Mark unwatched without position_seconds -> resets position to 0.0
    unwatched_response = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "path": episode_path,
            "event": "unwatched",
            "watched": False,
        },
    )
    assert unwatched_response.status_code == 201
    assert unwatched_response.json()["position_seconds"] == 0.0

    state_unwatched = api_client.get(
        f"/api/v1/watch/episode/{episode_identifier}/state"
    ).json()
    assert state_unwatched["watched"] is False
    assert state_unwatched["position_seconds"] == 0.0

    # Set position to 300.0
    api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "path": episode_path,
            "event": "stop",
            "position_seconds": 300.0,
        },
    )

    # Mark complete without position_seconds -> resets position to 0.0
    complete_response = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "path": episode_path,
            "event": "complete",
            "watched": True,
        },
    )
    assert complete_response.status_code == 201
    assert complete_response.json()["position_seconds"] == 0.0

    state_complete = api_client.get(
        f"/api/v1/watch/episode/{episode_identifier}/state"
    ).json()
    assert state_complete["watched"] is True
    assert state_complete["position_seconds"] == 0.0


def test_watch_event_marks_season_watched_and_unwatched(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_list = api_client.get("/api/v1/library/series").json()
    assert len(series_list) > 0
    first_series = series_list[0]
    first_season = first_series["seasons"][0]
    season_identifier = first_season["id"]
    season_episodes = first_season["episodes"]
    assert len(season_episodes) > 0

    # Mark season watched
    response_watched = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "season",
            "media_id": season_identifier,
            "event": "complete",
            "watched": True,
        },
    )
    assert response_watched.status_code == 201
    assert response_watched.json()["watched"] is True

    # Check season state
    season_state = api_client.get(
        f"/api/v1/watch/season/{season_identifier}/state"
    ).json()
    assert season_state["watched"] is True

    # Verify all episodes of that season are marked watched
    series_detail = api_client.get(
        f"/api/v1/library/series/{first_series['id']}"
    ).json()
    matching_season = next(
        season
        for season in series_detail["seasons"]
        if season["id"] == season_identifier
    )
    assert matching_season["watched_episode_count"] == len(season_episodes)
    for episode_item in matching_season["episodes"]:
        assert episode_item["watched"] is True

    # Mark season unwatched
    response_unwatched = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "season",
            "media_id": season_identifier,
            "event": "unwatched",
            "watched": False,
        },
    )
    assert response_unwatched.status_code == 201
    assert response_unwatched.json()["watched"] is False

    # Check season state again
    season_state_after = api_client.get(
        f"/api/v1/watch/season/{season_identifier}/state"
    ).json()
    assert season_state_after["watched"] is False

    series_detail_after = api_client.get(
        f"/api/v1/library/series/{first_series['id']}"
    ).json()
    matching_season_after = next(
        season
        for season in series_detail_after["seasons"]
        if season["id"] == season_identifier
    )
    assert matching_season_after["watched_episode_count"] == 0
    for episode_item in matching_season_after["episodes"]:
        assert episode_item["watched"] is False


def test_watch_event_marks_series_watched_and_unwatched(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_list = api_client.get("/api/v1/library/series").json()
    assert len(series_list) > 0
    first_series = series_list[0]
    series_identifier = first_series["id"]

    # Mark series watched
    response_watched = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "series",
            "media_id": series_identifier,
            "event": "complete",
            "watched": True,
        },
    )
    assert response_watched.status_code == 201
    assert response_watched.json()["watched"] is True

    # Check series watch state
    series_state = api_client.get(
        f"/api/v1/watch/series/{series_identifier}/state"
    ).json()
    assert series_state["watched"] is True

    # Verify series detail has all episodes and seasons watched
    series_detail = api_client.get(f"/api/v1/library/series/{series_identifier}").json()
    for season in series_detail["seasons"]:
        assert season["watched_episode_count"] == len(season["episodes"])
        for episode in season["episodes"]:
            assert episode["watched"] is True

    # Mark series unwatched
    response_unwatched = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "series",
            "media_id": series_identifier,
            "event": "unwatched",
            "watched": False,
        },
    )
    assert response_unwatched.status_code == 201
    assert response_unwatched.json()["watched"] is False

    series_state_after = api_client.get(
        f"/api/v1/watch/series/{series_identifier}/state"
    ).json()
    assert series_state_after["watched"] is False

    series_detail_after = api_client.get(
        f"/api/v1/library/series/{series_identifier}"
    ).json()
    assert series_detail_after["watched_count"] == 0
    for season in series_detail_after["seasons"]:
        assert season["watched_episode_count"] == 0
        for episode in season["episodes"]:
            assert episode["watched"] is False


def test_metadata_search_and_match(api_client: TestClient) -> None:
    response = api_client.get(
        "/api/v1/services/metadata/search",
        params={"type": "series", "query": "Test"},
    )
    assert response.status_code == 200
    matches = response.json()["matches"]
    assert matches[0]["name"] == "Test Show"

    # Also test media_type param and "tv" alias normalization
    response_tv = api_client.get(
        "/api/v1/services/metadata/search",
        params={"media_type": "tv", "query": "Test"},
    )
    assert response_tv.status_code == 200
    assert response_tv.json()["type"] == "series"

    # Missing media_type/type parameter returns 422
    response_missing = api_client.get(
        "/api/v1/services/metadata/search",
        params={"query": "Test"},
    )
    assert response_missing.status_code == 422

    response = api_client.get(
        "/api/v1/services/metadata/search",
        params={"type": "movie", "query": "Some Movie"},
    )
    assert response.status_code == 200
    assert response.json()["matches"][0]["title"] == "Some Movie"


def test_metadata_match_updates_series(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_identifier = api_client.get("/api/v1/library/series").json()[0]["id"]

    # Before match, episode names are from file discovery stubs
    initial_detail = api_client.get(
        f"/api/v1/library/series/{series_identifier}"
    ).json()
    assert initial_detail["seasons"][0]["episodes"][0]["name"] != "Pilot"

    response = api_client.post(
        f"/api/v1/services/metadata/series/{series_identifier}/match",
        json={"tmdb_identifier": "999"},
    )
    assert response.status_code == 202
    assert response.json()["rescan_required"] is False
    assert response.json()["media"]["tmdb_identifier"] == "999"

    detail = api_client.get(f"/api/v1/library/series/{series_identifier}").json()
    assert detail["tmdb_identifier"] == "999"
    assert detail["locked_metadata"] is True
    assert detail["name"] == "Test Show"
    assert detail["year"] == 2024

    # Assert episodes have their names updated to TMDB episode names
    assert len(detail["seasons"]) >= 1
    season_one = detail["seasons"][0]
    episodes = season_one["episodes"]
    assert len(episodes) >= 2
    episode_by_number = {episode["episode_number"]: episode for episode in episodes}
    assert episode_by_number[1]["name"] == "Pilot"
    assert episode_by_number[2]["name"] == "Second"
    # Verify versions are preserved on episode 1 (which had two files: .mkv and .mp4)
    assert len(episode_by_number[1]["versions"]) == 2

    # Also test "tv" alias in path
    response_tv_match = api_client.post(
        f"/api/v1/services/metadata/tv/{series_identifier}/match",
        json={"tmdb_identifier": "888"},
    )
    assert response_tv_match.status_code == 202
    assert response_tv_match.json()["rescan_required"] is False
    assert response_tv_match.json()["media"]["tmdb_identifier"] == "888"


def test_metadata_match_unknown_media_returns_404(
    api_client: TestClient,
) -> None:
    response = api_client.post(
        "/api/v1/services/metadata/series/424242/match",
        json={"tmdb_identifier": "999"},
    )
    assert response.status_code == 404

    response_movie = api_client.post(
        "/api/v1/services/metadata/movie/424242/match",
        json={"tmdb_identifier": "999"},
    )
    assert response_movie.status_code == 404


def test_metadata_match_updates_movie(api_app: FastAPI, api_client: TestClient) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "movie", "pass_number": 1})
    _wait_for_idle(api_app)
    movie_identifier = api_client.get("/api/v1/library/movies").json()[0]["id"]

    response = api_client.post(
        f"/api/v1/services/metadata/movie/{movie_identifier}/match",
        json={"tmdb_identifier": "200"},
    )
    assert response.status_code == 202
    assert response.json()["rescan_required"] is False
    assert response.json()["media"]["tmdb_identifier"] == "200"

    detail = api_client.get(f"/api/v1/library/movies/{movie_identifier}").json()
    assert detail["tmdb_identifier"] == "200"
    assert detail["locked_metadata"] is True
    assert detail["name"] == "Some Movie"
    assert detail["runtime_seconds"] == 120 * 60


def test_metadata_match_unscoped_by_name_and_path(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_list = api_client.get("/api/v1/library/series").json()
    series_item = series_list[0]
    series_identifier = series_item["id"]
    series_name = series_item["name"]
    series_path = series_item.get("path")

    # Match by name without media_identifier in path
    response_by_name = api_client.post(
        "/api/v1/services/metadata/series/match",
        json={"tmdb_identifier": "999", "name": series_name},
    )
    assert response_by_name.status_code == 202
    assert response_by_name.json()["media"]["tmdb_identifier"] == "999"

    # Match by path
    response_by_path = api_client.post(
        "/api/v1/services/metadata/series/match",
        json={"tmdb_identifier": "888", "path": series_path},
    )
    assert response_by_path.status_code == 202
    assert response_by_path.json()["media"]["tmdb_identifier"] == "888"

    # Match by media_id
    response_by_id = api_client.post(
        "/api/v1/services/metadata/series/match",
        json={"tmdb_identifier": "999", "media_id": series_identifier},
    )
    assert response_by_id.status_code == 202
    assert response_by_id.json()["media"]["tmdb_identifier"] == "999"

    # Match movie by name
    api_client.post("/api/v1/scan", json={"library_id": "movie", "pass_number": 1})
    _wait_for_idle(api_app)
    movie_list = api_client.get("/api/v1/library/movies").json()
    movie_name = movie_list[0]["name"]
    response_movie_by_name = api_client.post(
        "/api/v1/services/metadata/movie/match",
        json={"tmdb_identifier": "200", "name": movie_name},
    )
    assert response_movie_by_name.status_code == 202
    assert response_movie_by_name.json()["media"]["tmdb_identifier"] == "200"

    # Unknown entity returns 404
    response_not_found = api_client.post(
        "/api/v1/services/metadata/series/match",
        json={"tmdb_identifier": "999", "name": "NonExistentShow123"},
    )
    assert response_not_found.status_code == 404


def test_source_items_include_database_id(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    items_response = api_client.get("/api/v1/sources/tv/items")
    assert items_response.status_code == 200
    items = items_response.json()
    for item in items.values():
        assert "id" in item
        assert isinstance(item["id"], int)


def test_metadata_tmdb_series_seasons_and_episodes(api_client: TestClient) -> None:
    seasons_response = api_client.get(
        "/api/v1/services/metadata/tmdb/series/999/seasons"
    )
    assert seasons_response.status_code == 200
    seasons = seasons_response.json()["seasons"]
    assert len(seasons) >= 1
    assert seasons[0]["season_number"] == 1

    episodes_response = api_client.get(
        "/api/v1/services/metadata/tmdb/series/999/episodes",
        params={"season_number": 1},
    )
    assert episodes_response.status_code == 200
    episodes = episodes_response.json()["episodes"]
    assert len(episodes) >= 1
    assert episodes[0]["name"] == "Pilot"


def test_metadata_manual_map_updates_episodes(
    api_app: FastAPI, api_client: TestClient
) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_identifier = api_client.get("/api/v1/library/series").json()[0]["id"]

    series_detail = api_client.get(f"/api/v1/library/series/{series_identifier}").json()
    episode_target = series_detail["seasons"][0]["episodes"][0]
    target_path = episode_target["path"]
    assert target_path is not None

    mapping_payload = {
        "episode_mappings": [
            {
                "path": target_path,
                "tmdb_identifier": "999",
                "tmdb_episode_identifier": "1001",
                "name": "Manually Mapped Episode",
                "episode_number": 1,
                "season_number": 1,
                "air_date": "2024-01-01",
                "overview": "Manually mapped overview description",
                "runtime_seconds": 1800,
            }
        ]
    }

    response = api_client.post(
        f"/api/v1/services/metadata/series/{series_identifier}/manual-map",
        json=mapping_payload,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "applied"

    updated_detail = api_client.get(
        f"/api/v1/library/series/{series_identifier}"
    ).json()
    assert updated_detail["locked_metadata"] is True
    updated_episode = updated_detail["seasons"][0]["episodes"][0]
    assert updated_episode["name"] == "Manually Mapped Episode"
    assert updated_episode["overview"] == "Manually mapped overview description"
    assert updated_episode["runtime_seconds"] == 1800


def test_metadata_manual_map_unknown_series_returns_404(
    api_client: TestClient,
) -> None:
    response = api_client.post(
        "/api/v1/services/metadata/series/999999/manual-map",
        json={"episode_mappings": []},
    )
    assert response.status_code == 404


def test_manual_episodes_metadata_map(api_app: FastAPI, api_client: TestClient) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_list = api_client.get("/api/v1/library/series").json()
    series_identifier = series_list[0]["id"]
    episode = series_list[0]["seasons"][0]["episodes"][0]
    episode_path = episode["path"]

    payload = {
        "episode_mappings": [
            {
                "path": episode_path,
                "name": "Updated Episode Title",
                "episode_number": 1,
                "tmdb_episode_identifier": "987654",
                "myanimelist_id": 500,
                "myanimelist_anime_id": 500,
                "myanimelist_episode_number": 1,
                "watched": True,
            }
        ]
    }
    response = api_client.post(
        "/api/v1/services/metadata/episodes/manual-map",
        json=payload,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "applied"
    assert response.json()["stats"]["modified_episodes"] == 1

    updated_detail = api_client.get(
        f"/api/v1/library/series/{series_identifier}"
    ).json()
    assert updated_detail["locked_metadata"] is True
    updated_season = updated_detail["seasons"][0]
    assert updated_season["myanimelist_id"] == 500
    updated_episode = updated_season["episodes"][0]
    assert updated_episode["name"] == "Updated Episode Title"
    assert updated_episode["tmdb_episode_identifier"] == "987654"
    assert updated_episode["myanimelist_anime_id"] == 500
    assert updated_episode["myanimelist_episode_number"] == 1
    assert updated_episode["watched"] is True


def test_metadata_tmdb_series_seasons_and_episodes_error_cases(
    api_client: TestClient,
) -> None:
    # Invalid non-numeric TMDB identifier for episodes returns 422
    response_invalid = api_client.get(
        "/api/v1/services/metadata/tmdb/series/invalid-id/episodes"
    )
    assert response_invalid.status_code == 422

    # Unknown series for seasons returns 404 when get_series_by_id returns None
    from lan_streamer.providers.tmdb import tmdb_client

    original_get_series = tmdb_client.get_series_by_id
    try:
        tmdb_client.get_series_by_id = lambda identifier: None
        response_not_found = api_client.get(
            "/api/v1/services/metadata/tmdb/series/999999/seasons"
        )
        assert response_not_found.status_code == 404
    finally:
        tmdb_client.get_series_by_id = original_get_series


def test_rename_preview_and_apply(api_app: FastAPI, api_client: TestClient) -> None:
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_identifier = api_client.get("/api/v1/library/series").json()[0]["id"]

    preview_response = api_client.get(
        "/api/v1/services/rename/preview",
        params={
            "media_type": "series",
            "media_id": series_identifier,
            "template": "{SeriesTitle} - S{SeasonNumber:02d}E{EpisodeNumber:02d}",
        },
    )
    assert preview_response.status_code == 200
    previews = preview_response.json()
    assert len(previews) == 3
    assert all(item["safe"] is True for item in previews)
    assert any("Test Show - S01E01" in item["new_name"] for item in previews)

    dry_run = api_client.post(
        "/api/v1/services/rename/apply",
        json={
            "media_type": "series",
            "media_id": series_identifier,
            "template": "{SeriesTitle} - S{SeasonNumber:02d}E{EpisodeNumber:02d}",
            "dry_run": True,
        },
    )
    assert dry_run.status_code == 200
    assert dry_run.json()["dry_run"] is True
    assert len(dry_run.json()["previews"]) == 3


def test_rename_movie_returns_501(api_client: TestClient) -> None:
    response = api_client.get(
        "/api/v1/services/rename/preview",
        params={"media_type": "movie", "media_id": 1},
    )
    assert response.status_code == 501
    response = api_client.post(
        "/api/v1/services/rename/apply",
        json={"media_type": "movie", "media_id": 1, "dry_run": True},
    )
    assert response.status_code == 501


def test_rename_preview_unknown_series_returns_404(
    api_client: TestClient,
) -> None:
    response = api_client.get(
        "/api/v1/services/rename/preview",
        params={"media_type": "series", "media_id": 424242},
    )
    assert response.status_code == 404


def test_subtitle_search_and_download(
    api_app: FastAPI,
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeOpenSubtitlesClient:
        def login(self) -> bool:
            return True

        def get_download_link(self, file_identifier: int) -> str:
            return "http://127.0.0.1/subtitles/test.srt"

        def download_subtitle(self, download_url: str) -> bytes:
            return b"WEBVTT\n\n1\n00:00:00.000 --> 00:00:02.000\nHello"

        def search_subtitles(self, **kwargs: Any) -> list[dict[str, Any]]:
            return [{"file_id": 7, "language": kwargs.get("languages")}]

    monkeypatch.setattr(
        "lan_streamer.providers.opensubtitles.OpenSubtitlesClient",
        FakeOpenSubtitlesClient,
    )
    import shutil

    monkeypatch.setattr(
        shutil,
        "which",
        lambda command: None if command == "ffprobe" else shutil.which(command),
    )
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 0})
    _wait_for_idle(api_app)
    series = api_client.get("/api/v1/library/series").json()[0]
    assert series["tmdb_identifier"] == "100"
    episode_identifier = series["seasons"][0]["episodes"][0]["id"]

    response = api_client.get(
        "/api/v1/services/subtitles",
        params={"media_type": "episode", "media_id": episode_identifier},
    )
    assert response.status_code == 200
    assert response.json() == []

    missing_key_response = api_client.get(
        "/api/v1/services/subtitles/search",
        params={"query": "Example Show S01E01", "language": "en"},
    )
    assert missing_key_response.status_code == 503

    api_app.state.agent_config.set("opensubtitles_api_key", "test-opensubtitles-key")

    search = api_client.get(
        "/api/v1/services/subtitles/search",
        params={"media_type": "episode", "media_id": episode_identifier},
    )
    assert search.status_code == 200
    assert search.json()[0]["file_id"] == 7

    query_search = api_client.get(
        "/api/v1/services/subtitles/search",
        params={"query": "Example Show S01E01", "language": "en,es,fr,de"},
    )
    assert query_search.status_code == 200
    assert query_search.json()[0]["file_id"] == 7

    downloaded = api_client.post(
        "/api/v1/services/subtitles/7/download",
        json={
            "media_type": "episode",
            "media_id": episode_identifier,
            "language": "en",
        },
    )
    assert downloaded.status_code == 200, (
        f"Expected 200 but got {downloaded.status_code}: {downloaded.text}"
    )
    body = downloaded.json()
    assert body["language"] == "en"
    assert body["path"].endswith(".en.srt")

    stored = api_client.get(
        "/api/v1/services/subtitles",
        params={"media_type": "episode", "media_id": episode_identifier},
    ).json()
    assert len(stored) == 1
    subtitle_path = stored[0]["path"]
    with open(subtitle_path, encoding="utf-8") as subtitle_file:
        assert subtitle_file.read().startswith("WEBVTT")


def test_subtitle_download_rejects_no_file_on_disk(
    api_client: TestClient,
) -> None:
    response = api_client.post(
        "/api/v1/services/subtitles/7/download",
        json={"media_type": "episode", "media_id": 424242, "language": "en"},
    )
    assert response.status_code == 404


def test_sse_resumes_history_and_finishes_on_scan_done(
    api_app: FastAPI, api_client: TestClient
) -> None:
    _start_scan_and_wait(api_app, library_identifier="tv", pass_number=1)

    with api_client.stream("GET", "/api/v1/events?until_finished=1") as response:
        assert response.status_code == 200
        payload = list(response.iter_lines())
    payload_text = "\n".join(payload)
    assert "event: scan.log" in payload_text
    assert "event: scan.finished" in payload_text
    assert (
        f'"sequence": {api_app.state.progress_broker.latest_sequence}' in payload_text
    )


def test_sse_live_event_and_sequence_resume(
    api_app: FastAPI, api_client: TestClient
) -> None:
    broker = api_app.state.progress_broker

    # Publish an event followed by scan.finished to close the stream cleanly
    broker.publish("test.first", {"val": 1})
    broker.publish("scan.finished", {"job_id": 1, "status": "done"})

    with api_client.stream("GET", "/api/v1/events?until_finished=1") as response:
        assert response.status_code == 200
        first_payload = list(response.iter_lines())

    first_text = "\n".join(first_payload)
    assert "event: test.first" in first_text
    assert "event: scan.finished" in first_text

    # Record sequence before publishing second batch
    resume_sequence = broker.latest_sequence

    # Publish a second event followed by scan.finished
    broker.publish("test.second", {"val": 2})
    broker.publish("scan.finished", {"job_id": 2, "status": "done"})

    # Connect with Last-Event-ID header to resume after resume_sequence
    headers = {"last-event-id": str(resume_sequence)}
    with api_client.stream(
        "GET", "/api/v1/events?until_finished=1", headers=headers
    ) as response:
        assert response.status_code == 200
        resumed_payload = list(response.iter_lines())

    resumed_text = "\n".join(resumed_payload)
    # The resumed stream must contain the fresh event but NOT the prior event
    assert "event: test.second" in resumed_text
    assert "event: test.first" not in resumed_text

    # 3. Test live queue event dispatch during an active stream
    def _publish_live() -> None:
        time.sleep(0.05)
        broker.publish("test.live", {"live": True})
        time.sleep(0.05)
        broker.publish("scan.finished", {"job_id": 3, "status": "done"})

    live_thread = threading.Thread(target=_publish_live, daemon=True)
    live_thread.start()

    with api_client.stream(
        "GET",
        "/api/v1/events?until_finished=1",
        headers={"last-event-id": str(broker.latest_sequence)},
    ) as response:
        assert response.status_code == 200
        live_payload = list(response.iter_lines())

    live_thread.join(timeout=1.0)
    live_text = "\n".join(live_payload)
    assert "event: test.live" in live_text
    assert "event: scan.finished" in live_text


def test_sse_live_only_skips_buffered_history(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """The live=1 handshake must not replay events buffered before connection."""
    broker = api_app.state.progress_broker
    broker.publish("test.history", {"val": "old"})
    broker.publish("scan.finished", {"job_id": 1, "status": "done"})

    def _publish_live() -> None:
        time.sleep(0.05)
        broker.publish("test.live_only", {"val": "new"})
        broker.publish("scan.finished", {"job_id": 2, "status": "done"})

    live_thread = threading.Thread(target=_publish_live, daemon=True)
    live_thread.start()

    with api_client.stream("GET", "/api/v1/events?live=1&until_finished=1") as response:
        assert response.status_code == 200
        live_payload = list(response.iter_lines())

    live_thread.join(timeout=1.0)
    live_text = "\n".join(live_payload)
    # The handshake publishes the resume point so a disconnect before the
    # first real event cannot cause the client to skip future events.
    assert live_payload[0].startswith("id: ")
    assert "event: test.history" not in live_text
    assert "event: test.live_only" in live_text


def test_sse_reports_gap_when_history_dropped(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """An old resume point must surface a stream.gap before replaying the tail."""
    from scan_agent.scan.progress import ProgressBroker

    broker = ProgressBroker(max_history=3)
    api_app.state.progress_broker = broker
    for index in range(10):
        broker.publish("test.event", {"index": index})
    broker.publish("scan.finished", {"job_id": 1, "status": "done"})

    with api_client.stream(
        "GET",
        "/api/v1/events?until_finished=1",
        headers={"last-event-id": "1"},
    ) as response:
        assert response.status_code == 200
        payload_lines = list(response.iter_lines())

    payload_text = "\n".join(payload_lines)
    # Sequences 1..8 are dropped; the oldest retained event is 9.
    assert payload_lines[0] == "id: 8"
    assert "event: stream.gap" in payload_text
    assert '"last_sequence": 1' in payload_text
    assert '"oldest_sequence": 9' in payload_text
    assert '"latest_sequence": 11' in payload_text
    assert payload_text.index("event: stream.gap") < payload_text.index(
        "event: test.event"
    )
    assert "event: test.event" in payload_text
    assert '"index": 8' in payload_text
    assert "event: scan.finished" in payload_text


def test_sse_recovers_from_broker_sequence_rollback(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """A Last-Event-ID ahead of the broker must not stall the live stream."""
    from scan_agent.scan.progress import ProgressBroker

    broker = ProgressBroker()
    api_app.state.progress_broker = broker

    def _publish_after_rollback() -> None:
        time.sleep(0.05)
        broker.publish("test.after_rollback", {"value": 1})
        time.sleep(0.05)
        broker.publish("scan.finished", {"job_id": 9, "status": "done"})

    publisher_thread = threading.Thread(target=_publish_after_rollback, daemon=True)
    publisher_thread.start()

    with api_client.stream(
        "GET",
        "/api/v1/events?until_finished=1",
        headers={"last-event-id": "9999"},
    ) as response:
        assert response.status_code == 200
        payload_lines = list(response.iter_lines())

    publisher_thread.join(timeout=1.0)
    payload_text = "\n".join(payload_lines)
    assert "event: test.after_rollback" in payload_text
    assert '"value": 1' in payload_text
    assert "event: scan.finished" in payload_text


def test_count_items_per_library_endpoint(
    api_app: FastAPI, api_client: TestClient
) -> None:
    libraries = api_client.get("/api/v1/libraries").json()
    by_name = {entry["name"]: entry["counts"] for entry in libraries}
    assert by_name["TV Shows"]["series"] == 0
    assert all(value == 0 for counts in by_name.values() for value in counts.values())


def test_static_files_served(api_client: TestClient) -> None:
    response = api_client.get("/")
    assert response.status_code == 200
    assert "LAN Streamer" in response.text

    for filename in ["style.css", "logic.js", "api.js", "app.js", "index.html"]:
        static_response = api_client.get(f"/static/{filename}")
        assert static_response.status_code == 200


def test_serve_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    import uvicorn

    from scan_agent import serve

    serve._ensure_import_path()
    monkeypatch.setattr(sys, "argv", ["scan-agent"])
    mock_run = MagicMock()
    monkeypatch.setattr(uvicorn, "run", mock_run)
    monkeypatch.setattr("scan_agent.api.main.create_app", MagicMock())
    serve.main()
    assert mock_run.called


def test_filesystem_browse_default(api_client: TestClient) -> None:
    response = api_client.get("/api/v1/filesystem/browse")
    assert response.status_code == 200
    payload = response.json()
    assert "current_path" in payload
    assert "directories" in payload
    assert "shortcuts" in payload
    assert isinstance(payload["directories"], list)
    assert isinstance(payload["shortcuts"], list)


def test_filesystem_browse_custom_path(api_client: TestClient, tmp_path: Path) -> None:
    first_folder = tmp_path / "SubfolderA"
    second_folder = tmp_path / "SubfolderB"
    hidden_folder = tmp_path / ".hidden_folder"
    regular_file = tmp_path / "video.mkv"

    first_folder.mkdir()
    second_folder.mkdir()
    hidden_folder.mkdir()
    regular_file.write_text("dummy video content")

    response = api_client.get(
        "/api/v1/filesystem/browse", params={"path": str(tmp_path)}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["current_path"] == str(tmp_path.resolve())

    directory_names = [entry["name"] for entry in payload["directories"]]
    assert "SubfolderA" in directory_names
    assert "SubfolderB" in directory_names
    assert ".hidden_folder" not in directory_names
    assert "video.mkv" not in directory_names


def test_filesystem_browse_nonexistent_path(api_client: TestClient) -> None:
    response = api_client.get(
        "/api/v1/filesystem/browse",
        params={"path": "/nonexistent/directory/path/that/does/not/exist"},
    )
    assert response.status_code == 404
    assert "Directory does not exist" in response.json()["detail"]


def test_images_poster_empty_path(api_client: TestClient) -> None:
    response = api_client.get("/api/v1/images/poster", params={"path": ""})
    assert response.status_code == 400


def test_images_poster_not_found(api_client: TestClient) -> None:
    response = api_client.get(
        "/api/v1/images/poster", params={"path": "/nonexistent/poster.jpg"}
    )
    assert response.status_code == 404


def test_images_poster_direct_file(api_client: TestClient, tmp_path: Path) -> None:
    image_file = tmp_path / "poster.jpg"
    image_file.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIFfakejpeg")

    response = api_client.get("/api/v1/images/poster", params={"path": str(image_file)})
    assert response.status_code == 200
    assert response.content == b"\xff\xd8\xff\xe0\x00\x10JFIFfakejpeg"


def test_images_poster_from_cache(
    api_client: TestClient, api_app: FastAPI, tmp_path: Path
) -> None:
    cache_dir = Path(api_app.state.agent_config.cache_directory)
    images_dir = cache_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    cached_image = images_dir / "tmdb_series_test99.jpg"
    cached_image.write_bytes(b"cached_poster_bytes")

    response = api_client.get(
        "/api/v1/images/poster",
        params={"path": "/remote/agent/path/tmdb_series_test99.jpg"},
    )
    assert response.status_code == 200
    assert response.content == b"cached_poster_bytes"


def test_images_poster_from_direct_cache_directory(
    api_client: TestClient, api_app: FastAPI, tmp_path: Path
) -> None:
    cache_dir = Path(api_app.state.agent_config.cache_directory)
    cache_dir.mkdir(parents=True, exist_ok=True)
    direct_image = cache_dir / "direct_poster_test.jpg"
    direct_image.write_bytes(b"direct_cached_poster")

    response = api_client.get(
        "/api/v1/images/poster",
        params={"path": "direct_poster_test.jpg"},
    )
    assert response.status_code == 200
    assert response.content == b"direct_cached_poster"


def test_images_poster_from_tmdb_cached(
    api_client: TestClient,
    api_app: FastAPI,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cached_tmdb_file = tmp_path / "tmdb_mocked_poster.jpg"
    cached_tmdb_file.write_bytes(b"tmdb_mock_bytes")

    from lan_streamer.providers.tmdb import tmdb_client

    monkeypatch.setattr(
        tmdb_client, "get_cached_image", lambda stem: str(cached_tmdb_file)
    )

    response = api_client.get(
        "/api/v1/images/poster",
        params={"path": "tmdb_mocked_poster.jpg"},
    )
    assert response.status_code == 200
    assert response.content == b"tmdb_mock_bytes"


def test_sse_queue_drops_oldest_when_full() -> None:
    """The per-client SSE queue is bounded and drops the oldest event."""
    import asyncio

    from scan_agent.api.routes_scan import _put_message_on_queue

    async def run() -> None:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=2)
        await queue.put({"sequence": 1})
        await queue.put({"sequence": 2})
        _put_message_on_queue(queue, {"sequence": 3})
        _put_message_on_queue(queue, {"sequence": 4})
        remaining = [await queue.get() for _ in range(queue.qsize())]
        assert [entry["sequence"] for entry in remaining] == [3, 4]

    asyncio.run(run())


def test_sse_enqueue_ignores_closed_event_loop() -> None:
    """Enqueueing after the loop closed must not raise."""
    import asyncio

    from scan_agent.api.routes_scan import _enqueue_after_loop_close_safe

    loop = asyncio.new_event_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    loop.close()
    _enqueue_after_loop_close_safe(
        loop, queue, {"sequence": 1, "event": "ping", "payload": {}}
    )


def test_watch_event_publishes_sse_event(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """Recording a watch event must publish a watch.updated event to the progress broker."""
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episode = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ][0]
    episode_identifier = episode["id"]
    episode_path = episode["path"]

    broker = api_app.state.progress_broker
    sequence_before = broker.latest_sequence

    created_response = api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "media_id": episode_identifier,
            "event": "complete",
            "position_seconds": 1234.5,
            "watched": True,
        },
    )
    assert created_response.status_code == 201

    watch_messages = [
        message
        for message in broker.pending_since(sequence_before)
        if message.get("event") == "watch.updated"
    ]
    assert len(watch_messages) >= 1
    latest_payload = watch_messages[-1]["payload"]
    assert latest_payload["media_type"] == "episode"
    assert latest_payload["media_id"] == episode_identifier
    assert latest_payload["path"] == episode_path
    assert latest_payload["watched"] is True
    assert latest_payload["position_seconds"] == 1234.5


def test_watch_sync_publishes_sse_event(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """Bulk syncing watch events must publish watch.updated events to the progress broker."""
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    episode = api_client.get("/api/v1/library/series").json()[0]["seasons"][0][
        "episodes"
    ][0]
    episode_path = episode["path"]

    broker = api_app.state.progress_broker
    sequence_before = broker.latest_sequence

    sync_response = api_client.post(
        "/api/v1/watch/sync",
        json=[
            {
                "media_type": "episode",
                "path": episode_path,
                "event": "complete",
                "watched": True,
                "position_seconds": 999.0,
            }
        ],
    )
    assert sync_response.status_code == 200

    watch_messages = [
        message
        for message in broker.pending_since(sequence_before)
        if message.get("event") == "watch.updated"
    ]
    assert len(watch_messages) >= 1
    assert watch_messages[-1]["payload"]["path"] == episode_path
    assert watch_messages[-1]["payload"]["watched"] is True


def test_metadata_match_publishes_sse_event(
    api_app: FastAPI, api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Applying a metadata match must publish a metadata.updated event to the progress broker."""
    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)
    series_identifier = api_client.get("/api/v1/library/series").json()[0]["id"]

    class MockTmdbClient:
        def is_configured(self) -> bool:
            return True

        def get_series_by_id(self, tmdb_identifier: str) -> dict[str, Any]:
            return {
                "name": "Matched Series Title",
                "overview": "Matched series overview",
                "first_air_date": "2024-01-01",
                "poster_path": "/matched_poster.jpg",
                "backdrop_path": "/matched_backdrop.jpg",
                "status": "Ended",
                "seasons": [],
            }

        def get_series_season(
            self, tmdb_identifier: int, season_number: int
        ) -> dict[str, Any]:
            return {"episodes": []}

    monkeypatch.setattr("scan_agent.api.routes_services._tmdb_client", MockTmdbClient)

    broker = api_app.state.progress_broker
    sequence_before = broker.latest_sequence

    match_response = api_client.post(
        f"/api/v1/services/metadata/series/{series_identifier}/match",
        json={"tmdb_identifier": "99999"},
    )
    assert match_response.status_code == 202

    metadata_messages = [
        message
        for message in broker.pending_since(sequence_before)
        if message.get("event") == "metadata.updated"
    ]
    assert len(metadata_messages) >= 1
    payload = metadata_messages[-1]["payload"]
    assert payload["media_type"] == "series"
    assert payload["media_identifier"] == series_identifier
    assert payload["tmdb_identifier"] == "99999"
    assert payload["name"] == "Matched Series Title"
    assert payload["poster_path"] == "/matched_poster.jpg"
    assert "media" not in payload
    assert "seasons" not in payload
    assert "episodes" not in payload
    assert set(payload) <= {
        "media_type",
        "media_identifier",
        "tmdb_identifier",
        "name",
        "poster_path",
        "library_id",
    }
    assert isinstance(payload.get("library_id"), int)


def test_scan_finished_includes_libraries(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """scan.finished event must include the target libraries."""
    broker = api_app.state.progress_broker
    sequence_before = broker.latest_sequence

    api_client.post("/api/v1/scan", json={"library_id": "tv", "pass_number": 1})
    _wait_for_idle(api_app)

    finished_messages = [
        message
        for message in broker.pending_since(sequence_before)
        if message.get("event") == "scan.finished"
    ]
    assert len(finished_messages) >= 1
    payload = finished_messages[-1]["payload"]
    assert "libraries" in payload
    assert "TV Shows" in payload["libraries"]
    assert payload["library_names"] == payload["libraries"]
    assert "library_ids" in payload
    assert payload["library_ids"]
    assert all(isinstance(library_id, int) for library_id in payload["library_ids"])
    with get_session(api_app.state.engine) as session:
        library_row = session.scalars(
            select(Library).where(Library.name == "TV Shows")
        ).one()
    assert library_row.id in payload["library_ids"]


def test_browse_watch_status_filter_for_series_and_movies(
    api_app: FastAPI, api_client: TestClient
) -> None:
    """Browse endpoints must filter series and movies by watch_status."""
    api_client.post("/api/v1/scan", json={"pass_number": 1})
    _wait_for_idle(api_app)

    series_list = api_client.get("/api/v1/library/series").json()
    assert len(series_list) >= 1
    first_series = series_list[0]
    episodes = first_series["seasons"][0]["episodes"]
    assert len(episodes) >= 2

    # Initially unwatched
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=unwatched").json()) == 1
    )
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=in_progress").json())
        == 0
    )
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=watched").json()) == 0
    )

    # Mark one episode watched -> in_progress
    api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "episode",
            "media_id": episodes[0]["id"],
            "event": "complete",
            "watched": True,
        },
    )
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=in_progress").json())
        == 1
    )
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=unwatched").json()) == 0
    )

    # Mark entire series watched -> watched
    api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "series",
            "media_id": first_series["id"],
            "event": "complete",
            "watched": True,
        },
    )
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=watched").json()) == 1
    )
    assert (
        len(api_client.get("/api/v1/library/series?watch_status=in_progress").json())
        == 0
    )

    # Movies: unwatched -> in_progress -> watched
    movies_list = api_client.get("/api/v1/library/movies").json()
    assert len(movies_list) >= 1
    movie_id = movies_list[0]["id"]
    assert (
        len(api_client.get("/api/v1/library/movies?watch_status=unwatched").json()) == 1
    )
    api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "movie",
            "media_id": movie_id,
            "event": "stop",
            "position_seconds": 120.0,
        },
    )
    assert (
        len(api_client.get("/api/v1/library/movies?watch_status=in_progress").json())
        == 1
    )
    api_client.post(
        "/api/v1/watch/events",
        json={
            "media_type": "movie",
            "media_id": movie_id,
            "event": "complete",
            "watched": True,
        },
    )
    assert (
        len(api_client.get("/api/v1/library/movies?watch_status=watched").json()) == 1
    )
