"""On-the-fly ffmpeg HLS remux/transcode session manager and subtitle converter."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_SRT_TIMESTAMP_PATTERN = re.compile(
    r"(\d{2}:\d{2}:\d{2}),(\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}),(\d{3})"
)
_SAFE_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+\.ts$")

DIRECT_PLAY_CONTAINERS: frozenset[str] = frozenset({".mp4", ".m4v", ".mov", ".webm"})
DIRECT_PLAY_VIDEO_CODECS: frozenset[str] = frozenset(
    {"h264", "avc", "avc1", "vp8", "vp9", "av1"}
)
COPY_VIDEO_CODECS: frozenset[str] = frozenset({"h264", "avc", "avc1"})


def convert_srt_to_vtt(srt_text: str) -> str:
    """Convert SubRip (.srt) subtitle text into WebVTT (.vtt) format."""
    normalized = srt_text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    converted = _SRT_TIMESTAMP_PATTERN.sub(r"\1.\2 --> \3.\4", normalized)
    if converted.startswith("WEBVTT"):
        return converted
    return f"WEBVTT\n\n{converted}"


def is_direct_play_compatible(file_path: Path, video_codec: str | None) -> bool:
    """Return True when the container and video codec are natively browser-playable."""
    suffix = file_path.suffix.lower()
    if suffix not in DIRECT_PLAY_CONTAINERS:
        return False
    if not video_codec:
        return suffix in {".mp4", ".m4v", ".webm"}
    return video_codec.strip().lower() in DIRECT_PLAY_VIDEO_CODECS


@dataclass
class HlsSession:
    """Active ffmpeg HLS remux/transcode session."""

    session_identifier: str
    media_path: Path
    directory: Path
    process: subprocess.Popen[bytes]
    start_seconds: float = 0.0
    created_at: float = field(default_factory=time.monotonic)
    last_accessed_at: float = field(default_factory=time.monotonic)

    @property
    def playlist_path(self) -> Path:
        """Return the path to the generated HLS m3u8 playlist."""
        return self.directory / "index.m3u8"


class HlsSessionManager:
    """Manage ephemeral ffmpeg HLS sessions with idle eviction and cleanup."""

    def __init__(
        self,
        max_sessions: int = 4,
        idle_timeout_seconds: float = 1800.0,
        playlist_wait_seconds: float = 6.0,
    ) -> None:
        self._sessions: dict[str, HlsSession] = {}
        self._lock = threading.Lock()
        self._max_sessions = max_sessions
        self._idle_timeout_seconds = idle_timeout_seconds
        self._playlist_wait_seconds = playlist_wait_seconds

    def build_ffmpeg_command(
        self,
        ffmpeg_binary: str,
        media_path: Path,
        output_directory: Path,
        video_codec: str | None = None,
        start_seconds: float = 0.0,
    ) -> list[str]:
        """Build the ffmpeg command for HLS remux (H.264 copy) or transcode."""
        command: list[str] = [ffmpeg_binary, "-hide_banner", "-loglevel", "warning"]
        if start_seconds > 0:
            command.extend(["-ss", f"{start_seconds:.3f}"])
        command.extend(["-i", str(media_path)])

        normalized_codec = (video_codec or "").strip().lower()
        if normalized_codec in COPY_VIDEO_CODECS:
            command.extend(["-c:v", "copy"])
        else:
            command.extend(
                [
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "23",
                    "-pix_fmt",
                    "yuv420p",
                ]
            )

        command.extend(
            [
                "-c:a",
                "aac",
                "-ac",
                "2",
                "-b:a",
                "192k",
                "-sn",
                "-f",
                "hls",
                "-hls_time",
                "4",
                "-hls_list_size",
                "0",
                "-hls_flags",
                "independent_segments",
                "-hls_segment_filename",
                str(output_directory / "seg_%05d.ts"),
                str(output_directory / "index.m3u8"),
            ]
        )
        return command

    def start_session(
        self,
        media_path: Path,
        video_codec: str | None = None,
        start_seconds: float = 0.0,
    ) -> HlsSession:
        """Start an ffmpeg HLS session and wait briefly for the initial playlist."""
        ffmpeg_binary = shutil.which("ffmpeg")
        if not ffmpeg_binary:
            raise RuntimeError("ffmpeg binary not found on PATH")

        self.cleanup_expired_sessions()

        with self._lock:
            while len(self._sessions) >= self._max_sessions:
                oldest_identifier = min(
                    self._sessions,
                    key=lambda key: self._sessions[key].last_accessed_at,
                )
                oldest = self._sessions.pop(oldest_identifier)
                self._terminate_session(oldest)

        session_identifier = uuid.uuid4().hex
        output_directory = Path(
            tempfile.mkdtemp(prefix=f"scan_agent_hls_{session_identifier[:8]}_")
        )
        command = self.build_ffmpeg_command(
            ffmpeg_binary=ffmpeg_binary,
            media_path=media_path,
            output_directory=output_directory,
            video_codec=video_codec,
            start_seconds=start_seconds,
        )
        logger.info(
            "Starting HLS session %s for '%s' (codec=%s, start=%.1fs)",
            session_identifier,
            media_path,
            video_codec,
            start_seconds,
        )
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        session = HlsSession(
            session_identifier=session_identifier,
            media_path=media_path,
            directory=output_directory,
            process=process,
            start_seconds=start_seconds,
        )
        with self._lock:
            self._sessions[session_identifier] = session

        deadline = time.monotonic() + self._playlist_wait_seconds
        while time.monotonic() < deadline:
            if (
                session.playlist_path.exists()
                and session.playlist_path.stat().st_size > 0
            ):
                return session
            if process.poll() is not None:
                stderr_output = ""
                if process.stderr is not None:
                    stderr_output = process.stderr.read().decode(
                        "utf-8", errors="replace"
                    )
                self.stop_session(session_identifier)
                raise RuntimeError(
                    f"ffmpeg exited early ({process.returncode}): {stderr_output.strip()}"
                )
            time.sleep(0.1)

        return session

    def get_session(self, session_identifier: str) -> HlsSession | None:
        """Return an active HLS session and refresh its last-accessed timestamp."""
        with self._lock:
            session = self._sessions.get(session_identifier)
            if session is not None:
                session.last_accessed_at = time.monotonic()
            return session

    def get_segment_path(
        self, session_identifier: str, segment_name: str
    ) -> Path | None:
        """Resolve a validated .ts segment path inside the session directory."""
        if not _SAFE_SEGMENT_PATTERN.match(segment_name):
            return None
        session = self.get_session(session_identifier)
        if session is None:
            return None
        candidate = (session.directory / segment_name).resolve()
        if candidate.parent != session.directory.resolve() or not candidate.is_file():
            return None
        return candidate

    def stop_session(self, session_identifier: str) -> bool:
        """Stop an active HLS session and remove its temporary segments."""
        with self._lock:
            session = self._sessions.pop(session_identifier, None)
        if session is None:
            return False
        self._terminate_session(session)
        return True

    def cleanup_expired_sessions(self) -> int:
        """Terminate and remove sessions idle longer than ``idle_timeout_seconds``."""
        now = time.monotonic()
        expired: list[HlsSession] = []
        with self._lock:
            expired_keys = [
                key
                for key, session in self._sessions.items()
                if now - session.last_accessed_at > self._idle_timeout_seconds
            ]
            for key in expired_keys:
                expired.append(self._sessions.pop(key))
        for session in expired:
            self._terminate_session(session)
        return len(expired)

    def stop_all(self) -> None:
        """Stop all active HLS sessions during application shutdown."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            self._terminate_session(session)

    def _terminate_session(self, session: HlsSession) -> None:
        """Terminate ffmpeg subprocess and remove temporary directory."""
        logger.info("Stopping HLS session %s", session.session_identifier)
        try:
            if session.process.poll() is None:
                session.process.terminate()
                try:
                    session.process.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    session.process.kill()
                    session.process.wait(timeout=2.0)
        except OSError:
            logger.debug(
                "Error terminating ffmpeg for session %s",
                session.session_identifier,
                exc_info=True,
            )
        finally:
            shutil.rmtree(session.directory, ignore_errors=True)
