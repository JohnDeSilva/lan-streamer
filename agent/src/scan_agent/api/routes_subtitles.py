"""Subtitle listing, search, and download routes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from scan_agent.api.deps import get_database_session
from scan_agent.api.schemas import SubtitleDownload
from scan_agent.db.repository import (
    add_subtitle,
    get_episode_media_path,
    get_episode_meta,
    get_movie_media_path,
    get_movie_meta,
    list_subtitles,
)

if TYPE_CHECKING:
    import pathlib

    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

subtitles_router = APIRouter(tags=["subtitles"])


def _subtitle_context(
    session: Session,
    media_type: str,
    media_identifier: int,
) -> tuple[str | None, int | None, int | None, str | None]:
    """Resolve TMDB context needed to search subtitles."""
    if media_type == "episode":
        return get_episode_meta(session, media_identifier)
    return get_movie_meta(session, media_identifier)


def _media_path(
    session: Session, media_type: str, media_identifier: int
) -> pathlib.Path | None:
    """Return the primary media file Path for an episode or movie."""
    if media_type == "episode":
        return get_episode_media_path(session, media_identifier)
    return get_movie_media_path(session, media_identifier)


@subtitles_router.get("/services/subtitles")
def get_subtitles(
    session: Session = Depends(get_database_session),
    media_type: str = Query(pattern="^(episode|movie)$"),
    media_id: int = Query(),
) -> list[dict[str, Any]]:
    """Return stored subtitle entries for an episode or movie."""
    return list_subtitles(session, media_type, media_id)


@subtitles_router.get("/services/subtitles/search")
def search_subtitles(
    request: Request,
    session: Session = Depends(get_database_session),
    media_type: str | None = Query(default=None, pattern="^(episode|movie)$"),
    media_id: int | None = Query(default=None),
    query: str | None = Query(default=None, max_length=200),
    tmdb_id: int | None = Query(default=None, ge=1),
    season_number: int | None = Query(default=None, ge=0),
    episode_number: int | None = Query(default=None, ge=0),
    language: str = Query(default="en", max_length=64),
) -> list[dict[str, Any]]:
    """Search OpenSubtitles for an episode/movie via TMDB context or explicit query."""
    agent_configuration = getattr(request.app.state, "agent_config", None)
    if not getattr(agent_configuration, "opensubtitles_api_key", ""):
        logger.warning(
            "Subtitle search rejected: OpenSubtitles API key is not configured on this scan agent"
        )
        raise HTTPException(
            status_code=503,
            detail="OpenSubtitles API key is not configured on this scan agent",
        )
    resolved_tmdb_id: int | None = tmdb_id
    resolved_season = season_number
    resolved_episode = episode_number
    resolved_query = query.strip() if query else None

    if resolved_tmdb_id is None and resolved_query is None:
        if media_type is None or media_id is None:
            raise HTTPException(
                status_code=422,
                detail="Provide either media_type + media_id, tmdb_id, or query",
            )
        tmdb_identifier, ctx_season, ctx_episode, display_name = _subtitle_context(
            session, media_type, media_id
        )
        if tmdb_identifier is None:
            raise HTTPException(
                status_code=404, detail="Media item has no TMDB identifier"
            )
        if str(tmdb_identifier).isdigit():
            resolved_tmdb_id = int(tmdb_identifier)
        else:
            resolved_query = display_name
        if resolved_season is None:
            resolved_season = ctx_season
        if resolved_episode is None:
            resolved_episode = ctx_episode

    from lan_streamer.providers.opensubtitles import OpenSubtitlesClient

    logger.info(
        "Agent subtitle search: media_type=%s media_id=%s tmdb_id=%s query=%r season=%s episode=%s language=%r",
        media_type,
        media_id,
        resolved_tmdb_id,
        resolved_query if resolved_tmdb_id is None else None,
        resolved_season,
        resolved_episode,
        language,
    )
    client = OpenSubtitlesClient()
    results = client.search_subtitles(
        tmdb_id=resolved_tmdb_id,
        query=resolved_query if resolved_tmdb_id is None else None,
        season_number=resolved_season,
        episode_number=resolved_episode,
        languages=language,
    )
    logger.info("Agent subtitle search returned %d results", len(results))
    if media_type is not None and media_id is not None:
        for result in results:
            result["media_type"] = media_type
            result["media_id"] = media_id
    return results


@subtitles_router.post("/services/subtitles/{file_identifier}/download")
def download_subtitle(
    file_identifier: int,
    payload: SubtitleDownload,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Download a subtitle file next to the media item and store its row."""
    media_path = _media_path(session, payload.media_type, payload.media_id)
    if media_path is None:
        raise HTTPException(status_code=404, detail="Media item has no file on disk")
    from lan_streamer.providers.opensubtitles import OpenSubtitlesClient

    client = OpenSubtitlesClient()
    if not client.login() and not client.token:
        raise HTTPException(status_code=502, detail="OpenSubtitles login failed")
    download_url = client.get_download_link(file_identifier)
    if download_url is None:
        raise HTTPException(
            status_code=502, detail="OpenSubtitles download link failed"
        )
    content = client.download_subtitle(download_url)
    if not content:
        raise HTTPException(status_code=502, detail="OpenSubtitles download failed")
    subtitle_path = media_path.with_name(f"{media_path.stem}.{payload.language}.srt")
    subtitle_path.write_bytes(content)
    logger.info("API wrote subtitle file %s", subtitle_path)
    return add_subtitle(
        session,
        payload.media_type,
        payload.media_id,
        str(subtitle_path),
        payload.language,
        "opensubtitles",
        forced=payload.forced,
    )
