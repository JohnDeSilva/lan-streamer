import contextlib
import functools
import json
import logging
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ffprobe_semaphore = threading.BoundedSemaphore(3)


@functools.lru_cache(maxsize=1)
def _get_ffprobe_command() -> str:
    """
    Resolves the ffprobe command or path, checking standard PATH and typical fallback locations.
    """
    logger.debug("Resolving ffprobe command path...")
    # 1. Check standard PATH
    path_resolved = shutil.which("ffprobe")
    if path_resolved:
        logger.info(f"Resolved ffprobe command in system PATH: '{path_resolved}'")
        return path_resolved

    # 2. Check common installation directories on macOS/Linux
    common_paths = [
        "/opt/homebrew/bin/ffprobe",  # Apple Silicon Homebrew
        "/usr/local/bin/ffprobe",  # Intel Homebrew / standard Unix install
        "/opt/local/bin/ffprobe",  # MacPorts
    ]
    for path_str in common_paths:
        if os.path.exists(path_str) and os.access(path_str, os.X_OK):
            logger.info(f"Resolved ffprobe command via fallback path: '{path_str}'")
            return path_str

    # 3. Default back to 'ffprobe' and let the system attempt to resolve it
    logger.warning(
        "ffprobe command not found in PATH or standard installation locations. Defaulting to 'ffprobe'."
    )
    return "ffprobe"


def _extract_video_runtime(file_path: str) -> int | None:
    """
    Extracts video runtime in minutes directly from the video file itself.
    First attempts using ffprobe via subprocess for clean offline parsing,
    falling back to libvlc media parsing if ffprobe is unavailable.
    """
    if not file_path or not os.path.exists(file_path):
        return None

    try:
        with _ffprobe_semaphore:
            process_result: subprocess.CompletedProcess[str] = subprocess.run(
                [
                    _get_ffprobe_command(),
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    file_path,
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
        if process_result.returncode == 0 and process_result.stdout.strip():
            duration_seconds: float = float(process_result.stdout.strip())
            return round(duration_seconds / 60.0)
    except (
        OSError,
        subprocess.SubprocessError,
        subprocess.TimeoutExpired,
        ValueError,
    ) as error_instance:
        logger.debug(f"ffprobe extraction failed for '{file_path}': {error_instance}")

    try:
        import vlc

        vlc_instance: Any = vlc.Instance("--quiet")
        media_object: Any = vlc_instance.media_new(file_path)
        media_object.parse()
        duration_milliseconds: int = media_object.get_duration()
        if duration_milliseconds > 0:
            return round(duration_milliseconds / 60000.0)
    except (ImportError, OSError, ValueError, TypeError) as error_instance:
        logger.debug(f"vlc extraction failed for '{file_path}': {error_instance}")

    return None


def _select_primary_video_stream(
    streams: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Select the primary video stream, ignoring embedded cover art."""
    video_streams: list[dict[str, Any]] = []
    for stream in streams:
        if stream.get("codec_type") != "video":
            continue
        disposition: dict[str, Any] = stream.get("disposition") or {}
        if disposition.get("attached_pic") == 1:
            continue
        video_streams.append(stream)

    if not video_streams:
        return None

    default_streams: list[dict[str, Any]] = [
        stream
        for stream in video_streams
        if (stream.get("disposition") or {}).get("default") == 1
    ]
    candidates: list[dict[str, Any]] = default_streams or video_streams

    def _pixel_count(stream: dict[str, Any]) -> int:
        width: int = int(stream.get("width") or 0)
        height: int = int(stream.get("height") or 0)
        return width * height

    return max(candidates, key=_pixel_count)


def get_detailed_file_info(file_path: str) -> dict[str, Any]:
    """
    Extracts exhaustive technical metadata from a video file using ffprobe.
    Returns a dictionary containing resolution, codecs, track listings, and runtime.
    """
    info: dict[str, Any] = {
        "path": file_path,
        "size_bytes": None,
        "video_type": None,
        "resolution": None,
        "video_codec": None,
        "bit_rate": None,
        "audio_tracks": [],
        "subtitle_tracks": [],
        "runtime": None,
    }

    if not file_path:
        logger.debug("get_detailed_file_info: Empty file path provided.")
        return info

    if not os.path.exists(file_path):
        logger.warning(
            f"get_detailed_file_info: File path does not exist on disk: '{file_path}'"
        )
        return info

    path_obj = Path(file_path)
    try:
        info["size_bytes"] = path_obj.stat().st_size
    except OSError:
        logger.exception(
            f"get_detailed_file_info: Failed to read file stats/size for '{file_path}'"
        )

    suffix = path_obj.suffix
    info["video_type"] = suffix.upper().replace(".", "") if suffix else None

    try:
        with _ffprobe_semaphore:
            process_result = subprocess.run(
                [
                    _get_ffprobe_command(),
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    file_path,
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
        if process_result.returncode == 0:
            data = json.loads(process_result.stdout)
            streams = data.get("streams", [])
            format_data = data.get("format", {})

            # Extract runtime from duration
            duration_str = format_data.get("duration")
            if duration_str:
                try:
                    duration_seconds = float(duration_str)
                    info["runtime"] = round(duration_seconds / 60.0)
                except ValueError:
                    pass

            bit_rate_str = format_data.get("bit_rate")
            if bit_rate_str:
                with contextlib.suppress(ValueError):
                    info["bit_rate"] = int(bit_rate_str)
            if not info.get("bit_rate") and duration_str:
                try:
                    dur = float(duration_str)
                    if dur > 0 and info["size_bytes"] is not None:
                        info["bit_rate"] = round((info["size_bytes"] * 8) / dur)
                except ValueError, TypeError:
                    pass

            primary_video_stream = _select_primary_video_stream(streams)
            if primary_video_stream is not None:
                width = primary_video_stream.get("width")
                height = primary_video_stream.get("height")
                if width and height:
                    info["resolution"] = f"{width}x{height}"
                info["video_codec"] = primary_video_stream.get("codec_name", "unknown")

            for stream in streams:
                codec_type = stream.get("codec_type")
                if codec_type not in ("audio", "subtitle"):
                    continue
                codec_name = stream.get("codec_name", "unknown")
                tags = stream.get("tags", {})
                language = tags.get("language", "und")
                title = tags.get("title", "")

                track_info = {
                    "index": stream.get("index"),
                    "codec": codec_name,
                    "language": language,
                    "title": title,
                }

                if codec_type == "audio":
                    info["audio_tracks"].append(track_info)
                elif codec_type == "subtitle":
                    info["subtitle_tracks"].append(track_info)

    except (
        OSError,
        subprocess.SubprocessError,
        subprocess.TimeoutExpired,
        ValueError,
        TypeError,
    ):
        logger.exception(f"Failed to extract detailed info for {file_path}")

    if not info.get("runtime"):
        info["runtime"] = _extract_video_runtime(file_path)

    return info


def get_stub_file_info(file_path: str) -> dict[str, Any]:
    """
    Instantly returns basic size/type file info without doing heavy FFmpeg/ffprobe calls.
    Sets codec/resolution/runtime to default placeholder values.
    """
    info: dict[str, Any] = {
        "path": file_path,
        "size_bytes": None,
        "video_type": None,
        "resolution": "Unknown",
        "video_codec": "Unknown",
        "bit_rate": None,
        "audio_tracks": [],
        "subtitle_tracks": [],
        "runtime": 0,
    }

    if not file_path:
        return info

    path_obj = Path(file_path)
    try:
        if path_obj.exists():
            info["size_bytes"] = path_obj.stat().st_size
    except OSError:
        logger.exception(
            f"get_stub_file_info: Failed to read file stats/size for '{file_path}'"
        )

    suffix = path_obj.suffix
    info["video_type"] = suffix.upper().replace(".", "") if suffix else None

    return info
