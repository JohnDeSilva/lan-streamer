"""Services router facade: re-exports metadata, rename, and subtitle routers."""

from __future__ import annotations

from typing import Any

from scan_agent.api.routes_metadata import (
    _movie_enrichment,
    _series_enrichment,
    _sync_matched_media_cast,
    manual_episodes_metadata_map,
    manual_metadata_map,
    metadata_match,
    metadata_match_unscoped,
    metadata_router,
    metadata_search,
    tmdb_series_episodes,
    tmdb_series_seasons,
)
from scan_agent.api.routes_rename import rename_apply, rename_preview, rename_router
from scan_agent.api.routes_subtitles import (
    _media_path,
    _subtitle_context,
    download_subtitle,
    get_subtitles,
    search_subtitles,
    subtitles_router,
)


def _tmdb_client() -> Any:
    """Return the desktop TMDB client singleton (installed by the bridge)."""
    from lan_streamer.providers.tmdb import tmdb_client

    return tmdb_client


__all__ = [
    "_media_path",
    "_movie_enrichment",
    "_series_enrichment",
    "_subtitle_context",
    "_sync_matched_media_cast",
    "_tmdb_client",
    "download_subtitle",
    "get_subtitles",
    "manual_episodes_metadata_map",
    "manual_metadata_map",
    "metadata_match",
    "metadata_match_unscoped",
    "metadata_router",
    "metadata_search",
    "rename_apply",
    "rename_preview",
    "rename_router",
    "search_subtitles",
    "subtitles_router",
    "tmdb_series_episodes",
    "tmdb_series_seasons",
]
