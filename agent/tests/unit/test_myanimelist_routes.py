"""Unit tests for MyAnimeList agent routes and watch-event sync."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from scan_agent.api.main import create_app
from scan_agent.config import AgentConfig
from scan_agent.db.connection import create_engine_for_database, init_database
from scan_agent.db.models import Episode, Library, Season, Series

if TYPE_CHECKING:
    from pathlib import Path


def _build_test_client(tmp_path: Path) -> tuple[TestClient, AgentConfig, object]:
    config = AgentConfig(data_directory=tmp_path)
    engine = create_engine_for_database(config.database_path)
    init_database(engine)
    app = create_app(agent_config=config, engine=engine)
    return TestClient(app), config, engine


def test_mal_config_and_auth_routes(tmp_path: Path) -> None:
    client, _config, _ = _build_test_client(tmp_path)

    resp = client.get("/api/v1/services/myanimelist/status")
    assert resp.status_code == 200
    assert resp.json()["configured"] is False
    assert resp.json()["authenticated"] is False

    update_resp = client.put(
        "/api/v1/config",
        json={
            "myanimelist_client_id": "test-client-id",
            "myanimelist_client_secret": "secret",
        },
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["myanimelist_client_id"] == "test-client-id"
    assert update_resp.json()["myanimelist_client_secret"] == "*****"

    mock_mal = MagicMock()
    mock_mal.is_configured.return_value = True
    mock_mal.is_authenticated.return_value = False
    mock_mal.generate_auth_url.return_value = "https://myanimelist.example.invalid/auth"
    mock_mal.exchange_auth_code.return_value = (True, "Authentication successful!")

    with patch("scan_agent.api.routes_mal._myanimelist_client", return_value=mock_mal):
        url_resp = client.post("/api/v1/services/myanimelist/auth/url")
        assert url_resp.status_code == 200
        assert url_resp.json()["auth_url"] == "https://myanimelist.example.invalid/auth"

        exchange_resp = client.post(
            "/api/v1/services/myanimelist/auth/exchange",
            json={"code": "http://localhost/?code=auth-code-123"},
        )
        assert exchange_resp.status_code == 200
        mock_mal.exchange_auth_code.assert_called_once()
        assert mock_mal.exchange_auth_code.call_args[0][0] == "auth-code-123"


def test_watch_event_triggers_agent_mal_update(tmp_path: Path) -> None:
    from sqlalchemy.orm import Session

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=1,
            name="Season 1",
            myanimelist_id=5555,
        )
        session.add(season)
        session.flush()
        episode = Episode(
            season_id=season.id,
            episode_number=3,
            path="/media/anime/Test Anime/S01E03.mkv",
            myanimelist_anime_id=5555,
            myanimelist_episode_number=3,
        )
        session.add(episode)
        session.commit()
        episode_id = episode.id

    with patch(
        "lan_streamer.providers.myanimelist.trigger_mal_push_async"
    ) as mock_push:
        resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "media_id": episode_id,
                "event": "complete",
                "watched": True,
            },
        )
        assert resp.status_code == 201
        mock_push.assert_called_once_with(5555, 3)


def test_mal_config_whitespace_secret_ignored_and_clear_works(tmp_path: Path) -> None:
    client, config, _ = _build_test_client(tmp_path)

    resp = client.put(
        "/api/v1/config",
        json={
            "myanimelist_client_id": "  client-123  ",
            "myanimelist_client_secret": "   ",
        },
    )
    assert resp.status_code == 200
    assert config.myanimelist_client_id == "client-123"
    assert config.myanimelist_client_secret == ""
    assert resp.json()["myanimelist_client_secret"] == ""

    client.put("/api/v1/config", json={"myanimelist_client_secret": "real-secret"})
    assert config.myanimelist_client_secret == "real-secret"

    clear_resp = client.put(
        "/api/v1/config", json={"clear_myanimelist_client_secret": True}
    )
    assert clear_resp.status_code == 200
    assert config.myanimelist_client_secret == ""
    assert clear_resp.json()["myanimelist_client_secret"] == ""


def test_mal_auth_exchange_extracts_bare_code_param_and_logs(
    tmp_path: Path, caplog
) -> None:
    client, config, _ = _build_test_client(tmp_path)
    config.set("myanimelist_client_id", "abcdef1234567890")

    mock_mal = MagicMock()
    mock_mal.is_configured.return_value = True
    mock_mal.generate_auth_url.return_value = "https://myanimelist.example.invalid/auth"
    mock_mal.exchange_auth_code.return_value = (
        False,
        "Authentication failed (401): Client authentication failed",
    )

    with (
        patch("scan_agent.api.routes_mal._myanimelist_client", return_value=mock_mal),
        caplog.at_level("INFO", logger="scan_agent.api.routes_mal"),
    ):
        url_resp = client.post("/api/v1/services/myanimelist/auth/url")
        assert url_resp.status_code == 200

        exchange_resp = client.post(
            "/api/v1/services/myanimelist/auth/exchange",
            json={"code": "code=bare-code-456&state=xyz"},
        )
        assert exchange_resp.status_code == 400
        mock_mal.exchange_auth_code.assert_called_once()
        assert mock_mal.exchange_auth_code.call_args[0][0] == "bare-code-456"

    assert "Starting MAL auth code exchange" in caplog.text
    assert "MAL auth code exchange failed" in caplog.text
    assert "abcdef1234567890" not in caplog.text


def test_mal_match_season_updates_season_and_episodes(tmp_path: Path) -> None:
    from sqlalchemy.orm import Session

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(series_id=series.id, season_number=2, name="Season 2")
        session.add(season)
        session.flush()
        ep1 = Episode(
            season_id=season.id,
            episode_number=1,
            path="/media/anime/Test Anime/S02E01.mkv",
        )
        ep2 = Episode(
            season_id=season.id,
            episode_number=2,
            path="/media/anime/Test Anime/S02E02.mkv",
        )
        session.add_all([ep1, ep2])
        session.commit()
        season_id = season.id
        ep1_id = ep1.id
        ep2_id = ep2.id

    resp = client.post(
        f"/api/v1/services/myanimelist/seasons/{season_id}/match",
        json={"anime_id": 98765, "starting_episode_number": 13},
    )
    assert resp.status_code == 200
    assert resp.json()["myanimelist_id"] == 98765
    assert resp.json()["episodes_updated"] == 2

    with Session(engine) as session:
        refreshed_season = session.get(Season, season_id)
        refreshed_ep1 = session.get(Episode, ep1_id)
        refreshed_ep2 = session.get(Episode, ep2_id)
        assert refreshed_season is not None
        assert refreshed_season.myanimelist_id == 98765
        assert refreshed_ep1 is not None
        assert refreshed_ep1.myanimelist_anime_id == 98765
        assert refreshed_ep1.myanimelist_episode_number == 13
        assert refreshed_ep2 is not None
        assert refreshed_ep2.myanimelist_anime_id == 98765
        assert refreshed_ep2.myanimelist_episode_number == 14

    missing_resp = client.post(
        "/api/v1/services/myanimelist/seasons/999999/match",
        json={"anime_id": 123},
    )
    assert missing_resp.status_code == 404


def test_mal_episode_match_persists_override_and_handles_missing(
    tmp_path: Path,
) -> None:
    from sqlalchemy.orm import Session

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=0,
            name="Specials",
            myanimelist_id=100,
        )
        session.add(season)
        session.flush()
        episode = Episode(
            season_id=season.id,
            episode_number=1,
            name="OVA 1",
            path="/media/anime/Test Anime/S00E01.mkv",
        )
        session.add(episode)
        session.commit()
        episode_id = episode.id

    resp = client.post(
        f"/api/v1/services/myanimelist/episodes/{episode_id}/match",
        json={"anime_id": 54321, "mal_episode_number": 2},
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "matched",
        "episode_id": episode_id,
        "myanimelist_anime_id": 54321,
        "myanimelist_episode_number": 2,
    }

    with Session(engine) as session:
        refreshed_episode = session.get(Episode, episode_id)
        assert refreshed_episode is not None
        assert refreshed_episode.myanimelist_anime_id == 54321
        assert refreshed_episode.myanimelist_episode_number == 2

    missing_resp = client.post(
        "/api/v1/services/myanimelist/episodes/999999/match",
        json={"anime_id": 54321, "mal_episode_number": 1},
    )
    assert missing_resp.status_code == 404


def test_watch_event_by_path_and_sync_trigger_mal_push(tmp_path: Path) -> None:
    from sqlalchemy.orm import Session

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=1,
            name="Season 1",
            myanimelist_id=7777,
        )
        session.add(season)
        session.flush()
        ep1 = Episode(
            season_id=season.id,
            episode_number=1,
            path="/media/anime/Test Anime/S01E01.mkv",
        )
        ep4 = Episode(
            season_id=season.id,
            episode_number=4,
            path="/media/anime/Test Anime/S01E04.mkv",
        )
        session.add_all([ep1, ep4])
        session.commit()

    with patch(
        "lan_streamer.providers.myanimelist.trigger_mal_push_async"
    ) as mock_push:
        resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/anime/Test Anime/S01E01.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp.status_code == 201
        mock_push.assert_called_once_with(7777, 1)

    with patch(
        "lan_streamer.providers.myanimelist.trigger_mal_push_async"
    ) as mock_push:
        sync_resp = client.post(
            "/api/v1/watch/sync",
            json=[
                {
                    "media_type": "episode",
                    "path": "/media/anime/Test Anime/S01E04.mkv",
                    "event": "complete",
                    "watched": True,
                }
            ],
        )
        assert sync_resp.status_code == 200
        mock_push.assert_called_once_with(7777, 4)


def test_upsert_library_preserves_existing_mal_mappings(tmp_path: Path) -> None:
    from sqlalchemy.orm import Session

    from scan_agent.db.repository import upsert_library

    _, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=1,
            name="Season 1",
            myanimelist_id=8888,
        )
        session.add(season)
        session.flush()
        ep = Episode(
            season_id=season.id,
            episode_number=2,
            path="/media/anime/Test Anime/S01E02.mkv",
            myanimelist_anime_id=8888,
            myanimelist_episode_number=14,
        )
        session.add(ep)
        session.commit()

        upsert_library(
            session,
            {
                "name": "Anime",
                "media_type": "anime",
                "root_path": "/media/anime",
                "items": {
                    "Test Anime": {
                        "metadata": {"name": "Test Anime"},
                        "seasons": {
                            "Season 1": {
                                "metadata": {
                                    "season_number": 1,
                                    "myanimelist_id": None,
                                },
                                "episodes": [
                                    {
                                        "name": "Episode 2",
                                        "episode_number": 2,
                                        "path": "/media/anime/Test Anime/S01E02.mkv",
                                        "myanimelist_anime_id": None,
                                        "myanimelist_episode_number": None,
                                    }
                                ],
                            }
                        },
                    }
                },
            },
        )
        session.commit()

        refreshed_season = session.get(Season, season.id)
        refreshed_ep = session.get(Episode, ep.id)
        assert refreshed_season is not None
        assert refreshed_season.myanimelist_id == 8888
        assert refreshed_ep is not None
        assert refreshed_ep.myanimelist_anime_id == 8888
        assert refreshed_ep.myanimelist_episode_number == 14


def test_watch_event_end_to_end_mal_push_with_agent_config_and_logs(
    tmp_path: Path, caplog
) -> None:
    import threading

    from lan_streamer.providers.myanimelist import myanimelist_client
    from sqlalchemy.orm import Session

    client, config, engine = _build_test_client(tmp_path)
    config.set("myanimelist_client_id", "cid-123")
    config.set("myanimelist_access_token", "tok-abc")

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=1,
            name="Season 1",
            myanimelist_id=5555,
        )
        session.add(season)
        session.flush()
        ep = Episode(
            season_id=season.id,
            episode_number=3,
            path="/media/anime/Test Anime/S01E03.mkv",
            myanimelist_anime_id=5555,
            myanimelist_episode_number=3,
        )
        session.add(ep)
        session.commit()

    called = threading.Event()
    recorded_calls: list[tuple[int, int]] = []

    def _fake_update(anime_id: int, num_watched: int, total_episodes: int = 0) -> bool:
        recorded_calls.append((anime_id, num_watched))
        called.set()
        return True

    with (
        patch.object(
            myanimelist_client, "update_watched_status", side_effect=_fake_update
        ),
        caplog.at_level("INFO"),
    ):
        resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/anime/Test Anime/S01E03.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp.status_code == 201
        assert called.wait(timeout=2.0)

    assert recorded_calls == [(5555, 3)]
    assert "Collected MyAnimeList watch updates: {5555: 3}" in caplog.text
    assert "Dispatching MyAnimeList watch updates: {5555: 3}" in caplog.text
    assert "Triggering background MyAnimeList push for anime_id=5555" in caplog.text


def test_watch_event_skips_mal_push_when_unauthenticated_and_logs(
    tmp_path: Path, caplog
) -> None:
    from lan_streamer.providers.myanimelist import myanimelist_client
    from sqlalchemy.orm import Session

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=1,
            name="Season 1",
            myanimelist_id=5555,
        )
        session.add(season)
        session.flush()
        ep = Episode(
            season_id=season.id,
            episode_number=2,
            path="/media/anime/Test Anime/S01E02.mkv",
        )
        session.add(ep)
        session.commit()

    with (
        patch.object(myanimelist_client, "update_watched_status") as mock_update,
        caplog.at_level("INFO"),
    ):
        resp = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/anime/Test Anime/S01E02.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp.status_code == 201
        mock_update.assert_not_called()

    assert "Skipping MyAnimeList push for anime_id=5555" in caplog.text


def test_watch_event_unwatched_movie_and_dispatch_error(tmp_path: Path, caplog) -> None:
    from sqlalchemy.orm import Session

    from scan_agent.db.models import Movie

    client, _, engine = _build_test_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Anime", media_type="anime", root_path="/media/anime")
        session.add(lib)
        session.flush()
        series = Series(library_id=lib.id, name="Test Anime", folder_name="Test Anime")
        session.add(series)
        session.flush()
        season = Season(
            series_id=series.id,
            season_number=1,
            name="Season 1",
            myanimelist_id=5555,
        )
        session.add(season)
        session.flush()
        ep = Episode(
            season_id=season.id,
            episode_number=1,
            path="/media/anime/Test Anime/S01E01.mkv",
            watched=True,
        )
        movie = Movie(
            library_id=lib.id,
            name="Anime Movie",
            folder_name="Anime Movie",
            path="/media/anime/Anime Movie/movie.mkv",
            myanimelist_anime_id=4444,
        )
        session.add_all([ep, movie])
        session.commit()

    with patch(
        "lan_streamer.providers.myanimelist.trigger_mal_push_async"
    ) as mock_push:
        resp_unwatched = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "episode",
                "path": "/media/anime/Test Anime/S01E01.mkv",
                "event": "unwatched",
                "watched": False,
            },
        )
        assert resp_unwatched.status_code == 201
        mock_push.assert_not_called()

        resp_movie = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "movie",
                "path": "/media/anime/Anime Movie/movie.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp_movie.status_code == 201
        mock_push.assert_called_once_with(4444, 1)

    with (
        patch(
            "lan_streamer.providers.myanimelist.trigger_mal_push_async",
            side_effect=RuntimeError("dispatch boom"),
        ),
        caplog.at_level("WARNING"),
    ):
        resp_err = client.post(
            "/api/v1/watch/events",
            json={
                "media_type": "movie",
                "path": "/media/anime/Anime Movie/movie.mkv",
                "event": "complete",
                "watched": True,
            },
        )
        assert resp_err.status_code == 201

    assert "Failed to dispatch MyAnimeList watch updates" in caplog.text
