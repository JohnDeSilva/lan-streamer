"""Full-page season detail view with poster, overview, and episode table."""

import datetime as dt
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from lan_streamer import db
from lan_streamer.system.config import config

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import QMenu

    from lan_streamer.providers.myanimelist import myanimelist_client
    from lan_streamer.providers.tmdb import tmdb_client
    from lan_streamer.ui_views.controller import Controller
else:
    from lan_streamer.ui_views.proxy import QMenu, myanimelist_client, tmdb_client

logger = logging.getLogger(__name__)


class SeasonDetailView(QWidget):
    """Full-page season detail with poster, overview, episode table,
    TMDB metadata mapper, and MyAnimeList mapper tabs.

    Reads data from ``controller.cached_library_data`` and supports TMDB
    display group re-ordering.
    """

    back_requested = Signal()

    def __init__(
        self, controller_instance: Controller, parent: QWidget | None = None
    ) -> None:
        """Initialize the season detail view.

        Args:
            controller_instance: Application controller for data access.
            parent: Optional parent widget.
        """
        super().__init__(parent)
        self.controller: Controller = controller_instance
        self._current_series_name: str | None = None
        self._current_season_name: str | None = None

        # State for mapper tabs
        self._current_series_data: dict[str, Any] = {}
        self._current_season_data: dict[str, Any] = {}
        self._current_season_episodes: list[dict[str, Any]] = []

        # TMDB mapper state
        self._tmdb_mapper_episodes: list[dict[str, Any]] = []
        self._tmdb_entries: list[dict[str, Any]] = []
        self._tmdb_row_episodes: list[int] = []

        # MAL mapper state
        self._mal_selected_anime_id: int | None = None
        self._mal_local_episodes: list[dict[str, Any]] = []
        self._mal_row_episodes: list[int] = []
        self._mal_entries: list[
            dict[str, Any]
        ] = []  # list of {id, title} for tracked entries

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(15, 15, 15, 15)
        main_layout.setSpacing(15)

        back_button = QPushButton("\u2190 Back")
        back_button.clicked.connect(self.back_requested.emit)
        main_layout.addWidget(back_button)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setSpacing(15)
        scroll.setWidget(content)
        main_layout.addWidget(scroll)

        top_row = QHBoxLayout()
        top_row.setSpacing(20)

        # Left column: poster, title, overview
        left_container = QWidget()
        left_container.setMaximumWidth(200)
        left_column = QVBoxLayout(left_container)
        left_column.setSpacing(12)
        left_column.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._setup_left_column(left_column)
        top_row.addWidget(left_container)

        # Right column: QTabWidget with Episodes, Metadata Mapper, and MAL Mapper tabs
        self._tab_widget = QTabWidget()

        # --- Tab 0: Episodes ---
        self._episodes_tab = QWidget()
        episodes_tab_layout = QVBoxLayout(self._episodes_tab)
        episodes_tab_layout.setSpacing(10)

        episode_header = QLabel("Episodes")
        episode_header_font = QFont()
        episode_header_font.setPointSize(14)
        episode_header_font.setBold(True)
        episode_header.setFont(episode_header_font)
        episodes_tab_layout.addWidget(episode_header)

        self._episode_table = QTableWidget()
        self._episode_table.setColumnCount(6)
        self._episode_table.setHorizontalHeaderLabels(
            ["#", "Episode Title", "Air Date", "Runtime", "Progress", "Details"]
        )
        for col_index, resize_mode in enumerate(
            [
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Interactive,
            ]
        ):
            self._episode_table.horizontalHeader().setSectionResizeMode(
                col_index, resize_mode
            )
        self._episode_table.setColumnWidth(5, 90)
        self._episode_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self._episode_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._episode_table.verticalHeader().setVisible(False)
        self._episode_table.verticalHeader().setDefaultSectionSize(32)
        self._episode_table.setShowGrid(False)
        self._episode_table.cellClicked.connect(self._on_episode_cell_clicked)
        episodes_tab_layout.addWidget(self._episode_table, 1)

        # Season action row (inside episodes tab)
        self._season_actions_layout = QHBoxLayout()
        self._season_actions_layout.setSpacing(10)
        self._mark_season_button = QPushButton()
        self._mark_season_button.setObjectName("markSeasonWatchedButton")
        self._mark_season_button.clicked.connect(self._on_mark_season_watched)
        self._season_actions_layout.addWidget(self._mark_season_button)
        self._season_actions_layout.addStretch()
        episodes_tab_layout.addLayout(self._season_actions_layout)

        self._tab_widget.addTab(self._episodes_tab, "Episodes")

        # --- Tab 1: Manual Metadata Mapper ---
        self._metadata_mapper_tab = QWidget()
        self._setup_metadata_mapper_tab()
        self._tab_widget.addTab(self._metadata_mapper_tab, "Manual Metadata Mapper")

        # --- Tab 2: MyAnimeList Mapper ---
        self._mal_mapper_tab = QWidget()
        self._setup_mal_mapper_tab()
        self._tab_widget.addTab(self._mal_mapper_tab, "MyAnimeList Mapper")
        # Visibility will be updated in display_season() based on library type.

        top_row.addWidget(self._tab_widget, 1)
        self._content_layout.addLayout(top_row)

    def _setup_left_column(self, layout: QVBoxLayout) -> None:
        """Build the poster, title, and overview widgets in the left column."""
        self._poster_label = QLabel()
        self._poster_label.setFixedSize(200, 300)
        self._poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._poster_label.setStyleSheet(
            "background-color: #1a1a1f; border: 1px solid #2d2d35; border-radius: 8px;"
        )
        self._poster_label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._poster_label.customContextMenuRequested.connect(
            self._on_poster_context_menu
        )
        self._poster_label.setToolTip("Right-click to change poster")
        layout.addWidget(self._poster_label)

        self._title_label = QLabel()
        title_font = QFont()
        title_font.setPointSize(18)
        title_font.setBold(True)
        self._title_label.setFont(title_font)
        self._title_label.setWordWrap(True)
        self._title_label.setMaximumWidth(200)
        layout.addWidget(self._title_label)

        self._overview_label = QLabel()
        overview_font = QFont()
        overview_font.setPointSize(12)
        self._overview_label.setFont(overview_font)
        self._overview_label.setWordWrap(True)
        self._overview_label.setMaximumWidth(200)
        self._overview_label.setStyleSheet("color: #94A3B8;")
        layout.addWidget(self._overview_label)
        layout.addStretch()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def display_season(self, series_name: str, season_name: str) -> None:
        """Populate the view with series and season data from cached library.

        Applies TMDB display group re-ordering if configured.
        """
        self._current_series_name = series_name
        self._current_season_name = season_name
        logger.info("Displaying season '%s' of series '%s'", season_name, series_name)

        series_record: dict[str, Any] = self.controller.cached_library_data.get(
            series_name, {}
        )
        if not series_record:
            logger.warning("Series '%s' not found in cached data", series_name)
            self._title_label.setText(f"Series '{series_name}' not found")
            return

        self._current_series_data = series_record

        metadata_dict: dict[str, Any] = series_record.get("metadata", {})
        seasons_dict: dict[str, Any] = series_record.get("seasons", {})
        library_name = self.controller.current_library_name
        saved_group_id = config.get_series_preference(
            library_name, series_name, "display_group_id", "default"
        )

        # When a display group is configured, regroup seasons_dict so that
        # season_name (which may be a group name like "Arc 1") can be found
        # and episodes appear in the group-defined order.
        if saved_group_id != "default":
            tmdb_id = metadata_dict.get("tmdb_identifier")
            if tmdb_id:
                group_details = tmdb_client.get_episode_group_details(saved_group_id)
                if group_details and "groups" in group_details:
                    # Build episode lookup maps from original seasons
                    db_episodes_by_id: dict[str, dict[str, Any]] = {}
                    db_episodes_by_number: dict[tuple, dict[str, Any]] = {}
                    for s_name, s_data in seasons_dict.items():
                        s_num_match = re.search(r"\d+", s_name)
                        s_num = int(s_num_match.group()) if s_num_match else 0
                        for ep in s_data.get("episodes", []):
                            ep_id = ep.get("tmdb_episode_identifier") or ep.get(
                                "tmdb_identifier"
                            )
                            if ep_id:
                                db_episodes_by_id[str(ep_id)] = ep
                            ep_num = ep.get("tmdb_number")
                            if ep_num is not None:
                                db_episodes_by_number[(s_num, ep_num)] = ep

                    # Re-group using the configured display group
                    regrouped_seasons: dict[str, dict[str, Any]] = {}
                    for group in group_details["groups"]:
                        group_name = (
                            group.get("name") or f"Group {group.get('order', '')}"
                        )
                        episodes_list: list[dict[str, Any]] = []
                        for group_ep in group.get("episodes", []):
                            ep_id = str(group_ep.get("id", ""))
                            db_ep = db_episodes_by_id.get(ep_id)
                            if not db_ep:
                                db_ep = db_episodes_by_number.get(
                                    (
                                        group_ep.get("season_number"),
                                        group_ep.get("episode_number"),
                                    )
                                )

                            if db_ep:
                                new_ep = db_ep.copy()
                                new_ep["tmdb_number"] = group_ep.get("order") + 1
                                if group_ep.get("name"):
                                    new_ep["tmdb_name"] = group_ep.get("name")
                                episodes_list.append(new_ep)
                            else:
                                group_order = group_ep.get("order") + 1
                                ep_name = group_ep.get("name") or "TBA"
                                formatted_name = (
                                    f"{group_name} E{group_order:02d} - {ep_name}"
                                )
                                episodes_list.append(
                                    {
                                        "name": formatted_name,
                                        "path": None,
                                        "tmdb_episode_identifier": ep_id,
                                        "tmdb_identifier": ep_id,
                                        "tmdb_name": ep_name,
                                        "tmdb_number": group_order,
                                        "air_date": group_ep.get("air_date") or "",
                                        "runtime": group_ep.get("runtime") or 0,
                                        "jellyfin_id": "",
                                        "watched": False,
                                        "date_added": 0,
                                    }
                                )
                        if episodes_list:
                            regrouped_seasons[group_name] = {
                                "metadata": {
                                    "jellyfin_id": "",
                                    "poster_path": "",
                                },
                                "episodes": episodes_list,
                            }
                    seasons_dict = regrouped_seasons

        season_data: dict[str, Any] = seasons_dict.get(season_name, {})
        if not season_data:
            logger.warning(
                "Season '%s' not found for series '%s'", season_name, series_name
            )
            self._title_label.setText(f"Season '{season_name}' not found")
            return

        self._current_season_data = season_data

        # Poster
        season_meta: dict[str, Any] = season_data.get("metadata", {})
        poster_path: str = season_meta.get("poster_path") or metadata_dict.get(
            "poster_path", ""
        )
        pixmap_assigned = False
        if poster_path and Path(poster_path).is_file():
            pixmap = QPixmap(poster_path)
            if not pixmap.isNull():
                self._poster_label.setPixmap(
                    pixmap.scaled(
                        200,
                        300,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                pixmap_assigned = True
        if not pixmap_assigned:
            self._poster_label.clear()
            self._poster_label.setText("No Poster")

        self._title_label.setText(season_name)

        season_overview = season_meta.get("overview") or ""
        if not season_overview:
            tmdb_id = metadata_dict.get("tmdb_identifier")
            if tmdb_id:
                season_number = self._parse_season_number(season_name)
                if season_number is not None:
                    season_details = tmdb_client.get_season_details(
                        tmdb_id, season_number
                    )
                    if season_details and season_details.get("overview"):
                        season_overview = season_details["overview"]
                        season_meta["overview"] = season_overview
        if not season_overview:
            season_overview = metadata_dict.get("overview", "")
        self._overview_label.setText(season_overview or "No overview available.")

        # Episodes — already in display group order when a group was applied above
        episodes: list[dict[str, Any]] = list(season_data.get("episodes", []))

        if saved_group_id == "default":

            def _episode_sort_key(episode: dict[str, Any]) -> int:
                number = episode.get("tmdb_number")
                if isinstance(number, (int, float)):
                    return int(number)
                return 999999

            episodes.sort(key=_episode_sort_key)

        self._current_season_episodes = episodes
        self._build_episode_table(episodes, series_name, season_name)

        local_eps = [ep for ep in episodes if ep.get("path")]
        all_watched = len(local_eps) > 0 and all(
            ep.get("watched", False) for ep in local_eps
        )
        self._mark_season_button.setText(
            "Mark season as unwatched" if all_watched else "Mark season as watched"
        )

        # Update MAL tab visibility based on library type
        library_config = config.libraries.get(library_name, {})
        lib_type = library_config.get("type", "tv")
        mal_tab_index = self._tab_widget.indexOf(self._mal_mapper_tab)
        self._tab_widget.setTabVisible(mal_tab_index, lib_type == "anime")

        # Load TMDB and MAL mapper data for the current page context
        self._load_tmdb_mapper_data()
        self._load_mal_mapper_data()

    # ------------------------------------------------------------------
    # Episode table
    # ------------------------------------------------------------------

    def _on_episode_cell_clicked(self, row: int, column: int) -> None:
        """Play episode when the title column (index 1) is clicked."""
        if column != 1:
            return
        item = self._episode_table.item(row, 0)
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole) or ""
        if path:
            self.controller.playback_requested.emit(path)

    def _build_episode_table(
        self, episodes: list[dict[str, Any]], series_name: str, season_name: str
    ) -> None:
        """Populate the 6-column episode table with progress bars and context menu."""
        table = self._episode_table
        table.setRowCount(0)
        table.setRowCount(len(episodes))
        today_str = dt.datetime.now(dt.UTC).date().isoformat()

        # Compute which file paths are shared by multiple episodes
        path_counts: dict[str, int] = {}
        for ep in episodes:
            p = ep.get("path")
            if p:
                path_counts[p] = path_counts.get(p, 0) + 1
        shared_paths: set[str] = {p for p, c in path_counts.items() if c > 1}

        for row_index, episode in enumerate(episodes):
            self._fill_episode_row(
                table, row_index, episode, series_name, today_str, shared_paths
            )

        # Context menu
        def make_context_menu(
            ep_list: list[dict[str, Any]],
        ) -> Callable[[QPoint], None]:
            def show_menu(position: QPoint) -> None:
                item = table.itemAt(position)
                if not item:
                    return
                row = item.row()
                ep = ep_list[row]
                if not ep.get("path"):
                    return
                menu = QMenu(table)
                is_watched = bool(ep.get("watched", False))
                text = "Mark as Unwatched" if is_watched else "Mark as Watched"
                toggle = QAction(text, table)

                def on_toggle() -> None:
                    p = ep.get("path", "")
                    if p:
                        self.controller.mark_episode_watched(p, not is_watched)
                        self.display_season(series_name, season_name)

                toggle.triggered.connect(on_toggle)
                menu.addAction(toggle)

                remove = QAction("Remove Episode", table)

                def on_remove() -> None:
                    p = ep.get("path", "")
                    if not p:
                        return
                    from PySide6.QtWidgets import QMessageBox

                    confirm = QMessageBox.question(
                        self,
                        "Remove Episode",
                        f"Remove '{Path(p).name}' from the database? "
                        "Files will be re-discovered on the next scan.",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    if confirm == QMessageBox.StandardButton.Yes:
                        self.controller.delete_episode(p)
                        self.display_season(series_name, season_name)

                remove.triggered.connect(on_remove)
                menu.addAction(remove)
                menu.exec(table.viewport().mapToGlobal(position))

            return show_menu

        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(make_context_menu(episodes))

    def _fill_episode_row(
        self,
        table: QTableWidget,
        row: int,
        episode: dict[str, Any],
        series_name: str,
        today_str: str,
        shared_paths: set[str] | None = None,
    ) -> None:
        """Render a single episode row with icon, color, progress bar, and details button."""
        number = str(episode.get("tmdb_number") or (row + 1))
        title = episode.get("tmdb_name") or episode.get("name", "Unknown")
        path = episode.get("path") or ""
        watched = bool(episode.get("watched", False))
        air_date = episode.get("air_date") or ""
        runtime = episode.get("file_runtime") or episode.get("runtime") or 0
        runtime_str = f"{runtime} min" if runtime else ""
        is_shared = bool(path and shared_paths and path in shared_paths)

        # Icon and color
        if is_shared:
            color = QColor("#d97706")  # amber — shared file
            icon = "\u29c9  "
        elif path:
            if watched:
                color = QColor("#888888")
                icon = "\u2713  "
            else:
                color = QColor("#0e5296")
                icon = "\u25cf  "
        else:
            missing = False
            if air_date:
                try:
                    if dt.date.fromisoformat(air_date) < dt.datetime.now(dt.UTC).date():
                        missing = True
                except ValueError:
                    if air_date < today_str:
                        missing = True
            if missing:
                color = QColor("#ef4444")
                icon = "\u2715  "
            else:
                color = QColor("#a78bfa")
                icon = "\u25ca  "

        display_title = f"{icon}{title}"

        # Column 0: #
        num_item = QTableWidgetItem(number)
        num_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        num_item.setForeground(color)
        num_item.setData(Qt.ItemDataRole.UserRole, path)
        table.setItem(row, 0, num_item)

        # Column 1: Title
        tooltip = "Click to play" if path else ""
        if is_shared and self._current_season_episodes:
            shared_numbers = [
                str(i + 1)
                for i, e in enumerate(self._current_season_episodes)
                if e.get("path") == path and e is not episode
            ]
            if shared_numbers:
                tooltip = f"Shared file with episode(s): {', '.join(shared_numbers)}"
        title_item = QTableWidgetItem(display_title)
        title_item.setToolTip(tooltip)
        title_item.setForeground(color)
        table.setItem(row, 1, title_item)

        # Column 2: Air Date
        date_item = QTableWidgetItem(air_date)
        date_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        date_item.setForeground(color)
        table.setItem(row, 2, date_item)

        # Column 3: Runtime
        rt_item = QTableWidgetItem(runtime_str)
        rt_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        rt_item.setForeground(color)
        table.setItem(row, 3, rt_item)

        # Column 4: Progress bar
        progress = 100 if watched else 0
        if not watched and path:
            pos = episode.get("last_played_position", 0)
            if pos and pos > 0:
                total = (
                    episode.get("file_runtime") or episode.get("runtime") or 0
                ) * 60
                if total > 0:
                    progress = min(int(pos / total * 100), 99)
        progress_bar = QProgressBar()
        progress_bar.setRange(0, 100)
        progress_bar.setValue(progress)
        progress_bar.setTextVisible(True)
        progress_bar.setFixedHeight(18)
        progress_bar.setStyleSheet(
            "QProgressBar {"
            "  background-color: #1e1e24;"
            "  border: 1px solid #3d3d47;"
            "  border-radius: 4px;"
            "  text-align: center;"
            "  color: #E2E8F0;"
            "  font-size: 11px;"
            "}"
            "QProgressBar::chunk {"
            "  background-color: #2a82da;"
            "  border-radius: 3px;"
            "}"
        )
        pc = QWidget()
        pc.setStyleSheet("background-color: transparent;")
        pl = QHBoxLayout(pc)
        pl.setContentsMargins(4, 2, 4, 2)
        pl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pl.addWidget(progress_bar)
        table.setCellWidget(row, 4, pc)

        # Column 5: Details button
        details = QPushButton("...")
        details.setToolTip("Details")
        details.setObjectName(f"detailsEpisodeButton_{row}")
        details.setStyleSheet("padding: 2px 8px; font-weight: bold;")
        if path:

            def make_details_slot(
                target_series: str, target_path: str
            ) -> Callable[[], None]:
                return lambda: self.controller.episode_details_requested.emit(
                    target_series, target_path
                )

            details.clicked.connect(make_details_slot(series_name, path))
        else:
            details.setEnabled(False)
        dc = QWidget()
        dc.setStyleSheet("background-color: transparent;")
        dl = QHBoxLayout(dc)
        dl.setContentsMargins(2, 2, 2, 2)
        dl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dl.addWidget(details)
        table.setCellWidget(row, 5, dc)

    # ------------------------------------------------------------------
    # Display group re-ordering
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_season_number(season_name: str) -> int | None:
        """Extract season number from a season name like 'Season 1' or 'S01'."""
        match = re.search(r"(\d+)", season_name)
        if match:
            return int(match.group(1))
        return None

    # ------------------------------------------------------------------
    # Mark season watched
    # ------------------------------------------------------------------

    def _on_mark_season_watched(self) -> None:
        """Toggle watched state for all local episodes in the current season."""
        if not self._current_series_name or not self._current_season_name:
            return
        series = self.controller.cached_library_data.get(self._current_series_name, {})
        season = series.get("seasons", {}).get(self._current_season_name, {})
        eps = season.get("episodes", [])
        local = [e for e in eps if e.get("path")]
        all_watched = len(local) > 0 and all(e.get("watched", False) for e in local)

        self.controller.mark_season_watched(
            self._current_series_name, self._current_season_name, not all_watched
        )
        self.display_season(self._current_series_name, self._current_season_name)

    # ------------------------------------------------------------------
    # Poster context menu
    # ------------------------------------------------------------------

    def _on_poster_context_menu(self, position: QPoint) -> None:
        """Show context menu for changing the season poster."""
        menu = QMenu(self)
        action = QAction("\U0001f5bc  Change Poster\u2026", self)
        action.triggered.connect(self._open_poster_selector)
        menu.addAction(action)
        menu.exec(self._poster_label.mapToGlobal(position))

    def _open_poster_selector(self) -> None:
        """Open PosterSelectorDialog for the current season."""
        if not self._current_season_name:
            return
        from lan_streamer.ui_views.dialogs.poster_selector import PosterSelectorDialog

        logger.info(
            "Opening PosterSelectorDialog for season '%s'", self._current_season_name
        )
        dialog = PosterSelectorDialog(
            media_name=self._current_season_name,
            media_kind="season",
            series_name=self._current_series_name or "",
            parent=self,
        )
        dialog.poster_updated.connect(self._on_poster_updated)
        dialog.exec()

    def _on_poster_updated(self, new_poster_path: str) -> None:
        """Refresh the poster label after a poster change."""
        pixmap = QPixmap(new_poster_path)
        if not pixmap.isNull():
            self._poster_label.setPixmap(
                pixmap.scaled(
                    200,
                    300,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    # ------------------------------------------------------------------
    # Tab 1 — Manual Metadata Mapper (TMDB)
    # ------------------------------------------------------------------

    def _setup_metadata_mapper_tab(self) -> None:
        layout = QVBoxLayout(self._metadata_mapper_tab)
        layout.setSpacing(10)

        info_label = QLabel(
            "Manual metadata mapper — search for a TMDB series and map "
            "its episodes to local files."
        )
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        search_layout = QHBoxLayout()
        search_layout.addWidget(QLabel("Search TMDB:"))
        self._tmdb_search_input = QLineEdit()
        search_layout.addWidget(self._tmdb_search_input)
        self._tmdb_search_button = QPushButton("Search")
        self._tmdb_search_button.clicked.connect(self._on_search_tmdb)
        search_layout.addWidget(self._tmdb_search_button)
        layout.addLayout(search_layout)

        self._tmdb_selected_label = QLabel("No TMDB entries loaded")
        self._tmdb_selected_label.setStyleSheet(
            "padding: 6px 10px; background-color: #1e1e24; "
            "border: 1px solid #3d3d47; border-radius: 4px; color: #E2E8F0;"
        )
        layout.addWidget(self._tmdb_selected_label)

        add_another_layout = QHBoxLayout()
        self._tmdb_add_entry_button = QPushButton("Add Another TMDB Entry")
        self._tmdb_add_entry_button.setObjectName("accentButton")
        self._tmdb_add_entry_button.clicked.connect(self._on_add_tmdb_entry)
        add_another_layout.addWidget(self._tmdb_add_entry_button)
        add_another_layout.addStretch()
        layout.addLayout(add_another_layout)

        self._tmdb_mapper_table = QTableWidget()
        self._tmdb_mapper_table.setColumnCount(4)
        self._tmdb_mapper_table.setHorizontalHeaderLabels(
            ["Status", "TMDB Entry", "Episode #", "Mapped Local File"]
        )
        self._tmdb_mapper_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tmdb_mapper_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tmdb_mapper_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tmdb_mapper_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.Stretch
        )
        self._tmdb_mapper_table.setColumnWidth(2, 100)
        self._tmdb_mapper_table.verticalHeader().setDefaultSectionSize(40)
        self._tmdb_mapper_table.verticalHeader().setVisible(False)
        layout.addWidget(self._tmdb_mapper_table)

        self._tmdb_apply_button = QPushButton("Apply Manual Mappings")
        self._tmdb_apply_button.setObjectName("accentButton")
        self._tmdb_apply_button.clicked.connect(self._on_apply_metadata_mappings)
        layout.addWidget(self._tmdb_apply_button)

    def _load_tmdb_mapper_data(self) -> None:
        season_name = self._current_season_name or ""
        seasons_dict = self._current_series_data.get("seasons", {})
        self._tmdb_local_episodes = []
        current_season = seasons_dict.get(season_name, {})
        for ep in current_season.get("episodes", []):
            if ep.get("path"):
                self._tmdb_local_episodes.append(ep)
        self._tmdb_local_episodes.sort(
            key=lambda x: db.natural_sort_key(Path(x["path"]).name)
        )

        self._tmdb_mapper_episodes = []
        self._tmdb_entries = []
        self._tmdb_row_episodes = []
        self._tmdb_mapper_table.setRowCount(0)
        self._tmdb_selected_label.setText("No TMDB entries loaded")

        if not tmdb_client.is_configured():
            logger.info("TMDB mapper: client not configured, skipping")
            self._tmdb_selected_label.setText("TMDB API Key not configured in settings")
            return

        tmdb_id = self._current_series_data.get("metadata", {}).get("tmdb_identifier")
        season_number: int | None = None
        should_restore = tmdb_id is not None
        season_has_no_number = False

        logger.info(
            "TMDB mapper: season='%s', series tmdb_id=%s, should_restore=%s, local_ep_count=%d",
            season_name,
            tmdb_id,
            should_restore,
            len(self._tmdb_local_episodes),
        )

        if should_restore:
            series_title = (
                self._current_series_data.get("metadata", {}).get("tmdb_name")
                or f"ID: {tmdb_id}"
            )
            season_number = self._parse_season_number(season_name)
            logger.info(
                "TMDB mapper: parsed season_number=%s from season_name='%s'",
                season_number,
                season_name,
            )

            # When the season name has no number (e.g. "Specials"),
            # skip auto-restore — we cannot determine which TMDB season to fetch.
            # Also skip auto-search dialog — just show an empty table so the
            # user can manually search if desired.
            if season_number is None:
                should_restore = False
                season_has_no_number = True
                logger.info(
                    "TMDB mapper: no numeric season name, skip restore and auto-search",
                )

        if season_number is None:
            season_number = 1
            logger.info(
                "TMDB mapper: season_number defaulted to 1 for season='%s'",
                season_name,
            )

        logger.info(
            "TMDB mapper: should_restore=%s, season_number=%d, series_title='%s'",
            should_restore,
            season_number,
            self._current_series_data.get("metadata", {}).get("tmdb_name", "N/A"),
        )

        if should_restore:
            saved_group_id = self._current_series_data.get("metadata", {}).get(
                "tmdb_episode_group_id"
            )
            logger.info(
                "TMDB mapper: restoring with saved_group_id=%s",
                saved_group_id,
            )

            episodes: list[dict[str, Any]] = []
            if saved_group_id and saved_group_id != "default":
                group_details = tmdb_client.get_episode_group_details(saved_group_id)
                if group_details and "groups" in group_details:
                    matched_subgroup = None
                    for subgroup in group_details.get("groups", []):
                        sg_episodes = subgroup.get("episodes", [])
                        sg_season_numbers = {
                            e.get("season_number")
                            for e in sg_episodes
                            if e.get("season_number")
                        }
                        if (
                            season_number is not None
                            and season_number in sg_season_numbers
                        ):
                            matched_subgroup = subgroup
                            break
                    if not matched_subgroup:
                        for subgroup in group_details.get("groups", []):
                            sg_name = (subgroup.get("name") or "").lower()
                            if (
                                season_name.lower() in sg_name
                                or sg_name in season_name.lower()
                            ):
                                matched_subgroup = subgroup
                                break
                    if matched_subgroup:
                        raw = matched_subgroup.get("episodes", [])
                        logger.info(
                            "TMDB mapper: matched subgroup '%s' with %d episodes",
                            matched_subgroup.get("name", "?"),
                            len(raw),
                        )
                        for ep in raw:
                            episodes.append(
                                {
                                    "id": ep.get("id"),
                                    "name": ep.get("name"),
                                    "episode_number": ep.get("episode_number"),
                                    "order": ep.get(
                                        "order", (ep.get("episode_number") or 1) - 1
                                    ),
                                    "air_date": ep.get("air_date"),
                                    "runtime": ep.get("runtime"),
                                }
                            )
                    else:
                        logger.warning(
                            "TMDB mapper: no subgroup matched for season '%s' "
                            "in display group %s",
                            season_name,
                            saved_group_id,
                        )
            else:
                try:
                    logger.info(
                        "TMDB mapper: fetching episodes for ID %s, season %d",
                        tmdb_id,
                        season_number,
                    )
                    raw = self._get_tmdb_episodes(int(tmdb_id), season_number)
                    for ep in raw:
                        episodes.append(
                            {
                                "id": ep.get("id"),
                                "name": ep.get("name"),
                                "episode_number": ep.get("episode_number"),
                                "order": ep.get("episode_number", 1) - 1,
                                "air_date": ep.get("air_date"),
                                "runtime": ep.get("runtime"),
                            }
                        )
                    logger.info(
                        "TMDB mapper: fetched %d episodes for ID %s, season %d",
                        len(episodes),
                        tmdb_id,
                        season_number,
                    )
                except Exception:
                    logger.exception(
                        "Failed to fetch TMDB episodes for ID %s",
                        tmdb_id,
                    )

            if episodes:
                self._tmdb_entries.append(
                    {
                        "id": int(tmdb_id),
                        "title": series_title,
                        "season_number": season_number,
                    }
                )
                self._tmdb_selected_label.setText(
                    f"1 TMDB entry loaded ({series_title}) (S{season_number})"
                )
                self._populate_tmdb_episodes(
                    episodes,
                    int(tmdb_id),
                    series_title,
                    season_number=season_number,
                    append=False,
                )
                logger.info(
                    "TMDB mapper: restored %d episodes from series ID %s, season %d",
                    len(episodes),
                    tmdb_id,
                    season_number,
                )
                return

        # Auto-search when no saved TMDB entry exists.
        # Skip for non-numeric season names — we cannot determine which TMDB
        # season to use, so show an empty table for manual search.
        search_text = self._current_series_name or ""
        logger.info(
            "TMDB mapper: no restore, auto-search for '%s' (has %d local eps, "
            "season_has_no_number=%s)",
            search_text,
            len(self._tmdb_local_episodes),
            season_has_no_number,
        )
        if search_text and not season_has_no_number:
            try:
                results = self._search_tmdb_series(search_text)
            except (
                requests.exceptions.RequestException,
                OSError,
                ValueError,
                KeyError,
                RuntimeError,
            ):
                results = []
            if results:
                from lan_streamer.ui_views.dialogs.tmdb_search_results import (
                    TmdbSearchResultsDialog,
                )

                existing_ids = (
                    {entry["id"] for entry in self._tmdb_entries}
                    if self._tmdb_entries
                    else None
                )
                dialog = TmdbSearchResultsDialog(
                    results,
                    season_name,
                    self,
                    existing_mapped_ids=existing_ids,
                    agent_url=self._get_remote_agent_url(),
                )
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    series_id = dialog.selected_id()
                    title = dialog.selected_title()
                    selected_season_number = dialog.selected_season_number()
                    if series_id:
                        self._on_tmdb_entry_selected(
                            series_id,
                            selected_season_number,
                            title or f"ID: {series_id}",
                        )
                        return

        self._tmdb_search_input.setText(search_text)

    def _on_search_tmdb(self) -> None:
        """Search TMDB and replace the mapper table with the chosen entry."""
        query = self._tmdb_search_input.text().strip()
        logger.info("Search TMDB: '%s'", query)
        if not query:
            return

        try:
            results = self._search_tmdb_series(query)
        except Exception as exc:
            logger.exception("Failed to search TMDB")
            QMessageBox.warning(
                self,
                "Search Failed",
                f"Could not search TMDB: {exc}",
            )
            return

        if not results:
            QMessageBox.information(
                self,
                "No Results",
                "No TMDB entries found for your query.",
            )
            return

        from lan_streamer.ui_views.dialogs.tmdb_search_results import (
            TmdbSearchResultsDialog,
        )

        existing_ids = (
            {entry["id"] for entry in self._tmdb_entries}
            if self._tmdb_entries
            else None
        )
        dialog = TmdbSearchResultsDialog(
            results,
            self._current_season_name or "",
            self,
            existing_mapped_ids=existing_ids,
            agent_url=self._get_remote_agent_url(),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            series_id = dialog.selected_id()
            title = dialog.selected_title()
            season_number = dialog.selected_season_number()
            if series_id and title:
                self._on_tmdb_entry_selected(series_id, season_number, title)

    def _on_add_tmdb_entry(self) -> None:
        """Open TMDB search and append the chosen entry to the existing table."""
        query = self._tmdb_search_input.text().strip()
        if not query:
            QMessageBox.information(
                self,
                "Search Required",
                "Enter a search term first, then click Add Another TMDB Entry.",
            )
            return

        try:
            results = self._search_tmdb_series(query)
        except Exception as exc:
            logger.exception("Failed to search TMDB")
            QMessageBox.warning(self, "Search Failed", f"Could not search TMDB: {exc}")
            return

        if not results:
            QMessageBox.information(
                self,
                "No Results",
                "No TMDB entries found for your query.",
            )
            return

        from lan_streamer.ui_views.dialogs.tmdb_search_results import (
            TmdbSearchResultsDialog,
        )

        existing_ids = (
            {entry["id"] for entry in self._tmdb_entries}
            if self._tmdb_entries
            else None
        )
        dialog = TmdbSearchResultsDialog(
            results,
            self._current_season_name or "",
            self,
            existing_mapped_ids=existing_ids,
            agent_url=self._get_remote_agent_url(),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            series_id = dialog.selected_id()
            title = dialog.selected_title()
            season_number = dialog.selected_season_number()
            if series_id and title:
                self._append_tmdb_entry(series_id, title, season_number)

    def _on_tmdb_entry_selected(
        self, series_id: int, season_number: int, title: str
    ) -> None:
        """Replace the entire mapper table with a single TMDB entry."""
        self._tmdb_entries = []
        self._tmdb_mapper_episodes = []
        self._tmdb_row_episodes = []
        self._tmdb_mapper_table.setRowCount(0)
        logger.info(
            "TMDB entry selected ID: %s, Season: %s (%s)",
            series_id,
            season_number,
            title,
        )
        if not series_id:
            return

        try:
            raw_episodes = self._get_tmdb_episodes(series_id, season_number)
        except Exception as exc:
            logger.exception("Failed to fetch TMDB episodes for ID %s", series_id)
            QMessageBox.warning(
                self,
                "Fetch Failed",
                f"Could not fetch TMDB episodes: {exc}",
            )
            return
        if raw_episodes:
            self._tmdb_entries.append(
                {"id": series_id, "title": title, "season_number": season_number}
            )
            self._tmdb_selected_label.setText(
                f"1 TMDB entry loaded ({title}) (S{season_number})"
            )
            self._populate_tmdb_episodes(
                raw_episodes, series_id, title, season_number, append=False
            )
        self._tmdb_search_input.clear()

    def _append_tmdb_entry(
        self, series_id: int, title: str, season_number: int
    ) -> None:
        """Append a new TMDB entry's episodes to the existing mapper table."""
        logger.info(
            "Appending TMDB entry ID: %s, Season: %s (%s)",
            series_id,
            season_number,
            title,
        )
        try:
            raw_episodes = self._get_tmdb_episodes(series_id, season_number)
        except Exception as exc:
            logger.exception("Failed to fetch TMDB episodes for ID %s", series_id)
            QMessageBox.warning(
                self,
                "Fetch Failed",
                f"Could not fetch TMDB episodes: {exc}",
            )
            return
        if raw_episodes:
            self._tmdb_entries.append(
                {"id": series_id, "title": title, "season_number": season_number}
            )
            self._tmdb_selected_label.setText(
                f"{len(self._tmdb_entries)} TMDB entries loaded"
            )
            self._populate_tmdb_episodes(
                raw_episodes,
                series_id,
                title,
                season_number,
                append=True,
                filter_used_paths=True,
            )
        self._tmdb_search_input.clear()

    def _populate_tmdb_episodes(
        self,
        raw_episodes: list[dict[str, Any]],
        series_id: int,
        series_title: str,
        season_number: int = 1,
        append: bool = False,
        filter_used_paths: bool = False,
    ) -> None:
        """Populate the TMDB mapper table with episode rows."""
        episodes = []
        for ep in raw_episodes:
            episodes.append(
                {
                    "id": ep.get("id"),
                    "name": ep.get("name"),
                    "episode_number": ep.get("episode_number"),
                    "order": ep.get("order") or ep.get("episode_number", 1) - 1,
                    "air_date": ep.get("air_date"),
                    "runtime": ep.get("runtime"),
                }
            )

        start_row = self._tmdb_mapper_table.rowCount() if append else 0
        if not append:
            self._tmdb_mapper_table.setRowCount(0)
            self._tmdb_mapper_episodes = []
            self._tmdb_row_episodes = []

        num_episodes = len(episodes)
        new_ep_numbers = list(range(1, num_episodes + 1))
        total_rows = start_row + num_episodes
        self._tmdb_mapper_table.setRowCount(total_rows)
        self._tmdb_mapper_episodes.extend(episodes)
        self._tmdb_row_episodes.extend(new_ep_numbers)

        is_first_entry = start_row == 0 and not any(
            ep.get("tmdb_episode_identifier") for ep in self._tmdb_local_episodes
        )
        logger.info(
            "TMDB populate: %d episodes, %d local eps, start_row=%d, "
            "is_first_entry=%s, filter_used_paths=%s, append=%s",
            len(episodes),
            len(self._tmdb_local_episodes),
            start_row,
            is_first_entry,
            filter_used_paths,
            append,
        )

        used_paths: set[str] = set()
        for check_row in range(start_row):
            combo = self._tmdb_mapper_table.cellWidget(check_row, 3)
            if isinstance(combo, QComboBox) and combo.currentData():
                used_paths.add(combo.currentData())
        if used_paths:
            logger.info(
                "TMDB populate: %d paths already used in existing rows",
                len(used_paths),
            )

        for offset, tmdb_ep in enumerate(episodes):
            row_idx = start_row + offset
            ep_id = tmdb_ep.get("id")
            ep_name = tmdb_ep.get("name") or "TBA"
            ep_number = tmdb_ep.get("episode_number") or (tmdb_ep.get("order", 0) + 1)
            ep_air_date = tmdb_ep.get("air_date") or ""

            # Column 0: Status
            status_item = QTableWidgetItem("○")
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setForeground(QBrush(QColor("#6b7280")))
            status_item.setFlags(status_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._tmdb_mapper_table.setItem(row_idx, 0, status_item)

            # Column 1: TMDB Entry (series title + season)
            display_label = f"{series_title} (S{season_number})"
            entry_item = QTableWidgetItem(display_label)
            entry_item.setData(Qt.ItemDataRole.UserRole, series_id)
            entry_item.setData(Qt.ItemDataRole.UserRole + 1, ep_id)
            entry_item.setData(Qt.ItemDataRole.UserRole + 2, ep_name)
            entry_item.setData(Qt.ItemDataRole.UserRole + 3, ep_number)
            entry_item.setData(Qt.ItemDataRole.UserRole + 4, ep_air_date)
            entry_item.setData(Qt.ItemDataRole.UserRole + 5, season_number)
            entry_item.setFlags(entry_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._tmdb_mapper_table.setItem(row_idx, 1, entry_item)

            # Column 2: Episode # with name
            ep_num_item = QTableWidgetItem(
                f"S{season_number} E{ep_number:02d} - {ep_name}"
            )
            ep_num_item.setFlags(ep_num_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._tmdb_mapper_table.setItem(row_idx, 2, ep_num_item)

            # Column 3: Mapped Local File
            combo = QComboBox()
            combo.addItem("Unmapped / None", userData=None)
            selected_idx = 0
            for _idx, local_ep in enumerate(self._tmdb_local_episodes):
                local_path = local_ep["path"]
                if filter_used_paths and local_path in used_paths:
                    continue
                filename = Path(local_path).name
                combo.addItem(filename, userData=local_path)
                cur_id = local_ep.get("tmdb_episode_identifier") or local_ep.get(
                    "tmdb_identifier"
                )
                if cur_id and str(cur_id) == str(ep_id):
                    selected_idx = combo.count() - 1

            # Auto-match sequentially only for the first entry
            if (
                selected_idx == 0
                and is_first_entry
                and offset < len(self._tmdb_local_episodes)
            ):
                candidate_path = self._tmdb_local_episodes[offset]["path"]
                for combo_idx in range(1, combo.count()):
                    if combo.itemData(combo_idx) == candidate_path:
                        selected_idx = combo_idx
                        break

            is_mapped = selected_idx > 0
            if is_mapped:
                status_item.setText("●")
                status_item.setForeground(QBrush(QColor("#4caf50")))
            if not is_mapped:
                logger.debug(
                    "TMDB populate row %d: ep '%s' (#%d) -> Unmapped "
                    "(combo has %d choices)",
                    row_idx,
                    ep_name,
                    ep_number,
                    combo.count() - 1,
                )
            else:
                matched = combo.itemData(selected_idx)
                logger.info(
                    "TMDB populate row %d: ep '%s' (#%d) matched to '%s'",
                    row_idx,
                    ep_name,
                    ep_number,
                    matched,
                )

            combo.setCurrentIndex(selected_idx)
            self._tmdb_mapper_table.setCellWidget(row_idx, 3, combo)

    def _on_apply_metadata_mappings(self) -> None:
        if not self._tmdb_mapper_episodes:
            QMessageBox.warning(
                self, "No TMDB Data", "No TMDB episode data loaded to map against."
            )
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Mapping",
            "Are you sure you want to apply these manual mappings? "
            "This will overwrite existing metadata for these files.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        logger.info(
            "Manual Map: Applying mappings for series '%s', season '%s'",
            self._current_series_name,
            self._current_season_name,
        )

        updates: dict[str, dict[str, Any]] = {}
        for row_idx in range(self._tmdb_mapper_table.rowCount()):
            combo = self._tmdb_mapper_table.cellWidget(row_idx, 3)
            if isinstance(combo, QComboBox):
                selected_path = combo.currentData()
                if selected_path:
                    entry_item = self._tmdb_mapper_table.item(row_idx, 1)
                    if entry_item:
                        series_id = entry_item.data(Qt.ItemDataRole.UserRole)
                        ep_id = entry_item.data(Qt.ItemDataRole.UserRole + 1)
                        ep_name = entry_item.data(Qt.ItemDataRole.UserRole + 2)
                        ep_number = entry_item.data(Qt.ItemDataRole.UserRole + 3)
                        ep_air_date = entry_item.data(Qt.ItemDataRole.UserRole + 4)
                        updates[selected_path] = {
                            "tmdb_identifier": str(series_id) if series_id else "",
                            "tmdb_episode_identifier": str(ep_id) if ep_id else "",
                            "tmdb_name": ep_name or "",
                            "tmdb_number": ep_number,
                            "air_date": ep_air_date or "",
                        }
                        logger.debug(
                            "TMDB apply: mapping '%s' -> series=%s ep=%s '%s'",
                            selected_path,
                            series_id,
                            ep_id,
                            ep_name,
                        )

        modified_count = 0
        logger.info(
            "TMDB apply: %d updates from table rows, searching %d seasons",
            len(updates),
            len(self._current_series_data.get("seasons", {})),
        )
        for season_data in self._current_series_data.get("seasons", {}).values():
            for ep in season_data.get("episodes", []):
                p = ep.get("path")
                if p and p in updates:
                    for k, v in updates[p].items():
                        ep[k] = v
                    modified_count += 1

        library_name = self.controller.current_library_name
        is_pure_remote = (
            hasattr(self.controller, "_is_pure_remote_library")
            and self.controller._is_pure_remote_library(library_name) is True
        )
        if not is_pure_remote:
            db.save_library(library_name, self.controller.cached_library_data)
        self.controller.library_loaded.emit()

        # Synchronize manual mappings to remote scan agents
        mappings_for_agent: list[dict[str, Any]] = []
        for path_key, update_data in updates.items():
            entry_dict = dict(update_data)
            entry_dict["path"] = path_key
            if "tmdb_name" in update_data and "name" not in entry_dict:
                entry_dict["name"] = update_data["tmdb_name"]
            if "tmdb_number" in update_data and "episode_number" not in entry_dict:
                entry_dict["episode_number"] = update_data["tmdb_number"]
            mappings_for_agent.append(entry_dict)
        self.controller.sync_episode_metadata_mappings_to_agents(
            library_name, mappings_for_agent
        )

        QMessageBox.information(
            self,
            "Success",
            f"Successfully applied manual mappings for {modified_count} "
            f"episode file(s).",
        )

        if self._current_series_name and self._current_season_name:
            self.display_season(self._current_series_name, self._current_season_name)

    # ------------------------------------------------------------------
    # Tab 2 — MyAnimeList Mapper
    # ------------------------------------------------------------------

    def _setup_mal_mapper_tab(self) -> None:
        layout = QVBoxLayout(self._mal_mapper_tab)
        layout.setSpacing(10)

        search_layout = QHBoxLayout()
        search_layout.addWidget(QLabel("Search MyAnimeList:"))
        self._mal_search_input = QLineEdit()
        search_layout.addWidget(self._mal_search_input)
        self._mal_search_button = QPushButton("Search")
        self._mal_search_button.clicked.connect(self._on_search_mal)
        search_layout.addWidget(self._mal_search_button)
        layout.addLayout(search_layout)

        # macOS QComboBox popup rendering issues — use a label + dialog instead
        self._mal_selected_label = QLabel("No MAL entries loaded")
        self._mal_selected_label.setStyleSheet(
            "padding: 6px 10px; background-color: #1e1e24; "
            "border: 1px solid #3d3d47; border-radius: 4px; color: #E2E8F0;"
        )
        layout.addWidget(self._mal_selected_label)

        add_another_layout = QHBoxLayout()
        self._mal_add_entry_button = QPushButton("Add Another MAL Entry")
        self._mal_add_entry_button.setObjectName("accentButton")
        self._mal_add_entry_button.clicked.connect(self._on_add_mal_entry)
        add_another_layout.addWidget(self._mal_add_entry_button)
        add_another_layout.addStretch()
        layout.addLayout(add_another_layout)

        self._mal_mapper_table = QTableWidget()
        self._mal_mapper_table.setColumnCount(4)
        self._mal_mapper_table.setHorizontalHeaderLabels(
            ["Status", "MAL Entry", "Episode #", "Mapped Local File"]
        )
        self._mal_mapper_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self._mal_mapper_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self._mal_mapper_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self._mal_mapper_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.Stretch
        )
        self._mal_mapper_table.setColumnWidth(2, 100)
        self._mal_mapper_table.verticalHeader().setDefaultSectionSize(40)
        self._mal_mapper_table.verticalHeader().setVisible(False)
        layout.addWidget(self._mal_mapper_table)

        self._mal_apply_button = QPushButton("Apply MyAnimeList Mappings")
        self._mal_apply_button.setObjectName("accentButton")
        self._mal_apply_button.clicked.connect(self._on_apply_mal_mappings)
        layout.addWidget(self._mal_apply_button)

    def _get_remote_agent_url(self) -> str | None:
        """Return the scan agent URL for the current library if configured."""
        library_name = getattr(self.controller, "current_library_name", "")
        if not library_name:
            return None
        library_config = config.libraries.get(library_name, {})
        if not isinstance(library_config, dict):
            return None
        if library_config.get("agent_url"):
            return str(library_config["agent_url"])
        for source in library_config.get("sources", []) or []:
            if (
                isinstance(source, dict)
                and source.get("type") == "agent"
                and source.get("agent_url")
            ):
                return str(source["agent_url"])
        return None

    def _is_mal_configured(self) -> bool:
        """Check whether MyAnimeList is configured on the agent (for remote) or locally."""
        agent_url = self._get_remote_agent_url()
        if agent_url:
            try:
                from lan_streamer.services.scan_agent_client import (
                    ScanAgentConnectionError,
                    scan_agent_client,
                )

                status_data = scan_agent_client.get_mal_status(agent_url)
                if status_data.get("configured"):
                    return True
            except (
                ScanAgentConnectionError,
                requests.RequestException,
                ValueError,
                TypeError,
                OSError,
            ):
                logger.debug("Could not check MAL status on agent '%s'", agent_url)
        return bool(myanimelist_client.is_configured())

    def _search_tmdb_series(self, query: str) -> list[dict[str, Any]]:
        """Search TMDB series via the remote agent when available, else locally."""
        agent_url = self._get_remote_agent_url()
        if agent_url:
            try:
                from lan_streamer.services.scan_agent_client import scan_agent_client

                return scan_agent_client.search_tmdb_metadata(
                    agent_url, query, media_type="series"
                )
            except Exception:
                if not tmdb_client.is_configured():
                    raise
        return list(tmdb_client.search_series_full(query))

    def _get_tmdb_episodes(
        self, tmdb_identifier: int | str, season_number: int
    ) -> list[dict[str, Any]]:
        """Fetch TMDB episodes via the remote agent when available, else locally."""
        agent_url = self._get_remote_agent_url()
        if agent_url:
            try:
                from lan_streamer.services.scan_agent_client import scan_agent_client

                return scan_agent_client.get_tmdb_season_episodes(
                    agent_url, tmdb_identifier, season_number
                )
            except Exception:
                if not tmdb_client.is_configured():
                    raise
        return list(tmdb_client.get_episodes(int(tmdb_identifier), season_number))

    def _search_mal_anime(self, query: str) -> list[dict[str, Any]]:
        """Search MyAnimeList via the remote agent when available, else locally."""
        agent_url = self._get_remote_agent_url()
        if agent_url:
            try:
                from lan_streamer.services.scan_agent_client import scan_agent_client

                return scan_agent_client.search_mal_anime(agent_url, query)
            except Exception:
                if not myanimelist_client.is_configured():
                    raise
        return list(myanimelist_client.search_anime(query))

    def _get_mal_anime_details(self, anime_id: int) -> dict[str, Any] | None:
        """Fetch MyAnimeList details via the remote agent when available, else locally."""
        agent_url = self._get_remote_agent_url()
        if agent_url:
            try:
                from lan_streamer.services.scan_agent_client import scan_agent_client

                return scan_agent_client.get_mal_anime_details(agent_url, anime_id)
            except Exception:
                if not myanimelist_client.is_configured():
                    raise
        return myanimelist_client.get_anime_details(anime_id)

    def _run_mal_async(
        self,
        work_callable: Any,
        on_success: Any,
        on_error: Any | None = None,
    ) -> None:
        """Run blocking MAL/agent network work off the Qt UI thread."""
        next_generation = getattr(self, "_mal_request_generation", 0) + 1
        self._mal_request_generation = next_generation
        task_manager = getattr(self.controller, "async_task_manager", None)

        if task_manager is None or not hasattr(task_manager, "create_task"):
            try:
                result = work_callable()
            except Exception as error_instance:
                logger.exception("MAL mapper background operation failed")
                if on_error is not None:
                    on_error(error_instance)
                return
            if getattr(self, "_mal_request_generation", 0) == next_generation:
                on_success(result)
            return

        async def _execute() -> None:
            from lan_streamer.system.async_utils import run_in_executor

            try:
                result = await run_in_executor(work_callable)
            except Exception as error_instance:
                logger.exception("MAL mapper async operation failed")
                if (
                    getattr(self, "_mal_request_generation", 0) == next_generation
                    and on_error is not None
                ):
                    on_error(error_instance)
                return
            if getattr(self, "_mal_request_generation", 0) == next_generation:
                on_success(result)

        import uuid

        task_manager.create_task(_execute(), name=f"mal_mapper_{uuid.uuid4().hex}")

    def _load_mal_mapper_data(self) -> None:
        season_name = self._current_season_name or ""
        self._mal_local_episodes = []
        self._mal_entries = []
        logger.info("Loading MAL mapper data for season: '%s'", season_name)
        if not season_name:
            logger.warning("MAL mapper: no season name, skipping")
            return

        season_data = self._current_series_data.get("seasons", {}).get(season_name, {})
        for ep in season_data.get("episodes", []):
            if ep.get("path"):
                self._mal_local_episodes.append(ep)
        self._mal_local_episodes.sort(
            key=lambda x: db.natural_sort_key(Path(x["path"]).name)
        )
        logger.info(
            "MAL mapper: found %d local episodes for season '%s'",
            len(self._mal_local_episodes),
            season_name,
        )

        self._mal_mapper_table.setRowCount(0)
        self._mal_selected_anime_id = None
        self._mal_row_episodes = []
        self._mal_selected_label.setText("Loading MyAnimeList data...")

        episode_mal_ids: dict[int, list[str]] = {}
        for ep in self._mal_local_episodes:
            aid = ep.get("myanimelist_anime_id")
            if aid is not None:
                episode_mal_ids.setdefault(aid, []).append(ep.get("path", ""))

        saved_mal_id = season_data.get("metadata", {}).get("myanimelist_id")
        search_text = self._current_series_name or ""
        season_has_no_number = self._parse_season_number(season_name) is None

        def _fetch_initial_mal_data() -> dict[str, Any]:
            if not self._is_mal_configured():
                return {"configured": False}

            loaded_details: list[tuple[int, dict[str, Any]]] = []
            if episode_mal_ids:
                for aid in episode_mal_ids:
                    details = self._get_mal_anime_details(aid)
                    if details:
                        loaded_details.append((aid, details))
                if loaded_details:
                    return {
                        "configured": True,
                        "mode": "episode_ids",
                        "entries": loaded_details,
                    }

            if saved_mal_id:
                details = self._get_mal_anime_details(saved_mal_id)
                if details:
                    return {
                        "configured": True,
                        "mode": "season_id",
                        "entries": [(saved_mal_id, details)],
                    }

            if search_text and not season_has_no_number:
                try:
                    results = self._search_mal_anime(search_text)
                except Exception:
                    logger.exception("MAL mapper: auto-search failed")
                    results = []
                if results:
                    anime_id = results[0].get("id")
                    if anime_id:
                        details = self._get_mal_anime_details(anime_id)
                        if details:
                            return {
                                "configured": True,
                                "mode": "auto_search",
                                "entries": [(anime_id, details)],
                            }

            return {"configured": True, "mode": "empty", "entries": []}

        def _apply_initial_mal_data(payload: dict[str, Any]) -> None:
            if not payload.get("configured"):
                self._mal_selected_label.setText(
                    "MyAnimeList API Client ID not configured in settings or on remote agent"
                )
                return

            mode = payload.get("mode")
            entries = payload.get("entries", [])
            if mode == "empty" or not entries:
                self._mal_selected_label.setText("No MAL entries loaded")
                self._mal_search_input.setText(search_text)
                return

            if mode in ("season_id", "auto_search"):
                self._mal_selected_anime_id = entries[0][0]

            for index, (aid, details) in enumerate(entries):
                title = details.get("title") or f"ID: {aid}"
                self._mal_entries.append({"id": aid, "title": title})
                self._populate_mal_episodes(details, append=index > 0)

            if len(self._mal_entries) == 1:
                self._mal_selected_label.setText(
                    f"1 MAL entry loaded ({self._mal_entries[0]['title']})"
                )
            else:
                self._mal_selected_label.setText(
                    f"{len(self._mal_entries)} MAL entries loaded"
                )

        self._run_mal_async(_fetch_initial_mal_data, _apply_initial_mal_data)

    def _on_search_mal(self) -> None:
        """Search MAL off the UI thread and replace the mapper table with the chosen entry."""
        query = self._mal_search_input.text().strip()
        logger.info("Search MyAnimeList: '%s'", query)
        if not query:
            return

        self._mal_selected_label.setText(f"Searching MyAnimeList for '{query}'...")

        def _handle_results(results: list[dict[str, Any]]) -> None:
            if not results:
                self._mal_selected_label.setText("No MAL entries found")
                QMessageBox.information(
                    self,
                    "No Results",
                    "No MyAnimeList entries found for your query.",
                )
                return

            from lan_streamer.ui_views.dialogs.mal_search_results import (
                MalSearchResultsDialog,
            )

            existing_ids = (
                {entry["id"] for entry in self._mal_entries}
                if self._mal_entries
                else None
            )
            dialog = MalSearchResultsDialog(
                results, self, existing_mapped_ids=existing_ids
            )
            if dialog.exec() == QDialog.DialogCode.Accepted:
                anime_id = dialog.selected_id()
                if anime_id:
                    self._on_mal_entry_selected(anime_id)

        def _handle_error(exc: Exception) -> None:
            logger.error("Failed to search MyAnimeList: %s", exc)
            self._mal_selected_label.setText("MyAnimeList search failed")
            QMessageBox.warning(
                self,
                "Search Failed",
                f"Could not search MyAnimeList: {exc}",
            )

        self._run_mal_async(
            lambda: self._search_mal_anime(query), _handle_results, _handle_error
        )

    def _on_add_mal_entry(self) -> None:
        """Search MAL off the UI thread and append the chosen entry to the existing table."""
        query = self._mal_search_input.text().strip()
        if not query:
            QMessageBox.information(
                self,
                "Search Required",
                "Enter a search term first, then click Add Another MAL Entry.",
            )
            return

        self._mal_selected_label.setText(f"Searching MyAnimeList for '{query}'...")

        def _handle_results(results: list[dict[str, Any]]) -> None:
            if not results:
                self._mal_selected_label.setText("No MAL entries found")
                QMessageBox.information(
                    self,
                    "No Results",
                    "No MyAnimeList entries found for your query.",
                )
                return

            from lan_streamer.ui_views.dialogs.mal_search_results import (
                MalSearchResultsDialog,
            )

            existing_ids = (
                {entry["id"] for entry in self._mal_entries}
                if self._mal_entries
                else None
            )
            dialog = MalSearchResultsDialog(
                results, self, existing_mapped_ids=existing_ids
            )
            if dialog.exec() == QDialog.DialogCode.Accepted:
                anime_id = dialog.selected_id()
                title = dialog.selected_title()
                if anime_id:
                    self._append_mal_entry(anime_id, title or f"ID: {anime_id}")

        def _handle_error(exc: Exception) -> None:
            logger.error("Failed to search MyAnimeList: %s", exc)
            self._mal_selected_label.setText("MyAnimeList search failed")
            QMessageBox.warning(
                self, "Search Failed", f"Could not search MyAnimeList: {exc}"
            )

        self._run_mal_async(
            lambda: self._search_mal_anime(query), _handle_results, _handle_error
        )

    def _on_mal_entry_selected(self, anime_id: int) -> None:
        """Replace the entire mapper table with a single MAL entry asynchronously."""
        self._mal_selected_anime_id = anime_id
        self._mal_entries = []
        self._mal_mapper_table.setRowCount(0)
        self._mal_row_episodes = []
        logger.info("MAL entry selected ID: %s", anime_id)
        if not anime_id:
            return

        self._mal_selected_label.setText("Loading MyAnimeList details...")

        def _apply_details(details: dict[str, Any] | None) -> None:
            if details:
                title = details.get("title") or f"ID: {anime_id}"
                self._mal_entries.append({"id": anime_id, "title": title})
                self._mal_selected_label.setText(f"1 MAL entry loaded ({title})")
                self._populate_mal_episodes(details, append=False)

        def _handle_error(exc: Exception) -> None:
            logger.error("Failed to fetch MAL details for ID %s: %s", anime_id, exc)
            self._mal_selected_label.setText("Failed loading MAL details")
            QMessageBox.warning(
                self, "Fetch Failed", f"Could not fetch MyAnimeList details: {exc}"
            )

        self._run_mal_async(
            lambda: self._get_mal_anime_details(anime_id), _apply_details, _handle_error
        )

    def _append_mal_entry(self, anime_id: int, title: str) -> None:
        """Append a new MAL entry's episodes to the existing mapper table asynchronously."""
        logger.info("Appending MAL entry ID: %s (%s)", anime_id, title)
        self._mal_selected_label.setText("Loading MyAnimeList details...")

        def _apply_details(details: dict[str, Any] | None) -> None:
            if details:
                self._mal_entries.append({"id": anime_id, "title": title})
                self._mal_selected_label.setText(
                    f"{len(self._mal_entries)} MAL entries loaded"
                )
                self._populate_mal_episodes(
                    details, append=True, filter_used_paths=True
                )

        def _handle_error(exc: Exception) -> None:
            logger.error("Failed to fetch MAL details for ID %s: %s", anime_id, exc)
            self._mal_selected_label.setText("Failed loading MAL details")
            QMessageBox.warning(
                self, "Fetch Failed", f"Could not fetch MyAnimeList details: {exc}"
            )

        self._run_mal_async(
            lambda: self._get_mal_anime_details(anime_id), _apply_details, _handle_error
        )

    def _populate_mal_episodes(
        self,
        details: dict[str, Any],
        append: bool = False,
        filter_used_paths: bool = False,
    ) -> None:
        num_episodes = details.get("num_episodes") or 0
        if num_episodes == 0:
            num_episodes = max(12, len(self._mal_local_episodes) + 5)

        anime_id: int | None = details.get("id")
        anime_title: str = details.get("title") or f"ID: {anime_id}"

        start_row = self._mal_mapper_table.rowCount() if append else 0
        if not append:
            self._mal_mapper_table.setRowCount(0)
            self._mal_row_episodes = []

        new_ep_numbers = list(range(1, num_episodes + 1))
        total_rows = start_row + num_episodes
        self._mal_mapper_table.setRowCount(total_rows)
        self._mal_row_episodes.extend(new_ep_numbers)

        # Determine whether this is the first entry — for auto-matching
        is_first_entry = start_row == 0 and not any(
            ep.get("myanimelist_anime_id") for ep in self._mal_local_episodes
        )
        logger.info(
            "MAL populate: %d episodes, %d local eps, start_row=%d, "
            "is_first_entry=%s, filter_used_paths=%s, append=%s",
            num_episodes,
            len(self._mal_local_episodes),
            start_row,
            is_first_entry,
            filter_used_paths,
            append,
        )

        # Collect local file paths already used in existing rows
        used_paths: set[str] = set()
        for check_row in range(start_row):
            combo = self._mal_mapper_table.cellWidget(check_row, 3)
            if isinstance(combo, QComboBox) and combo.currentData():
                used_paths.add(combo.currentData())
        if used_paths:
            logger.info(
                "MAL populate: %d paths already used in existing rows",
                len(used_paths),
            )

        for offset, mal_ep_num in enumerate(new_ep_numbers):
            row_idx = start_row + offset

            # Column 0: Status
            status_item = QTableWidgetItem("○")
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setForeground(QBrush(QColor("#6b7280")))
            status_item.setFlags(status_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._mal_mapper_table.setItem(row_idx, 0, status_item)

            # Column 1: MAL Entry (anime title)
            entry_item = QTableWidgetItem(anime_title)
            entry_item.setData(Qt.ItemDataRole.UserRole, anime_id)
            entry_item.setFlags(entry_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._mal_mapper_table.setItem(row_idx, 1, entry_item)

            # Column 2: Episode #
            ep_item = QTableWidgetItem(f"Episode {mal_ep_num}")
            ep_item.setFlags(ep_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._mal_mapper_table.setItem(row_idx, 2, ep_item)

            # Column 3: Mapped Local File
            combo = QComboBox()
            combo.addItem("Unmapped / None", userData=None)
            selected_idx = 0
            for _idx, local_ep in enumerate(self._mal_local_episodes):
                local_path = local_ep["path"]
                if filter_used_paths and local_path in used_paths:
                    continue
                filename = Path(local_path).name
                combo.addItem(filename, userData=local_path)
                cur_anime_id = local_ep.get("myanimelist_anime_id")
                cur_ep_num = local_ep.get("myanimelist_episode_number")
                if cur_anime_id == anime_id and cur_ep_num == mal_ep_num:
                    selected_idx = combo.count() - 1

            # Auto-match sequentially only for the first entry
            if (
                selected_idx == 0
                and is_first_entry
                and offset < len(self._mal_local_episodes)
            ):
                candidate_path = self._mal_local_episodes[offset]["path"]
                for combo_idx in range(1, combo.count()):
                    if combo.itemData(combo_idx) == candidate_path:
                        selected_idx = combo_idx
                        break
                if selected_idx > 0:
                    logger.info(
                        "MAL populate row %d: auto-matched to '%s' (#%d)",
                        row_idx,
                        candidate_path,
                        mal_ep_num,
                    )

            is_mapped = selected_idx > 0
            if is_mapped:
                status_item.setText("●")
                status_item.setForeground(QBrush(QColor("#4caf50")))
            if not is_mapped:
                logger.debug(
                    "MAL populate row %d: ep #%d -> Unmapped (combo has %d choices)",
                    row_idx,
                    mal_ep_num,
                    combo.count() - 1,
                )
            else:
                logger.info(
                    "MAL populate row %d: ep #%d matched to '%s'",
                    row_idx,
                    mal_ep_num,
                    combo.itemData(selected_idx),
                )

            combo.setCurrentIndex(selected_idx)
            self._mal_mapper_table.setCellWidget(row_idx, 3, combo)

    def _on_apply_mal_mappings(self) -> None:
        season_name = self._current_season_name
        if not season_name:
            return

        if not self._mal_entries:
            QMessageBox.warning(
                self,
                "No MAL Entry Selected",
                "Please select at least one MyAnimeList entry first.",
            )
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Mapping",
            "Are you sure you want to apply these MyAnimeList mappings?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        # Collect active anime IDs from the table rows
        active_ids: set[int] = set()
        updates: dict[str, dict[str, Any]] = {}
        for row_idx in range(self._mal_mapper_table.rowCount()):
            entry_item = self._mal_mapper_table.item(row_idx, 1)
            if entry_item is None:
                continue
            row_anime_id: int | None = entry_item.data(Qt.ItemDataRole.UserRole)
            if row_anime_id is None:
                continue
            active_ids.add(row_anime_id)

            combo = self._mal_mapper_table.cellWidget(row_idx, 3)
            if isinstance(combo, QComboBox):
                selected_path = combo.currentData()
                if selected_path:
                    logger.debug(
                        "MAL apply: mapping '%s' -> anime_id=%s ep=%d",
                        selected_path,
                        row_anime_id,
                        self._mal_row_episodes[row_idx],
                    )
                    mal_ep_num = self._mal_row_episodes[row_idx]
                    updates[selected_path] = {
                        "myanimelist_anime_id": row_anime_id,
                        "myanimelist_episode_number": mal_ep_num,
                    }

        season_data = self._current_series_data.get("seasons", {}).get(season_name, {})
        if "metadata" not in season_data:
            season_data["metadata"] = {}

        # Set season-level MAL ID only when there's exactly one entry
        if len(self._mal_entries) == 1:
            season_data["metadata"]["myanimelist_id"] = self._mal_entries[0]["id"]
        else:
            season_data["metadata"]["myanimelist_id"] = None

        modified_count = 0
        for ep in season_data.get("episodes", []):
            p = ep.get("path")
            if p:
                if p in updates:
                    ep["myanimelist_anime_id"] = updates[p]["myanimelist_anime_id"]
                    ep["myanimelist_episode_number"] = updates[p][
                        "myanimelist_episode_number"
                    ]
                    modified_count += 1
                elif ep.get("myanimelist_anime_id") in active_ids:
                    ep["myanimelist_anime_id"] = None
                    ep["myanimelist_episode_number"] = None
                    modified_count += 1

        logger.info(
            "Applied MAL mappings to %d episode(s) in season '%s'",
            modified_count,
            season_name,
        )

        library_name = self.controller.current_library_name
        is_pure_remote = (
            hasattr(self.controller, "_is_pure_remote_library")
            and self.controller._is_pure_remote_library(library_name) is True
        )
        if not is_pure_remote:
            db.save_library(library_name, self.controller.cached_library_data)
        self.controller.library_loaded.emit()

        # Synchronize manual MAL mappings to remote scan agents
        mal_mappings_for_agent: list[dict[str, Any]] = []
        for path_key, update_data in updates.items():
            entry_dict = dict(update_data)
            entry_dict["path"] = path_key
            if season_data.get("metadata", {}).get("myanimelist_id"):
                entry_dict["myanimelist_id"] = season_data["metadata"]["myanimelist_id"]
            mal_mappings_for_agent.append(entry_dict)
        self.controller.sync_episode_metadata_mappings_to_agents(
            self.controller.current_library_name, mal_mappings_for_agent
        )

        QMessageBox.information(
            self,
            "Mappings Applied",
            f"Successfully applied MyAnimeList mappings to {modified_count} "
            f"episode(s).",
        )

        if self._current_series_name and self._current_season_name:
            self.display_season(self._current_series_name, self._current_season_name)
