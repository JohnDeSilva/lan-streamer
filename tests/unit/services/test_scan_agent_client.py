"""Unit tests for desktop client's ScanAgentClient service."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from lan_streamer.services.scan_agent_client import (
    DESKTOP_CLIENT_IDENTIFIER,
    ScanAgentClient,
    ScanAgentConnectionError,
    normalize_agent_url,
)


def test_normalize_agent_url() -> None:
    assert normalize_agent_url("http://127.0.0.1:8800/") == "http://127.0.0.1:8800"
    assert normalize_agent_url("https://127.0.0.1:8800") == "https://127.0.0.1:8800"
    assert normalize_agent_url("127.0.0.1:8800") == "http://127.0.0.1:8800"
    assert (
        normalize_agent_url("   http://127.0.0.1:8800/   ") == "http://127.0.0.1:8800"
    )

    with pytest.raises(ValueError, match="Invalid agent URL"):
        normalize_agent_url("")


def test_check_agent_health_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "status": "ok",
        "tmdb_configured": True,
        "libraries": 3,
    }

    with patch("requests.get", return_value=mock_response) as mock_get:
        health_payload = client.check_agent_health("http://127.0.0.1:8800")
        assert health_payload["status"] == "ok"
        assert health_payload["libraries"] == 3
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/health",
            timeout=5.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_check_agent_health_connection_error() -> None:
    client = ScanAgentClient()
    with (
        patch(
            "requests.get", side_effect=requests.RequestException("Connection refused")
        ),
        pytest.raises(
            ScanAgentConnectionError, match="Could not connect to scan agent"
        ),
    ):
        client.check_agent_health("http://127.0.0.1:8800")


def test_check_agent_health_bad_status_code() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 500
    mock_response.text = "Internal Server Error"

    with (
        patch("requests.get", return_value=mock_response),
        pytest.raises(ScanAgentConnectionError, match="returned HTTP 500"),
    ):
        client.check_agent_health("http://127.0.0.1:8800")


def test_fetch_agent_libraries_success() -> None:
    client = ScanAgentClient()
    mock_response_404 = MagicMock()
    mock_response_404.status_code = 404
    mock_response_200 = MagicMock()
    mock_response_200.status_code = 200
    mock_response_200.json.return_value = [
        {
            "id": "lib-tv-01",
            "name": "TV Shows",
            "media_type": "series",
            "root_path": "/media/tv",
            "enabled": True,
        }
    ]

    with patch(
        "requests.get", side_effect=[mock_response_404, mock_response_200]
    ) as mock_get:
        libraries_list = client.fetch_agent_libraries("http://127.0.0.1:8800")
        assert len(libraries_list) == 1
        assert libraries_list[0]["name"] == "TV Shows"
        assert libraries_list[0]["root_path"] == "/media/tv"
        assert mock_get.call_count == 2


def test_fetch_media_sources_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = [
        {
            "id": "src-tv-01",
            "name": "TV Shows",
            "media_type": "tv",
            "root_path": "/media/tv",
            "enabled": True,
        }
    ]

    with patch("requests.get", return_value=mock_response) as mock_get:
        sources_list = client.fetch_media_sources("http://127.0.0.1:8800")
        assert len(sources_list) == 1
        assert sources_list[0]["name"] == "TV Shows"
        assert sources_list[0]["root_path"] == "/media/tv"
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/sources",
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_fetch_library_items_success() -> None:
    client = ScanAgentClient()
    mock_response_404 = MagicMock()
    mock_response_404.status_code = 404
    mock_response_200 = MagicMock()
    mock_response_200.status_code = 200
    mock_response_200.json.return_value = {
        "Test Show": {
            "name": "Test Show",
            "seasons": {},
        }
    }

    with patch(
        "requests.get", side_effect=[mock_response_404, mock_response_200]
    ) as mock_get:
        items = client.fetch_library_items("http://127.0.0.1:8800", "lib-tv-01")
        assert "Test Show" in items
        assert mock_get.call_count == 2


def test_fetch_source_items_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "Test Show": {
            "name": "Test Show",
            "seasons": {},
        }
    }

    with patch("requests.get", return_value=mock_response) as mock_get:
        items = client.fetch_source_items("http://127.0.0.1:8800", "src-tv-01")
        assert "Test Show" in items
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/sources/src-tv-01/items",
            timeout=30.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_fetch_library_items_connection_error() -> None:
    client = ScanAgentClient()
    with (
        patch("requests.get", side_effect=requests.RequestException("boom")),
        pytest.raises(ScanAgentConnectionError, match="Could not fetch source items"),
    ):
        client.fetch_library_items("http://127.0.0.1:8800", "lib-tv-01")


def test_fetch_library_items_bad_status_code() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 404
    mock_response.text = "Not Found"

    with (
        patch("requests.get", return_value=mock_response),
        pytest.raises(ScanAgentConnectionError, match="returned HTTP 404"),
    ):
        client.fetch_library_items("http://127.0.0.1:8800", "lib-tv-01")


def test_fetch_library_items_invalid_payload() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = ["not", "a", "dict"]

    with (
        patch("requests.get", return_value=mock_response),
        pytest.raises(ScanAgentConnectionError, match="Expected dictionary"),
    ):
        client.fetch_library_items("http://127.0.0.1:8800", "lib-tv-01")


def test_download_poster_empty() -> None:
    client = ScanAgentClient()
    assert client.download_poster("http://127.0.0.1:8800", "") == ""
    assert client.download_poster("http://127.0.0.1:8800", "   ") == ""


def test_download_poster_local_file_exists(tmp_path) -> None:
    client = ScanAgentClient()
    local_image = tmp_path / "poster.jpg"
    local_image.write_bytes(b"existing_bytes")

    with patch("requests.get") as mock_get:
        result_path = client.download_poster(
            "http://127.0.0.1:8800", str(local_image), str(tmp_path)
        )
        assert result_path == str(local_image)
        mock_get.assert_not_called()


def test_download_poster_success(tmp_path) -> None:
    client = ScanAgentClient()
    destination_dir = tmp_path / "cache_images"
    destination_dir.mkdir()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = b"fake_image_bytes"

    with patch("requests.get", return_value=mock_response) as mock_get:
        result_path = client.download_poster(
            "http://127.0.0.1:8800",
            "/agent/cache/images/tmdb_series_42.jpg",
            local_destination_directory=str(destination_dir),
        )
        expected_saved_file = destination_dir / "tmdb_series_42.jpg"
        assert result_path == str(expected_saved_file)
        assert expected_saved_file.read_bytes() == b"fake_image_bytes"
        assert mock_get.called


def test_download_poster_reuses_cached_file_without_network(tmp_path) -> None:
    client = ScanAgentClient()
    destination_dir = tmp_path / "cache_images"
    destination_dir.mkdir()
    cached_file = destination_dir / "tmdb_series_42.jpg"
    cached_file.write_bytes(b"already_cached_bytes")

    with patch("requests.get") as mock_get:
        result_path = client.download_poster(
            "http://127.0.0.1:8800",
            "/agent/cache/images/tmdb_series_42.jpg",
            local_destination_directory=str(destination_dir),
        )
        assert result_path == str(cached_file)
        mock_get.assert_not_called()


def test_download_poster_failure(tmp_path) -> None:
    client = ScanAgentClient()
    destination_dir = tmp_path / "cache_images"
    destination_dir.mkdir()

    mock_response = MagicMock()
    mock_response.status_code = 404

    with patch("requests.get", return_value=mock_response):
        result_path = client.download_poster(
            "http://127.0.0.1:8800",
            "/agent/cache/images/missing.jpg",
            local_destination_directory=str(destination_dir),
        )
        assert result_path == ""


def test_fetch_library_items_quotes_identifier() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {}

    with patch("requests.get", return_value=mock_response) as mock_get:
        client.fetch_library_items("http://127.0.0.1:8800", "Anime & Cartoons")
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/sources/Anime%20%26%20Cartoons/items",
            timeout=30.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_fetch_agent_config_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "scheduled_scan_interval_hours": 4,
        "scheduled_scan_enabled": True,
        "filesystem_watching_enabled": True,
        "filesystem_watching_debounce_seconds": 30,
    }

    with patch("requests.get", return_value=mock_response) as mock_get:
        payload = client.fetch_agent_config("http://127.0.0.1:8800")
        assert payload["scheduled_scan_interval_hours"] == 4
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/config",
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_update_agent_config_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"scheduled_scan_interval_hours": 8}

    with patch("requests.put", return_value=mock_response) as mock_put:
        result = client.update_agent_config(
            "http://127.0.0.1:8800", {"scheduled_scan_interval_hours": 8}
        )
        assert result["scheduled_scan_interval_hours"] == 8
        mock_put.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/config",
            json={"scheduled_scan_interval_hours": 8},
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_fetch_scan_status_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"running": None, "last_job": {"id": 1}}

    with patch("requests.get", return_value=mock_response) as mock_get:
        status_payload = client.fetch_scan_status("http://127.0.0.1:8800")
        assert status_payload["running"] is None
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/scan/status",
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_trigger_agent_scan_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"id": 12, "status": "pending"}

    with patch("requests.post", return_value=mock_response) as mock_post:
        result = client.trigger_agent_scan(
            "http://127.0.0.1:8800",
            library_identifier="tv",
            pass_number=2,
            force_refresh=True,
        )
        assert result["id"] == 12
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/scan",
            json={
                "library_id": "tv",
                "pass_number": 2,
                "force_refresh": True,
            },
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_cancel_agent_scan_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"status": "cancelled"}

    with patch("requests.post", return_value=mock_response) as mock_post:
        result = client.cancel_agent_scan("http://127.0.0.1:8800")
        assert result["status"] == "cancelled"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/scan/cancel",
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_create_and_delete_agent_library() -> None:
    client = ScanAgentClient()
    post_response = MagicMock()
    post_response.status_code = 200
    post_response.json.return_value = {
        "id": "anime",
        "name": "Anime",
        "media_type": "anime",
        "root_path": "/media/anime",
    }

    with patch("requests.post", return_value=post_response) as mock_post:
        create_result = client.create_agent_library(
            "http://127.0.0.1:8800",
            name="Anime",
            media_type="anime",
            root_path="/media/anime",
        )
        assert create_result["id"] == "anime"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/libraries",
            json={
                "name": "Anime",
                "media_type": "anime",
                "root_path": "/media/anime",
                "root_paths": ["/media/anime"],
            },
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )

    delete_response = MagicMock()
    delete_response.status_code = 200
    delete_response.json.return_value = {"status": "deleted"}

    with patch("requests.delete", return_value=delete_response) as mock_delete:
        delete_result = client.delete_agent_library("http://127.0.0.1:8800", "anime")
        assert delete_result["status"] == "deleted"
        mock_delete.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/libraries/anime",
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_browse_filesystem_and_multi_root_create() -> None:
    client = ScanAgentClient()
    browse_response = MagicMock()
    browse_response.status_code = 200
    browse_response.json.return_value = {
        "current_path": "/media/tv",
        "parent_path": "/media",
        "directories": [{"name": "Season 1", "path": "/media/tv/Season 1"}],
        "shortcuts": ["/media", "/data"],
    }

    with patch("requests.get", return_value=browse_response) as mock_get:
        listing = client.browse_filesystem(
            "http://127.0.0.1:8800", directory_path="/media/tv"
        )
        assert listing["current_path"] == "/media/tv"
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/filesystem/browse?path=/media/tv",
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
            timeout=10.0,
        )

    post_response = MagicMock()
    post_response.status_code = 201
    post_response.json.return_value = {
        "id": "tv-shows",
        "name": "TV Shows",
        "media_type": "tv",
        "root_path": "/media/tv",
        "root_paths": ["/media/tv", "/archive/tv"],
    }
    with patch("requests.post", return_value=post_response) as mock_post:
        created = client.create_agent_library(
            "http://127.0.0.1:8800",
            name="TV Shows",
            media_type="tv",
            root_path="/media/tv",
            root_paths=["/media/tv", "/archive/tv"],
        )
        assert created["root_paths"] == ["/media/tv", "/archive/tv"]
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/libraries",
            json={
                "name": "TV Shows",
                "media_type": "tv",
                "root_path": "/media/tv",
                "root_paths": ["/media/tv", "/archive/tv"],
            },
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_create_and_delete_agent_source() -> None:
    client = ScanAgentClient()
    post_response = MagicMock()
    post_response.status_code = 201
    post_response.json.return_value = {
        "id": "anime",
        "name": "Anime",
        "media_type": "anime",
        "root_path": "/media/anime",
    }

    with patch("requests.post", return_value=post_response) as mock_post:
        create_result = client.create_agent_source(
            "http://127.0.0.1:8800",
            name="Anime",
            media_type="anime",
            root_path="/media/anime",
        )
        assert create_result["id"] == "anime"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/sources",
            json={
                "name": "Anime",
                "media_type": "anime",
                "root_path": "/media/anime",
                "root_paths": ["/media/anime"],
            },
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )

    delete_response = MagicMock()
    delete_response.status_code = 204

    with patch("requests.delete", return_value=delete_response) as mock_delete:
        delete_result = client.delete_agent_source("http://127.0.0.1:8800", "anime")
        assert delete_result["status"] == "deleted"
        mock_delete.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/sources/anime",
            timeout=10.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
        )


def test_record_watch_event_and_sync() -> None:
    client = ScanAgentClient()
    mock_post_response = MagicMock()
    mock_post_response.status_code = 201
    mock_post_response.json.return_value = {"event": "complete", "status": "recorded"}

    with patch("requests.post", return_value=mock_post_response) as mock_post:
        result = client.record_watch_event(
            agent_url="http://127.0.0.1:8800",
            media_type="episode",
            path="/media/anime/Show/S01E01.mkv",
            event="complete",
            watched=True,
            position_seconds=123.4,
        )
        assert result["status"] == "recorded"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/watch/events",
            json={
                "media_type": "episode",
                "event": "complete",
                "client_id": DESKTOP_CLIENT_IDENTIFIER,
                "path": "/media/anime/Show/S01E01.mkv",
                "position_seconds": 123.4,
                "watched": True,
            },
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
            timeout=10.0,
        )

    # Test bulk sync
    sync_mock_response = MagicMock()
    sync_mock_response.status_code = 200
    sync_mock_response.json.return_value = {"status": "synced", "updated_count": 2}

    with patch("requests.post", return_value=sync_mock_response) as mock_sync_post:
        sync_result = client.sync_watch_events(
            agent_url="http://127.0.0.1:8800",
            events=[
                {"media_type": "episode", "path": "/p1", "watched": True},
                {"media_type": "episode", "path": "/p2", "watched": False},
            ],
        )
        assert sync_result["status"] == "synced"
        mock_sync_post.assert_called_once()


def test_apply_manual_metadata_mappings() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "status": "applied",
        "stats": {"modified_episodes": 1},
    }

    with patch("requests.post", return_value=mock_response) as mock_post:
        result = client.apply_manual_metadata_mappings(
            agent_url="http://127.0.0.1:8800",
            episode_mappings=[
                {
                    "path": "/media/anime/Show/S01E01.mkv",
                    "myanimelist_id": 500,
                    "myanimelist_anime_id": 500,
                    "myanimelist_episode_number": 1,
                    "watched": True,
                }
            ],
        )
        assert result["status"] == "applied"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/services/metadata/episodes/manual-map",
            json={
                "episode_mappings": [
                    {
                        "path": "/media/anime/Show/S01E01.mkv",
                        "myanimelist_id": 500,
                        "myanimelist_anime_id": 500,
                        "myanimelist_episode_number": 1,
                        "watched": True,
                    }
                ]
            },
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
            timeout=15.0,
        )


def test_match_metadata_with_id_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 202
    mock_response.json.return_value = {
        "status": "accepted",
        "rescan_required": False,
        "media": {"tmdb_identifier": "999"},
    }

    with patch("requests.post", return_value=mock_response) as mock_post:
        result = client.match_metadata(
            agent_url="http://127.0.0.1:8800",
            media_type="series",
            tmdb_identifier="999",
            media_identifier=42,
        )
        assert result["status"] == "accepted"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/services/metadata/series/42/match",
            json={
                "tmdb_identifier": "999",
                "media_id": 42,
                "media_identifier": 42,
            },
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
            timeout=30.0,
        )


def test_match_metadata_unscoped_success() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "status": "accepted",
        "rescan_required": False,
    }

    with patch("requests.post", return_value=mock_response) as mock_post:
        result = client.match_metadata(
            agent_url="http://127.0.0.1:8800",
            media_type="movie",
            tmdb_identifier="555",
            name="Movie Title",
            path="/remote/media/movies/Movie.mkv",
        )
        assert result["status"] == "accepted"
        mock_post.assert_called_once_with(
            "http://127.0.0.1:8800/api/v1/services/metadata/movie/match",
            json={
                "tmdb_identifier": "555",
                "name": "Movie Title",
                "path": "/remote/media/movies/Movie.mkv",
            },
            headers={
                "Accept": "application/json",
                "User-Agent": "LanStreamer-Desktop/1.0",
            },
            timeout=30.0,
        )


def test_match_metadata_error_handling() -> None:
    client = ScanAgentClient()
    mock_response = MagicMock()
    mock_response.status_code = 404
    mock_response.text = "Not found"

    with (
        patch("requests.post", return_value=mock_response),
        pytest.raises(ScanAgentConnectionError, match="returned HTTP 404"),
    ):
        client.match_metadata(
            agent_url="http://127.0.0.1:8800",
            media_type="series",
            tmdb_identifier="999",
            media_identifier=9999,
        )

    with (
        patch("requests.post", side_effect=requests.RequestException("Timeout")),
        pytest.raises(ScanAgentConnectionError, match="Could not apply metadata match"),
    ):
        client.match_metadata(
            agent_url="http://127.0.0.1:8800",
            media_type="series",
            tmdb_identifier="999",
            media_identifier=9999,
        )


def test_sync_watch_events_tags_events_with_client_identifier() -> None:
    """Bulk watch syncs must be tagged so their SSE echoes can be suppressed."""
    client = ScanAgentClient()
    mock_post_response = MagicMock()
    mock_post_response.status_code = 200
    mock_post_response.json.return_value = {"status": "synced", "updated_count": 1}

    with patch("requests.post", return_value=mock_post_response) as mock_post:
        result = client.sync_watch_events(
            agent_url="http://127.0.0.1:8800",
            events=[{"media_type": "episode", "path": "/media/a.mkv", "watched": True}],
        )

    assert result["status"] == "synced"
    posted_events = mock_post.call_args[1]["json"]
    assert posted_events[0]["client_id"] == DESKTOP_CLIENT_IDENTIFIER
    assert posted_events[0]["path"] == "/media/a.mkv"


def test_tmdb_proxy_endpoints() -> None:
    client = ScanAgentClient()

    search_resp = MagicMock()
    search_resp.status_code = 200
    search_resp.json.return_value = {"matches": [{"id": 100, "name": "Test Show"}]}
    with patch("requests.get", return_value=search_resp) as mock_get:
        matches = client.search_tmdb_metadata(
            "http://127.0.0.1:8800", "Test Show", media_type="series", limit=15
        )
        assert matches == [{"id": 100, "name": "Test Show"}]
        assert (
            "http://127.0.0.1:8800/api/v1/services/metadata/search"
            in mock_get.call_args[0][0]
        )

    seasons_resp = MagicMock()
    seasons_resp.status_code = 200
    seasons_resp.json.return_value = {"seasons": [{"season_number": 1}]}
    with patch("requests.get", return_value=seasons_resp) as mock_get:
        seasons = client.get_tmdb_series_seasons("http://127.0.0.1:8800", 100)
        assert seasons == [{"season_number": 1}]
        assert (
            mock_get.call_args[0][0]
            == "http://127.0.0.1:8800/api/v1/services/metadata/tmdb/series/100/seasons"
        )

    episodes_resp = MagicMock()
    episodes_resp.status_code = 200
    episodes_resp.json.return_value = {"episodes": [{"episode_number": 1}]}
    with patch("requests.get", return_value=episodes_resp) as mock_get:
        episodes = client.get_tmdb_season_episodes("http://127.0.0.1:8800", 100, 2)
        assert episodes == [{"episode_number": 1}]
        assert (
            mock_get.call_args[0][0]
            == "http://127.0.0.1:8800/api/v1/services/metadata/tmdb/series/100/episodes?season_number=2"
        )


def test_subtitle_proxy_endpoints() -> None:
    client = ScanAgentClient()

    search_resp = MagicMock()
    search_resp.status_code = 200
    search_resp.json.return_value = [{"attributes": {"language": "en"}}]
    with patch("requests.get", return_value=search_resp) as mock_get:
        results = client.search_subtitles(
            agent_url="http://127.0.0.1:8800",
            media_type="episode",
            media_id=42,
            query="Show S01E01",
            language="en",
        )
        assert len(results) == 1
        assert (
            mock_get.call_args[0][0]
            == "http://127.0.0.1:8800/api/v1/services/subtitles/search"
        )
        assert mock_get.call_args[1]["params"]["media_id"] == 42

    download_resp = MagicMock()
    download_resp.status_code = 200
    download_resp.json.return_value = {"path": "/media/Show/S01E01.en.srt"}
    with patch("requests.post", return_value=download_resp) as mock_post:
        saved = client.download_subtitle(
            agent_url="http://127.0.0.1:8800",
            file_identifier=99,
            media_type="episode",
            media_id=42,
            language="en",
        )
        assert saved["path"] == "/media/Show/S01E01.en.srt"
        assert (
            mock_post.call_args[0][0]
            == "http://127.0.0.1:8800/api/v1/services/subtitles/99/download"
        )
