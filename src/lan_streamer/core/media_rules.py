"""Pure-Python season, version-dict, episode-merging, and air-date rules."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

_SEASON_NUMBER_RE = re.compile(r"(\d+)")


def derive_season_number(season_name: str) -> int:
    """Derive a numeric season index from a season folder name.

    ``"Specials"`` maps to 0; otherwise the first integer found in the name
    is used, falling back to 1.
    """
    if season_name.lower() == "specials":
        return 0
    match = _SEASON_NUMBER_RE.search(season_name)
    return int(match.group(1)) if match else 1


def season_name_from_number(season_number: int) -> str:
    """Return the conventional season name for a numeric index."""
    return "Specials" if season_number == 0 else f"Season {season_number}"


def version_to_media_file_values(version: dict[str, Any]) -> dict[str, Any]:
    """Map a scanner version dict onto ``MediaFile`` column values."""
    return {
        "path": version.get("path"),
        "size_bytes": version.get("size_bytes"),
        "duration_seconds": version.get("runtime"),
        "codec": version.get("video_codec"),
        "resolution": version.get("resolution"),
        "container": version.get("video_type"),
    }


def media_file_values_to_version(
    *,
    path: str | None,
    size_bytes: int | None = None,
    container: str | None = None,
    codec: str | None = None,
    resolution: str | None = None,
    duration_seconds: float | None = None,
) -> dict[str, Any]:
    """Map stored media-file fields back onto a scanner version dict."""
    return {
        "path": path,
        "size_bytes": size_bytes,
        "video_type": container,
        "video_codec": codec,
        "resolution": resolution,
        "bit_rate": None,
        "audio_tracks": [],
        "subtitle_tracks": [],
        "runtime": duration_seconds,
    }


def is_episode_unaired(
    air_date: str | None,
    *,
    has_media_files: bool,
    has_path: bool,
    is_missing: bool = False,
    today_iso: str | None = None,
) -> bool:
    """Return True when an episode has a future air date or is an undated placeholder."""
    cleaned_air_date = (air_date or "").strip()
    comparison_date = today_iso or datetime.now(tz=UTC).date().isoformat()
    if cleaned_air_date:
        return cleaned_air_date[:10] > comparison_date
    return bool(is_missing or (not has_path and not has_media_files))


def merge_season_episodes(
    existing_episodes: list[dict[str, Any]],
    incoming_episodes: list[dict[str, Any]],
    preserve_watched: bool = False,
) -> list[dict[str, Any]]:
    """Merge episodes from multiple representations of the same season number."""
    merged_episodes: list[dict[str, Any]] = []
    episodes_by_number: dict[int, dict[str, Any]] = {}
    episodes_by_path: dict[str, dict[str, Any]] = {}

    def _add_or_merge(episode_item: dict[str, Any]) -> None:
        item_copy = dict(episode_item)
        number = item_copy.get("episode_number") or item_copy.get("tmdb_number")
        path = item_copy.get("path")
        target: dict[str, Any] | None = None

        if number is not None and number > 0 and number in episodes_by_number:
            target = episodes_by_number[number]
        elif path and path in episodes_by_path:
            target = episodes_by_path[path]

        if target is not None:
            target_last_played = target.get("last_played_at") or 0
            incoming_last_played = item_copy.get("last_played_at") or 0
            for key, val in item_copy.items():
                if val is None:
                    continue
                if preserve_watched and key == "watched":
                    if val or incoming_last_played > target_last_played:
                        target["watched"] = val
                elif preserve_watched and key in (
                    "last_played_at",
                    "last_played_position",
                ):
                    if (
                        target.get(key) is None
                        or incoming_last_played >= target_last_played
                    ):
                        target[key] = val
                elif target.get(key) is None or key in (
                    "watched",
                    "last_played_at",
                    "last_played_position",
                ):
                    target[key] = val
            existing_versions = target.get("versions") or []
            incoming_versions = item_copy.get("versions") or []
            existing_vpaths = {
                v.get("path") for v in existing_versions if v.get("path")
            }
            for version in incoming_versions:
                if version.get("path") and version["path"] not in existing_vpaths:
                    existing_versions.append(version)
                    existing_vpaths.add(version["path"])
            if existing_versions:
                target["versions"] = existing_versions
        else:
            merged_episodes.append(item_copy)
            if number is not None and number > 0:
                episodes_by_number[number] = item_copy
            if path:
                episodes_by_path[path] = item_copy
            for version in item_copy.get("versions") or []:
                if version.get("path"):
                    episodes_by_path[version["path"]] = item_copy

    for single_episode in existing_episodes:
        _add_or_merge(single_episode)
    for single_episode in incoming_episodes:
        _add_or_merge(single_episode)

    return merged_episodes
