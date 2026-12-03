"""MyAnimeList authentication, search, and detail routes for the scan agent."""

from __future__ import annotations

import logging
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from scan_agent.api.deps import get_database_session
from scan_agent.db.models import Episode, Season

logger = logging.getLogger(__name__)

mal_router = APIRouter(tags=["myanimelist"])


class MalAuthExchangeRequest(BaseModel):
    """Payload for exchanging a MyAnimeList OAuth2 authorization code."""

    model_config = ConfigDict(extra="ignore")

    code: str = Field(min_length=1)
    code_verifier: str | None = None


class MalSeasonMatchRequest(BaseModel):
    """Payload for matching a season to a MyAnimeList anime entry."""

    model_config = ConfigDict(extra="ignore")

    anime_id: int = Field(ge=1)
    starting_episode_number: int = Field(default=1, ge=1)


class MalEpisodeMatchRequest(BaseModel):
    """Payload for matching an episode to a specific MyAnimeList entry and episode."""

    model_config = ConfigDict(extra="ignore")

    anime_id: int = Field(ge=1)
    mal_episode_number: int = Field(default=1, ge=1)


def _myanimelist_client() -> Any:
    """Return the bridged MyAnimeListClient singleton."""
    from lan_streamer.providers.myanimelist import myanimelist_client

    return myanimelist_client


def _mask_identifier(value: str) -> str:
    """Return a masked representation of a client identifier for safe logging."""
    cleaned = (value or "").strip()
    if not cleaned:
        return "<empty>"
    if len(cleaned) <= 8:
        return f"*** (len={len(cleaned)})"
    return f"{cleaned[:4]}...{cleaned[-4:]} (len={len(cleaned)})"


def _extract_authorization_code(raw_input: str) -> str:
    """Extract the OAuth ``code`` parameter if a full redirect URL was pasted."""
    cleaned = raw_input.strip()
    if cleaned.startswith(("http://", "https://")) or "code=" in cleaned:
        parsed = urlparse(cleaned)
        query_string = parsed.query or (
            cleaned.lstrip("?") if "code=" in cleaned else ""
        )
        query_params = parse_qs(query_string)
        codes = query_params.get("code")
        if codes and codes[0].strip():
            return codes[0].strip()
    return cleaned


@mal_router.get("/services/myanimelist/status")
def mal_status(request: Request) -> dict[str, Any]:
    """Return MyAnimeList configuration and authentication status."""
    config = request.app.state.agent_config
    client = _myanimelist_client()
    return {
        "configured": bool(client.is_configured()),
        "authenticated": bool(client.is_authenticated()),
        "client_id": config.myanimelist_client_id,
        "has_client_secret": bool(config.myanimelist_client_secret.strip()),
        "expires_at": config.myanimelist_token_expires_at,
    }


@mal_router.post("/services/myanimelist/auth/url")
def mal_auth_url(request: Request) -> dict[str, Any]:
    """Generate a MyAnimeList OAuth2 PKCE authorization URL."""
    client = _myanimelist_client()
    config = request.app.state.agent_config
    if not client.is_configured():
        logger.warning("MAL auth URL requested before Client ID was configured")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MyAnimeList Client ID must be configured on the agent first.",
        )
    code_verifier = secrets.token_urlsafe(64)[:128]
    request.app.state.mal_code_verifier = code_verifier
    logger.info(
        "Generating MAL auth URL (client_id=%s, has_client_secret=%s, code_verifier_length=%d)",
        _mask_identifier(config.myanimelist_client_id),
        bool(config.myanimelist_client_secret.strip()),
        len(code_verifier),
    )
    auth_url = client.generate_auth_url(code_verifier)
    return {"auth_url": auth_url, "code_verifier": code_verifier}


@mal_router.post("/services/myanimelist/auth/exchange")
def mal_auth_exchange(
    request: Request,
    payload: MalAuthExchangeRequest,
) -> dict[str, Any]:
    """Exchange a MyAnimeList OAuth2 authorization code (or redirect URL) for tokens."""
    client = _myanimelist_client()
    config = request.app.state.agent_config
    if not client.is_configured():
        logger.warning("MAL auth code exchange requested without Client ID configured")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MyAnimeList Client ID is not configured on the agent.",
        )
    verifier_source = (
        "payload" if (payload.code_verifier or "").strip() else "app_state"
    )
    code_verifier = (
        payload.code_verifier
        or getattr(request.app.state, "mal_code_verifier", None)
        or ""
    ).strip()
    if not code_verifier:
        logger.warning(
            "MAL auth code exchange failed: missing PKCE code_verifier "
            "(client_id=%s, has_client_secret=%s)",
            _mask_identifier(config.myanimelist_client_id),
            bool(config.myanimelist_client_secret.strip()),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing PKCE code_verifier. Generate a new authorization URL first.",
        )
    raw_input = payload.code.strip()
    is_url_input = raw_input.startswith(("http://", "https://")) or "code=" in raw_input
    authorization_code = _extract_authorization_code(payload.code)
    logger.info(
        "Starting MAL auth code exchange "
        "(client_id=%s, has_client_secret=%s, client_secret_length=%d, "
        "verifier_source=%s, code_verifier_length=%d, input_is_url=%s, code_length=%d)",
        _mask_identifier(config.myanimelist_client_id),
        bool(config.myanimelist_client_secret.strip()),
        len(config.myanimelist_client_secret.strip()),
        verifier_source,
        len(code_verifier),
        is_url_input,
        len(authorization_code),
    )
    success, message = client.exchange_auth_code(authorization_code, code_verifier)
    if not success:
        logger.warning(
            "MAL auth code exchange failed (client_id=%s, has_client_secret=%s): %s",
            _mask_identifier(config.myanimelist_client_id),
            bool(config.myanimelist_client_secret.strip()),
            message,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message,
        )
    request.app.state.mal_code_verifier = None
    logger.info(
        "MAL auth code exchange succeeded (client_id=%s, expires_at=%s)",
        _mask_identifier(config.myanimelist_client_id),
        config.myanimelist_token_expires_at,
    )
    return {
        "authenticated": True,
        "message": message,
        "expires_at": config.myanimelist_token_expires_at,
    }


@mal_router.post("/services/myanimelist/auth/disconnect")
def mal_auth_disconnect() -> dict[str, Any]:
    """Clear stored MyAnimeList OAuth2 tokens on the agent."""
    client = _myanimelist_client()
    client.remove_connection()
    logger.info("MyAnimeList account disconnected via API")
    return {"authenticated": False}


@mal_router.get("/services/myanimelist/search")
def mal_search(
    query: str = Query(min_length=1, max_length=200),
) -> dict[str, Any]:
    """Search MyAnimeList for anime entries using the agent's credentials."""
    client = _myanimelist_client()
    if not client.is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MyAnimeList Client ID is not configured on the agent.",
        )
    results = client.search_anime(query)
    return {"results": results}


@mal_router.get("/services/myanimelist/anime/{anime_id}")
def mal_anime_details(
    anime_id: int = Path(ge=1),
) -> dict[str, Any]:
    """Fetch full MyAnimeList details for a single anime ID."""
    client = _myanimelist_client()
    if not client.is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MyAnimeList Client ID is not configured on the agent.",
        )
    details = client.get_anime_details(anime_id)
    if details is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"MyAnimeList entry {anime_id} not found.",
        )
    return details


@mal_router.post("/services/myanimelist/seasons/{season_identifier}/match")
def mal_match_season(
    payload: MalSeasonMatchRequest,
    season_identifier: int = Path(ge=1),
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Match a season and its episodes to a MyAnimeList anime ID."""
    season = session.scalar(
        select(Season)
        .options(selectinload(Season.episodes))
        .where(Season.id == season_identifier)
    )
    if season is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Season {season_identifier} not found.",
        )

    season.myanimelist_id = payload.anime_id
    sorted_episodes = sorted(
        season.episodes, key=lambda episode: episode.episode_number or 0
    )
    for index, episode in enumerate(sorted_episodes):
        episode.myanimelist_anime_id = payload.anime_id
        episode.myanimelist_episode_number = payload.starting_episode_number + index

    session.commit()
    logger.info(
        "Matched season %d (series_id=%d, season_number=%d) to MAL anime_id=%d "
        "(starting_episode=%d, episodes_updated=%d)",
        season.id,
        season.series_id,
        season.season_number,
        payload.anime_id,
        payload.starting_episode_number,
        len(sorted_episodes),
    )
    return {
        "status": "matched",
        "season_id": season.id,
        "myanimelist_id": season.myanimelist_id,
        "episodes_updated": len(sorted_episodes),
    }


@mal_router.post("/services/myanimelist/episodes/{episode_identifier}/match")
def mal_match_episode(
    payload: MalEpisodeMatchRequest,
    episode_identifier: int = Path(ge=1),
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Match an individual episode to a MyAnimeList entry (series, movie, OVA, etc.)."""
    episode = session.scalar(select(Episode).where(Episode.id == episode_identifier))
    if episode is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Episode {episode_identifier} not found.",
        )

    episode.myanimelist_anime_id = payload.anime_id
    episode.myanimelist_episode_number = payload.mal_episode_number
    session.commit()
    logger.info(
        "Matched episode %d (season_id=%d, episode_number=%s) to MAL anime_id=%d "
        "(mal_episode_number=%d)",
        episode.id,
        episode.season_id,
        episode.episode_number,
        payload.anime_id,
        payload.mal_episode_number,
    )
    return {
        "status": "matched",
        "episode_id": episode.id,
        "myanimelist_anime_id": episode.myanimelist_anime_id,
        "myanimelist_episode_number": episode.myanimelist_episode_number,
    }
