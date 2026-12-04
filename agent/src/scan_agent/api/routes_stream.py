"""Video streaming, HTTP range direct play, HLS remux, and WebVTT subtitle routes."""

from __future__ import annotations

import logging
import mimetypes
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select

from scan_agent.api.deps import get_database_session
from scan_agent.db.models import MediaFile, Subtitle
from scan_agent.db.repository import get_watch_state, list_subtitles
from scan_agent.stream.hls import (
    HlsSessionManager,
    convert_srt_to_vtt,
    is_direct_play_compatible,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)
stream_router = APIRouter(tags=["stream"])

_RANGE_HEADER_PATTERN = re.compile(r"^bytes=(\d*)-(\d*)$")
_CHUNK_SIZE = 1024 * 1024


def _resolve_media_file(
    session: Session,
    media_type: str,
    media_identifier: int,
    version_identifier: int | None = None,
) -> tuple[MediaFile, Path]:
    """Resolve the requested MediaFile row and verify its file exists on disk."""
    if media_type not in {"movie", "episode"}:
        raise HTTPException(status_code=422, detail="Invalid media_type")

    statement = (
        select(MediaFile)
        .where(
            MediaFile.media_type == media_type,
            MediaFile.media_id == media_identifier,
        )
        .order_by(MediaFile.id.asc())
    )
    rows = list(session.scalars(statement))
    if not rows:
        raise HTTPException(status_code=404, detail="Media item has no files")

    if version_identifier is not None:
        matched = next((row for row in rows if row.id == version_identifier), None)
        if matched is None:
            raise HTTPException(status_code=404, detail="Media version not found")
        candidate_path = Path(matched.path)
        if not candidate_path.is_file():
            raise HTTPException(status_code=404, detail="Media file not found on disk")
        return matched, candidate_path

    for row in rows:
        candidate_path = Path(row.path)
        if candidate_path.is_file():
            return row, candidate_path

    raise HTTPException(status_code=404, detail="Media file not found on disk")


def _get_hls_manager(request: Request) -> HlsSessionManager:
    """Return the application's HlsSessionManager, creating one lazily if needed."""
    manager = getattr(request.app.state, "hls_manager", None)
    if isinstance(manager, HlsSessionManager):
        return manager
    manager = HlsSessionManager()
    request.app.state.hls_manager = manager
    return manager


def _iter_file_range(
    file_path: Path, start: int, end: int, chunk_size: int = _CHUNK_SIZE
) -> Iterator[bytes]:
    """Yield byte chunks from ``file_path`` between ``start`` and ``end`` inclusive."""
    remaining = end - start + 1
    with file_path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            data = handle.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@stream_router.get("/stream/{media_type}/{media_identifier}/info")
def stream_info(
    media_type: str,
    media_identifier: int,
    version_id: int | None = Query(default=None),
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Return playback metadata, recommended stream mode, and available subtitles."""
    media_file, media_path = _resolve_media_file(
        session, media_type, media_identifier, version_id
    )
    watch_state = get_watch_state(session, media_type, media_identifier)
    subtitles = list_subtitles(session, media_type, media_identifier)

    subtitle_entries: list[dict[str, Any]] = []
    for sub in subtitles:
        sub_path = Path(sub["path"])
        if not sub_path.is_file():
            continue
        language = sub.get("language") or "und"
        subtitle_entries.append(
            {
                "id": sub["id"],
                "language": language,
                "label": f"{language}{' (Forced)' if sub.get('forced') else ''}",
                "forced": bool(sub.get("forced", False)),
                "url": f"/api/v1/stream/subtitles/{sub['id']}.vtt",
            }
        )

    direct_compatible = is_direct_play_compatible(media_path, media_file.codec)
    version_query = f"?version_id={media_file.id}" if version_id is not None else ""
    return {
        "media_type": media_type,
        "media_id": media_identifier,
        "version_id": media_file.id,
        "path": str(media_path),
        "codec": media_file.codec,
        "container": media_file.container or media_path.suffix.lstrip("."),
        "resolution": media_file.resolution,
        "duration_seconds": media_file.duration_seconds,
        "watched": bool(watch_state.get("watched", False)),
        "last_played_position": float(watch_state.get("last_played_position") or 0.0),
        "mode": "direct" if direct_compatible else "hls",
        "direct_url": f"/api/v1/stream/{media_type}/{media_identifier}/direct{version_query}",
        "hls_start_url": f"/api/v1/stream/{media_type}/{media_identifier}/hls{version_query}",
        "subtitles": subtitle_entries,
    }


@stream_router.get("/stream/{media_type}/{media_identifier}/direct")
def stream_direct(
    media_type: str,
    media_identifier: int,
    request: Request,
    version_id: int | None = Query(default=None),
    session: Session = Depends(get_database_session),
) -> Response:
    """Stream a browser-compatible media file with HTTP Range (206) support."""
    _media_file, media_path = _resolve_media_file(
        session, media_type, media_identifier, version_id
    )
    file_size = media_path.stat().st_size
    content_type, _ = mimetypes.guess_type(str(media_path))
    media_mime = content_type or "video/mp4"

    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            str(media_path),
            media_type=media_mime,
            headers={"Accept-Ranges": "bytes"},
        )

    match = _RANGE_HEADER_PATTERN.match(range_header.strip())
    if not match:
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="Invalid Range header",
        )

    start_raw, end_raw = match.groups()
    if start_raw == "" and end_raw == "":
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="Empty Range header",
        )

    if start_raw == "":
        suffix_length = int(end_raw)
        start = max(0, file_size - suffix_length)
        end = file_size - 1
    else:
        start = int(start_raw)
        end = int(end_raw) if end_raw else file_size - 1

    if start >= file_size or end < start:
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="Requested range out of bounds",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    end = min(end, file_size - 1)
    content_length = end - start + 1
    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
    }
    return StreamingResponse(
        _iter_file_range(media_path, start, end),
        status_code=status.HTTP_206_PARTIAL_CONTENT,
        media_type=media_mime,
        headers=headers,
    )


@stream_router.post("/stream/{media_type}/{media_identifier}/hls")
def start_hls_stream(
    media_type: str,
    media_identifier: int,
    request: Request,
    start_seconds: float = Query(default=0.0, ge=0.0),
    version_id: int | None = Query(default=None),
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Start an on-the-fly ffmpeg HLS remux/audio-transcode session."""
    media_file, media_path = _resolve_media_file(
        session, media_type, media_identifier, version_id
    )
    manager = _get_hls_manager(request)
    try:
        hls_session = manager.start_session(
            media_path=media_path,
            video_codec=media_file.codec,
            start_seconds=start_seconds,
        )
    except RuntimeError as error:
        logger.exception("Failed starting HLS stream for '%s'", media_path)
        raise HTTPException(status_code=500, detail=str(error)) from error

    return {
        "session_id": hls_session.session_identifier,
        "playlist_url": f"/api/v1/stream/hls/{hls_session.session_identifier}/index.m3u8",
        "start_seconds": start_seconds,
    }


@stream_router.get("/stream/hls/{session_identifier}/index.m3u8")
def get_hls_playlist(session_identifier: str, request: Request) -> Response:
    """Serve the live HLS playlist for an active session."""
    manager = _get_hls_manager(request)
    hls_session = manager.get_session(session_identifier)
    if hls_session is None or not hls_session.playlist_path.exists():
        raise HTTPException(status_code=404, detail="HLS session or playlist not found")
    playlist_text = hls_session.playlist_path.read_text(encoding="utf-8")
    return Response(
        content=playlist_text,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


@stream_router.get("/stream/hls/{session_identifier}/{segment_name}")
def get_hls_segment(
    session_identifier: str, segment_name: str, request: Request
) -> FileResponse:
    """Serve a validated .ts segment from an active HLS session."""
    manager = _get_hls_manager(request)
    segment_path = manager.get_segment_path(session_identifier, segment_name)
    if segment_path is None:
        raise HTTPException(status_code=404, detail="HLS segment not found")
    return FileResponse(str(segment_path), media_type="video/mp2t")


@stream_router.delete("/stream/hls/{session_identifier}")
@stream_router.post("/stream/hls/{session_identifier}/stop")
def stop_hls_stream(session_identifier: str, request: Request) -> dict[str, Any]:
    """Terminate an active HLS session and delete its temporary segments."""
    manager = _get_hls_manager(request)
    stopped = manager.stop_session(session_identifier)
    return {"stopped": stopped}


@stream_router.get("/stream/subtitles/{subtitle_identifier}.vtt")
def stream_subtitle_vtt(
    subtitle_identifier: int,
    session: Session = Depends(get_database_session),
) -> Response:
    """Serve a stored subtitle file converted to WebVTT for HTML5 <track>."""
    subtitle_row = session.scalar(
        select(Subtitle).where(Subtitle.id == subtitle_identifier)
    )
    if subtitle_row is None:
        raise HTTPException(status_code=404, detail="Subtitle not found")
    subtitle_path = Path(subtitle_row.path)
    if not subtitle_path.is_file():
        raise HTTPException(status_code=404, detail="Subtitle file not found on disk")
    raw_text = subtitle_path.read_text(encoding="utf-8", errors="replace")
    vtt_text = (
        raw_text
        if subtitle_path.suffix.lower() == ".vtt"
        else convert_srt_to_vtt(raw_text)
    )
    return Response(content=vtt_text, media_type="text/vtt; charset=utf-8")
