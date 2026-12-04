import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lan_streamer.providers.opensubtitles import opensubtitles_client
from lan_streamer.ui_views.proxy import QMessageBox

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller import Controller

logger = logging.getLogger(__name__)


class SubtitleSearchDialog(QDialog):
    """
    Search and download subtitles from OpenSubtitles.com.
    """

    def __init__(
        self,
        media_name: str,
        media_record: dict[str, Any],
        controller_instance: Controller,
        is_movie: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        logger.info(
            f"Initializing SubtitleSearchDialog for media '{media_name}' (is_movie: {is_movie})"
        )
        self.media_name = media_name
        self.media_record = media_record
        self.controller = controller_instance
        self.is_movie = is_movie
        self.results: list[dict[str, Any]] = []

        self.setWindowTitle(f"Search Subtitles: {media_name}")
        self.resize(800, 500)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        search_layout = QHBoxLayout()
        self.query_edit = QLineEdit()

        if self.is_movie:
            tmdb_name = self.media_record.get("tmdb_name") or self.media_name
            year = self.media_record.get("year", "")
            default_query = f"{tmdb_name} {year}".strip()
        else:
            series_record = self.controller.cached_library_data.get(self.media_name, {})
            tmdb_name = (
                series_record.get("metadata", {}).get("tmdb_name") or self.media_name
            )
            season_num = self.media_record.get("season_number", 1)
            episode_num = self.media_record.get("tmdb_number", 1)
            default_query = f"{tmdb_name} S{season_num:02d}E{episode_num:02d}"

        self._default_query = default_query
        self.query_edit.setText(default_query)
        search_layout.addWidget(QLabel("Query:"))
        search_layout.addWidget(self.query_edit)

        self.lang_edit = QLineEdit("en")
        self.lang_edit.setFixedWidth(50)
        search_layout.addWidget(QLabel("Languages:"))
        search_layout.addWidget(self.lang_edit)

        search_btn = QPushButton("Search")
        search_btn.clicked.connect(self._on_search_clicked)
        search_layout.addWidget(search_btn)
        layout.addLayout(search_layout)

        self.results_table = QTableWidget(0, 4)
        self.results_table.setHorizontalHeaderLabels(
            ["Language", "Filename", "Rating", "Downloads"]
        )
        self.results_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        layout.addWidget(self.results_table)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.download_btn = QPushButton("Download Selected")
        self.download_btn.setEnabled(False)
        self.download_btn.clicked.connect(self._on_download_clicked)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        buttons.addWidget(close_btn)
        buttons.addWidget(self.download_btn)
        layout.addLayout(buttons)

        self.results_table.itemSelectionChanged.connect(
            lambda: self.download_btn.setEnabled(
                len(self.results_table.selectedItems()) > 0
            )
        )

    def _get_agent_url_for_library(self, library_configuration: Any) -> str | None:
        """Extract the primary configured scan agent URL from a library config dict."""
        from lan_streamer.system.config import get_library_sources

        if not isinstance(library_configuration, dict):
            return None
        for source_entry in get_library_sources(library_configuration):
            if source_entry.get("type") == "agent" and source_entry.get("agent_url"):
                return str(source_entry["agent_url"])
        agent_url = library_configuration.get("agent_url")
        return str(agent_url) if agent_url else None

    def _get_remote_agent_url(self) -> str | None:
        """Return the configured remote scan agent URL for the current media or library."""
        from lan_streamer.system.config import config

        record_agent_url = self.media_record.get("agent_url")
        if record_agent_url:
            logger.info(
                "SubtitleSearchDialog using agent URL from media record: %s",
                record_agent_url,
            )
            return str(record_agent_url)

        library_name = getattr(self.controller, "current_library_name", "")
        if library_name and library_name != "Combined View":
            agent_url = self._get_agent_url_for_library(
                config.libraries.get(library_name)
            )
            if agent_url:
                logger.info(
                    "SubtitleSearchDialog using agent URL '%s' for library '%s'",
                    agent_url,
                    library_name,
                )
                return agent_url

        candidate_library_names: list[str] = []
        record_library_name = self.media_record.get("library_name")
        if isinstance(record_library_name, str) and record_library_name:
            candidate_library_names.append(record_library_name)

        cached_data = getattr(self.controller, "cached_library_data", {})
        if isinstance(cached_data, dict):
            cached_entry = cached_data.get(self.media_name, {})
            if isinstance(cached_entry, dict):
                cached_library_name = cached_entry.get("library_name")
                if isinstance(cached_library_name, str) and cached_library_name:
                    candidate_library_names.append(cached_library_name)

        remote_memory_cache = getattr(
            self.controller, "_remote_library_memory_cache", {}
        )
        if isinstance(remote_memory_cache, dict):
            for cached_lib_name, cached_items in remote_memory_cache.items():
                if isinstance(cached_items, dict) and self.media_name in cached_items:
                    candidate_library_names.append(str(cached_lib_name))

        for candidate_name in candidate_library_names:
            agent_url = self._get_agent_url_for_library(
                config.libraries.get(candidate_name)
            )
            if agent_url:
                logger.info(
                    "SubtitleSearchDialog resolved agent URL '%s' from owning library '%s'",
                    agent_url,
                    candidate_name,
                )
                return agent_url

        scan_agents = getattr(config, "scan_agents", {})
        if isinstance(scan_agents, dict):
            for configured_url, agent_settings in scan_agents.items():
                if not configured_url:
                    continue
                if isinstance(agent_settings, dict) and not agent_settings.get(
                    "enabled", True
                ):
                    continue
                logger.info(
                    "SubtitleSearchDialog falling back to configured scan agent '%s'",
                    configured_url,
                )
                return str(configured_url)
        logger.info(
            "SubtitleSearchDialog found no configured remote agent for library '%s'; using local OpenSubtitles config",
            library_name,
        )
        return None

    def _extract_tmdb_identifier(self) -> int | None:
        """Resolve the TMDB numeric identifier from movie or series metadata."""
        if self.is_movie:
            metadata = self.media_record.get("metadata", {})
            raw_tmdb = (
                self.media_record.get("tmdb_id")
                or self.media_record.get("tmdb_identifier")
                or (metadata.get("tmdb_id") if isinstance(metadata, dict) else None)
                or (
                    metadata.get("tmdb_identifier")
                    if isinstance(metadata, dict)
                    else None
                )
            )
        else:
            series_record = self.controller.cached_library_data.get(self.media_name, {})
            metadata = (
                series_record.get("metadata", {})
                if isinstance(series_record, dict)
                else {}
            )
            raw_tmdb = (
                (metadata.get("tmdb_id") if isinstance(metadata, dict) else None)
                or (
                    metadata.get("tmdb_identifier")
                    if isinstance(metadata, dict)
                    else None
                )
                or (
                    series_record.get("tmdb_id")
                    if isinstance(series_record, dict)
                    else None
                )
                or (
                    series_record.get("tmdb_identifier")
                    if isinstance(series_record, dict)
                    else None
                )
            )
        if raw_tmdb is not None and str(raw_tmdb).isdigit():
            return int(raw_tmdb)
        return None

    def _on_search_clicked(self) -> None:
        query = self.query_edit.text().strip()
        langs = self.lang_edit.text().strip()
        logger.info(
            f"SubtitleSearchDialog executing search: query='{query}', languages='{langs}'"
        )

        tmdb_id = self._extract_tmdb_identifier()
        season_num = None if self.is_movie else self.media_record.get("season_number")
        episode_num = None if self.is_movie else self.media_record.get("tmdb_number")

        use_manual_query = bool(query and query != getattr(self, "_default_query", ""))
        effective_tmdb_id = None if use_manual_query else tmdb_id
        effective_query = query if (use_manual_query or not effective_tmdb_id) else None

        agent_url = self._get_remote_agent_url()
        logger.info(
            "SubtitleSearchDialog search params: media='%s', agent_url=%s, tmdb_id=%s, query=%r, season=%s, episode=%s, languages=%r",
            self.media_name,
            agent_url,
            effective_tmdb_id,
            effective_query,
            season_num,
            episode_num,
            langs or "en",
        )
        if agent_url:
            from lan_streamer.services.scan_agent_client import (
                ScanAgentConnectionError,
                scan_agent_client,
            )

            media_id_raw = self.media_record.get("id")
            media_id = (
                int(media_id_raw)
                if media_id_raw is not None and str(media_id_raw).isdigit()
                else None
            )
            try:
                self.results = scan_agent_client.search_subtitles(
                    agent_url=agent_url,
                    media_type="movie" if self.is_movie else "episode",
                    media_id=media_id,
                    query=effective_query,
                    tmdb_id=effective_tmdb_id,
                    season_number=season_num,
                    episode_number=episode_num,
                    language=langs or "en",
                )
            except ScanAgentConnectionError as error:
                logger.warning(
                    "Agent subtitle search failed on '%s', falling back if local credentials exist: %s",
                    agent_url,
                    error,
                )
                from lan_streamer.system.config import config

                if not config.opensubtitles_api_key:
                    error_text = str(error)
                    if "OpenSubtitles API key is not configured" in error_text:
                        user_message = (
                            f"The scan agent at {agent_url} does not have an OpenSubtitles API key configured.\n\n"
                            "Add your OpenSubtitles API key in the agent settings (Agent Control or Web UI) and try again."
                        )
                    else:
                        user_message = (
                            f"Could not search subtitles via scan agent ({agent_url}):\n\n"
                            f"{error_text}"
                        )
                    QMessageBox.warning(self, "Subtitle Search Error", user_message)
                    return
                self.results = opensubtitles_client.search_subtitles(
                    query=effective_query,
                    tmdb_id=effective_tmdb_id,
                    season_number=season_num,
                    episode_number=episode_num,
                    languages=langs,
                )
        else:
            self.results = opensubtitles_client.search_subtitles(
                query=effective_query,
                tmdb_id=effective_tmdb_id,
                season_number=season_num,
                episode_number=episode_num,
                languages=langs,
            )
        logger.info(f"SubtitleSearchDialog search found {len(self.results)} subtitles")

        self.results_table.setRowCount(0)
        for res in self.results:
            attr = res.get("attributes", {})
            row = self.results_table.rowCount()
            self.results_table.insertRow(row)

            self.results_table.setItem(
                row, 0, QTableWidgetItem(attr.get("language", ""))
            )
            self.results_table.setItem(
                row, 1, QTableWidgetItem(attr.get("release", ""))
            )
            self.results_table.setItem(
                row, 2, QTableWidgetItem(str(attr.get("ratings", 0)))
            )
            self.results_table.setItem(
                row, 3, QTableWidgetItem(str(attr.get("download_count", 0)))
            )

        if not self.results:
            from lan_streamer.system.config import config

            if not agent_url and not config.opensubtitles_api_key:
                QMessageBox.information(
                    self,
                    "Search",
                    "No subtitles found.\n\nNo OpenSubtitles API key is configured in local Settings or on a connected scan agent.",
                )
            else:
                QMessageBox.information(self, "Search", "No subtitles found.")

    def _on_download_clicked(self) -> None:
        selected_row = self.results_table.currentRow()
        if selected_row < 0 or selected_row >= len(self.results):
            return

        subtitle_data = self.results[selected_row]
        file_id = (
            subtitle_data.get("attributes", {}).get("files", [{}])[0].get("file_id")
        )
        logger.info(
            f"SubtitleSearchDialog downloading subtitle row {selected_row} (File ID: {file_id})"
        )
        if not file_id:
            logger.warning(
                "SubtitleSearchDialog download failed: no file ID found in metadata"
            )
            QMessageBox.warning(self, "Download", "No file ID found for this subtitle.")
            return

        lang = subtitle_data.get("attributes", {}).get("language", "en")
        agent_url = self._get_remote_agent_url()
        media_id_raw = self.media_record.get("id")
        if agent_url and media_id_raw is not None and str(media_id_raw).isdigit():
            from lan_streamer.services.scan_agent_client import (
                ScanAgentConnectionError,
                scan_agent_client,
            )

            try:
                saved = scan_agent_client.download_subtitle(
                    agent_url=agent_url,
                    file_identifier=int(file_id),
                    media_type="movie" if self.is_movie else "episode",
                    media_id=int(media_id_raw),
                    language=lang,
                )
                saved_path = saved.get("path", "")
                logger.info(
                    "SubtitleSearchDialog downloaded subtitle via agent to '%s'",
                    saved_path,
                )
                QMessageBox.information(
                    self,
                    "Download",
                    f"Subtitle saved via agent to:\n{saved_path}",
                )
                self.accept()
                return
            except ScanAgentConnectionError as error:
                logger.exception("SubtitleSearchDialog failed downloading via agent")
                QMessageBox.critical(
                    self,
                    "Download",
                    f"Failed to download subtitle via agent: {error}",
                )
                return

        download_url = opensubtitles_client.get_download_link(file_id)
        if not download_url:
            logger.warning(
                f"SubtitleSearchDialog download failed: could not get download link for File ID {file_id}"
            )
            QMessageBox.warning(
                self,
                "Download",
                "Could not get download link from OpenSubtitles. Check your OpenSubtitles username, password, and API key in Settings (or configure them on a connected scan agent).",
            )
            return

        content = opensubtitles_client.download_subtitle(download_url)
        if not content:
            logger.warning(
                f"SubtitleSearchDialog download failed: failed to fetch subtitle content from {download_url}"
            )
            QMessageBox.warning(
                self, "Download", "Failed to download subtitle content."
            )
            return

        # Save next to video file
        video_path = Path(self.media_record.get("path", ""))
        if not video_path.exists():
            QMessageBox.warning(self, "Download", "Video file not found on disk.")
            return

        lang = subtitle_data.get("attributes", {}).get("language", "en")
        sub_path = video_path.with_suffix(f".{lang}.srt")
        logger.info(f"SubtitleSearchDialog saving subtitle file to: '{sub_path}'")

        try:
            with open(sub_path, "wb") as f:
                f.write(content)
            logger.info("SubtitleSearchDialog successfully saved subtitle file")
            QMessageBox.information(self, "Download", f"Subtitle saved to:\n{sub_path}")
            self.accept()
        except Exception as e:
            logger.exception("SubtitleSearchDialog failed to save subtitle file")
            QMessageBox.critical(self, "Download", f"Error saving subtitle: {e}")
