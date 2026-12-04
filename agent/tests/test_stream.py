"""Tests for video streaming, HTTP range direct play, HLS remux, and WebVTT subtitles."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from scan_agent.api.main import create_app
from scan_agent.db.connection import get_session
from scan_agent.db.models import MediaFile
from scan_agent.db.repository import add_subtitle, upsert_library
from scan_agent.stream.hls import (
    HlsSessionManager,
    convert_srt_to_vtt,
    is_direct_play_compatible,
)

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI
    from sqlalchemy.engine import Engine

    from scan_agent.config import AgentConfig


@pytest.fixture
def stream_app(agent_config: AgentConfig, database_engine: Engine) -> FastAPI:
    return create_app(agent_config=agent_config, engine=database_engine)


@pytest.fixture
def stream_client(stream_app: FastAPI) -> TestClient:
    return TestClient(stream_app)


def test_convert_srt_to_vtt() -> None:
    srt_text = (
        "\ufeff1\r\n"
        "00:00:01,250 --> 00:00:03,500\r\n"
        "Hello world!\r\n\r\n"
        "2\r\n"
        "00:01:02,000 --> 00:01:04,123\r\n"
        "Second line\r\n"
    )
    vtt = convert_srt_to_vtt(srt_text)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:01.250 --> 00:00:03.500" in vtt
    assert "00:01:02.000 --> 00:01:04.123" in vtt


def test_is_direct_play_compatible(tmp_path: Path) -> None:
    assert is_direct_play_compatible(tmp_path / "movie.mp4", "h264") is True
    assert is_direct_play_compatible(tmp_path / "movie.mp4", "hevc") is False
    assert is_direct_play_compatible(tmp_path / "movie.mkv", "h264") is False
    assert is_direct_play_compatible(tmp_path / "movie.webm", "vp9") is True


def test_build_ffmpeg_command_copy_vs_transcode(tmp_path: Path) -> None:
    manager = HlsSessionManager()
    copy_cmd = manager.build_ffmpeg_command(
        ffmpeg_binary="ffmpeg",
        media_path=tmp_path / "show.mkv",
        output_directory=tmp_path / "hls",
        video_codec="h264",
        start_seconds=42.5,
    )
    assert "-ss" in copy_cmd
    assert "42.500" in copy_cmd
    assert copy_cmd[copy_cmd.index("-c:v") + 1] == "copy"
    assert copy_cmd[copy_cmd.index("-c:a") + 1] == "aac"

    transcode_cmd = manager.build_ffmpeg_command(
        ffmpeg_binary="ffmpeg",
        media_path=tmp_path / "show.mkv",
        output_directory=tmp_path / "hls",
        video_codec="hevc",
        start_seconds=0.0,
    )
    assert "-ss" not in transcode_cmd
    assert transcode_cmd[transcode_cmd.index("-c:v") + 1] == "libx264"


def _seed_movie_with_file(
    stream_app: FastAPI, file_path: Path, codec: str, container: str
) -> int:
    engine = stream_app.state.engine
    with get_session(engine) as session:
        upsert_library(
            session,
            {
                "name": "Movies",
                "media_type": "movie",
                "root_path": str(file_path.parent),
                "items": {
                    "Stream Test Movie": {
                        "type": "movie",
                        "folder_name": "Stream Test Movie",
                        "path": str(file_path),
                        "versions": [
                            {
                                "path": str(file_path),
                                "size": file_path.stat().st_size,
                                "duration_seconds": 120,
                                "codec": codec,
                                "resolution": "1920x1080",
                                "container": container,
                            }
                        ],
                    }
                },
            },
        )
        media_file = (
            session.query(MediaFile).filter(MediaFile.path == str(file_path)).one()
        )
        media_file.codec = codec
        media_file.container = container
        session.flush()
        return int(media_file.media_id)


def test_stream_info_direct_play_range_and_vtt(
    stream_app: FastAPI, stream_client: TestClient, tmp_path: Path
) -> None:
    movie_file = tmp_path / "movie.mp4"
    movie_file.write_bytes(b"0123456789ABCDEF")
    subtitle_file = tmp_path / "movie.en.srt"
    subtitle_file.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHi there\n", encoding="utf-8"
    )

    movie_id = _seed_movie_with_file(
        stream_app, movie_file, codec="h264", container="mp4"
    )
    with get_session(stream_app.state.engine) as session:
        sub_row = add_subtitle(
            session, "movie", movie_id, str(subtitle_file), "en", "opensubtitles"
        )
        subtitle_id = sub_row["id"]

    info = stream_client.get(f"/api/v1/stream/movie/{movie_id}/info")
    assert info.status_code == 200
    payload = info.json()
    assert payload["mode"] == "direct"
    assert payload["codec"] == "h264"
    assert len(payload["subtitles"]) == 1
    assert (
        payload["subtitles"][0]["url"] == f"/api/v1/stream/subtitles/{subtitle_id}.vtt"
    )

    full = stream_client.get(f"/api/v1/stream/movie/{movie_id}/direct")
    assert full.status_code == 200
    assert full.content == b"0123456789ABCDEF"

    partial = stream_client.get(
        f"/api/v1/stream/movie/{movie_id}/direct",
        headers={"Range": "bytes=2-5"},
    )
    assert partial.status_code == 206
    assert partial.headers["Content-Range"] == "bytes 2-5/16"
    assert partial.content == b"2345"

    bad_range = stream_client.get(
        f"/api/v1/stream/movie/{movie_id}/direct",
        headers={"Range": "bytes=999-1000"},
    )
    assert bad_range.status_code == 416

    vtt = stream_client.get(f"/api/v1/stream/subtitles/{subtitle_id}.vtt")
    assert vtt.status_code == 200
    assert "text/vtt" in vtt.headers["content-type"]
    assert "00:00:00.000 --> 00:00:01.000" in vtt.text


def test_stream_hls_lifecycle(
    stream_app: FastAPI, stream_client: TestClient, tmp_path: Path
) -> None:
    mkv_file = tmp_path / "movie.mkv"
    mkv_file.write_bytes(b"dummy mkv")
    movie_id = _seed_movie_with_file(
        stream_app, mkv_file, codec="h264", container="matroska"
    )

    info = stream_client.get(f"/api/v1/stream/movie/{movie_id}/info")
    assert info.status_code == 200
    assert info.json()["mode"] == "hls"

    fake_process = MagicMock()
    fake_process.poll.return_value = None

    def fake_popen(command: list[str], **_kwargs: Any) -> MagicMock:
        playlist_path = tmp_path / "unused"
        for arg in command:
            if arg.endswith("index.m3u8"):
                playlist_path = type(mkv_file)(arg)
                break
        playlist_path.write_text(
            "#EXTM3U\n#EXTINF:4.0,\nseg_00000.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        (playlist_path.parent / "seg_00000.ts").write_bytes(b"TSDATA")
        return fake_process

    with (
        patch("scan_agent.stream.hls.shutil.which", return_value="/usr/bin/ffmpeg"),
        patch("scan_agent.stream.hls.subprocess.Popen", side_effect=fake_popen),
    ):
        started = stream_client.post(
            f"/api/v1/stream/movie/{movie_id}/hls", params={"start_seconds": 10}
        )
        assert started.status_code == 200
        session_id = started.json()["session_id"]

        playlist = stream_client.get(f"/api/v1/stream/hls/{session_id}/index.m3u8")
        assert playlist.status_code == 200
        assert "seg_00000.ts" in playlist.text

        segment = stream_client.get(f"/api/v1/stream/hls/{session_id}/seg_00000.ts")
        assert segment.status_code == 200
        assert segment.content == b"TSDATA"

        traversal = stream_client.get(f"/api/v1/stream/hls/{session_id}/..%2Fsecret.ts")
        assert traversal.status_code == 404

        stopped = stream_client.delete(f"/api/v1/stream/hls/{session_id}")
        assert stopped.status_code == 200
        assert stopped.json()["stopped"] is True
        fake_process.terminate.assert_called_once()
