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
