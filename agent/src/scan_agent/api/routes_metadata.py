"""TMDB metadata search, match, cast sync, and manual mapping routes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from scan_agent.api.deps import get_database_session, get_progress_broker
from scan_agent.api.schemas import ManualMetadataMappingRequest, MetadataMatch
from scan_agent.db.repository import (
    apply_manual_episode_mappings,
    apply_manual_metadata_mappings,
    find_movie_entity,
    find_series_entity,
    set_movie_metadata_match,
    set_series_metadata_match,
    sync_media_cast_from_tmdb_credits,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from scan_agent.scan.progress import ProgressBroker

logger = logging.getLogger(__name__)

metadata_router = APIRouter(tags=["metadata"])


def _get_tmdb_client() -> Any:
    """Resolve the TMDB client via ``routes_services`` so test monkeypatches apply."""
    from scan_agent.api import routes_services

    return routes_services._tmdb_client()


def _series_enrichment(tmdb_item: dict[str, Any]) -> dict[str, Any]:
    """Extract display fields from a TMDB series payload."""
    first_air = tmdb_item.get("first_air_date") or ""
    last_air = tmdb_item.get("last_air_date") or ""
    year = None
    if first_air:
        try:
            year = int(first_air[:4])
        except ValueError:
            year = None
    return {
        "name": tmdb_item.get("name"),
        "overview": tmdb_item.get("overview"),
        "poster_path": tmdb_item.get("poster_path"),
        "backdrop_path": tmdb_item.get("backdrop_path"),
        "year": year,
        "status": tmdb_item.get("status"),
        "air_date_first": first_air or None,
        "air_date_last": last_air or None,
    }


def _movie_enrichment(tmdb_item: dict[str, Any]) -> dict[str, Any]:
    """Extract display fields from a TMDB movie payload."""
    release = tmdb_item.get("release_date") or ""
    year = None
    if release:
        try:
            year = int(release[:4])
        except ValueError:
            year = None
    runtime = tmdb_item.get("runtime")
    return {
        "name": tmdb_item.get("title"),
        "overview": tmdb_item.get("overview"),
        "poster_path": tmdb_item.get("poster_path"),
        "backdrop_path": tmdb_item.get("backdrop_path"),
        "year": year,
        "runtime_seconds": int(runtime) * 60 if runtime else None,
    }


def _sync_matched_media_cast(
    *,
    session: Session,
    client: Any,
    media_type: str,
    media_identifier: int,
    tmdb_identifier: str | int,
) -> None:
    """Fetch TMDB credits and store ``people`` / ``media_cast`` on metadata match."""
    try:
        numeric_tmdb_id = int(tmdb_identifier)
        credits_fn = getattr(
            client,
            "get_movie_credits" if media_type == "movie" else "get_series_credits",
            None,
        )
        if not callable(credits_fn):
            return
        credits_data = credits_fn(numeric_tmdb_id)
        if not credits_data:
            return

        profile_fn = getattr(client, "download_and_cache_profile", None)

        def _download_profile(profile_path: str, person_tmdb_id: int | None) -> str:
            if person_tmdb_id is None or not callable(profile_fn):
                return ""
            return str(profile_fn(profile_path, person_tmdb_id) or "")

        if media_type == "movie":
            sync_media_cast_from_tmdb_credits(
                session,
                credits_data,
                movie_id=media_identifier,
                profile_downloader=_download_profile,
            )
        else:
            sync_media_cast_from_tmdb_credits(
                session,
                credits_data,
                series_id=media_identifier,
                profile_downloader=_download_profile,
            )
    except (OSError, RuntimeError, ValueError, TypeError) as error:
        logger.warning(
            "Failed refreshing cast on metadata match for %s id=%s (tmdb=%s): %s",
            media_type,
            media_identifier,
            tmdb_identifier,
            error,
        )


@metadata_router.get("/services/metadata/search")
def metadata_search(
    query: str = Query(min_length=1, max_length=200),
    media_type: str | None = Query(default=None, pattern="^(series|movie|tv)$"),
    type_name: str | None = Query(
        default=None, alias="type", pattern="^(series|movie|tv)$"
    ),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    """Search TMDB for candidate series or movie matches."""
    resolved_media_type = type_name or media_type
    if not resolved_media_type:
        raise HTTPException(
            status_code=422,
            detail="Query parameter 'type' or 'media_type' is required",
        )
    if resolved_media_type == "tv":
        resolved_media_type = "series"
    client = _get_tmdb_client()
    if not client.is_configured():
        raise HTTPException(status_code=502, detail="TMDB API key is not configured")
    if resolved_media_type == "series":
        matches = client.search_series_full(query, limit=limit)
    else:
        matches = client.search_movie_full(query, limit=limit)
    return {"type": resolved_media_type, "query": query, "matches": matches}


@metadata_router.post(
    "/services/metadata/{media_type}/{media_identifier}/match",
    status_code=status.HTTP_202_ACCEPTED,
)
def metadata_match(
    media_type: str = Path(pattern="^(series|movie|tv)$"),
    media_identifier: int = Path(ge=1),
    payload: MetadataMatch = ...,  # type: ignore[assignment]
    session: Session = Depends(get_database_session),
    progress_broker: ProgressBroker = Depends(get_progress_broker),
) -> dict[str, Any]:
    """Point a series/movie at a TMDB identifier and sync metadata immediately."""
    resolved_media_type = "series" if media_type == "tv" else media_type
    client = _get_tmdb_client()
    if not client.is_configured():
        raise HTTPException(status_code=502, detail="TMDB API key is not configured")
    enrichment: dict[str, Any] = {}
    if resolved_media_type == "series":
        details = client.get_series_by_id(payload.tmdb_identifier)
        if details:
            enrichment = _series_enrichment(details)
        result = set_series_metadata_match(
            session,
            media_identifier,
            payload.tmdb_identifier,
            enrichment,
            tmdb_client=client,
            tmdb_details=details,
        )
    elif resolved_media_type == "movie":
        details = client.get_movie_by_id(payload.tmdb_identifier)
        if details:
            enrichment = _movie_enrichment(details)
        result = set_movie_metadata_match(
            session, media_identifier, payload.tmdb_identifier, enrichment
        )
    else:
        raise HTTPException(status_code=400, detail="media_type must be series/movie")
    if result is None:
        raise HTTPException(status_code=404, detail="Unknown media identifier")
    _sync_matched_media_cast(
        session=session,
        client=client,
        media_type=resolved_media_type,
        media_identifier=media_identifier,
        tmdb_identifier=payload.tmdb_identifier,
    )
    event_payload: dict[str, Any] = {
        "media_type": resolved_media_type,
        "media_identifier": media_identifier,
        "tmdb_identifier": payload.tmdb_identifier,
        "name": result.get("name"),
        "poster_path": result.get("poster_path"),
    }
    library_identifier = result.get("library_id")
    if isinstance(library_identifier, int):
        event_payload["library_id"] = library_identifier
    progress_broker.publish("metadata.updated", event_payload)
    return {
        "status": "accepted",
        "rescan_required": False,
        "media": result,
    }


@metadata_router.post(
    "/services/metadata/{media_type}/match",
    status_code=status.HTTP_202_ACCEPTED,
)
def metadata_match_unscoped(
    media_type: str = Path(pattern="^(series|movie|tv)$"),
    payload: MetadataMatch = ...,  # type: ignore[assignment]
    session: Session = Depends(get_database_session),
    progress_broker: ProgressBroker = Depends(get_progress_broker),
) -> dict[str, Any]:
    """Apply a TMDB metadata match by identifying media by ID, name, or path."""
    resolved_media_type = "series" if media_type == "tv" else media_type
    target_identifier = payload.media_id or payload.media_identifier

    if target_identifier is None:
        if resolved_media_type == "series":
            series_entity = find_series_entity(
                session, name=payload.name, path=payload.path
            )
            if series_entity is None:
                raise HTTPException(status_code=404, detail="Series not found")
            target_identifier = series_entity.id
        elif resolved_media_type == "movie":
            movie_entity = find_movie_entity(
                session, name=payload.name, path=payload.path
            )
            if movie_entity is None:
                raise HTTPException(status_code=404, detail="Movie not found")
            target_identifier = movie_entity.id
        else:
            raise HTTPException(
                status_code=400, detail="media_type must be series/movie"
            )

    return metadata_match(
        media_type=media_type,
        media_identifier=target_identifier,
        payload=payload,
        session=session,
        progress_broker=progress_broker,
    )


@metadata_router.get("/services/metadata/tmdb/series/{tmdb_identifier}/seasons")
def tmdb_series_seasons(
    tmdb_identifier: str = Path(min_length=1),
) -> dict[str, Any]:
    """Return TMDB seasons for a series."""
    client = _get_tmdb_client()
    if not client.is_configured():
        raise HTTPException(status_code=502, detail="TMDB API key is not configured")
    series_details = client.get_series_by_id(tmdb_identifier)
    if not series_details:
        raise HTTPException(status_code=404, detail="TMDB series not found")
    seasons = series_details.get("seasons", [])
    return {"tmdb_identifier": tmdb_identifier, "seasons": seasons}


@metadata_router.get("/services/metadata/tmdb/series/{tmdb_identifier}/episodes")
def tmdb_series_episodes(
    tmdb_identifier: str = Path(min_length=1),
    season_number: int = Query(default=1, ge=0),
) -> dict[str, Any]:
    """Return TMDB episodes for a series and season number."""
    client = _get_tmdb_client()
    if not client.is_configured():
        raise HTTPException(status_code=502, detail="TMDB API key is not configured")
    try:
        numeric_tmdb_identifier = int(tmdb_identifier)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid TMDB identifier") from None
    episodes = client.get_episodes(numeric_tmdb_identifier, season_number)
    return {
        "tmdb_identifier": tmdb_identifier,
        "season_number": season_number,
        "episodes": episodes or [],
    }


@metadata_router.post("/services/metadata/series/{series_identifier}/manual-map")
def manual_metadata_map(
    series_identifier: int = Path(ge=1),
    payload: ManualMetadataMappingRequest = ...,  # type: ignore[assignment]
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Apply manual episode mappings to a series and lock metadata."""
    updated_series = apply_manual_metadata_mappings(
        session, series_identifier, payload.episode_mappings
    )
    if updated_series is None:
        raise HTTPException(status_code=404, detail="Unknown series identifier")
    return {
        "status": "applied",
        "series": updated_series,
    }


@metadata_router.post("/services/metadata/episodes/manual-map")
def manual_episodes_metadata_map(
    payload: ManualMetadataMappingRequest,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Apply manual episode mappings across any series/episodes by matching path or episode id."""
    stats = apply_manual_episode_mappings(session, payload.episode_mappings)
    return {
        "status": "applied",
        "stats": stats,
    }
