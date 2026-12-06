"""Unit tests for file_property_scanner.py — ffprobe stream selection and technical metadata."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from lan_streamer.scanner.file_property_scanner import (
    _select_primary_video_stream,
    get_detailed_file_info,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_select_primary_video_stream_skips_high_res_attached_pic() -> None:
    """Embedded cover art (attached_pic=1) must be ignored even if larger than the video."""
    streams: list[dict[str, Any]] = [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1920,
            "height": 1080,
            "disposition": {"default": 0, "attached_pic": 0},
        },
        {
            "index": 1,
            "codec_type": "video",
            "codec_name": "mjpeg",
            "width": 2000,
            "height": 3000,
            "disposition": {"default": 0, "attached_pic": 1},
        },
    ]

    selected = _select_primary_video_stream(streams)
    assert selected is not None
    assert selected["index"] == 0
    assert selected["codec_name"] == "h264"


def test_select_primary_video_stream_prefers_default_stream() -> None:
    """A video stream marked disposition.default=1 is preferred over secondary streams."""
    streams: list[dict[str, Any]] = [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "hevc",
            "width": 3840,
            "height": 2160,
            "disposition": {"default": 1, "attached_pic": 0},
        },
        {
            "index": 1,
            "codec_type": "video",
            "codec_name": "h264",
            "width": 640,
            "height": 360,
            "disposition": {"default": 0, "attached_pic": 0},
        },
    ]

    selected = _select_primary_video_stream(streams)
    assert selected is not None
    assert selected["index"] == 0
    assert selected["width"] == 3840


def test_select_primary_video_stream_falls_back_to_highest_resolution() -> None:
    """When no stream is marked default, the highest-resolution video stream wins."""
    streams: list[dict[str, Any]] = [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "h264",
            "width": 640,
            "height": 360,
        },
        {
            "index": 1,
            "codec_type": "video",
            "codec_name": "hevc",
            "width": 3840,
            "height": 2160,
        },
    ]

    selected = _select_primary_video_stream(streams)
    assert selected is not None
    assert selected["index"] == 1
    assert selected["codec_name"] == "hevc"


def test_select_primary_video_stream_returns_none_when_only_attached_pic() -> None:
    """If only attached_pic streams exist, no primary video stream is returned."""
    streams: list[dict[str, Any]] = [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "mjpeg",
            "width": 640,
            "height": 360,
            "disposition": {"attached_pic": 1},
        }
    ]

    assert _select_primary_video_stream(streams) is None


def test_get_detailed_file_info_keeps_4k_resolution_with_trailing_thumbnail_stream(
    tmp_path: Path,
) -> None:
    """A trailing 640x360 stream must not overwrite the main 4K stream's resolution."""
    movie_file = tmp_path / "movie.mkv"
    movie_file.write_bytes(b"fake mkv content")

    ffprobe_payload: dict[str, Any] = {
        "format": {"duration": "7200.0", "bit_rate": "25000000"},
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 3840,
                "height": 2160,
                "disposition": {"default": 1, "attached_pic": 0},
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "truehd",
                "tags": {"language": "eng", "title": "English Atmos"},
            },
            {
                "index": 2,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "eng", "title": "English"},
            },
            {
                "index": 3,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "width": 640,
                "height": 360,
                "disposition": {"default": 0, "attached_pic": 1},
            },
        ],
    }

    completed = subprocess.CompletedProcess(
        args=["ffprobe"],
        returncode=0,
        stdout=json.dumps(ffprobe_payload),
        stderr="",
    )

    with (
        patch(
            "lan_streamer.scanner.file_property_scanner._get_ffprobe_command",
            return_value="ffprobe",
        ),
        patch(
            "lan_streamer.scanner.file_property_scanner.subprocess.run",
            return_value=completed,
        ),
    ):
        info = get_detailed_file_info(str(movie_file))

    assert info["resolution"] == "3840x2160"
    assert info["video_codec"] == "hevc"
    assert info["runtime"] == 120
    assert len(info["audio_tracks"]) == 1
    assert len(info["subtitle_tracks"]) == 1
