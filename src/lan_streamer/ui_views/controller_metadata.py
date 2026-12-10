"""Metadata matching, refreshing, subtitle merging, and rename orchestration."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller_types import ControllerMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)


class ControllerMetadataMixin(_Base):
    """Mixin managing TMDB/Jellyfin metadata matching, refresh, and file operations."""

    def _dispatch_metadata_match_to_agents(
        self, series_name: str, match_dictionary: dict[str, Any], is_movie: bool
    ) -> None:
        """Blocking dispatch of a manual metadata match to agents for this library."""
        from lan_streamer.system.config import get_library_sources

        library_config = self._config.libraries.get(self.current_library_name, {})
        sources = get_library_sources(library_config)
        agent_urls = [
            source_entry["agent_url"]
            for source_entry in sources
            if source_entry.get("type") == "agent" and source_entry.get("agent_url")
        ]
        if not agent_urls and library_config.get("agent_url"):
            agent_urls = [library_config["agent_url"]]

        if not agent_urls:
            return

        series_record = self.cached_library_data.get(series_name, {})
        target_dict = series_record if is_movie else series_record.get("metadata", {})
        target_tmdb_identifier = (
            target_dict.get("tmdb_identifier")
            or match_dictionary.get("id")
            or match_dictionary.get("tmdb_id")
        )
        if not target_tmdb_identifier:
            return

        # Never forward a local database row id: the agent's ids belong to a
        # different database and could resolve to an unrelated item. Use the
        # unscoped endpoint, which resolves by remote path first, then name.
        mount_mappings = library_config.get("mount_mappings", {})
        raw_path = series_record.get("path")
        if not raw_path and not is_movie:
            for season_data in series_record.get("seasons", {}).values():
                for episode_record in season_data.get("episodes", []):
                    episode_path = episode_record.get("path")
                    if episode_path:
                        # Series.path on the agent is the show directory, i.e.
                        # two levels above the episode file.
                        raw_path = str(Path(episode_path).parent.parent)
                        break
                if raw_path:
                    break
        media_type = "movie" if is_movie else "series"

        def run_agent_match() -> None:
            import requests

            from lan_streamer.services.path_mapping_service import (
                map_local_path_to_remote,
            )
            from lan_streamer.services.scan_agent_client import (
                ScanAgentConnectionError,
                scan_agent_client,
            )

            for agent_url in agent_urls:
                source_mount_mappings = dict(mount_mappings)
                for source_entry in sources:
                    if (
                        source_entry.get("agent_url") == agent_url
                        and "mount_mappings" in source_entry
                    ):
                        source_mount_mappings.update(
                            source_entry.get("mount_mappings", {})
                        )
                remote_path = (
                    map_local_path_to_remote(raw_path, source_mount_mappings)
                    if raw_path
                    else None
                )
                try:
                    scan_agent_client.match_metadata(
                        agent_url=agent_url,
                        media_type=media_type,
                        tmdb_identifier=str(target_tmdb_identifier),
                        name=series_name,
                        path=remote_path,
                    )
                    logger.info(
                        "Synchronized metadata match for '%s' to agent '%s'",
                        series_name,
                        agent_url,
                    )
                except (
                    ScanAgentConnectionError,
                    requests.RequestException,
                    OSError,
                    ValueError,
                    KeyError,
                ) as sync_error:
                    logger.warning(
                        "Failed synchronizing metadata match for '%s' to agent '%s': %s",
                        series_name,
                        agent_url,
                        sync_error,
                    )

        run_agent_match()

    def _sync_metadata_match_to_agents(
        self, series_name: str, match_dictionary: dict[str, Any], is_movie: bool
    ) -> None:
        """Propagate a manual metadata match to agents on a background task."""

        async def run_async_task() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(
                self._dispatch_metadata_match_to_agents,
                series_name,
                match_dictionary,
                is_movie,
            )

        task_name = f"metadata_match_sync_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(run_async_task(), name=task_name)

    def _download_provider_artwork(
        self,
        target_dict: dict[str, Any],
        match_dictionary: dict[str, Any],
        is_movie: bool,
    ) -> None:
        if match_dictionary.get("poster_path"):
            raw_poster_path: str = match_dictionary.get("poster_path", "")
            tmdb_identifier_value: str = target_dict.get("tmdb_identifier", "")
            if raw_poster_path and tmdb_identifier_value:
                prefix = "tmdb_movie_" if is_movie else "tmdb_series_"
                cached_image_path: str | None = self._tmdb_client.download_image(
                    raw_poster_path, f"{prefix}{tmdb_identifier_value}"
                )
                target_dict["poster_path"] = cached_image_path or raw_poster_path
            else:
                target_dict["poster_path"] = raw_poster_path

    def apply_metadata_match(
        self, series_name: str, match_dictionary: dict[str, Any]
    ) -> None:
        logger.info(
            f"Controller applying metadata match for '{series_name}': {match_dictionary}"
        )
        if series_name not in self.cached_library_data:
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        target_dict: dict[str, Any] = (
            series_record if is_movie else series_record.get("metadata", {})
        )

        provider_name: str = match_dictionary.get("provider", "TMDB")
        target_identifier: str = match_dictionary.get("id", "")

        if provider_name == "Jellyfin":
            target_dict["jellyfin_id"] = target_identifier
            tmdb_id_mapped: str = match_dictionary.get("tmdb_id", "")
            if tmdb_id_mapped:
                target_dict["tmdb_identifier"] = tmdb_id_mapped
        else:
            target_dict["tmdb_identifier"] = target_identifier

        if match_dictionary.get("name"):
            target_dict["tmdb_name"] = match_dictionary.get("name", "")
        if match_dictionary.get("overview"):
            target_dict["overview"] = match_dictionary.get("overview", "")

        if not is_movie and match_dictionary.get("first_air_date"):
            target_dict["first_air_date"] = match_dictionary.get("first_air_date", "")
        elif is_movie and match_dictionary.get("first_air_date"):
            air_date_str = match_dictionary.get("first_air_date", "")
            if air_date_str:
                with contextlib.suppress(ValueError):
                    target_dict["year"] = int(air_date_str.split("-")[0])

        # For movies, save immediately (no episode sync needed). Artwork
        # downloads are network-bound, so finalize them off the UI thread.
        if is_movie:
            target_dict["locked_metadata"] = True
            self._finalize_metadata_match_async(
                series_name,
                target_dict,
                match_dictionary,
                is_movie,
                sync_to_agents=True,
            )
            return

        # TV series: clear old metadata and sync TMDB episodes in background.
        series_record["metadata"] = target_dict
        new_tmdb_identifier: str = target_dict.get("tmdb_identifier", "")
        if not new_tmdb_identifier:
            self._finalize_metadata_match_async(
                series_name,
                target_dict,
                match_dictionary,
                is_movie,
                sync_to_agents=False,
            )
            return

        # Clear old TMDB fields from series/season metadata and episodes
        target_dict["locked_metadata"] = False
        target_dict.pop("tmdb_episode_group_id", None)
        for _season_name, season_data in list(series_record.get("seasons", {}).items()):
            season_data.get("metadata", {}).pop("tmdb_identifier", None)
            filtered_episodes = []
            for episode in season_data.get("episodes", []):
                if episode.get("path"):
                    for key in [
                        "tmdb_name",
                        "tmdb_identifier",
                        "tmdb_episode_identifier",
                        "tmdb_number",
                        "air_date",
                        "runtime",
                    ]:
                        episode.pop(key, None)
                    filtered_episodes.append(episode)
            season_data["episodes"] = filtered_episodes

        saved_group_id = None
        poster_path = match_dictionary.get("poster_path")

        # Resolve the series directory from the library root paths
        from lan_streamer.system.config import get_library_sources

        sources = get_library_sources(library_config)
        agent_urls = [
            source_entry["agent_url"]
            for source_entry in sources
            if source_entry.get("type") == "agent" and source_entry.get("agent_url")
        ]
        if not agent_urls and library_config.get("agent_url"):
            agent_urls = [library_config["agent_url"]]

        root_paths: list[str] = library_config.get("paths", [])
        series_directory: Path | None = None
        for root_path in root_paths:
            potential_dir = Path(root_path) / series_name
            if potential_dir.is_dir():
                series_directory = potential_dir
                break

        is_remote = library_config.get("management_type") == "remote" or (
            bool(agent_urls) and series_directory is None
        )
        if is_remote:
            target_dict["locked_metadata"] = True
            self._finalize_metadata_match_async(
                series_name,
                target_dict,
                match_dictionary,
                is_movie,
                sync_to_agents=True,
            )
            return

        if self.worker_manager.metadata_apply.is_running:
            logger.info("MetadataApplyWorker is already running. Skipping.")
            return

        # Do not dispatch to the agent until the local apply succeeds: both
        # writers touch the same library, and a concurrent remote sync could
        # otherwise overwrite the local match with a stale snapshot.
        self._pending_agent_metadata_matches[series_name] = (
            dict(match_dictionary),
            is_movie,
        )

        self.worker_manager.metadata_apply.start(
            lambda: self._build_metadata_apply_worker(
                series_record=series_record,
                tmdb_identifier=new_tmdb_identifier,
                saved_group_id=saved_group_id,
                series_directory=series_directory,
                async_task_manager=self.async_task_manager,
                poster_path=poster_path,
                is_movie=False,
                show_future_episodes=library_config.get("show_future_episodes", True),
                tmdb_client=self._tmdb_client,
            ),
            finished=lambda synced_data, cached_poster: (
                self._on_metadata_apply_finished(
                    series_name, synced_data, cached_poster
                )
            ),
            error=lambda error_message: self._on_metadata_apply_error(
                series_name, error_message
            ),
        )

    def _on_metadata_apply_finished(
        self, series_name: str, synced_data: dict[str, Any], poster_path: str
    ) -> None:
        """Handle successful metadata apply — apply synced data and save."""
        logger.info(
            f"Metadata apply finished for '{series_name}', saving to database..."
        )
        self.cached_library_data[series_name] = synced_data
        # Lock metadata to prevent auto-discovery from overwriting the manual match
        target_dict = synced_data.get("metadata", synced_data)
        target_dict["locked_metadata"] = True
        if poster_path:
            target_dict["poster_path"] = poster_path

        self._finish_metadata_match(series_name)
        pending_agent_match = self._pending_agent_metadata_matches.pop(
            series_name, None
        )
        if pending_agent_match is not None:
            pending_match_dictionary, pending_is_movie = pending_agent_match
            self._sync_metadata_match_to_agents(
                series_name, pending_match_dictionary, pending_is_movie
            )

    def _on_metadata_apply_error(self, series_name: str, error_message: str) -> None:
        """Handle metadata apply failure — save what we have and warn."""
        logger.error(f"Metadata apply failed for '{series_name}': {error_message}")
        # The local apply failed, so do not let the agent overwrite the local
        # library with a match the desktop could not persist.
        self._pending_agent_metadata_matches.pop(series_name, None)
        self._finish_metadata_match(series_name)

    def _finalize_metadata_match_async(
        self,
        series_name: str,
        target_dict: dict[str, Any],
        match_dictionary: dict[str, Any],
        is_movie: bool,
        sync_to_agents: bool,
    ) -> None:
        """Download artwork and persist a match without blocking the UI thread.

        Poster/backdrop downloads are synchronous HTTP requests with long
        timeouts. The database save and signal emission must stay on the UI
        thread, so only the artwork fetch runs in the executor.
        """

        def download_artwork() -> None:
            self._download_provider_artwork(target_dict, match_dictionary, is_movie)

        async def run_finalization() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(download_artwork)
            self._finish_metadata_match(series_name)
            if sync_to_agents:
                # Await the dispatch in this task instead of spawning a nested
                # task, which would be orphaned by the no-event-loop fallback.
                await run_in_executor(
                    self._dispatch_metadata_match_to_agents,
                    series_name,
                    match_dictionary,
                    is_movie,
                )

        task_name = f"metadata_finalize_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(run_finalization(), name=task_name)

    def _finish_metadata_match(self, series_name: str) -> None:
        """Finalize metadata match: save to DB and emit signals."""
        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        if self.current_library_name and not self._is_pure_remote_library(
            self.current_library_name
        ):
            if is_movie:
                self._db.save_movie_library(
                    self.current_library_name, self.cached_library_data
                )
            else:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
            self._schedule_cast_and_images_refresh(
                self.current_library_name, series_name, is_movie
            )

        self.status_changed.emit(
            f"Successfully applied metadata match to '{series_name}'."
        )
        self.library_loaded.emit()
        if self.selected_series_name == series_name:
            if is_movie:
                self.movie_selected.emit(series_name)
            else:
                self.series_selected.emit(series_name)

    def _schedule_cast_and_images_refresh(
        self, library_name: str, item_name: str, is_movie: bool
    ) -> None:
        """Fetch and store TMDB credits and images off-thread after a local metadata match."""

        def _refresh() -> None:
            from sqlalchemy import select

            from lan_streamer.db.connection import get_session
            from lan_streamer.db.models import (
                Movie,
                MovieLibrary,
                Series,
                SeriesLibrary,
            )
            from lan_streamer.services import metadata_cast, metadata_images

            record: Movie | Series | None = None
            with get_session() as session:
                if is_movie:
                    record = session.scalars(
                        select(Movie)
                        .join(Movie.libraries, isouter=True)
                        .where(
                            (Movie.library_name == library_name)
                            | (MovieLibrary.library_name == library_name),
                            Movie.name == item_name,
                        )
                    ).first()
                else:
                    record = session.scalars(
                        select(Series)
                        .join(Series.libraries, isouter=True)
                        .where(
                            (Series.library_name == library_name)
                            | (SeriesLibrary.library_name == library_name),
                            Series.name == item_name,
                        )
                    ).first()
                if record is None or not record.tmdb_identifier:
                    return
                try:
                    tmdb_id = int(record.tmdb_identifier)
                except TypeError, ValueError:
                    return
                record_id = record.id

            if is_movie:
                metadata_cast.fetch_and_store_movie_credits(record_id, tmdb_id)
                metadata_images.fetch_and_store_movie_images(record_id, tmdb_id)
            else:
                metadata_cast.fetch_and_store_series_credits(record_id, tmdb_id)
                metadata_images.fetch_and_store_series_images(record_id, tmdb_id)

        async def _run_refresh() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(_refresh)

        try:
            asyncio.get_running_loop()
            self.async_task_manager.create_task(
                _run_refresh(),
                name=f"refresh_cast_{uuid.uuid4().hex}",
            )
        except RuntimeError:
            pass

    def apply_jellyfin_watch_match(
        self, series_name: str, match_dictionary: dict[str, Any]
    ) -> None:
        logger.info(
            f"Controller applying Jellyfin watch history match for '{series_name}': {match_dictionary}"
        )
        if series_name not in self.cached_library_data:
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        target_dict: dict[str, Any] = (
            series_record if is_movie else series_record.get("metadata", {})
        )

        target_identifier: str = match_dictionary.get("id", "")
        target_dict["jellyfin_id"] = target_identifier

        if self.current_library_name and not self._is_pure_remote_library(
            self.current_library_name
        ):
            if is_movie:
                self._db.save_movie_library(
                    self.current_library_name, self.cached_library_data
                )
            else:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )

        self.status_changed.emit(
            f"Successfully linked Jellyfin watch history for '{series_name}'."
        )
        self.library_loaded.emit()
        if self.selected_series_name == series_name:
            if is_movie:
                self.movie_selected.emit(series_name)
            else:
                self.series_selected.emit(series_name)

    def apply_episode_metadata_match(
        self, series_name: str, episode_path: str, match_dictionary: dict[str, Any]
    ) -> None:
        logger.info(
            f"Controller applying episode metadata match for '{series_name}' at '{episode_path}': {match_dictionary}"
        )
        if series_name not in self.cached_library_data:
            return

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        episode_found: bool = False

        for season_data in series_record.get("seasons", {}).values():
            for episode_record in season_data.get("episodes", []):
                if episode_record.get("path") == episode_path:
                    target_identifier: str = str(match_dictionary.get("id", ""))
                    episode_record["tmdb_identifier"] = target_identifier
                    episode_record["tmdb_episode_identifier"] = target_identifier
                    if match_dictionary.get("name"):
                        episode_record["tmdb_name"] = match_dictionary.get("name", "")
                    if match_dictionary.get("episode_number") is not None:
                        episode_record["tmdb_number"] = match_dictionary.get(
                            "episode_number"
                        )
                    if match_dictionary.get("air_date"):
                        episode_record["air_date"] = match_dictionary.get(
                            "air_date", ""
                        )
                    if match_dictionary.get("runtime"):
                        episode_record["runtime"] = match_dictionary.get("runtime", 0)
                    episode_found = True
                    break
            if episode_found:
                break

        if episode_found:
            if self.current_library_name:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )

            self.status_changed.emit(
                f"Successfully applied episode metadata match to '{series_name}'."
            )
            self.library_loaded.emit()
            if self.selected_series_name == series_name:
                self.series_selected.emit(series_name)

    def update_episode_metadata(
        self, series_name: str, episode_path: str, metadata_dictionary: dict[str, Any]
    ) -> None:
        """Persists manual metadata overrides for a specific episode."""
        logger.info(
            f"Controller updating episode metadata for '{series_name}' at '{episode_path}'"
        )
        if series_name not in self.cached_library_data:
            return

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        episode_found: bool = False

        for season_data in series_record.get("seasons", {}).values():
            for episode_record in season_data.get("episodes", []):
                if episode_record.get("path") == episode_path:
                    for key, value in metadata_dictionary.items():
                        episode_record[key] = value
                    episode_found = True
                    break
            if episode_found:
                break

        if episode_found:
            if self.current_library_name:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
            self.library_loaded.emit()
            if self.selected_series_name == series_name:
                self.series_selected.emit(series_name)

    def toggle_series_lock(self, series_name: str, locked: bool) -> None:
        """
        Updates the locked_metadata flag for a series or movie and persists it to the database.
        """
        logger.info(f"Controller toggling lock for '{series_name}' to {locked}")
        if series_name not in self.cached_library_data:
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"

        series_record: dict[str, Any] = self.cached_library_data[series_name]
        if is_movie:
            series_record["locked_metadata"] = locked
            if self.current_library_name:
                self._db.save_movie_library(
                    self.current_library_name, self.cached_library_data
                )
            self.movie_selected.emit(series_name)
        else:
            if "metadata" not in series_record:
                series_record["metadata"] = {}
            series_record["metadata"]["locked_metadata"] = locked
            if self.current_library_name:
                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
            self.series_selected.emit(series_name)

        self.library_loaded.emit()

    def trigger_series_refresh(self, series_name: str) -> None:
        """Triggers a background RefreshSeriesWorker for the specified series or movie."""
        if not self.current_library_name:
            self.status_changed.emit("Select a library first.")
            return

        if self.worker_manager.scan.is_running:
            self.status_changed.emit("A scan is already in progress.")
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        library_type = library_config.get("type", "tv")
        is_movie = library_type == "movie"
        root_directories = library_config.get("paths", [])

        self.status_changed.emit(f"Refreshing metadata for '{series_name}'...")

        if self._is_pure_remote_library(self.current_library_name):
            self._trigger_remote_item_refresh(
                self.current_library_name, series_name, library_config, is_movie
            )
            return

        from lan_streamer.system.config import get_library_sources

        has_agent_sources = any(
            source_entry.get("type") == "agent" and source_entry.get("agent_url")
            for source_entry in get_library_sources(library_config)
        )
        if has_agent_sources:
            self._trigger_remote_item_refresh(
                self.current_library_name, series_name, library_config, is_movie
            )

        from lan_streamer.backend import RefreshSeriesWorker

        self.worker_manager.refresh.start(
            lambda: RefreshSeriesWorker(
                library_name=self.current_library_name,
                item_name=series_name,
                library_type=library_type,
                root_directories=root_directories,
                existing_library=self.cached_library_data,
                async_task_manager=self.async_task_manager,
            ),
            finished=self._on_refresh_finished,
            error=self._on_worker_error,
        )

    def _trigger_remote_item_refresh(
        self,
        library_name: str,
        item_name: str,
        library_config: dict[str, Any],
        is_movie: bool,
    ) -> None:
        """Dispatch a single-item TMDB refresh (or fallback scan) to remote agents."""
        item_record = self.cached_library_data.get(item_name, {})
        target_dict = item_record if is_movie else item_record.get("metadata", {})
        has_tmdb_id = bool(
            isinstance(target_dict, dict) and target_dict.get("tmdb_identifier")
        )

        def _dispatch() -> None:
            if has_tmdb_id:
                self._dispatch_metadata_match_to_agents(item_name, {}, is_movie)
                return

            from lan_streamer.services.scan_agent_client import scan_agent_client
            from lan_streamer.system.config import get_library_sources

            for source_entry in get_library_sources(library_config):
                if source_entry.get("type") != "agent":
                    continue
                agent_url = str(source_entry.get("agent_url") or "").strip()
                source_id = str(
                    source_entry.get("source_identifier")
                    or source_entry.get("source_id")
                    or library_name
                ).strip()
                if agent_url and source_id:
                    scan_agent_client.trigger_agent_scan(
                        agent_url, library_identifier=source_id, force_refresh=True
                    )

        async def _run_remote_refresh() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            await run_in_executor(_dispatch)
            self.status_changed.emit(
                f"Remote metadata refresh triggered for '{item_name}'."
            )
            self._queue_remote_sync(library_name)

        try:
            asyncio.get_running_loop()
            self.async_task_manager.create_task(
                _run_remote_refresh(),
                name=f"remote_refresh_{uuid.uuid4().hex}",
            )
        except RuntimeError:
            _dispatch()
            self._queue_remote_sync(library_name)

    def _on_refresh_finished(self, updated_library: dict[str, Any]) -> None:
        refresh_worker = self.worker_manager.refresh.instance
        scanned_library_name = (
            getattr(refresh_worker, "library_name", None) or self.current_library_name
        )
        if scanned_library_name:
            if self.current_library_name == scanned_library_name:
                self.cached_library_data = updated_library
                self._cache_series_metrics()
                self.status_changed.emit("Metadata refresh completed successfully.")
                if not self.is_video_playing:
                    self.library_loaded.emit()
            else:
                item_name = getattr(refresh_worker, "item_name", None) or "item"
                self.status_changed.emit(
                    f"Background refresh for '{item_name}' completed successfully."
                )

    def trigger_series_scan(self, series_name: str) -> None:
        """Triggers a background ScanSingleSeriesWorker for the specified series or movie."""
        if not self.current_library_name:
            self.status_changed.emit("Select a library first.")
            return

        if self.worker_manager.scan.is_running:
            self.status_changed.emit("A scan is already in progress.")
            return

        if self.worker_manager.scan_series.is_running:
            self.status_changed.emit("A series scan is already in progress.")
            return

        library_config = self._config.libraries.get(self.current_library_name, {})
        library_type = library_config.get("type", "tv")
        root_directories = library_config.get("paths", [])

        self.status_changed.emit(f"Scanning folders for '{series_name}'...")

        from lan_streamer.backend import ScanSingleSeriesWorker

        self.worker_manager.scan_series.start(
            lambda: ScanSingleSeriesWorker(
                library_name=self.current_library_name,
                series_name=series_name,
                library_type=library_type,
                root_directories=root_directories,
                existing_library=self.cached_library_data,
                async_task_manager=self.async_task_manager,
            ),
            finished=self._on_series_scan_finished,
            error=self._on_worker_error,
        )

    def _on_series_scan_finished(self, updated_library: dict[str, Any]) -> None:
        scan_series_worker = self.worker_manager.scan_series.instance
        scanned_library_name = (
            getattr(scan_series_worker, "library_name", None)
            or self.current_library_name
        )
        if scanned_library_name:
            if self.current_library_name == scanned_library_name:
                self.cached_library_data = updated_library
                self._cache_series_metrics()
                self.status_changed.emit("Series scan completed successfully.")
                if not self.is_video_playing:
                    self.library_loaded.emit()
            else:
                series_name = (
                    getattr(scan_series_worker, "series_name", None) or "series"
                )
                self.status_changed.emit(
                    f"Background scan for '{series_name}' completed successfully."
                )

    def refresh_episode_metadata(self, series_name: str, episode_path: str) -> None:
        """
        Queries TMDB directly for the specific episode's metadata and updates it,
        bypassing lock status (since targeted).
        """
        logger.info(
            f"Controller refreshing episode metadata for '{series_name}' at '{episode_path}'"
        )
        if series_name not in self.cached_library_data:
            return

        series_record = self.cached_library_data[series_name]
        series_tmdb_id = series_record.get("metadata", {}).get("tmdb_identifier")
        if not series_tmdb_id:
            logger.warning(
                "Cannot refresh episode metadata because series has no TMDB identifier"
            )
            return

        target_episode: dict[str, Any] | None = None
        target_season_name: str | None = None
        for season_name, season_data in series_record.get("seasons", {}).items():
            for ep in season_data.get("episodes", []):
                if ep.get("path") == episode_path:
                    target_episode = ep
                    target_season_name = season_name
                    break
            if target_episode:
                break

        if not target_episode or target_season_name is None:
            logger.warning("Episode not found in cache")
            return

        if target_season_name.lower() == "specials":
            season_index = 0
        else:
            m = re.search(r"\d+", target_season_name)
            season_index = int(m.group()) if m else 1

        episode_num = target_episode.get("episode_number") or target_episode.get(
            "tmdb_number"
        )
        if episode_num is None:
            logger.warning("Episode has no episode number")
            return

        try:
            tmdb_episodes = self._tmdb_client.get_episodes(series_tmdb_id, season_index)
            matched_ep = None
            for ep in tmdb_episodes:
                if ep.get("episode_number") == episode_num:
                    matched_ep = ep
                    break

            if matched_ep:
                target_episode["tmdb_name"] = matched_ep.get("name", "")
                target_episode["name"] = matched_ep.get("name", "")
                target_episode["overview"] = matched_ep.get("overview", "")
                target_episode["air_date"] = matched_ep.get("air_date", "")
                target_episode["runtime"] = matched_ep.get("runtime", 0)

                self._db.save_library(
                    self.current_library_name, self.cached_library_data
                )
                self.library_loaded.emit()
                if self.selected_series_name == series_name:
                    self.series_selected.emit(series_name)
                logger.info("Successfully refreshed episode metadata from TMDB")
            else:
                logger.warning(
                    f"Could not find episode {episode_num} in TMDB season {season_index}"
                )
        except Exception:
            logger.exception("Failed to refresh episode metadata from TMDB")

    def update_movie_metadata(
        self, movie_name: str, movie_path: str, metadata: dict[str, Any]
    ) -> None:
        """
        Updates movie metadata in the database and refreshes local cache.
        Strictly typed with no abbreviations.
        """
        if movie_name not in self.cached_library_data:
            return

        movie_data = self.cached_library_data[movie_name]
        movie_data.update(metadata)

        owning_library = movie_data.get("library_name") or self.current_library_name
        if self._is_pure_remote_library(owning_library):
            if owning_library in self._remote_library_memory_cache:
                remote_entry = self._remote_library_memory_cache[owning_library].get(
                    movie_name
                )
                if isinstance(remote_entry, dict):
                    remote_entry.update(metadata)
        elif owning_library and owning_library != "__combined__":
            self._db.save_library(owning_library, self.cached_library_data)
        self._cache_series_metrics()
        self.library_loaded.emit()

    def merge_subtitles(self, video_path: str, subtitle_paths: list[str]) -> None:
        """Triggers background ffmpeg worker to merge external subtitles into video file."""
        if self.worker_manager.subtitle_merge.is_running:
            self.status_changed.emit("Subtitle merge already in progress.")
            return

        from lan_streamer.backend import SubtitleMergeWorker

        self.status_changed.emit("Merging external subtitles into video file...")
        self.worker_manager.subtitle_merge.start(
            lambda: SubtitleMergeWorker(
                video_path, subtitle_paths, async_task_manager=self.async_task_manager
            ),
            finished=self._on_subtitle_merge_finished,
            error=self._on_worker_error,
        )

    def _on_subtitle_merge_finished(self, final_path: str) -> None:
        self.status_changed.emit("Subtitles merged successfully.")
        # Trigger scan to update metadata/details if needed
        self.trigger_scan(force_refresh=False)

    def reencode_video_colorspace(self, video_path: str) -> None:
        """Trigger background ffmpeg worker to re-encode video to BT.709 SDR."""
        if self.worker_manager.video_reencode.is_running:
            self.status_changed.emit("Video color-space re-encode already in progress.")
            return

        from lan_streamer.backend import VideoColorSpaceWorker

        self.status_changed.emit(
            "Re-encoding video to standard BT.709 SDR color space..."
        )
        self.worker_manager.video_reencode.start(
            lambda: VideoColorSpaceWorker(
                video_path, async_task_manager=self.async_task_manager
            ),
            finished=self._on_video_colorspace_reencode_finished,
            error=self._on_worker_error,
        )

    def _on_video_colorspace_reencode_finished(self, final_path: str) -> None:
        self.status_changed.emit(
            f"Video color space re-encoded successfully: {Path(final_path).name}"
        )
        self.trigger_scan(force_refresh=False)

    def embed_metadata(self, video_path: str, metadata: dict[str, str]) -> None:
        """Triggers background ffmpeg worker to embed metadata into video file."""
        if self.worker_manager.metadata_embed.is_running:
            self.status_changed.emit("Metadata embedding already in progress.")
            return

        from lan_streamer.backend import MetadataEmbedWorker

        self.status_changed.emit("Embedding metadata into video file...")
        self.worker_manager.metadata_embed.start(
            lambda: MetadataEmbedWorker(
                video_path, metadata, async_task_manager=self.async_task_manager
            ),
            finished=self._on_metadata_embed_finished,
            error=self._on_worker_error,
        )

    def _on_metadata_embed_finished(self, final_path: str) -> None:
        self.status_changed.emit("Metadata embedded successfully.")
        self.trigger_scan(force_refresh=False)

    def embed_metadata_series(self, series_name: str) -> None:
        """Triggers background worker to embed metadata for all episodes in a series."""
        if self.worker_manager.metadata_embed.is_running:
            self.status_changed.emit("Metadata embedding already in progress.")
            return

        if series_name not in self.cached_library_data:
            return

        series_record = self.cached_library_data[series_name]
        all_episodes = []
        for season in series_record.get("seasons", {}).values():
            for ep in season.get("episodes", []):
                all_episodes.append(ep)

        if not all_episodes:
            self.status_changed.emit("No episodes found in series.")
            return

        from lan_streamer.backend import SeriesMetadataEmbedWorker

        self.status_changed.emit(f"Embedding metadata for series '{series_name}'...")
        self.worker_manager.metadata_embed.start(
            lambda: SeriesMetadataEmbedWorker(
                series_name, all_episodes, async_task_manager=self.async_task_manager
            ),
            progress_updated=self.global_progress_updated.emit,
            finished=lambda: self.status_changed.emit(
                "Series metadata embedding finished."
            ),
            error=self._on_worker_error,
        )

    def update_series_name(self, old_name: str, new_name: str) -> None:
        """Renames a series in the database and updates cache."""
        if old_name not in self.cached_library_data or not new_name:
            return

        series_data = self.cached_library_data.pop(old_name)
        self.cached_library_data[new_name] = series_data

        self._db.save_library(self.current_library_name, self.cached_library_data)
        self._cache_series_metrics()
        self.library_loaded.emit()
        # Trigger re-selection to update UI
        self.selected_series_name = new_name
        self.series_selected.emit(new_name)

    def apply_rename_batch(self, preview_results: list[dict[str, Any]]) -> None:
        logger.info(
            f"Controller executing batch renames for {len(preview_results)} files."
        )
        from lan_streamer.scanner.renamer import perform_rename

        def on_rename_success(old_path_string: str, new_path_string: str) -> None:
            self._db.update_episode_path(old_path_string, new_path_string)
            for series_dictionary in self.cached_library_data.values():
                for season_dictionary in series_dictionary.get("seasons", {}).values():
                    for episode_dictionary in season_dictionary.get("episodes", []):
                        if episode_dictionary.get("default_path") == old_path_string:
                            episode_dictionary["default_path"] = new_path_string
                        if episode_dictionary.get("path") == old_path_string:
                            episode_dictionary["path"] = new_path_string
                        versions = episode_dictionary.get("versions") or []
                        for v in versions:
                            if v.get("path") == old_path_string:
                                v["path"] = new_path_string

        perform_rename(preview_results, on_rename_success)

        if self.current_library_name:
            self._db.save_library(self.current_library_name, self.cached_library_data)

        self.status_changed.emit("Batch renaming completed successfully.")
        self.library_loaded.emit()
        if self.selected_series_name:
            self.series_selected.emit(self.selected_series_name)
