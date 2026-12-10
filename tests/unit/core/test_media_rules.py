"""Unit tests for pure-Python lan_streamer.core.media_rules."""

from __future__ import annotations

from lan_streamer.core.media_rules import (
    derive_season_number,
    is_episode_unaired,
    media_file_values_to_version,
    merge_season_episodes,
    season_name_from_number,
    version_to_media_file_values,
)


def test_derive_season_number_and_name() -> None:
    assert derive_season_number("Specials") == 0
    assert derive_season_number("specials") == 0
    assert derive_season_number("Season 03") == 3
    assert derive_season_number("Unknown") == 1

    assert season_name_from_number(0) == "Specials"
    assert season_name_from_number(2) == "Season 2"


def test_version_dict_roundtrip() -> None:
    version = {
        "path": "/tv/show/s01e01.mkv",
        "size_bytes": 1024,
        "runtime": 1400,
        "video_codec": "hevc",
        "resolution": "1920x1080",
        "video_type": "mkv",
    }
    values = version_to_media_file_values(version)
    assert values == {
        "path": "/tv/show/s01e01.mkv",
        "size_bytes": 1024,
        "duration_seconds": 1400,
        "codec": "hevc",
        "resolution": "1920x1080",
        "container": "mkv",
    }
    restored = media_file_values_to_version(**values)
    assert restored["path"] == "/tv/show/s01e01.mkv"
    assert restored["video_codec"] == "hevc"
    assert restored["runtime"] == 1400


def test_is_episode_unaired() -> None:
    assert (
        is_episode_unaired(
            "2099-01-01", has_media_files=True, has_path=True, today_iso="2026-12-09"
        )
        is True
    )
    assert (
        is_episode_unaired(
            "2020-01-01", has_media_files=False, has_path=False, today_iso="2026-12-09"
        )
        is False
    )
    assert (
        is_episode_unaired(
            None, has_media_files=False, has_path=False, today_iso="2026-12-09"
        )
        is True
    )
    assert (
        is_episode_unaired(
            "",
            has_media_files=True,
            has_path=True,
            is_missing=True,
            today_iso="2026-12-09",
        )
        is True
    )


def test_merge_season_episodes_combines_versions_and_preserves_watched() -> None:
    existing = [
        {
            "episode_number": 1,
            "path": "/root1/s01e01.mkv",
            "watched": True,
            "last_played_at": 200.0,
            "versions": [{"path": "/root1/s01e01.mkv"}],
        }
    ]
    incoming = [
        {
            "episode_number": 1,
            "path": "/root2/s01e01.mp4",
            "watched": False,
            "last_played_at": 100.0,
            "versions": [{"path": "/root2/s01e01.mp4"}],
        },
        {
            "episode_number": 2,
            "path": "/root2/s01e02.mkv",
            "versions": [{"path": "/root2/s01e02.mkv"}],
        },
    ]
    merged = merge_season_episodes(existing, incoming, preserve_watched=True)
    assert len(merged) == 2
    assert merged[0]["watched"] is True
    assert [v["path"] for v in merged[0]["versions"]] == [
        "/root1/s01e01.mkv",
        "/root2/s01e01.mp4",
    ]
