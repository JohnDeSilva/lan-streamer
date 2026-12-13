"""
Core scanner — dispatches to pass-specific implementations.

The 3-pass architecture:

- **Pass 1** (``pass1_file_discovery``): Walk filesystem, find video files,
  create stub episode/movie records. No TMDB calls, no ffprobe.
- **Pass 2** (``pass2_metadata``): Resolve TMDB metadata for series, seasons,
  episodes, and movies. No filesystem walking.
- **Pass 3** (``pass3_technical``): Batch ffprobe scan to fill in technical
  metadata and cleanup missing files.
"""

import atexit
import concurrent.futures
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lan_streamer.scanner.parser import has_video_files

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger("lan_streamer.scanner")

_global_scan_executor: ThreadPoolExecutor | None = None
_global_scan_executor_lock = threading.Lock()


def get_scan_executor(max_workers: int | None = None) -> ThreadPoolExecutor:
    """Return the global shared ThreadPoolExecutor instance."""
    global _global_scan_executor  # noqa: PLW0603
    if _global_scan_executor is None:
        with _global_scan_executor_lock:
            if _global_scan_executor is None:
                if max_workers is None:
                    from lan_streamer.system.config import config

                    max_workers = getattr(config, "scan_concurrency", 4) or 4
                _global_scan_executor = ThreadPoolExecutor(
                    max_workers=max_workers,
                    thread_name_prefix="scan_worker",
                )
    return _global_scan_executor


def shutdown_scan_executor() -> None:
    """Shut down the global scan executor, cancelling queued futures."""
    global _global_scan_executor  # noqa: PLW0603
    with _global_scan_executor_lock:
        executor = _global_scan_executor
        if executor is not None:
            logger.info("Shutting down global scan executor...")
            executor.shutdown(wait=False, cancel_futures=True)
            _global_scan_executor = None
            logger.info("Global scan executor shut down.")


atexit.register(shutdown_scan_executor)


class LibraryDict(dict[str, Any]):
    """Custom dict subclass that tracks unavailable root directories."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.unavailable_directories: list[str] = []

    def __repr__(self) -> str:
        return f"LibraryDict({len(self)} items, unavailable={self.unavailable_directories})"


@dataclass
class ScanContext:
    """Shared progress/interruption state threaded through the scan passes."""

    detail_callback: Callable | None = None
    season_callback: Callable | None = None
    movie_callback: Callable | None = None
    is_interrupted: Callable | None = None
    tmdb_prefetch_executor: concurrent.futures.ThreadPoolExecutor | None = None


def scan_directories(
    root_directories: list[str],
    library_type: str = "tv",
    existing_library: dict[str, Any] | None = None,
    jellyfin_data: dict[str, Any] | None = None,
    force_refresh: bool = False,
    single_item_refresh: bool = False,
    show_future_episodes: bool = True,
    pass_number: int = 0,
    **scan_options: Any,
) -> LibraryDict:
    """Dispatch to the appropriate pass implementation.

    Args:
        root_directories: Filesystem roots to scan.
        library_type: ``"tv"`` (default) or ``"movie"``.
        existing_library: Previously-persisted library data (from DB).
        jellyfin_data: Jellyfin correlation data (Pass 2 only).
        force_refresh: Re-scan even when mtimes match.
        single_item_refresh: Force-refresh metadata for a single item.
        show_future_episodes: Include future-dated TMDB placeholders.
        pass_number: Which pass to execute (0 = all, 1 = discovery, 2 = metadata, 3 = technical).
        **scan_options: Accepts ``detail_callback``, ``season_callback``,
            ``movie_callback``, ``is_interrupted`` and ``tmdb_prefetch_executor``
            which are bundled into a :class:`ScanContext` for the passes.

    Returns:
        A :class:`LibraryDict` with discovered / resolved series/movie data.
    """
    detail_callback: Callable | None = scan_options.pop("detail_callback", None)
    season_callback: Callable | None = scan_options.pop("season_callback", None)
    movie_callback: Callable | None = scan_options.pop("movie_callback", None)
    is_interrupted: Callable | None = scan_options.pop("is_interrupted", None)
    tmdb_prefetch_executor: concurrent.futures.ThreadPoolExecutor | None = (
        scan_options.pop("tmdb_prefetch_executor", None)
    )
    scan_context = ScanContext(
        detail_callback=detail_callback,
        season_callback=season_callback,
        movie_callback=movie_callback,
        is_interrupted=is_interrupted,
        tmdb_prefetch_executor=tmdb_prefetch_executor,
    )
    existing_library = existing_library or {}

    if pass_number == 0:
        logger.info(
            "=== Scan Pass 1/3 Starting: File Discovery for %d roots ===",
            len(root_directories),
        )
        library_discovered = _scan_pass1(
            root_directories=root_directories,
            library_type=library_type,
            existing_library=existing_library,
            force_refresh=force_refresh,
            scan_context=scan_context,
        )
        logger.info(
            "=== Scan Pass 1/3 Complete: Discovered %d items ===",
            len(library_discovered),
        )
        unavailable = list(library_discovered.unavailable_directories)
        logger.info(
            "=== Scan Pass 2/3 Starting: Metadata Resolution for %d items ===",
            len(library_discovered),
        )
        library_resolved = _scan_pass2(
            root_directories=root_directories,
            library_type=library_type,
            existing_library=library_discovered,
            jellyfin_data=jellyfin_data,
            force_refresh=force_refresh,
            single_item_refresh=single_item_refresh,
            show_future_episodes=show_future_episodes,
            scan_context=scan_context,
        )
        logger.info(
            "=== Scan Pass 2/3 Complete: Metadata resolved for %d items ===",
            len(library_resolved),
        )
        logger.info(
            "=== Scan Pass 3/3 Starting: Technical Metadata Probing for %d items ===",
            len(library_resolved),
        )
        result = _scan_pass3(
            root_directories=root_directories,
            library_type=library_type,
            existing_library=library_resolved,
            force_refresh=force_refresh,
            scan_context=scan_context,
        )
        result.unavailable_directories = unavailable
        logger.info(
            "=== Scan Pass 3/3 Complete: Technical probing complete for %d items ===",
            len(result),
        )
        return result
    if pass_number == 1:
        return _scan_pass1(
            root_directories=root_directories,
            library_type=library_type,
            existing_library=existing_library,
            force_refresh=force_refresh,
            scan_context=scan_context,
        )
    if pass_number == 2:
        return _scan_pass2(
            root_directories=root_directories,
            library_type=library_type,
            existing_library=existing_library,
            jellyfin_data=jellyfin_data,
            force_refresh=force_refresh,
            single_item_refresh=single_item_refresh,
            show_future_episodes=show_future_episodes,
            scan_context=scan_context,
        )
    if pass_number == 3:
        return _scan_pass3(
            root_directories=root_directories,
            library_type=library_type,
            existing_library=existing_library,
            force_refresh=force_refresh,
            scan_context=scan_context,
        )
    raise ValueError(f"Invalid pass_number: {pass_number!r} (expected 0, 1, 2, or 3)")


# =============================================================================
#  Pass 1 — File discovery
# =============================================================================


def _scan_pass1(
    root_directories: list[str],
    library_type: str,
    existing_library: dict[str, Any],
    force_refresh: bool,
    scan_context: ScanContext,
) -> LibraryDict:
    """Walk filesystem, discover files, create stub records.

    Each series/movie directory is scanned in parallel via the global executor.
    """
    detail_callback = scan_context.detail_callback
    season_callback = scan_context.season_callback
    movie_callback = scan_context.movie_callback
    is_interrupted = scan_context.is_interrupted
    from lan_streamer.scanner.pass1_file_discovery import (
        scan_movie_pass1,
        scan_series_pass1,
    )

    library = LibraryDict()

    for root_directory in root_directories:
        if is_interrupted and is_interrupted():
            logger.info("Pass 1: interruption detected, stopping.")
            break

        root_path = Path(root_directory)
        if not root_path.exists() or not root_path.is_dir():
            logger.warning("Root directory '%s' is unavailable.", root_directory)
            library.unavailable_directories.append(root_directory)
            if detail_callback:
                detail_callback("unavailable_root", {"root": root_directory})
            continue

        # Sort series directories by mtime (newest first).
        series_dirs = sorted(
            [
                Path(root_path / entry.name)
                for entry in os.scandir(root_path)
                if entry.is_dir()
                and not entry.name.startswith(".")
                and has_video_files(Path(root_path / entry.name))
            ],
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )

        logger.info(
            "Pass 1: scanning root directory '%s' (%d %s folders)",
            root_directory,
            len(series_dirs),
            library_type,
        )
        if detail_callback:
            detail_callback(
                "root_total", {"root": root_directory, "total": len(series_dirs)}
            )

        # Parallel scan via executor.
        executor = get_scan_executor()
        futures = {}
        for series_dir in series_dirs:
            if is_interrupted and is_interrupted():
                break
            series_name = series_dir.name
            if detail_callback:
                detail_callback(
                    "start_folder", {"root": root_directory, "folder": series_name}
                )

            existing = existing_library.get(series_name)
            if library_type == "movie":
                future = executor.submit(
                    scan_movie_pass1,
                    series_dir,
                    existing_movie_data=existing,
                    force_refresh=force_refresh,
                    detail_callback=detail_callback,
                )
            else:
                future = executor.submit(
                    scan_series_pass1,
                    series_dir,
                    existing_series_data=existing,
                    force_refresh=force_refresh,
                    detail_callback=detail_callback,
                )
            futures[future] = (series_name, series_dir)

        for future in concurrent.futures.as_completed(futures):
            if is_interrupted and is_interrupted():
                for f in futures:
                    f.cancel()
                break
            series_name, series_dir = futures[future]
            try:
                series_data = future.result()
            except Exception:
                logger.exception("Pass 1: error scanning '%s'", series_name)
                if detail_callback:
                    detail_callback(
                        "finish_folder",
                        {
                            "root": root_directory,
                            "folder": series_name,
                            "skipped": True,
                        },
                    )
                continue

            if series_data is None:
                if detail_callback:
                    detail_callback(
                        "finish_folder",
                        {
                            "root": root_directory,
                            "folder": series_name,
                            "skipped": True,
                        },
                    )
                continue

            # Merge with existing entry when an item spans multiple root directories
            series_data = _merge_pass1_entry(
                library, series_name, series_data, series_dir, library_type
            )
            library[series_name] = series_data

            if library_type == "movie":
                if movie_callback and series_data:
                    movie_callback(series_name, series_data)
            elif season_callback and series_data:
                for season_name, season_data in series_data.get("seasons", {}).items():
                    season_callback(series_name, series_data, season_name, season_data)

            if detail_callback:
                detail_callback(
                    "finish_folder",
                    {"root": root_directory, "folder": series_name, "skipped": False},
                )

    _merge_existing_library_entries(library, existing_library, library_type)

    return library


def _merge_pass1_entry(
    library: LibraryDict,
    entry_name: str,
    entry_data: dict[str, Any],
    entry_dir: Path,
    library_type: str,
) -> dict[str, Any]:
    """Merge *entry_data* into *library[entry_name]* when spanning multiple roots."""
    if entry_name not in library:
        return entry_data
    if library_type == "movie":
        existing_version_count = len(library[entry_name].get("versions", []))
        merged = merge_movie_data(library[entry_name], entry_data)
        logger.info(
            "Pass 1: merged movie '%s' from '%s' into existing entry (%d -> %d versions)",
            entry_name,
            entry_dir,
            existing_version_count,
            len(merged.get("versions", [])),
        )
        return merged
    existing_season_count = len(library[entry_name].get("seasons", {}))
    merged = merge_series_data(library[entry_name], entry_data)
    logger.info(
        "Pass 1: merged series '%s' from '%s' into existing entry (%d -> %d seasons)",
        entry_name,
        entry_dir,
        existing_season_count,
        len(merged.get("seasons", {})),
    )
    return merged


def _merge_existing_library_entries(
    library: LibraryDict,
    existing_library: dict[str, Any] | None,
    library_type: str,
) -> None:
    """Merge existing DB seasons/versions and preserve entries not found on disk."""
    if not existing_library:
        return
    for series_name in list(library.keys()):
        existing_data = existing_library.get(series_name)
        if not existing_data:
            continue
        if library_type == "movie":
            library[series_name] = merge_movie_data(existing_data, library[series_name])
        elif existing_data.get("seasons"):
            library[series_name] = merge_series_data(
                existing_data, library[series_name]
            )
    for old_name, old_data in existing_library.items():
        if old_name not in library:
            library[old_name] = old_data


# =============================================================================
#  Pass 2 — Metadata resolution
# =============================================================================


def _scan_pass2(
    root_directories: list[str],
    library_type: str,
    existing_library: dict[str, Any],
    jellyfin_data: dict[str, Any] | None,
    force_refresh: bool,
    single_item_refresh: bool,
    show_future_episodes: bool,
    scan_context: ScanContext,
) -> LibraryDict:
    """Resolve TMDB metadata for all items in *existing_library*.

    No filesystem walking — operates entirely on previously-discovered data.
    """
    detail_callback = scan_context.detail_callback
    season_callback = scan_context.season_callback
    movie_callback = scan_context.movie_callback
    is_interrupted = scan_context.is_interrupted
    tmdb_prefetch_executor = scan_context.tmdb_prefetch_executor
    from lan_streamer.scanner.pass2_metadata import scan_movie_pass2, scan_series_pass2

    library = LibraryDict()

    # Group items by root directory for progress reporting.
    items_by_root: dict[str, list[tuple[str, Any]]] = {}
    resolved_roots = (
        [str(Path(r).resolve()) for r in root_directories] if root_directories else [""]
    )

    for series_name, existing_series in existing_library.items():
        m_root = _resolve_item_root(
            series_name, existing_series, library_type, resolved_roots
        )
        items_by_root.setdefault(m_root, []).append((series_name, existing_series))

    for m_root, items in items_by_root.items():
        if is_interrupted and is_interrupted():
            break
        if detail_callback:
            detail_callback("root_total", {"root": m_root, "total": len(items)})

        executor = get_scan_executor()
        futures = {}
        for series_name, existing in items:
            if is_interrupted and is_interrupted():
                break
            if detail_callback:
                detail_callback("start_folder", {"root": m_root, "folder": series_name})

            series_dir = Path(series_name)  # dummy path; not used for fs walking
            if library_type == "movie":
                future = executor.submit(
                    scan_movie_pass2,
                    series_dir,
                    existing_movie_data=existing,
                    jellyfin_data=jellyfin_data,
                    force_refresh=force_refresh,
                    single_item_refresh=single_item_refresh,
                    detail_callback=detail_callback,
                )
            else:
                # Find the actual series directory.
                actual_dir = None
                if existing and existing.get("path"):
                    candidate_path = Path(existing["path"])
                    if candidate_path.exists() and candidate_path.is_dir():
                        actual_dir = candidate_path
                if actual_dir is None:
                    actual_dir = _find_series_dir(series_name, root_directories)
                if actual_dir is None:
                    logger.warning(
                        "Pass 2: could not find directory for series '%s'", series_name
                    )
                    if detail_callback:
                        detail_callback(
                            "finish_folder",
                            {"root": m_root, "folder": series_name, "skipped": True},
                        )
                    continue
                future = executor.submit(
                    scan_series_pass2,
                    actual_dir,
                    existing_series_data=existing,
                    tmdb_series=None,
                    jellyfin_data=jellyfin_data,
                    force_refresh=force_refresh,
                    single_item_refresh=single_item_refresh,
                    show_future_episodes=show_future_episodes,
                    detail_callback=detail_callback,
                    season_callback=season_callback,
                    tmdb_prefetch_executor=tmdb_prefetch_executor,
                )
            futures[future] = (series_name, m_root)

        for future in concurrent.futures.as_completed(futures):
            if is_interrupted and is_interrupted():
                for f in futures:
                    f.cancel()
                break
            series_name, future_root = futures[future]
            try:
                result = future.result()
            except Exception:
                logger.exception(
                    "Pass 2: error resolving metadata for '%s'", series_name
                )
                if detail_callback:
                    detail_callback(
                        "finish_folder",
                        {"root": future_root, "folder": series_name, "skipped": True},
                    )
                continue

            if result is not None:
                library[series_name] = result
                if library_type == "movie" and movie_callback:
                    movie_callback(series_name, result)
            if detail_callback:
                detail_callback(
                    "finish_folder",
                    {"root": m_root, "folder": series_name, "skipped": False},
                )

    # Preserve items that didn't get metadata resolved.
    for old_name, old_data in existing_library.items():
        if old_name not in library:
            library[old_name] = old_data

    # Consolidate series entries that resolved to the same TMDB identifier
    # (e.g. a series split across multiple root directories with slightly
    # different folder names).
    if library_type != "movie":
        _consolidate_series_by_tmdb(library)

    return library


def _consolidate_series_by_tmdb(library: LibraryDict) -> None:
    """Merge series entries in *library* that share the same non-empty ``tmdb_id``."""
    tmdb_primary_keys: dict[Any, str] = {}
    consolidated_names: list[str] = []
    for entry_name in list(library.keys()):
        entry_data = library[entry_name]
        if not isinstance(entry_data, dict):
            continue
        tmdb_identifier = (entry_data.get("metadata") or {}).get("tmdb_id")
        if not tmdb_identifier:
            continue
        primary_name = tmdb_primary_keys.get(tmdb_identifier)
        if primary_name is None:
            tmdb_primary_keys[tmdb_identifier] = entry_name
        elif primary_name != entry_name:
            library[primary_name] = merge_series_data(library[primary_name], entry_data)
            consolidated_names.append(entry_name)
    for duplicate_name in consolidated_names:
        del library[duplicate_name]


# =============================================================================
#  Pass 3 — Technical metadata + cleanup
# =============================================================================


def _scan_pass3(
    root_directories: list[str],
    library_type: str,
    existing_library: dict[str, Any],
    force_refresh: bool,
    scan_context: ScanContext,
) -> LibraryDict:
    """Batch ffprobe scan and cleanup for all items in *existing_library*."""
    is_interrupted = scan_context.is_interrupted
    from lan_streamer.scanner.pass3_technical import scan_movie_pass3, scan_series_pass3

    library = LibraryDict()

    resolved_roots = (
        [str(Path(r).resolve()) for r in root_directories] if root_directories else [""]
    )
    items_by_root: dict[str, list[tuple[str, Any]]] = {}
    for series_name, existing_series in existing_library.items():
        m_root = _resolve_item_root(
            series_name, existing_series, library_type, resolved_roots
        )
        items_by_root.setdefault(m_root, []).append((series_name, existing_series))

    detail_callback = scan_context.detail_callback
    if detail_callback:
        detail_callback("pass_start", {"pass": 3, "items_count": len(existing_library)})

    for _m_root, items in items_by_root.items():
        if is_interrupted and is_interrupted():
            break
        for series_name, existing in items:
            if is_interrupted and is_interrupted():
                break
            if detail_callback:
                detail_callback(
                    "start_folder", {"root": _m_root, "folder": series_name}
                )
            if library_type == "movie":
                result = scan_movie_pass3(
                    Path(series_name),
                    existing,
                    force_refresh=force_refresh,
                )
            else:
                actual_dir = _find_series_dir(series_name, root_directories) or Path(
                    series_name
                )
                result = scan_series_pass3(
                    actual_dir,
                    existing,
                    force_refresh=force_refresh,
                )
            if result is not None:
                library[series_name] = result
            if detail_callback:
                detail_callback(
                    "finish_folder",
                    {"root": _m_root, "folder": series_name, "skipped": False},
                )

    for old_name, old_data in existing_library.items():
        if old_name not in library:
            library[old_name] = old_data

    if detail_callback:
        detail_callback("pass_finished", {"pass": 3, "items_count": len(library)})

    return library


# =============================================================================
#  Helpers
# =============================================================================


def _resolve_item_root(
    series_name: str,
    series_data: dict[str, Any],
    library_type: str,
    resolved_roots: list[str],
) -> str:
    """Determine which root directory an item belongs to."""
    for root in resolved_roots:
        root_path = Path(root)
        paths: list[str] = []
        if library_type == "movie":
            if series_data.get("path"):
                paths.append(series_data["path"])
            if series_data.get("default_path"):
                paths.append(series_data["default_path"])
            for version in series_data.get("versions", []):
                if version.get("path"):
                    paths.append(version["path"])
        else:
            for season in series_data.get("seasons", {}).values():
                for episode in season.get("episodes", []):
                    if episode.get("path"):
                        paths.append(episode["path"])

        for p in paths:
            try:
                Path(p).resolve().relative_to(root_path)
                return root
            except ValueError:
                continue
            except OSError:
                continue
        if (root_path / series_name).exists():
            return root
    return resolved_roots[0] if resolved_roots else ""


def _find_series_dir(series_name: str, root_directories: list[str]) -> Path | None:
    """Find the actual filesystem directory for a series."""
    for root in root_directories:
        candidate = Path(root) / series_name
        if candidate.exists() and candidate.is_dir():
            return candidate
    return None


def _episode_merge_key(episode: dict[str, Any]) -> tuple:
    """Return a dedup key for an episode dict.

    Key is scoped to a single season (caller already groups by season name).
    Priority:
    1. ``episode_number`` (or fallback ``tmdb_number``) as an int key.
    2. ``("path", path)`` when a path is set.
    3. ``("id", name)`` as last resort.
    """
    ep_num = episode.get("episode_number", 0) or episode.get("tmdb_number", 0)
    if ep_num:
        return (int(ep_num),)
    ep_path = episode.get("path")
    if ep_path:
        return ("path", ep_path)
    return ("id", episode.get("name", ""))


def _merge_episode_into_entry(
    existing_entry: dict[str, Any],
    episode: dict[str, Any],
) -> None:
    """Merge a duplicate/incoming episode dict into an existing entry in-place."""
    existing_paths = {
        v.get("path") for v in existing_entry.get("versions", []) if v.get("path")
    }
    incoming_versions = list(episode.get("versions", []))
    if not incoming_versions and episode.get("path"):
        incoming_versions = [{"path": episode["path"]}]
    for version in incoming_versions:
        if version.get("path") and version["path"] not in existing_paths:
            existing_entry["versions"].append(version)
            existing_paths.add(version["path"])
    incoming_path = episode.get("path")
    existing_path = existing_entry.get("path")
    if (
        incoming_path
        and (not existing_path or not Path(str(existing_path)).exists())
        and (Path(str(incoming_path)).exists() or not existing_path)
    ):
        existing_entry["path"] = incoming_path
    if not existing_entry.get("name") and episode.get("name"):
        existing_entry["name"] = episode["name"]

    # Reconcile watched status and playback offset
    existing_last_played = existing_entry.get("last_played_at") or 0
    incoming_last_played = episode.get("last_played_at") or 0
    same_truncated_second = int(existing_last_played) == int(incoming_last_played) and (
        float(existing_last_played).is_integer()
        or float(incoming_last_played).is_integer()
    )
    previous_watched = bool(existing_entry.get("watched"))
    if not same_truncated_second and incoming_last_played > existing_last_played:
        existing_entry["watched"] = bool(episode.get("watched"))
        existing_entry["last_played_at"] = episode.get("last_played_at")
        if episode.get("last_played_position") is not None:
            existing_entry["last_played_position"] = episode.get("last_played_position")
    elif not same_truncated_second and existing_last_played > incoming_last_played:
        pass
    else:
        if episode.get("watched") or existing_entry.get("watched"):
            existing_entry["watched"] = True
        if existing_last_played or incoming_last_played:
            existing_entry["last_played_at"] = max(
                existing_last_played, incoming_last_played
            )
        if (
            existing_entry.get("last_played_position") is None
            and episode.get("last_played_position") is not None
        ):
            existing_entry["last_played_position"] = episode.get("last_played_position")
    if bool(existing_entry.get("watched")) != previous_watched:
        logger.info(
            "merge_series_data changed episode watched status for '%s': %s -> %s "
            "(existing_last_played=%s, incoming_last_played=%s)",
            existing_entry.get("path") or existing_entry.get("name"),
            previous_watched,
            bool(existing_entry.get("watched")),
            existing_last_played,
            incoming_last_played,
        )

    # Reconcile episode metadata maps
    if not existing_entry.get("tmdb_episode_identifier") and episode.get(
        "tmdb_episode_identifier"
    ):
        existing_entry["tmdb_episode_identifier"] = episode["tmdb_episode_identifier"]
    if not existing_entry.get("myanimelist_anime_id") and episode.get(
        "myanimelist_anime_id"
    ):
        existing_entry["myanimelist_anime_id"] = episode["myanimelist_anime_id"]
    if not existing_entry.get("myanimelist_episode_number") and episode.get(
        "myanimelist_episode_number"
    ):
        existing_entry["myanimelist_episode_number"] = episode[
            "myanimelist_episode_number"
        ]


def _merge_episodes_by_number(
    existing_episodes: list[dict[str, Any]],
    incoming_episodes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge two episode lists, combining versions for episodes with the same number.

    Episodes are matched by ``episode_number`` or ``tmdb_number``; unnumbered
    episodes are deduplicated by path.
    """
    by_key: dict[tuple, dict[str, Any]] = {}

    for episode in (*existing_episodes, *incoming_episodes):
        key = _episode_merge_key(episode)
        if key in by_key:
            _merge_episode_into_entry(by_key[key], episode)
        else:
            entry = dict(episode)
            entry_versions = list(episode.get("versions", []))
            if not entry_versions and episode.get("path"):
                entry_versions = [{"path": episode["path"]}]
            entry["versions"] = entry_versions
            by_key[key] = entry

    return list(by_key.values())


def merge_series_data(
    existing: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """Merge two series data dicts, combining seasons and episodes from both.

    When the same season exists in both inputs, episodes within that season
    are merged by number (versions combined). The *incoming* data takes
    precedence for top-level metadata.
    """
    from lan_streamer.scanner.parser import _parse_season_number

    merged = {**existing, **incoming}
    if existing.get("_has_new_files") or incoming.get("_has_new_files"):
        merged["_has_new_files"] = True
    existing_seasons = existing.get("seasons", {})
    incoming_seasons = incoming.get("seasons", {})
    merged_seasons: dict[str, Any] = {}

    existing_by_key: dict[tuple[str, Any], tuple[str, dict[str, Any]]] = {}
    for season_name, season_dict in existing_seasons.items():
        if not isinstance(season_dict, dict):
            continue
        parsed_number = _parse_season_number(season_name)
        season_key = (
            ("number", parsed_number)
            if parsed_number is not None
            else ("name", season_name.strip().lower())
        )
        existing_by_key[season_key] = (season_name, season_dict)

    incoming_by_key: dict[tuple[str, Any], tuple[str, dict[str, Any]]] = {}
    for season_name, season_dict in incoming_seasons.items():
        if not isinstance(season_dict, dict):
            continue
        parsed_number = _parse_season_number(season_name)
        season_key = (
            ("number", parsed_number)
            if parsed_number is not None
            else ("name", season_name.strip().lower())
        )
        incoming_by_key[season_key] = (season_name, season_dict)

    all_keys = list(existing_by_key.keys())
    for incoming_key in incoming_by_key:
        if incoming_key not in existing_by_key:
            all_keys.append(incoming_key)

    for season_key in all_keys:
        if season_key in existing_by_key and season_key in incoming_by_key:
            existing_name, existing_season = existing_by_key[season_key]
            incoming_name, incoming_season = incoming_by_key[season_key]
            primary_season_name = (
                incoming_name
                if incoming_name.lower().startswith("season")
                else existing_name
            )
            merged_season = {**existing_season, **incoming_season}
            merged_metadata = {
                **existing_season.get("metadata", {}),
                **incoming_season.get("metadata", {}),
            }
            if not merged_metadata.get("myanimelist_id"):
                merged_metadata["myanimelist_id"] = existing_season.get(
                    "metadata", {}
                ).get("myanimelist_id") or incoming_season.get("metadata", {}).get(
                    "myanimelist_id"
                )
            merged_season["metadata"] = merged_metadata
            merged_season["episodes"] = _merge_episodes_by_number(
                existing_season.get("episodes", []),
                incoming_season.get("episodes", []),
            )
            merged_season["_changed"] = True
            merged_seasons[primary_season_name] = merged_season
        elif season_key in existing_by_key:
            season_name, season_dict = existing_by_key[season_key]
            merged_seasons[season_name] = season_dict
        else:
            season_name, season_dict = incoming_by_key[season_key]
            merged_seasons[season_name] = season_dict

    merged["seasons"] = merged_seasons
    return merged


def merge_movie_data(
    existing: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """Merge two movie data dicts, combining file versions and preserving metadata."""
    from lan_streamer.scanner.versioning import choose_active_version

    merged: dict[str, Any] = {**existing, **incoming}
    merged["versions"] = list(existing.get("versions", []))
    if not merged["versions"] and existing.get("path"):
        merged["versions"] = [{"path": existing["path"]}]

    # Preserve non-empty metadata fields from existing when incoming is blank/stub.
    for key in (
        "tmdb_identifier",
        "tmdb_name",
        "overview",
        "poster_path",
        "backdrop_path",
        "year",
        "rating",
        "genre",
        "runtime",
        "jellyfin_id",
        "myanimelist_anime_id",
        "imdb_identifier",
        "origin_country",
        "status",
        "content_rating",
        "collection_identifier",
        "collection_name",
        "default_path",
    ):
        if not merged.get(key) and existing.get(key):
            merged[key] = existing[key]
    if existing.get("locked_metadata") or incoming.get("locked_metadata"):
        merged["locked_metadata"] = True

    _merge_episode_into_entry(merged, incoming)

    # Upgrade technical metadata on matching version paths if one side is populated.
    existing_by_path = {
        v["path"]: v
        for v in existing.get("versions", [])
        if isinstance(v, dict) and v.get("path")
    }
    incoming_by_path = {
        v["path"]: v
        for v in incoming.get("versions", [])
        if isinstance(v, dict) and v.get("path")
    }
    for version in merged["versions"]:
        version_path = version.get("path") if isinstance(version, dict) else None
        if not version_path:
            continue
        other = incoming_by_path.get(version_path) or existing_by_path.get(version_path)
        if not other:
            continue
        for tech_key in (
            "video_codec",
            "resolution",
            "bit_rate",
            "audio_tracks",
            "subtitle_tracks",
        ):
            cur_val = version.get(tech_key)
            other_val = other.get(tech_key)
            if (
                (not cur_val or cur_val == "Unknown")
                and other_val
                and other_val != "Unknown"
            ):
                version[tech_key] = other_val

    explicit_default = merged.get("default_path") or None
    live_versions = [
        v
        for v in merged["versions"]
        if isinstance(v, dict) and v.get("path") and Path(str(v["path"])).exists()
    ]
    candidate_versions = live_versions or merged["versions"]
    active = choose_active_version(candidate_versions, explicit_default)
    if active.get("path"):
        merged["path"] = active["path"]
        for tech_key in (
            "video_codec",
            "resolution",
            "bit_rate",
            "audio_tracks",
            "subtitle_tracks",
        ):
            if active.get(tech_key) is not None:
                merged[tech_key] = active[tech_key]

    return merged
