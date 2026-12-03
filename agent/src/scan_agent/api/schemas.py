"""Pydantic request/response schemas for the agent REST API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

LibraryMediaType = Literal["tv", "anime", "movie"]
MediaTypeTv = LibraryMediaType
RenameTarget = Literal["series", "movie"]
SubtitleMediaType = Literal["episode", "movie"]
WatchMediaType = Literal["episode", "movie", "season", "series"]
WatchEventName = Literal["play", "stop", "complete", "unwatched"]


class ConfigUpdate(BaseModel):
    """Subset of the agent config that can be updated in place."""

    model_config = ConfigDict(extra="ignore")

    tmdb_api_key: str | None = None
    scan_concurrency: int | None = Field(default=None, ge=1, le=32)
    opensubtitles_api_key: str | None = None
    opensubtitles_username: str | None = None
    opensubtitles_password: str | None = None
    clear_opensubtitles_password: bool | None = None
    myanimelist_client_id: str | None = None
    myanimelist_client_secret: str | None = None
    clear_myanimelist_client_secret: bool | None = None
    jellyfin_url: str | None = None
    jellyfin_api_key: str | None = None
    clear_jellyfin_api_key: bool | None = None
    cache_directory: str | None = None
    log_directory: str | None = None
    log_level: str | None = None
    scheduled_scan_enabled: bool | None = None
    scheduled_scan_interval_hours: int | None = Field(default=None, ge=1, le=168)
    filesystem_watching_enabled: bool | None = None
    filesystem_watching_debounce_seconds: int | None = Field(
        default=None, ge=1, le=3600
    )


class LibraryWrite(BaseModel):
    """Create/replace a library definition (supports single or multiple root paths)."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1)
    media_type: MediaTypeTv
    root_path: str | None = None
    root_paths: list[str] | None = None
    enabled: bool = True

    @model_validator(mode="after")
    def _normalize_roots(self) -> LibraryWrite:
        cleaned_roots: list[str] = []
        for raw_path in self.root_paths or []:
            stripped = str(raw_path).strip()
            if stripped and stripped not in cleaned_roots:
                cleaned_roots.append(stripped)
        if self.root_path and self.root_path.strip():
            primary = self.root_path.strip()
            if primary not in cleaned_roots:
                cleaned_roots.insert(0, primary)
        if not cleaned_roots:
            raise ValueError("At least one root_path or root_paths entry is required")
        self.root_paths = cleaned_roots
        self.root_path = cleaned_roots[0]
        return self


class LibraryPatch(BaseModel):
    """Partial update of a library definition."""

    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, min_length=1)
    media_type: MediaTypeTv | None = None
    root_path: str | None = Field(default=None, min_length=1)
    root_paths: list[str] | None = None
    enabled: bool | None = None


# Media Source aliases
MediaSourceWrite = LibraryWrite
MediaSourcePatch = LibraryPatch


class ScanRequest(BaseModel):
    """Trigger a scan for one media source / library or all."""

    model_config = ConfigDict(extra="ignore")

    library_id: str | None = None
    source_id: str | None = None
    pass_number: int = Field(default=0, ge=0, le=3)
    force_refresh: bool = False

    @property
    def target_identifier(self) -> str | None:
        """Target identifier prioritizing source_id over legacy library_id."""
        return self.source_id or self.library_id


class MetadataMatch(BaseModel):
    """Point a series/movie at a specific TMDB identifier."""

    model_config = ConfigDict(extra="ignore")

    tmdb_identifier: str = Field(min_length=1)
    media_id: int | None = None
    media_identifier: int | None = None
    name: str | None = None
    path: str | None = None


class RenameRequest(BaseModel):
    """Preview or apply a rename for a media item."""

    model_config = ConfigDict(extra="ignore")

    media_type: RenameTarget
    media_id: int
    template: str | None = None
    dry_run: bool = True


class SubtitleDownload(BaseModel):
    """Search and download a subtitle for an episode or movie."""

    model_config = ConfigDict(extra="ignore")

    media_type: SubtitleMediaType
    media_id: int
    language: str = "en"
    forced: bool = False


class WatchEventWrite(BaseModel):
    """Record a playback event from a desktop client."""

    model_config = ConfigDict(extra="ignore")

    media_type: WatchMediaType = "episode"
    media_id: int | None = None
    path: str | None = None
    event: WatchEventName = "complete"
    position_seconds: float | None = None
    client_id: str | None = None
    watched: bool | None = None


class ManualEpisodeMapping(BaseModel):
    """Manual mapping of a local file to a TMDB episode."""

    model_config = ConfigDict(extra="ignore")

    path: str = Field(min_length=1)
    episode_identifier: int | None = None
    tmdb_identifier: str | None = None
    tmdb_episode_identifier: str | None = None
    name: str | None = None
    episode_number: int | None = None
    season_number: int | None = None
    air_date: str | None = None
    overview: str | None = None
    runtime_seconds: int | None = None
    myanimelist_id: int | None = None
    myanimelist_anime_id: int | None = None
    myanimelist_episode_number: int | None = None
    watched: bool | None = None


class ManualMetadataMappingRequest(BaseModel):
    """Request payload to manually map episodes for a series."""

    model_config = ConfigDict(extra="ignore")

    episode_mappings: list[ManualEpisodeMapping]
