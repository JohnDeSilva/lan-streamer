"""Background scan orchestration wrapping the reused desktop scanner."""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from scan_agent.config import AgentConfig, install_into_lan_streamer
from scan_agent.db.connection import get_session
from scan_agent.db.models import ScanJob
from scan_agent.db.repository import (
    get_or_create_library,
    list_media_needing_cast,
    load_library_dict,
    preserve_live_watch_state,
    record_missing_files,
    sync_media_cast_from_tmdb_credits,
    upsert_library,
)
from scan_agent.db.serializers import scan_job_to_dict
from scan_agent.scan.progress import BrokerLogHandler

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from scan_agent.scan.progress import ProgressBroker

logger = logging.getLogger(__name__)

_BrokerLogHandler = BrokerLogHandler


def _file_exists_on_disk(path_string: str | None) -> bool:
    if not path_string:
        return False
    try:
        return Path(path_string).exists()
    except ValueError, OSError:
        return False


def _series_has_episode_files(series_data: dict[str, Any]) -> bool:
    """Return True if the series data dictionary contains at least one episode file."""
    if not isinstance(series_data, dict):
        return False
    seasons = series_data.get("seasons", {})
    if not isinstance(seasons, dict) or not seasons:
        return False
    for season_data in seasons.values():
        if not isinstance(season_data, dict):
            continue
        episodes = season_data.get("episodes", [])
        if not isinstance(episodes, list):
            continue
        for episode in episodes:
            if not isinstance(episode, dict):
                continue
            path = episode.get("path")
            if path and _file_exists_on_disk(path):
                return True
            for version in episode.get("versions", []):
                if isinstance(version, dict):
                    version_path = version.get("path")
                    if version_path and _file_exists_on_disk(version_path):
                        return True
    return False


def _movie_has_media_files(movie_data: dict[str, Any]) -> bool:
    """Return True if the movie data dictionary contains at least one media file."""
    if not isinstance(movie_data, dict):
        return False
    path = movie_data.get("path")
    if path and _file_exists_on_disk(path):
        return True
    for version in movie_data.get("versions", []):
        if isinstance(version, dict):
            version_path = version.get("path")
            if version_path and _file_exists_on_disk(version_path):
                return True
    return False


def _extract_root_paths(library_definition: dict[str, Any]) -> list[str]:
    """Return deduplicated root paths for a library definition."""
    roots: list[str] = []
    for raw_path in library_definition.get("root_paths") or []:
        stripped = str(raw_path).strip()
        if stripped and stripped not in roots:
            roots.append(stripped)
    primary = str(library_definition.get("root_path") or "").strip()
    if primary and primary not in roots:
        roots.insert(0, primary)
    return roots


class ScanOrchestrator:
    """Runs the reused ``lan_streamer.scanner.scan_directories`` pipeline.

    One scan runs at a time in a background thread; progress and log lines
    are bridged into a :class:`ProgressBroker` for SSE consumers. Results are
    written into the agent database via the repository.
    """

    def __init__(
        self,
        agent_config: AgentConfig,
        engine: Engine,
        progress_broker: ProgressBroker,
    ) -> None:
        """Initialise the orchestrator and install the agent config bridge.

        The desktop config singleton is replaced *before* any scanner import
        so the reused providers read our keys dynamically.
        """
        self._agent_config = agent_config
        self._engine = engine
        self._progress_broker = progress_broker
        self._is_interrupted = threading.Event()
        self._state_lock = threading.Lock()
        self._running_job_id: int | None = None
        self._last_job_id: int | None = None
        install_into_lan_streamer(agent_config)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start_scan(
        self,
        library_identifier: str | int | None = None,
        pass_number: int = 0,
        force_refresh: bool = False,
        source_identifier: str | int | None = None,
    ) -> ScanJob:
        """Start a background scan and return the pending :class:`ScanJob`.

        Args:
            library_identifier: Config library/source id or name; ``None`` scans all
                configured media sources.
            pass_number: Scanner pass to run (0 = all, 1 = discovery,
                2 = metadata, 3 = technical).
            force_refresh: Re-scan even when directory mtimes match.
            source_identifier: Media source identifier (preferred over library_identifier).

        Raises:
            RuntimeError: When another scan is already running.
            ValueError: When no media sources are configured or the identifier is
                unknown.
        """
        target_identifier = (
            source_identifier if source_identifier is not None else library_identifier
        )
        with self._state_lock:
            if self._running_job_id is not None:
                raise RuntimeError("A scan is already running")
            self._is_interrupted.clear()
            target_libraries = self._resolve_target_libraries(target_identifier)
            job = self._create_job(target_identifier, pass_number, target_libraries)
            self._running_job_id = job.id
        thread = threading.Thread(
            target=self._run_scan,
            args=(job.id, target_libraries, pass_number, force_refresh),
            name="scan-agent-scan",
            daemon=True,
        )
        try:
            thread.start()
        except Exception as error:
            with self._state_lock:
                self._running_job_id = None
            self._mark_job_failed(job.id, error)
            raise
        logger.info(
            "Scan job %s started (%d media sources)", job.id, len(target_libraries)
        )
        return job

    def cancel(self) -> None:
        """Request cancellation of the running scan.

        The scanner pipeline checks the interruption flag between items; the
        current item completes before the scan stops.
        """
        self._is_interrupted.set()
        logger.info("Scan cancellation requested")

    def status(self) -> dict[str, Any]:
        """Return running and last job information as plain dicts."""
        with self._state_lock:
            running_job_id = self._running_job_id
            last_job_id = self._last_job_id
        running_job: dict[str, Any] | None = None
        last_job: dict[str, Any] | None = None
        with get_session(self._engine) as session:
            if running_job_id is not None:
                job = session.get(ScanJob, running_job_id)
                running_job = scan_job_to_dict(job) if job is not None else None
            if last_job_id is not None:
                job = session.get(ScanJob, last_job_id)
                last_job = scan_job_to_dict(job) if job is not None else None
        return {
            "running": running_job,
            "last_job": last_job,
            "is_interrupted": self._is_interrupted.is_set(),
        }

    # ------------------------------------------------------------------
    # Background execution
    # ------------------------------------------------------------------

    def _run_scan(
        self,
        job_id: int,
        target_libraries: list[dict[str, Any]],
        pass_number: int,
        force_refresh: bool,
    ) -> None:
        """Execute the scan pipeline for every target library."""
        self._mark_job_running(job_id)
        lan_streamer_logger = logging.getLogger("lan_streamer")
        scan_agent_logger = logging.getLogger("scan_agent")
        lan_streamer_has_handler = any(
            isinstance(handler, _BrokerLogHandler)
            and getattr(handler, "_broker", None) is self._progress_broker
            for handler in lan_streamer_logger.handlers
        )
        scan_agent_has_handler = any(
            isinstance(handler, _BrokerLogHandler)
            and getattr(handler, "_broker", None) is self._progress_broker
            for handler in scan_agent_logger.handlers
        )
        temporary_log_handler: _BrokerLogHandler | None = None
        if not lan_streamer_has_handler or not scan_agent_has_handler:
            temporary_log_handler = _BrokerLogHandler(self._progress_broker)
            if not lan_streamer_has_handler:
                lan_streamer_logger.addHandler(temporary_log_handler)
            if not scan_agent_has_handler:
                scan_agent_logger.addHandler(temporary_log_handler)
        target_log_level_name = getattr(self._agent_config, "log_level", "INFO").upper()
        target_log_level = getattr(logging, target_log_level_name, logging.INFO)
        lan_streamer_logger.setLevel(target_log_level)
        scan_agent_logger.setLevel(target_log_level)
        pass_description = (
            "all passes (1+2+3)" if pass_number == 0 else f"pass {pass_number}"
        )
        self._progress_broker.publish_log(
            f"Scan job #{job_id} started for {len(target_libraries)} libraries ({pass_description})"
        )
        try:
            if pass_number in (0, 3) and shutil.which("ffprobe") is None:
                logger.warning(
                    "ffprobe not found on PATH; pass 3 technical metadata "
                    "will be skipped (files keep stub info)"
                )
            aggregate_stats: dict[str, Any] = {
                "series": 0,
                "seasons": 0,
                "episodes": 0,
                "movies": 0,
                "media_files": 0,
                "missing_files": 0,
                "unavailable_directories": [],
                "libraries": 0,
            }
            library_errors: list[str] = []
            for library_definition in target_libraries:
                if self._is_interrupted.is_set():
                    logger.info("Scan job %s interrupted; stopping", job_id)
                    break
                library_name = str(library_definition.get("name", "Unknown"))
                try:
                    library_stats = self._scan_single_library(
                        library_definition, pass_number, force_refresh
                    )
                    for key in (
                        "series",
                        "seasons",
                        "episodes",
                        "movies",
                        "media_files",
                        "missing_files",
                    ):
                        aggregate_stats[key] += int(library_stats.get(key, 0))
                    aggregate_stats["unavailable_directories"].extend(
                        library_stats.get("unavailable_directories", [])
                    )
                    aggregate_stats["libraries"] += 1
                except Exception as library_error:
                    logger.exception(
                        "Scan of library '%s' failed during job %s",
                        library_name,
                        job_id,
                    )
                    self._progress_broker.publish_log(
                        f"ERROR: Scan of library '{library_name}' failed: {library_error}"
                    )
                    library_errors.append(f"{library_name}: {library_error}")

            if library_errors:
                aggregate_stats["errors"] = library_errors

            if self._is_interrupted.is_set():
                self._mark_job_finished(job_id, "cancelled", aggregate_stats)
            elif library_errors and aggregate_stats["libraries"] == 0:
                self._mark_job_failed(
                    job_id,
                    RuntimeError(
                        f"All target libraries failed: {'; '.join(library_errors)}"
                    ),
                )
            else:
                self._mark_job_finished(job_id, "done", aggregate_stats)
        except Exception as error:
            logger.exception("Scan job %s failed", job_id)
            self._mark_job_failed(job_id, error)
        finally:
            logger.info("Scan job %s finished", job_id)
            if temporary_log_handler is not None:
                logging.getLogger("lan_streamer").removeHandler(temporary_log_handler)
                logging.getLogger("scan_agent").removeHandler(temporary_log_handler)
            try:
                target_library_names = [
                    str(library_definition.get("name", ""))
                    for library_definition in target_libraries
                ]
                target_library_ids = self._resolve_target_library_ids(target_libraries)
                # Publish scan.finished before clearing _running_job_id so callers
                # polling status() for idle always observe the finished event.
                self._progress_broker.publish(
                    "scan.finished",
                    {
                        "job_id": job_id,
                        "status": self._load_job_status(job_id),
                        "sources": target_library_names,
                        "source_names": list(target_library_names),
                        "source_ids": target_library_ids,
                        "libraries": target_library_names,
                        "library_names": list(target_library_names),
                        "library_ids": target_library_ids,
                    },
                )
            finally:
                with self._state_lock:
                    self._running_job_id = None
                    self._last_job_id = job_id

    def _resolve_target_library_ids(
        self, target_libraries: list[dict[str, Any]]
    ) -> list[int]:
        """Resolve persisted ``Library`` row ids for the scan target definitions.

        Resolution is best-effort: definitions missing required keys and
        database errors are logged and skipped so the ``scan.finished``
        event is always published.

        Args:
            target_libraries: Library definition dictionaries from the agent
                config (``name``, ``media_type``, ``root_path``).

        Returns:
            The resolved integer library row ids, aligned with the
            definitions that could be resolved.
        """
        library_ids: list[int] = []
        for library_definition in target_libraries:
            if not isinstance(library_definition, dict):
                logger.warning(
                    "Skipping library id resolution for non-mapping definition: %r",
                    library_definition,
                )
                continue
            library_name = library_definition.get("name")
            media_type = library_definition.get("media_type")
            root_path = library_definition.get("root_path")
            if not (
                isinstance(library_name, str)
                and library_name
                and isinstance(media_type, str)
                and isinstance(root_path, str)
                and root_path
            ):
                logger.warning(
                    "Skipping library id resolution for incomplete definition: %r",
                    library_definition,
                )
                continue
            try:
                with get_session(self._engine) as session:
                    library_row = get_or_create_library(
                        session, library_name, media_type, root_path
                    )
                    library_ids.append(int(library_row.id))
            except Exception:
                logger.exception(
                    "Failed to resolve Library row id for library '%s'", library_name
                )
        return library_ids

    def _scan_single_library(
        self,
        library_definition: dict[str, Any],
        pass_number: int,
        force_refresh: bool,
    ) -> dict[str, Any]:
        """Scan one library root and persist the results."""
        library_name = str(library_definition["name"])
        media_type = str(library_definition["media_type"])
        root_paths = _extract_root_paths(library_definition)
        root_path = root_paths[0]
        with get_session(self._engine) as session:
            library_row = get_or_create_library(
                session, library_name, media_type, root_path
            )
            existing_library = load_library_dict(session, library_row.id)
        # Lazy import: the desktop scanner must only be imported after the
        # config bridge has installed our agent config.
        from lan_streamer.scanner.core import scan_directories

        self._progress_broker.publish(
            "scan.progress",
            {
                "type": "library_start",
                "source": library_name,
                "library": library_name,
                "root": root_path,
                "roots": root_paths,
            },
        )
        self._progress_broker.publish_log(
            f"Scanning media source '{library_name}' ({media_type}) at {', '.join(root_paths)}..."
        )
        result = scan_directories(
            root_directories=root_paths,
            library_type=media_type,
            existing_library=existing_library,
            force_refresh=force_refresh,
            pass_number=pass_number,
            detail_callback=self._detail_callback,
            movie_callback=self._movie_callback,
            season_callback=self._season_callback,
            is_interrupted=self._is_interrupted.is_set,
        )
        if all(root not in result.unavailable_directories for root in root_paths):
            empty_folders = [
                folder_name
                for folder_name, item_data in result.items()
                if (
                    not _movie_has_media_files(item_data)
                    if media_type == "movie"
                    else not _series_has_episode_files(item_data)
                )
            ]
            for folder_name in empty_folders:
                logger.info(
                    "Omitting %s folder with no media files from scan results: '%s'",
                    media_type,
                    folder_name,
                )
                del result[folder_name]

        with get_session(self._engine) as session:
            preserve_live_watch_state(session, library_row, result)
            stats = upsert_library(
                session,
                {
                    "name": library_name,
                    "media_type": media_type,
                    "root_path": root_path,
                    "items": result,
                },
            )
            missing_count = record_missing_files(session, library_row.id, result)
        self._populate_missing_cast(library_row.id, media_type)
        stats["missing_files"] = missing_count
        stats["unavailable_directories"] = list(result.unavailable_directories)
        self._progress_broker.publish(
            "scan.progress",
            {
                "type": "library_finished",
                "source": library_name,
                "library": library_name,
                "stats": stats,
            },
        )
        self._progress_broker.publish_log(
            f"Media source '{library_name}' finished: {stats.get('series', 0)} series, "
            f"{stats.get('episodes', 0)} episodes, {stats.get('movies', 0)} movies."
        )
        return stats

    def _populate_missing_cast(self, library_id: int, media_type: str) -> None:
        """Fetch and store TMDB credits for newly scanned items missing cast rows."""
        with get_session(self._engine) as session:
            pending = list_media_needing_cast(session, library_id, media_type)
        if not pending:
            return

        from lan_streamer.providers.tmdb import tmdb_client

        if not tmdb_client.is_configured():
            return

        def _download_profile(profile_path: str, person_tmdb_id: int | None) -> str:
            if person_tmdb_id is None:
                return ""
            return str(
                tmdb_client.download_and_cache_profile(profile_path, person_tmdb_id)
                or ""
            )

        for db_id, tmdb_id in pending:
            if self._is_interrupted.is_set():
                break
            try:
                credits_data = (
                    tmdb_client.get_movie_credits(tmdb_id)
                    if media_type == "movie"
                    else tmdb_client.get_series_credits(tmdb_id)
                )
                if not credits_data:
                    continue
                with get_session(self._engine) as session:
                    if media_type == "movie":
                        sync_media_cast_from_tmdb_credits(
                            session,
                            credits_data,
                            movie_id=db_id,
                            profile_downloader=_download_profile,
                        )
                    else:
                        sync_media_cast_from_tmdb_credits(
                            session,
                            credits_data,
                            series_id=db_id,
                            profile_downloader=_download_profile,
                        )
            except (OSError, RuntimeError, ValueError, TypeError) as error:
                logger.warning(
                    "Failed fetching cast for %s id=%s (tmdb=%s): %s",
                    media_type,
                    db_id,
                    tmdb_id,
                    error,
                )

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _detail_callback(self, event_type: str, event_data: dict[str, Any]) -> None:
        """Bridge scanner detail events into ``scan.progress`` events and logs."""
        self._progress_broker.publish(
            "scan.progress", {"type": event_type, **event_data}
        )
        if event_type == "start_offline_scan" or (
            event_type == "pass_start" and event_data.get("pass") == 1
        ):
            self._progress_broker.publish_log("--- Starting Pass 1: File Discovery ---")
        elif event_type == "start_metadata_resolution" or (
            event_type == "pass_start" and event_data.get("pass") == 2
        ):
            self._progress_broker.publish_log(
                "--- Starting Pass 2: TMDB Metadata Resolution ---"
            )
        elif event_type == "start_technical_probe" or (
            event_type == "pass_start" and event_data.get("pass") == 3
        ):
            self._progress_broker.publish_log(
                "--- Starting Pass 3: Technical Probing (ffprobe) ---"
            )

    def _movie_callback(self, movie_name: str, movie_data: dict[str, Any]) -> None:
        """Bridge scanner movie completion into a progress event."""
        self._progress_broker.publish(
            "scan.progress", {"type": "movie_finished", "movie": movie_name}
        )
        self._progress_broker.publish_log(f"Processed movie: '{movie_name}'")

    def _season_callback(
        self,
        series_name: str,
        series_data: dict[str, Any],
        season_name: str,
        season_data: dict[str, Any],
    ) -> None:
        """Bridge scanner season completion into a progress event."""
        self._progress_broker.publish(
            "scan.progress",
            {
                "type": "season_finished",
                "series": series_name,
                "season": season_name,
            },
        )
        self._progress_broker.publish_log(
            f"Processed season '{season_name}' of series '{series_name}'"
        )

    # ------------------------------------------------------------------
    # Job bookkeeping
    # ------------------------------------------------------------------

    def _resolve_target_libraries(
        self, target_identifier: str | int | None
    ) -> list[dict[str, Any]]:
        """Resolve config media source definitions for a scan request."""
        sources = self._agent_config.sources
        if not sources:
            raise ValueError("No media sources configured; add one before scanning")
        if target_identifier is None:
            return list(sources.values())
        for identifier, definition in sources.items():
            if str(identifier) == str(target_identifier) or definition.get(
                "name"
            ) == str(target_identifier):
                return [definition]
        raise ValueError(
            f"Unknown library or media source identifier: {target_identifier}"
        )

    def _create_job(
        self,
        library_identifier: str | int | None,
        pass_number: int,
        target_libraries: list[dict[str, Any]],
    ) -> ScanJob:
        """Persist a pending :class:`ScanJob` row and return it."""
        library_id: int | None = None
        if library_identifier is not None:
            definition = target_libraries[0]
            with get_session(self._engine) as session:
                library_row = get_or_create_library(
                    session,
                    str(definition["name"]),
                    str(definition["media_type"]),
                    str(definition["root_path"]),
                )
                library_id = library_row.id
        with get_session(self._engine) as session:
            job = ScanJob(
                library_id=library_id,
                pass_number=pass_number,
                status="pending",
                started_at=time.time(),
            )
            session.add(job)
            session.flush()
            session.refresh(job)
            return job

    def _mark_job_running(self, job_id: int) -> None:
        """Set the job status to ``running``."""
        with get_session(self._engine) as session:
            job = session.get(ScanJob, job_id)
            if job is not None:
                job.status = "running"

    def _mark_job_finished(
        self, job_id: int, status: str, stats: dict[str, Any]
    ) -> None:
        """Record a completed (done or cancelled) job with its stats."""
        with get_session(self._engine) as session:
            job = session.get(ScanJob, job_id)
            if job is not None:
                job.status = status
                job.finished_at = time.time()
                job.stats_json = json.dumps(stats)

    def _mark_job_failed(self, job_id: int, error: Exception) -> None:
        """Record a failed job with its error text."""
        with get_session(self._engine) as session:
            job = session.get(ScanJob, job_id)
            if job is not None:
                job.status = "error"
                job.finished_at = time.time()
                job.error_text = str(error)

    def _load_job_status(self, job_id: int) -> str:
        """Return the persisted status string for *job_id*."""
        with get_session(self._engine) as session:
            job = session.get(ScanJob, job_id)
            return job.status if job is not None else "unknown"
