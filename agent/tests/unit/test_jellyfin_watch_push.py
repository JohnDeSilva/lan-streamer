"""Unit tests for remote scan-agent Jellyfin configuration and watch-history push."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING
from unittest.mock import patch

from fastapi.testclient import TestClient

from scan_agent.api.main import create_app
from scan_agent.config import AgentConfig
from scan_agent.db.connection import create_engine_for_database, init_database
from scan_agent.db.models import Episode, Library, Movie, Season, Series

if TYPE_CHECKING:
    from pathlib import Path


def _build_test_client(tmp_path: Path):
    config = AgentConfig(data_directory=tmp_path)
    engine = create_engine_for_database(config.database_path)
    init_database(engine)
    app = create_app(agent_config=config, engine=engine)
    return TestClient(app), config, engine


def test_jellyfin_config_api_masking_and_clearing(tmp_path: Path) -> None:
    client, config, _ = _build_test_client(tmp_path)

    resp = client.put(
        "/api/v1/config",
        json={
            "jellyfin_url": "  http://jellyfin.local:8096  ",
            "jellyfin_api_key": "  secret-jf-key  ",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert config.jellyfin_url == "http://jellyfin.local:8096"
    assert config.jellyfin_api_key == "secret-jf-key"
    assert body["jellyfin_url"] == "http://jellyfin.local:8096"
    assert body["jellyfin_api_key"] == "*****"
    assert body["jellyfin_configured"] is True

    # Sending masked placeholder should not overwrite real key
    client.put("/api/v1/config", json={"jellyfin_api_key": "*****"})
    assert config.jellyfin_api_key == "secret-jf-key"

    clear_resp = client.put("/api/v1/config", json={"clear_jellyfin_api_key": True})
    assert clear_resp.status_code == 200
    assert config.jellyfin_api_key == ""
    assert clear_resp.json()["jellyfin_api_key"] == ""
    assert clear_resp.json()["jellyfin_configured"] is False


def test_watch_event_pushes_jellyfin_watched_and_unwatched_with_direct_id(
    tmp_path: Path, caplog
) -> None:
    from lan_streamer.providers.jellyfin import jellyfin_client
    from sqlalchemy.orm import Session

    client, config, engine = _build_test_client(tmp_path)
    config.set("jellyfin_url", "http://jellyfin.local:8096")
    config.set("jellyfin_api_key", "jf-token-123")

    with Session(engine) as session:
        lib = Library(name="TV", media_type="tv", root_path="/media/tv")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Show", folder_name="Test Show")
        session.add(series)
        session.flush()
        season = Season(series_id=series.id, season_number=1, name="Season 1")
        session.add(season)
        session.flush()
        ep = Episode(
            season_id=season.id,
            episode_number=1,
            name="Pilot",
            path="/media/tv/Test Show/S01E01.mkv",
            jellyfin_id="jf-ep-1",
        )
        session.add(ep)
        session.commit()

    recorded_calls: list[tuple[str, bool]] = []
    called = threading.Event()

    def _fake_set_watched(item_id: str, watched: bool) -> None:
        recorded_calls.append((item_id, watched))
        called.set()

    with (
        patch.object(
            jellyfin_client, "set_watched_status", side_effect=_fake_set_watched
        ),
        patch.object(jellyfin_client, "get_jellyfin_correlation_data") as mock_corr,
        caplog.at_level("INFO"),
    ):
        resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/tv/Test Show/S01E01.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp.status_code == 201
        assert called.wait(timeout=2.0)

        called.clear()
        resp_unwatched = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/tv/Test Show/S01E01.mkv",
                "event": "unwatched",
                "watched": False,
            },
        )
        assert resp_unwatched.status_code == 201
        assert called.wait(timeout=2.0)

        mock_corr.assert_not_called()

    assert recorded_calls == [("jf-ep-1", True), ("jf-ep-1", False)]
    assert "Collected 1 Jellyfin watch update(s)" in caplog.text
    assert "Dispatching 1 Jellyfin watch update(s)" in caplog.text
    assert "Triggering background Jellyfin push for 1 item(s)" in caplog.text


def test_watch_event_resolves_jellyfin_id_via_correlation_and_ignores_play_checkpoint(
    tmp_path: Path,
) -> None:
    from lan_streamer.providers.jellyfin import jellyfin_client
    from sqlalchemy.orm import Session

    client, config, engine = _build_test_client(tmp_path)
    config.set("jellyfin_url", "http://jellyfin.local:8096")
    config.set("jellyfin_api_key", "jf-token-123")

    with Session(engine) as session:
        lib = Library(name="TV", media_type="tv", root_path="/media/tv")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Show A", folder_name="Show A")
        session.add(series)
        session.flush()
        season = Season(series_id=series.id, season_number=1, name="Season 1")
        session.add(season)
        session.flush()
        ep_by_path = Episode(
            season_id=season.id,
            episode_number=1,
            name="Ep 1",
            path="/media/tv/Show A/S01E01.mkv",
        )
        ep_by_name = Episode(
            season_id=season.id,
            episode_number=2,
            name="Ep 2",
            path="/media/tv/Show A/S01E02.mkv",
        )
        movie = Movie(
            library_id=lib.id,
            name="Film",
            folder_name="Film",
            path="/media/tv/Film/film.mkv",
            tmdb_identifier="99999",
        )
        session.add_all([ep_by_path, ep_by_name, movie])
        session.commit()

    recorded_calls: list[tuple[str, bool]] = []
    batch_done = threading.Event()

    def _fake_set_watched(item_id: str, watched: bool) -> None:
        recorded_calls.append((item_id, watched))
        if len(recorded_calls) >= 3:
            batch_done.set()

    correlation_payload = {
        "path_map": {"/media/tv/Show A/S01E01.mkv": {"id": "jf-path-1"}},
        "tmdb_episode_map": {"99999": "jf-tmdb-movie"},
        "name_map": {("show a", "ep 2"): "jf-name-2"},
    }

    with (
        patch.object(
            jellyfin_client,
            "get_jellyfin_correlation_data",
            return_value=correlation_payload,
        ) as mock_corr,
        patch.object(
            jellyfin_client, "set_watched_status", side_effect=_fake_set_watched
        ),
    ):
        # Play position checkpoint must NOT trigger Jellyfin push
        play_resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/tv/Show A/S01E01.mkv",
                "event": "play",
                "position_seconds": 120.0,
            },
        )
        assert play_resp.status_code == 201
        mock_corr.assert_not_called()

        sync_resp = client.post(
            "/api/v1/watch/sync",
            json=[
                {
                    "media_type": "episode",
                    "path": "/media/tv/Show A/S01E01.mkv",
                    "event": "complete",
                    "watched": True,
                },
                {
                    "media_type": "episode",
                    "path": "/media/tv/Show A/S01E01.mkv",
                    "event": "complete",
                    "watched": True,
                },
                {
                    "media_type": "episode",
                    "path": "/media/tv/Show A/S01E02.mkv",
                    "event": "complete",
                    "watched": True,
                },
                {
                    "media_type": "movie",
                    "path": "/media/tv/Film/film.mkv",
                    "event": "complete",
                    "watched": True,
                },
            ],
        )
        assert sync_resp.status_code == 200
        assert batch_done.wait(timeout=2.0)
        # Correlation fetched only once for the coalesced batch
        mock_corr.assert_called_once()

    assert recorded_calls == [
        ("jf-path-1", True),
        ("jf-name-2", True),
        ("jf-tmdb-movie", True),
    ]


def test_watch_event_skips_jellyfin_when_unconfigured_and_logs_dispatch_error(
    tmp_path: Path, caplog
) -> None:
    from lan_streamer.providers.jellyfin import jellyfin_client
    from sqlalchemy.orm import Session

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Movies", media_type="movie", root_path="/media/movies")
        session.add(lib)
        session.flush()
        movie = Movie(
            library_id=lib.id,
            name="Movie One",
            folder_name="Movie One",
            path="/media/movies/Movie One/movie.mkv",
            jellyfin_id="jf-m1",
        )
        session.add(movie)
        session.commit()

    with (
        patch.object(jellyfin_client, "set_watched_status") as mock_set,
        caplog.at_level("INFO"),
    ):
        resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "movie",
                "path": "/media/movies/Movie One/movie.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp.status_code == 201
        mock_set.assert_not_called()

    assert "Skipping Jellyfin push for 1 item(s) (not configured)" in caplog.text

    with (
        patch(
            "lan_streamer.providers.jellyfin.trigger_jellyfin_push_async",
            side_effect=RuntimeError("jf boom"),
        ),
        caplog.at_level("WARNING"),
    ):
        resp_err = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "movie",
                "path": "/media/movies/Movie One/movie.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp_err.status_code == 201

    assert "Failed to dispatch 1 Jellyfin watch update(s)" in caplog.text


def test_upsert_library_preserves_existing_jellyfin_ids(tmp_path: Path) -> None:
    from sqlalchemy.orm import Session

    from scan_agent.db.repository import upsert_library

    _, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="TV", media_type="tv", root_path="/media/tv")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Show", folder_name="Show")
        session.add(series)
        session.flush()
        season = Season(series_id=series.id, season_number=1, name="Season 1")
        session.add(season)
        session.flush()
        ep = Episode(
            season_id=season.id,
            episode_number=1,
            path="/media/tv/Show/S01E01.mkv",
            jellyfin_id="jf-ep-keep",
        )
        session.add(ep)
        session.commit()

        upsert_library(
            session,
            {
                "name": "TV",
                "media_type": "tv",
                "root_path": "/media/tv",
                "items": {
                    "Show": {
                        "metadata": {"name": "Show"},
                        "seasons": {
                            "Season 1": {
                                "metadata": {"season_number": 1},
                                "episodes": [
                                    {
                                        "name": "Ep 1",
                                        "episode_number": 1,
                                        "path": "/media/tv/Show/S01E01.mkv",
                                        "jellyfin_id": None,
                                    }
                                ],
                            }
                        },
                    }
                },
            },
        )
        session.commit()

        refreshed_ep = session.get(Episode, ep.id)
        assert refreshed_ep is not None
        assert refreshed_ep.jellyfin_id == "jf-ep-keep"
