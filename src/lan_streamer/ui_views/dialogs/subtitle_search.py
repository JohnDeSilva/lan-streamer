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

    def _get_remote_agent_url(self) -> str | None:
        """Return the configured remote scan agent URL for the current library, if any."""
        from lan_streamer.system.config import config, get_library_sources

        library_name = getattr(self.controller, "current_library_name", "")
        library_config = config.libraries.get(library_name, {})
        if not isinstance(library_config, dict):
            return None
        for source_entry in get_library_sources(library_config):
            if source_entry.get("type") == "agent" and source_entry.get("agent_url"):
                return str(source_entry["agent_url"])
        agent_url = library_config.get("agent_url")
        return str(agent_url) if agent_url else None

    def _on_search_clicked(self) -> None:
        query = self.query_edit.text().strip()
        langs = self.lang_edit.text().strip()
        logger.info(
            f"SubtitleSearchDialog executing search: query='{query}', languages='{langs}'"
        )

        tmdb_id = None
        season_num = None
        episode_num = None

        if self.is_movie:
            tmdb_id_str = self.media_record.get("tmdb_id")
            tmdb_id = (
                int(tmdb_id_str) if tmdb_id_str and str(tmdb_id_str).isdigit() else None
            )
        else:
            series_record = self.controller.cached_library_data.get(self.media_name, {})
            tmdb_id_str = series_record.get("metadata", {}).get("tmdb_id")
            tmdb_id = (
                int(tmdb_id_str) if tmdb_id_str and str(tmdb_id_str).isdigit() else None
            )
            season_num = self.media_record.get("season_number")
            episode_num = self.media_record.get("tmdb_number")

        agent_url = self._get_remote_agent_url()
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
                    query=query if not tmdb_id else None,
                    tmdb_id=tmdb_id,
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
                    QMessageBox.warning(
                        self,
                        "Search",
                        f"Could not search subtitles via agent: {error}",
                    )
                    return
                self.results = opensubtitles_client.search_subtitles(
                    query=query if not tmdb_id else None,
                    tmdb_id=tmdb_id,
                    season_number=season_num,
                    episode_number=episode_num,
                    languages=langs,
                )
        else:
            self.results = opensubtitles_client.search_subtitles(
                query=query if not tmdb_id else None,
                tmdb_id=tmdb_id,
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
                "Could not get download link. Check your credentials in Settings.",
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
