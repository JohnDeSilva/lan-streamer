"""
Pass 3 — technical metadata enrichment and missing-file cleanup.

Batch ffprobe scan for episodes/movies with stub (Unknown) technical data and
cleanup of records whose video files no longer exist on disk.  No TMDB calls or
filesystem walking for discovery.
"""

import logging
from pathlib import Path
from typing import Any

from lan_streamer.scanner.file_property_scanner import get_detailed_file_info

logger = logging.getLogger("lan_streamer.scanner.pass3_technical")

_UPGRADE_FIELDS = (
    "resolution",
    "video_codec",
    "bit_rate",
    "audio_tracks",
    "subtitle_tracks",
    "runtime",
    "size_bytes",
    "video_type",
)


def _upgrade_episode_metadata(
    episode: dict[str, Any],
    force_refresh: bool,
) -> dict[str, Any]:
    """Upgrade technical metadata via ffprobe when codec is stub or forced."""
    video_path: str | None = episode.get("path")
    current_codec: str | None = episode.get("video_codec")

    is_stub: bool = current_codec is None or current_codec == "Unknown"

    if (not is_stub and not force_refresh) or not video_path:
        return episode

    file_path = Path(video_path)
    if not file_path.exists():
        logger.warning(
            "Cannot upgrade '%s': file gone at '%s'.",
            episode.get("name", "unknown"),
            video_path,
        )
        return episode

    logger.info(
        "Upgrading technical metadata for '%s' (stub=%s, force=%s).",
        episode.get("name", "unknown"),
        is_stub,
        force_refresh,
    )
    detailed: dict[str, Any] = get_detailed_file_info(video_path)

    for field in _UPGRADE_FIELDS:
        value = detailed.get(field)
        if value is not None:
            episode[field] = value

    for version in episode.get("versions", []):
        if version.get("path") == video_path:
            for field in _UPGRADE_FIELDS:
                value = detailed.get(field)
                if value is not None:
                    version[field] = value

    return episode


def _handle_missing_file(episode: dict[str, Any]) -> dict[str, Any]:
    """Clear missing path or promote a surviving version when a file is gone."""
    video_path: str | None = episode.get("path")
    if not video_path:
        return episode
    if Path(video_path).exists():
        return episode

    logger.warning(
        "Episode '%s' — file gone at '%s'; clearing path.",
        episode.get("name", "unknown"),
        video_path,
    )
    surviving_path: str | None = None
    for version in episode.get("versions", []):
        version_path = version.get("path")
        if version_path == video_path:
            version["path"] = None
        elif (
            surviving_path is None
            and isinstance(version_path, str)
            and version_path
            and Path(version_path).exists()
        ):
            surviving_path = version_path

    if surviving_path is not None:
        logger.info(
            "Episode '%s' — promoting surviving version '%s' as primary path.",
            episode.get("name", "unknown"),
            surviving_path,
        )
        episode["path"] = surviving_path
    else:
        episode["path"] = None
    return episode


def _upgrade_orphan_versions(movie_data: dict[str, Any], movie_name: str) -> None:
    """Upgrade or clean up version entries with a different path than active."""
    active_path: str | None = movie_data.get("path")
    for version in movie_data.get("versions", []):
        version_path: str | None = version.get("path")
        if not version_path or version_path == active_path:
            continue
        version_file = Path(version_path)
        if version_file.exists():
            if version.get("video_codec") == "Unknown":
                detailed = get_detailed_file_info(version_path)
                for field in _UPGRADE_FIELDS:
                    value = detailed.get(field)
                    if value is not None:
                        version[field] = value
        else:
            logger.warning(
                "Orphan version '%s' for '%s' gone; clearing path.",
                version_path,
                movie_name,
            )
            version["path"] = None


def scan_series_pass3(
    series_directory: Path,
    existing_series_data: dict[str, Any],
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Pass 3 for series — upgrade stubs and mark missing files.

    Args:
        series_directory: Series folder (used for logging context).
        existing_series_data: Series dict with seasons → episodes.
        force_refresh: Re-scan every episode even if codec is known.

    Returns:
        Updated *existing_series_data* (mutated in-place).
    """
    series_name: str = existing_series_data.get("name", series_directory.name)
    logger.info(
        "Pass 3 (technical) for '%s' at '%s' (force_refresh=%s).",
        series_name,
        series_directory,
        force_refresh,
    )

    seasons: dict[str, Any] = existing_series_data.get("seasons", {})
    for season_data in seasons.values():
        episodes: list[dict[str, Any]] = season_data.get("episodes", [])
        for _index, episode in enumerate(episodes):
            _upgrade_episode_metadata(episode, force_refresh)
            _handle_missing_file(episode)

    logger.info(
        "Pass 3 (technical) finished for '%s' at '%s'.",
        series_name,
        series_directory,
    )
    return existing_series_data


def scan_movie_pass3(
    series_directory: Path,
    existing_movie_data: dict[str, Any],
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Pass 3 for movies — upgrade stub and clean missing files.

    Args:
        series_directory: Movie folder (used for logging context).
        existing_movie_data: Movie dictionary.
        force_refresh: Re-scan even if codec is known.

    Returns:
        Updated *existing_movie_data* (mutated in-place).
    """
    movie_name: str = existing_movie_data.get("name", series_directory.name)
    logger.info(
        "Pass 3 (technical) for movie '%s' at '%s' (force_refresh=%s).",
        movie_name,
        series_directory,
        force_refresh,
    )

    _upgrade_episode_metadata(existing_movie_data, force_refresh)
    _handle_missing_file(existing_movie_data)
    _upgrade_orphan_versions(existing_movie_data, movie_name)

    versions = existing_movie_data.get("versions")
    if isinstance(versions, list) and versions:
        from lan_streamer.scanner.versioning import choose_active_version

        live_versions = [
            v
            for v in versions
            if isinstance(v, dict) and v.get("path") and Path(str(v["path"])).exists()
        ]
        candidate_versions = live_versions or versions
        raw_default = existing_movie_data.get("default_path")
        explicit_default = (
            raw_default if isinstance(raw_default, str) and raw_default else None
        )
        active_version = choose_active_version(candidate_versions, explicit_default)
        active_path = active_version.get("path")
        if active_path:
            if existing_movie_data.get("path") != active_path:
                logger.info(
                    "Movie '%s': selecting highest-quality active version '%s' (%s).",
                    movie_name,
                    active_path,
                    active_version.get("resolution") or "Unknown",
                )
            existing_movie_data["path"] = active_path
            for field in _UPGRADE_FIELDS:
                if active_version.get(field) is not None:
                    existing_movie_data[field] = active_version[field]

    logger.info(
        "Pass 3 (technical) finished for movie '%s' at '%s'.",
        movie_name,
        series_directory,
    )
    return existing_movie_data
