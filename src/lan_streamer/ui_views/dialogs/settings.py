import contextlib
import copy
import logging
import shlex
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from lan_streamer.system.config import config, split_multi_root_libraries
from lan_streamer.system.updater import UpdateCheckWorker
from lan_streamer.ui_views.dialogs.settings_libraries_tab import (
    SettingsLibrariesTabMixin,
)
from lan_streamer.ui_views.dialogs.settings_remote_tab import SettingsRemoteTabMixin
from lan_streamer.ui_views.dialogs.settings_system_tab import SettingsSystemTabMixin
from lan_streamer.ui_views.dialogs.update_dialog import UpdateDialog
from lan_streamer.ui_views.progress_widgets import (
    ScanProgressTree,
    SegmentedProgressBar,
)
from lan_streamer.ui_views.proxy import QFileDialog, QMessageBox

__all__ = [
    "Path",
    "QFileDialog",
    "QInputDialog",
    "QMessageBox",
    "SettingsDialog",
    "UpdateCheckWorker",
    "UpdateDialog",
    "config",
    "split_multi_root_libraries",
    "zipfile",
]

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller import Controller
    from lan_streamer.ui_views.dialogs.agent_probe_worker import (
        AgentProbeWorker,
        AutoDetectMountsWorker,
    )

logger = logging.getLogger(__name__)


class SettingsDialog(
    SettingsLibrariesTabMixin,
    SettingsRemoteTabMixin,
    SettingsSystemTabMixin,
    QDialog,
):
    """
    Configuration modal encapsulating system directory management and operational behaviors.
    """

    def __init__(
        self,
        controller_instance: Controller | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        logger.info("Initializing SettingsDialog")
        self.controller: Controller | None = controller_instance
        self.setWindowTitle("Application Configuration")
        self.resize(800, 700)

        self._init_scanning_widgets()
        self._init_integration_widgets()
        self._init_library_widgets()
        self._init_remote_agent_widgets()
        self._init_playback_widgets()
        self._init_system_widgets()
        self._init_combined_view_widgets()

        self._setup_ui()
        self._load_config()

    def _init_library_widgets(self) -> None:
        self.staged_libraries: dict[str, dict[str, Any]] = {}
        self.staged_scan_agents: dict[str, dict[str, Any]] = {}
        self.deleted_libraries: set[str] = set()
        self.renamed_libraries: dict[str, str] = {}
        self.library_name_input: QLineEdit = QLineEdit()
        self.library_type_input: QComboBox = QComboBox()
        self.library_management_type_input: QComboBox = QComboBox()
        self.library_selector: QComboBox = QComboBox()
        self.selected_library_type_combobox: QComboBox = QComboBox()
        self.local_library_scan_button: QPushButton = QPushButton("Scan Library")
        self.remote_library_scan_button: QPushButton = QPushButton(
            "Sync / Scan Library"
        )
        self.scan_target_library_combobox: QComboBox = QComboBox()
        self.library_management_mode_label: QLabel = QLabel("Management: Local")
        self.show_future_episodes_checkbox: QCheckBox = QCheckBox()
        self.anime_library_checkbox: QCheckBox = QCheckBox()
        self.directory_list_label: QLabel = QLabel("Root Directory:")
        self.directory_list_widget: QListWidget = QListWidget()
        self.library_order_list_widget: QListWidget = QListWidget()

    def _init_scanning_widgets(self) -> None:
        self.auto_scan_checkbox: QCheckBox = QCheckBox(
            "Enable automatic background scanning"
        )
        self.scan_interval_spinbox: QSpinBox = QSpinBox()
        self.scan_interval_spinbox.setRange(1, 168)
        self.scan_interval_spinbox.setSuffix(" hours")
        self.scan_concurrency_spinbox: QSpinBox = QSpinBox()
        self.scan_concurrency_spinbox.setRange(1, 16)
        self.scan_concurrency_spinbox.setSuffix(" threads")
        self.scan_concurrency_spinbox.setToolTip(
            "Number of concurrent worker threads used during library scanning.\n\n"
            "• Too high (8+): Causes severe mechanical hard drive thrashing and saturates network share (SMB/NFS) queues, leading to timeouts.\n"
            "• Too low (1): Significantly increases scan duration by processing everything sequentially.\n"
            "• Recommended: 2-4 threads for network drives (NAS/SMB/NFS) and mechanical HDDs; 4-8 threads for fast local SSDs."
        )
        self.scan_concurrency_warning_label: QLabel = QLabel(
            "⚠️ Concurrency Advice: Setting too high (8+) can cause severe mechanical HDD thrashing "
            "and saturate network share (SMB/NFS) request queues. Setting too low (1) results in slower sequential scans. "
            "2-4 threads recommended for network drives/HDDs; 4-8 threads for fast local SSDs."
        )
        self.scan_concurrency_warning_label.setWordWrap(True)
        self.scan_concurrency_warning_label.setStyleSheet(
            "font-size: 11px; color: #94a3b8; border: none; padding-top: 2px;"
        )

        self.force_refresh_checkbox: QCheckBox = QCheckBox(
            "Force refresh metadata (update/search TMDB)"
        )
        self.global_progress_bar: SegmentedProgressBar = SegmentedProgressBar()
        self.global_progress_bar.setVisible(False)
        self.scan_progress_tree: ScanProgressTree = ScanProgressTree()
        self.scan_progress_tree.setVisible(False)
        self.scan_report_display: QTextEdit = QTextEdit()
        self.scan_report_display.setReadOnly(True)
        self.scan_report_display.setFont(QFont("Courier New", 10))
        self.scan_report_display.setVisible(False)
        self._scan_running: bool = False
        self.current_scan_logs: list[str] = []

        if self.controller is not None:
            self.controller.global_progress_updated.connect(self._on_global_progress)
            self.controller.detail_progress_updated.connect(self._on_detail_progress)
            self.controller.scan_completed.connect(self._on_scan_completed)

    def _init_integration_widgets(self) -> None:
        self.jellyfin_url_input: QLineEdit = QLineEdit()
        self.jellyfin_key_input: QLineEdit = QLineEdit()
        self.sync_history_on_start_checkbox: QCheckBox = QCheckBox(
            "Sync watch history from Jellyfin on startup"
        )
        self.check_updates_startup_checkbox: QCheckBox = QCheckBox(
            "Automatically check for updates on startup"
        )
        self.update_release_channel_selector: QComboBox = QComboBox()
        self.update_release_channel_selector.addItems(
            ["Main Releases", "Release Candidates"]
        )
        self.tmdb_key_input: QLineEdit = QLineEdit()
        self.opensubtitles_username_input: QLineEdit = QLineEdit()
        self.opensubtitles_password_input: QLineEdit = QLineEdit()
        self.opensubtitles_api_key_input: QLineEdit = QLineEdit()

    def _init_remote_agent_widgets(self) -> None:
        # Dedicated Remote Libraries Setup widgets
        self.remote_agent_url_input: QLineEdit = QLineEdit()
        self.connect_agent_button: QPushButton = QPushButton("Connect to Agent")
        self.remote_agents_tree_widget: QTreeWidget = QTreeWidget()
        self.map_local_mount_button: QPushButton = QPushButton("Map Local Mount...")
        self.auto_detect_mounts_button: QPushButton = QPushButton("Auto-Detect Mounts")
        self.mount_discovery_max_depth_input: QSpinBox = QSpinBox()
        self.mount_discovery_max_depth_input.setRange(1, 15)
        self.mount_discovery_max_depth_input.setValue(5)
        self.mount_discovery_max_depth_input.setToolTip(
            "Maximum directory depth under each local mount point when auto-detecting remote library roots."
        )
        self.manage_remote_agent_button: QPushButton = QPushButton("Manage Agent...")
        self.remove_remote_agent_button: QPushButton = QPushButton("Remove Agent")
        self.refresh_remote_agents_button: QPushButton = QPushButton("Refresh Agents")

        # Scan Agents widgets (backward compatibility aliases)
        self.scan_agent_name_input: QLineEdit = QLineEdit()
        self.scan_agent_url_input: QLineEdit = self.remote_agent_url_input
        self.scan_agent_selector: QComboBox = QComboBox()
        self.scan_agent_status_label: QLabel = QLabel("Status: Ready")
        self.mount_detect_progress_bar: QProgressBar = QProgressBar()
        self.mount_detect_progress_bar.setRange(0, 0)
        self.mount_detect_progress_bar.setMaximumHeight(12)
        self.mount_detect_progress_bar.setVisible(False)
        self._mount_detect_found_count: int = 0

        # Remote library legacy mapping widgets
        self.remote_agent_selector: QComboBox = QComboBox()
        self.remote_library_selector: QComboBox = QComboBox()
        self.remote_root_path_label: QLabel = QLabel("Remote Path: None")
        self.remote_library_container: QWidget = QWidget()

        # Background probe workers for agent connectivity checks
        self._probe_worker: AgentProbeWorker | None = None
        self._refresh_agent_workers: list[AgentProbeWorker] = []
        self._mount_detect_workers: list[AutoDetectMountsWorker] = []

    def _init_playback_widgets(self) -> None:
        self.use_embedded_checkbox: QCheckBox = QCheckBox(
            "Use Embedded Video Player (uncheck for Standalone VLC)"
        )
        self.enable_caching_checkbox: QCheckBox = QCheckBox(
            "Copy Files to local Cache before Streaming"
        )
        self.enable_hw_accel_checkbox: QCheckBox = QCheckBox(
            "Enable Hardware Acceleration Decoding"
        )
        self.enable_next_episode_popup_checkbox: QCheckBox = QCheckBox(
            "Enable Next Episode Autoplay Popup"
        )
        self.watched_threshold_input: QLineEdit = QLineEdit()
        self.max_cache_size_input: QLineEdit = QLineEdit()
        self.vlc_buffer_input: QLineEdit = QLineEdit()
        self.vlc_deinterlace_selector: QComboBox = QComboBox()
        self.vlc_swscale_selector: QComboBox = QComboBox()
        self.vlc_skip_loop_filter_selector: QComboBox = QComboBox()
        self.vlc_extra_args_input: QLineEdit = QLineEdit()
        self.fullscreen_control_bar_position_selector: QComboBox = QComboBox()
        self.subtitle_position_selector: QComboBox = QComboBox()
        self.default_aspect_mode_selector: QComboBox = QComboBox()

    def _init_system_widgets(self) -> None:
        self.db_path_input: QLineEdit = QLineEdit()
        self.log_dir_input: QLineEdit = QLineEdit()
        self.log_retention_input: QLineEdit = QLineEdit()
        self.log_saving_mode_selector: QComboBox = QComboBox()
        self.log_level_selector: QComboBox = QComboBox()

        self.backup_directory_input: QLineEdit = QLineEdit()
        self.config_backup_frequency_input: QLineEdit = QLineEdit()
        self.database_backup_frequency_input: QLineEdit = QLineEdit()
        self.config_backup_retention_input: QLineEdit = QLineEdit()
        self.database_backup_retention_input: QLineEdit = QLineEdit()

        self.log_level_filter: QComboBox = QComboBox()
        self.log_search_input: QLineEdit = QLineEdit()
        self.log_autoscroll_checkbox: QCheckBox = QCheckBox()
        self.log_display: QPlainTextEdit = QPlainTextEdit()
        self.all_log_records: list[tuple[str, str]] = []
        self._logging_connected: bool = False

    def _init_combined_view_widgets(self) -> None:
        self.staged_combined_views: list[dict[str, Any]] = []
        self.enable_combined_view_checkbox: QCheckBox = QCheckBox(
            "Enable Combined Library View"
        )
        self.combined_views_list_widget: QListWidget = QListWidget()
        self.row_properties_group: QGroupBox = QGroupBox("Row Properties")
        self.row_name_input: QLineEdit = QLineEdit()
        self.row_enabled_checkbox: QCheckBox = QCheckBox("Enabled")
        self.row_sort_selector: QComboBox = QComboBox()
        self.row_filter_selector: QComboBox = QComboBox()
        self.row_max_items_spinbox: QSpinBox = QSpinBox()
        self.row_libraries_container: QScrollArea = QScrollArea()
        self.row_libraries_layout: QVBoxLayout = QVBoxLayout()

    def _create_header_with_info(self, text: str, info_text: str) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        header = QLabel(f"<b>{text}</b>")
        header.setStyleSheet("font-size: 14px;")
        layout.addWidget(header)

        info_btn = QPushButton("?")
        info_btn.setFixedSize(20, 20)
        info_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        info_btn.setToolTip("Click for details on how to get these credentials")
        info_btn.setFlat(True)
        info_btn.setStyleSheet(
            """
            QPushButton {
                color: #3498db;
                font-weight: bold;
                font-size: 16px;
                border: none;
                background: none;
                padding: 0;
            }
            QPushButton:hover {
                text-decoration: underline;
                color: #2980b9;
            }
        """
        )
        info_btn.clicked.connect(
            lambda: QMessageBox.information(self, f"About {text}", info_text)
        )
        layout.addWidget(info_btn)
        layout.addStretch()

        return container

    def _setup_ui(self) -> None:
        main_layout: QVBoxLayout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 20, 20, 20)
        main_layout.setSpacing(15)

        tab_container: QTabWidget = QTabWidget()

        # Connectivity Configuration Pane
        connectivity_tab: QWidget = self._build_connectivity_tab()

        # Library Management Pane
        management_tab: QWidget = self._build_management_tab()

        # Libraries Management Pane
        local_libraries_tab: QWidget = self._build_libraries_tab()

        # Dedicated Remote Sources Management Pane
        remote_libraries_tab: QWidget = self._build_remote_libraries_tab()

        # Combined View Setup Pane
        combined_tab: QWidget = self._build_combined_view_tab()

        # Video Player Settings Pane
        player_tab: QWidget = self._build_player_tab()

        # Advanced Settings Pane
        advanced_tab: QWidget = self._build_advanced_tab()

        # Running Logs Tab
        logs_tab: QWidget = self._build_logs_tab()

        # Add tabs in the requested order
        tab_container.addTab(management_tab, "Library Management")
        tab_container.addTab(local_libraries_tab, "Libraries")
        tab_container.addTab(remote_libraries_tab, "Remote Sources")
        tab_container.addTab(combined_tab, "Combined View")
        tab_container.addTab(player_tab, "Video Player")
        tab_container.addTab(connectivity_tab, "Remote API's")
        tab_container.addTab(advanced_tab, "Advanced")
        tab_container.addTab(logs_tab, "Logs")

        main_layout.addWidget(tab_container)

        # Dialog Standard Action Buttons
        buttons_layout: QHBoxLayout = QHBoxLayout()
        buttons_layout.addStretch()

        cancel_button: QPushButton = QPushButton("Discard")
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addWidget(cancel_button)

        save_button: QPushButton = QPushButton("Save Settings")
        save_button.setObjectName("accentButton")
        save_button.clicked.connect(self.save_config)
        buttons_layout.addWidget(save_button)

        main_layout.addLayout(buttons_layout)

    def _build_connectivity_tab(self) -> QWidget:
        connectivity_tab: QWidget = QWidget()
        connectivity_layout: QGridLayout = QGridLayout(connectivity_tab)
        connectivity_layout.setSpacing(12)
        connectivity_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Jellyfin Section
        jelly_header = self._create_header_with_info(
            "Jellyfin Server",
            "Jellyfin credentials allow Lan Streamer to sync your watch history.\n\n"
            "- Server URL: The address of your Jellyfin server (e.g. http://192.168.1.50:8096)\n"
            "- API Token: Create this in Jellyfin Dashboard -> Dashboard -> API Keys.",
        )
        connectivity_layout.addWidget(jelly_header, 0, 0, 1, 2)
        connectivity_layout.addWidget(QLabel("Server URL:"), 1, 0)
        connectivity_layout.addWidget(self.jellyfin_url_input, 1, 1)
        connectivity_layout.addWidget(QLabel("API Token:"), 2, 0)
        self.jellyfin_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        connectivity_layout.addWidget(self.jellyfin_key_input, 2, 1)
        connectivity_layout.addWidget(self.sync_history_on_start_checkbox, 3, 0, 1, 2)

        # TMDB Section
        tmdb_header = self._create_header_with_info(
            "The Movie Database (TMDB)",
            "TMDB is used to fetch posters, descriptions, and episode metadata.\n\n"
            "- API Key: Create a free key at https://www.themoviedb.org/settings/api",
        )
        connectivity_layout.addWidget(tmdb_header, 4, 0, 1, 2)
        connectivity_layout.addWidget(QLabel("API Key:"), 5, 0)
        self.tmdb_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        connectivity_layout.addWidget(self.tmdb_key_input, 5, 1)

        # OpenSubtitles Section
        osub_header = self._create_header_with_info(
            "OpenSubtitles.com",
            "Allows searching and downloading subtitles directly.\n\n"
            "- Username/Password: Your personal OpenSubtitles.com account.\n"
            "- API Key: MANDATORY for the app to connect. Create a free 'Consumer Key' "
            "at https://www.opensubtitles.com/en/consumers",
        )
        connectivity_layout.addWidget(osub_header, 6, 0, 1, 2)
        connectivity_layout.addWidget(QLabel("Username:"), 7, 0)
        connectivity_layout.addWidget(self.opensubtitles_username_input, 7, 1)
        connectivity_layout.addWidget(QLabel("Password:"), 8, 0)
        self.opensubtitles_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        connectivity_layout.addWidget(self.opensubtitles_password_input, 8, 1)
        connectivity_layout.addWidget(QLabel("API Key:"), 9, 0)
        self.opensubtitles_api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        connectivity_layout.addWidget(self.opensubtitles_api_key_input, 9, 1)

        # MyAnimeList Section
        mal_header = self._create_header_with_info(
            "MyAnimeList",
            "MyAnimeList integration allows Lan Streamer to push your watch history.\n\n"
            "To get a Client ID and Client Secret, register an application on MyAnimeList at:\n"
            "https://myanimelist.net/apiconfig/create\n\n"
            "Important: Configure the Redirect URI on MyAnimeList to exactly:\n"
            "http://localhost/\n"
            "(with a trailing slash - omitting the slash will cause a login redirect loop on MyAnimeList).",
        )
        connectivity_layout.addWidget(mal_header, 10, 0, 1, 2)
        connectivity_layout.addWidget(QLabel("Client ID:"), 11, 0)
        self.myanimelist_client_id_input: QLineEdit = QLineEdit()
        connectivity_layout.addWidget(self.myanimelist_client_id_input, 11, 1)

        connectivity_layout.addWidget(QLabel("Client Secret:"), 12, 0)
        self.myanimelist_client_secret_input: QLineEdit = QLineEdit()
        self.myanimelist_client_secret_input.setEchoMode(QLineEdit.EchoMode.Password)
        connectivity_layout.addWidget(self.myanimelist_client_secret_input, 12, 1)

        mal_buttons_layout = QHBoxLayout()
        self.myanimelist_status_label = QLabel("Status: Not connected")
        self.myanimelist_status_label.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        self.myanimelist_status_label.setStyleSheet("color: #e53935;")
        mal_buttons_layout.addWidget(self.myanimelist_status_label)

        self.myanimelist_link_button = QPushButton("Link MAL Account...")
        self.myanimelist_link_button.clicked.connect(self.link_myanimelist_account)
        mal_buttons_layout.addWidget(self.myanimelist_link_button)

        self.myanimelist_unlink_button = QPushButton("Remove MAL Connection")
        self.myanimelist_unlink_button.clicked.connect(self.unlink_myanimelist_account)
        self.myanimelist_unlink_button.setVisible(False)
        mal_buttons_layout.addWidget(self.myanimelist_unlink_button)

        connectivity_layout.addLayout(mal_buttons_layout, 13, 0, 1, 2)

        connectivity_layout.setRowStretch(14, 1)
        return connectivity_tab

    @staticmethod
    def _create_setting_description_label(text: str) -> QLabel:
        description_label = QLabel(text)
        description_label.setWordWrap(True)
        description_label.setStyleSheet(
            "font-size: 11px; color: #94a3b8; border: none; padding-left: 20px; padding-bottom: 4px;"
        )
        return description_label

    def _build_player_tab(self) -> QWidget:
        scroll_area: QScrollArea = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        player_tab: QWidget = QWidget()
        player_layout: QVBoxLayout = QVBoxLayout(player_tab)
        player_layout.setSpacing(10)

        player_layout.addWidget(self.use_embedded_checkbox)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Enable for integrated playback, overlays, and resume tracking inside the app. "
                "Disable to launch standalone VLC if 4K/HDR playback stutters in the embedded window "
                "(notably on macOS)."
            )
        )

        player_layout.addWidget(self.enable_caching_checkbox)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Enable when streaming high-bitrate 4K files over Wi-Fi or slow NAS/SMB mounts to "
                "eliminate network stalls. Disable for fast local drives or Gigabit Ethernet to start "
                "playback immediately."
            )
        )

        player_layout.addWidget(self.enable_hw_accel_checkbox)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Enable (recommended) to offload 4K/HEVC decoding to your GPU. Disable only if "
                "hardware decoding causes visual artifacts, green frames, or crashes."
            )
        )

        player_layout.addWidget(self.enable_next_episode_popup_checkbox)

        threshold_layout: QHBoxLayout = QHBoxLayout()
        threshold_layout.addWidget(QLabel("Watched Threshold (% of video length):"))
        self.watched_threshold_input.setFixedWidth(80)
        threshold_layout.addWidget(self.watched_threshold_input)
        threshold_layout.addStretch()
        player_layout.addLayout(threshold_layout)

        cache_size_layout: QHBoxLayout = QHBoxLayout()
        cache_size_layout.addWidget(QLabel("Max Local File Cache Size (GB):"))
        self.max_cache_size_input.setFixedWidth(80)
        cache_size_layout.addWidget(self.max_cache_size_input)
        cache_size_layout.addStretch()
        player_layout.addLayout(cache_size_layout)

        vlc_buffer_layout: QHBoxLayout = QHBoxLayout()
        vlc_buffer_layout.addWidget(QLabel("VLC Buffer Size (ms):"))
        self.vlc_buffer_input.setFixedWidth(80)
        vlc_buffer_layout.addWidget(self.vlc_buffer_input)
        vlc_buffer_layout.addStretch()
        player_layout.addLayout(vlc_buffer_layout)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Increase (e.g. 5000-10000 ms) for high-bitrate 4K streams over a network share. "
                "Keep lower (1000-3000 ms) on local disks for faster seeking."
            )
        )

        self._build_vlc_performance_section(player_layout)

        self.fullscreen_control_bar_position_selector.addItems(
            ["Bottom", "Top", "Left", "Right"]
        )
        position_layout: QHBoxLayout = QHBoxLayout()
        position_layout.addWidget(QLabel("Fullscreen Control Bar Position:"))
        self.fullscreen_control_bar_position_selector.setFixedWidth(120)
        position_layout.addWidget(self.fullscreen_control_bar_position_selector)
        position_layout.addStretch()
        player_layout.addLayout(position_layout)

        self.subtitle_position_selector.addItems(["Bottom", "Top"])
        subtitle_position_layout: QHBoxLayout = QHBoxLayout()
        subtitle_position_layout.addWidget(QLabel("Subtitle Position:"))
        self.subtitle_position_selector.setFixedWidth(120)
        subtitle_position_layout.addWidget(self.subtitle_position_selector)
        subtitle_position_layout.addStretch()
        player_layout.addLayout(subtitle_position_layout)

        self.default_aspect_mode_selector.addItem("Fit (Original / Letterbox)", "fit")
        self.default_aspect_mode_selector.addItem(
            "Fill Screen (Crop to Fit / Zoom)", "fill"
        )
        self.default_aspect_mode_selector.addItem("Stretch to Fit", "stretch")
        self.default_aspect_mode_selector.addItem("16:9 (Widescreen)", "16:9")
        self.default_aspect_mode_selector.addItem("21:9 (Ultrawide)", "21:9")
        self.default_aspect_mode_selector.addItem("4:3 (Standard)", "4:3")
        self.default_aspect_mode_selector.addItem("16:10", "16:10")
        self.default_aspect_mode_selector.addItem("2.35:1 (Cinemascope)", "2.35:1")

        aspect_mode_layout: QHBoxLayout = QHBoxLayout()
        aspect_mode_layout.addWidget(QLabel("Default Aspect Ratio / Zoom:"))
        self.default_aspect_mode_selector.setFixedWidth(240)
        aspect_mode_layout.addWidget(self.default_aspect_mode_selector)
        aspect_mode_layout.addStretch()
        player_layout.addLayout(aspect_mode_layout)

        player_layout.addStretch()
        scroll_area.setWidget(player_tab)
        return scroll_area

    def _build_vlc_performance_section(self, player_layout: QVBoxLayout) -> None:
        """Build VLC decoding/filtering controls and their usage explanations."""
        self.vlc_deinterlace_selector.clear()
        self.vlc_deinterlace_selector.addItem(
            "Off (Recommended for 4K / Progressive)", "off"
        )
        self.vlc_deinterlace_selector.addItem("Auto (Interlaced Streams Only)", "auto")
        self.vlc_deinterlace_selector.addItem("Always On (Yadif Software Filter)", "on")
        deinterlace_layout: QHBoxLayout = QHBoxLayout()
        deinterlace_layout.addWidget(QLabel("Deinterlacing Mode:"))
        self.vlc_deinterlace_selector.setFixedWidth(280)
        deinterlace_layout.addWidget(self.vlc_deinterlace_selector)
        deinterlace_layout.addStretch()
        player_layout.addLayout(deinterlace_layout)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Keep Off for 4K UHD and modern progressive video - forcing Yadif runs a heavy CPU "
                "filter that can cause 4K frame drops even with hardware acceleration enabled. "
                "Use Auto or Always On only for interlaced DVDs, TV broadcasts, or 1080i captures "
                "showing horizontal combing artifacts."
            )
        )

        self.vlc_swscale_selector.clear()
        self.vlc_swscale_selector.addItem(
            "Fast Bilinear (Low CPU - Recommended for 4K)", "fast_bilinear"
        )
        self.vlc_swscale_selector.addItem("Bilinear (Balanced)", "bilinear")
        self.vlc_swscale_selector.addItem("Lanczos (High Quality, High CPU)", "lanczos")
        swscale_layout: QHBoxLayout = QHBoxLayout()
        swscale_layout.addWidget(QLabel("Software Scaling Quality:"))
        self.vlc_swscale_selector.setFixedWidth(280)
        swscale_layout.addWidget(self.vlc_swscale_selector)
        swscale_layout.addStretch()
        player_layout.addLayout(swscale_layout)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Controls CPU scaling when VLC resizes video in software. Use Fast Bilinear to "
                "avoid 4K stutter when downscaling or using high-DPI displays; choose Lanczos only "
                "for lower-resolution (480p/720p) video where extra sharpness is desired."
            )
        )

        self.vlc_skip_loop_filter_selector.clear()
        self.vlc_skip_loop_filter_selector.addItem("None - Full Quality (Default)", 0)
        self.vlc_skip_loop_filter_selector.addItem("Skip Non-Reference Frames", 1)
        self.vlc_skip_loop_filter_selector.addItem("Skip Bidirectional Frames", 2)
        self.vlc_skip_loop_filter_selector.addItem("Skip Non-Key Frames", 3)
        self.vlc_skip_loop_filter_selector.addItem(
            "Skip All Frames (Fastest / Lowest Quality)", 4
        )
        loop_filter_layout: QHBoxLayout = QHBoxLayout()
        loop_filter_layout.addWidget(QLabel("Deblocking Loop Filter Skip:"))
        self.vlc_skip_loop_filter_selector.setFixedWidth(280)
        loop_filter_layout.addWidget(self.vlc_skip_loop_filter_selector)
        loop_filter_layout.addStretch()
        player_layout.addLayout(loop_filter_layout)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Keep at None for full H.264/HEVC image quality. Enable frame skipping only if "
                "software decoding still stutters on high-bitrate 4K files without hardware "
                "acceleration (trades slight blocking artifacts for smoother playback)."
            )
        )

        extra_args_layout: QHBoxLayout = QHBoxLayout()
        extra_args_layout.addWidget(QLabel("Extra VLC Arguments:"))
        self.vlc_extra_args_input.setPlaceholderText(
            "e.g. --drop-late-frames --skip-frames"
        )
        extra_args_layout.addWidget(self.vlc_extra_args_input)
        player_layout.addLayout(extra_args_layout)
        player_layout.addWidget(
            self._create_setting_description_label(
                "Optional space-separated VLC CLI flags appended at player startup. Leave empty "
                "unless troubleshooting specific VLC output or decoding issues."
            )
        )

    def _load_config(self) -> None:
        self.jellyfin_url_input.setText(config.jellyfin_url)
        self.jellyfin_key_input.setText(config.jellyfin_api_key)
        self.sync_history_on_start_checkbox.setChecked(config.sync_history_on_start)
        self.check_updates_startup_checkbox.setChecked(
            config.check_for_updates_on_startup
        )
        channel_index = self.update_release_channel_selector.findText(
            "Release Candidates"
            if config.update_release_channel == "rc"
            else "Main Releases"
        )
        if channel_index >= 0:
            self.update_release_channel_selector.setCurrentIndex(channel_index)
        self.tmdb_key_input.setText(config.tmdb_api_key)
        self.opensubtitles_username_input.setText(config.opensubtitles_username)
        self.opensubtitles_password_input.setText(config.opensubtitles_password)
        self.opensubtitles_api_key_input.setText(config.opensubtitles_api_key)
        self.myanimelist_client_id_input.setText(config.myanimelist_client_id)
        self.myanimelist_client_secret_input.setText(config.myanimelist_client_secret)
        self._update_mal_status_ui()

        self.use_embedded_checkbox.setChecked(config.use_embedded_player)
        self.enable_caching_checkbox.setChecked(config.enable_caching)
        self.enable_hw_accel_checkbox.setChecked(config.enable_hw_accel)
        self.enable_next_episode_popup_checkbox.setChecked(
            config.enable_next_episode_popup
        )
        self.watched_threshold_input.setText(str(int(config.watched_threshold * 100)))
        self.max_cache_size_input.setText(str(config.max_cache_size_gb))
        self.vlc_buffer_input.setText(str(config.vlc_buffer_ms))
        deinterlace_index = self.vlc_deinterlace_selector.findData(
            getattr(config, "vlc_deinterlace_mode", "off")
        )
        if deinterlace_index >= 0:
            self.vlc_deinterlace_selector.setCurrentIndex(deinterlace_index)
        swscale_index = self.vlc_swscale_selector.findData(
            getattr(config, "vlc_swscale_mode", "fast_bilinear")
        )
        if swscale_index >= 0:
            self.vlc_swscale_selector.setCurrentIndex(swscale_index)
        skip_loop_index = self.vlc_skip_loop_filter_selector.findData(
            int(getattr(config, "vlc_skip_loop_filter", 0))
        )
        if skip_loop_index >= 0:
            self.vlc_skip_loop_filter_selector.setCurrentIndex(skip_loop_index)
        extra_args = getattr(config, "vlc_extra_args", [])
        if isinstance(extra_args, list):
            self.vlc_extra_args_input.setText(
                shlex.join(str(arg) for arg in extra_args)
            )
        else:
            self.vlc_extra_args_input.setText(str(extra_args or ""))
        self.fullscreen_control_bar_position_selector.setCurrentText(
            config.fullscreen_control_bar_position
        )
        self.subtitle_position_selector.setCurrentText(config.subtitle_position)
        aspect_mode_index = self.default_aspect_mode_selector.findData(
            getattr(config, "default_video_aspect_mode", "fit")
        )
        if aspect_mode_index >= 0:
            self.default_aspect_mode_selector.setCurrentIndex(aspect_mode_index)

        self.db_path_input.setText(config.database_path)
        self.log_dir_input.setText(config.log_directory)
        self.log_retention_input.setText(str(config.max_log_retention_days))
        self.log_saving_mode_selector.setCurrentText(
            "Divided Service Logs"
            if config.divide_logs_by_service
            else "Single Global File"
        )
        self.log_level_selector.setCurrentText(config.log_level.upper())

        self.backup_directory_input.setText(config.backup_directory)
        self.config_backup_frequency_input.setText(str(config.config_backup_frequency))
        self.database_backup_frequency_input.setText(
            str(config.database_backup_frequency)
        )
        self.config_backup_retention_input.setText(str(config.config_backup_retention))
        self.database_backup_retention_input.setText(
            str(config.database_backup_retention)
        )

        self.auto_scan_checkbox.setChecked(config.auto_scan_enabled)
        self.scan_interval_spinbox.setValue(config.scan_interval_hours)
        self.scan_concurrency_spinbox.setValue(
            getattr(config, "scan_concurrency", 4) or 4
        )

        self.staged_libraries = {}
        for library_name, library_config in config.libraries.items():
            staged_entry: dict[str, Any] = {
                "type": library_config.get("type", "tv"),
                "management_type": library_config.get("management_type", "local"),
                "paths": list(library_config.get("paths", [])),
                "archive_paths": list(library_config.get("archive_paths", [])),
                "show_future_episodes": library_config.get(
                    "show_future_episodes", True
                ),
                "group_collections_inline": bool(
                    library_config.get("group_collections_inline", False)
                ),
                "agent_url": library_config.get("agent_url", ""),
                "remote_library_id": library_config.get("remote_library_id", ""),
                "remote_root_path": library_config.get("remote_root_path", ""),
                "remote_root_paths": list(library_config.get("remote_root_paths", [])),
                "mount_mappings": dict(library_config.get("mount_mappings", {})),
            }
            if library_config.get("sources"):
                staged_entry["sources"] = [
                    dict(source_dict) for source_dict in library_config["sources"]
                ]
            self.staged_libraries[library_name] = staged_entry
        self.staged_scan_agents = copy.deepcopy(getattr(config, "scan_agents", {}))
        self.mount_discovery_max_depth_input.setValue(
            int(getattr(config, "mount_discovery_max_depth", 5))
        )
        self._populate_remote_agents_tree()
        self._refresh_scan_agent_selectors()
        self._refresh_library_selector()

        self.enable_combined_view_checkbox.setChecked(config.enable_combined_view)
        self.staged_combined_views = [dict(row) for row in config.combined_views]
        self._refresh_combined_views_list()

        # Populate initial logs from the buffer
        from lan_streamer.system.logging_handler import qt_log_handler

        self.all_log_records = list(qt_log_handler.buffer)
        self._refresh_log_display()

        # Connect live log signals
        qt_log_handler.emitter.log_emitted.connect(self._on_log_emitted)
        self._logging_connected = True

    def _save_player_config(self) -> None:
        """Persist Player tab widgets into the global config object."""
        config.use_embedded_player = self.use_embedded_checkbox.isChecked()
        config.enable_caching = self.enable_caching_checkbox.isChecked()
        config.enable_hw_accel = self.enable_hw_accel_checkbox.isChecked()
        config.enable_next_episode_popup = (
            self.enable_next_episode_popup_checkbox.isChecked()
        )
        try:
            parsed_threshold = float(self.watched_threshold_input.text().strip())
            if parsed_threshold > 1.0:
                config.watched_threshold = parsed_threshold / 100.0
            else:
                config.watched_threshold = parsed_threshold
        except ValueError:
            pass

        with contextlib.suppress(ValueError):
            config.max_cache_size_gb = float(self.max_cache_size_input.text().strip())

        with contextlib.suppress(ValueError):
            config.vlc_buffer_ms = int(self.vlc_buffer_input.text().strip())
        config.vlc_deinterlace_mode = str(
            self.vlc_deinterlace_selector.currentData() or "off"
        )
        config.vlc_swscale_mode = str(
            self.vlc_swscale_selector.currentData() or "fast_bilinear"
        )
        skip_loop_data = self.vlc_skip_loop_filter_selector.currentData()
        config.vlc_skip_loop_filter = (
            int(skip_loop_data) if skip_loop_data is not None else 0
        )
        raw_extra_args = self.vlc_extra_args_input.text().strip()
        if raw_extra_args:
            try:
                config.vlc_extra_args = shlex.split(raw_extra_args)
            except ValueError:
                config.vlc_extra_args = raw_extra_args.split()
        else:
            config.vlc_extra_args = []
        config.fullscreen_control_bar_position = (
            self.fullscreen_control_bar_position_selector.currentText()
        )
        config.subtitle_position = self.subtitle_position_selector.currentText()
        config.default_video_aspect_mode = (
            self.default_aspect_mode_selector.currentData() or "fit"
        )

    @Slot()
    def save_config(self) -> None:
        logger.info(
            "SettingsDialog save_config called to persist configuration settings"
        )
        db_freq = 0
        db_ret = 0
        with contextlib.suppress(ValueError):
            db_freq = int(self.database_backup_frequency_input.text().strip())
        with contextlib.suppress(ValueError):
            db_ret = int(self.database_backup_retention_input.text().strip())

        cfg_freq = 0
        cfg_ret = 0
        with contextlib.suppress(ValueError):
            cfg_freq = int(self.config_backup_frequency_input.text().strip())
        with contextlib.suppress(ValueError):
            cfg_ret = int(self.config_backup_retention_input.text().strip())

        warnings: list[str] = []
        if db_freq > 0 and db_ret < db_freq:
            warnings.append(
                f"- Database Backup Retention ({db_ret} days) is less than its backup frequency ({db_freq} days)."
            )
        if cfg_freq > 0 and cfg_ret < cfg_freq:
            warnings.append(
                f"- Config Backup Retention ({cfg_ret} days) is less than its backup frequency ({cfg_freq} days)."
            )

        if warnings:
            warning_text = (
                "The following backup settings have retention times less than their backup frequencies:\n\n"
                + "\n".join(warnings)
                + "\n\nThis may result in backup files being cleaned up before a new backup is created.\n\nDo you want to save these settings anyway?"
            )
            confirm = QMessageBox.question(
                self,
                "Backup Retention Warning",
                warning_text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirm == QMessageBox.StandardButton.No:
                return

        config.jellyfin_url = self.jellyfin_url_input.text().strip()
        config.jellyfin_api_key = self.jellyfin_key_input.text().strip()
        config.tmdb_api_key = self.tmdb_key_input.text().strip()
        config.opensubtitles_username = self.opensubtitles_username_input.text().strip()
        config.opensubtitles_password = self.opensubtitles_password_input.text().strip()
        config.opensubtitles_api_key = self.opensubtitles_api_key_input.text().strip()
        config.myanimelist_client_id = self.myanimelist_client_id_input.text().strip()
        config.myanimelist_client_secret = (
            self.myanimelist_client_secret_input.text().strip()
        )
        config.sync_history_on_start = self.sync_history_on_start_checkbox.isChecked()
        config.check_for_updates_on_startup = (
            self.check_updates_startup_checkbox.isChecked()
        )
        config.update_release_channel = (
            "rc"
            if self.update_release_channel_selector.currentText()
            == "Release Candidates"
            else "stable"
        )

        self._save_player_config()

        if self.db_path_input.text().strip():
            config.database_path = self.db_path_input.text().strip()
        if self.log_dir_input.text().strip():
            config.log_directory = self.log_dir_input.text().strip()

        config.log_level = self.log_level_selector.currentText()
        with contextlib.suppress(ValueError):
            config.max_log_retention_days = int(self.log_retention_input.text().strip())

        config.divide_logs_by_service = (
            self.log_saving_mode_selector.currentText() == "Divided Service Logs"
        )

        if self.backup_directory_input.text().strip():
            config.backup_directory = self.backup_directory_input.text().strip()

        with contextlib.suppress(ValueError):
            config.config_backup_frequency = int(
                self.config_backup_frequency_input.text().strip()
            )

        with contextlib.suppress(ValueError):
            config.database_backup_frequency = int(
                self.database_backup_frequency_input.text().strip()
            )

        with contextlib.suppress(ValueError):
            config.config_backup_retention = int(
                self.config_backup_retention_input.text().strip()
            )

        with contextlib.suppress(ValueError):
            config.database_backup_retention = int(
                self.database_backup_retention_input.text().strip()
            )

        config.auto_scan_enabled = self.auto_scan_checkbox.isChecked()
        config.scan_interval_hours = self.scan_interval_spinbox.value()
        config.scan_concurrency = self.scan_concurrency_spinbox.value()

        normalized_libraries, _ = split_multi_root_libraries(self.staged_libraries)
        config.libraries = normalized_libraries
        self._apply_staged_remote_agent_libraries()
        config.enable_combined_view = self.enable_combined_view_checkbox.isChecked()
        config.combined_views = self.staged_combined_views
        config.save()  # Persist startup-critical keys to config file
        config.save_to_db()  # Persist all DB-backed keys to database

        for old_library_name, new_library_name in self.renamed_libraries.items():
            if old_library_name != new_library_name:
                try:
                    from lan_streamer.db.library import rename_library_records

                    rename_library_records(old_library_name, new_library_name)
                except Exception:
                    logger.exception(
                        "Failed to rename library records from '%s' to '%s'",
                        old_library_name,
                        new_library_name,
                    )

        for deleted_library_name in self.deleted_libraries:
            try:
                from lan_streamer.db.library import delete_library_records

                delete_library_records(deleted_library_name)
            except Exception:
                logger.exception(
                    "Failed to delete library records for '%s'",
                    deleted_library_name,
                )

        # Restart the scheduled scan service with the new settings
        if self.controller is not None:
            self.controller.scheduled_scan_service.stop()
            self.controller.scheduled_scan_service.interval_seconds = (
                float(config.scan_interval_hours) * 3600.0
            )
            if config.auto_scan_enabled:
                self.controller.start_scheduled_scans()
            self.controller.start_agent_event_listeners()

        from lan_streamer.system.logging_handler import set_application_log_level

        set_application_log_level(config.log_level)
        self.accept()

    @Slot()
    def link_myanimelist_account(self) -> None:

        from lan_streamer.ui_views.proxy import myanimelist_client

        client_id = self.myanimelist_client_id_input.text().strip()
        client_secret = self.myanimelist_client_secret_input.text().strip()
        if not client_id:
            QMessageBox.warning(
                self, "MyAnimeList Configuration", "Please enter a Client ID."
            )
            return

        config.myanimelist_client_id = client_id
        config.myanimelist_client_secret = client_secret
        config.save_to_db()

        import secrets
        import string

        chars = string.ascii_letters + string.digits
        code_verifier = "".join(secrets.choice(chars) for _ in range(128))

        auth_url = myanimelist_client.generate_auth_url(code_verifier)

        import webbrowser

        webbrowser.open(auth_url)

        text, ok = QInputDialog.getText(
            self,
            "Link MyAnimeList Account",
            "An authorization page has been opened in your browser.\n\n"
            "1. Sign in to MyAnimeList and click 'Allow' to authorize the app.\n"
            "2. The browser will then redirect to a blank page starting with 'http://localhost/?code=...'.\n"
            "   (Make sure your App Redirect URL in MyAnimeList is exactly 'http://localhost/')\n"
            "3. Copy that final redirected URL from your browser's address bar and paste it below:\n\n"
            "(Do NOT copy the initial MyAnimeList sign-in page URL)",
        )
        if not ok or not text.strip():
            return

        from urllib.parse import parse_qs, urlparse

        if (
            "myanimelist.net/v1/oauth2/authorize" in text
            or "response_type=code" in text
        ):
            QMessageBox.warning(
                self,
                "Link MyAnimeList Account",
                "It looks like you copied the initial authorization URL by mistake.\n\n"
                "You must sign in and approve the application in the browser first, "
                "then copy the final redirect URL (starting with http://localhost/?code=...) "
                "and paste it here.",
            )
            return

        query = urlparse(text).query
        params = parse_qs(query)
        code_list = params.get("code")
        code = code_list[0].strip() if code_list else text.strip()

        if not code or code.startswith("http"):
            QMessageBox.warning(
                self,
                "Link MyAnimeList Account",
                "Could not find authorization code in the provided URL/text.\n\n"
                "Make sure you copy the final redirect URL starting with 'http://localhost/?code=' after authorizing.",
            )
            return

        success, msg = myanimelist_client.exchange_auth_code(code, code_verifier)
        if success:
            QMessageBox.information(self, "Link MyAnimeList Account", msg)
        else:
            QMessageBox.critical(self, "Link MyAnimeList Account", msg)

        self._update_mal_status_ui()

    @Slot()
    def unlink_myanimelist_account(self) -> None:
        from lan_streamer.ui_views.proxy import myanimelist_client

        confirm = QMessageBox.question(
            self,
            "Remove MyAnimeList Connection",
            "Are you sure you want to disconnect MyAnimeList? This will clear your authentication credentials.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            myanimelist_client.remove_connection()
            self._update_mal_status_ui()

    def _update_mal_status_ui(self) -> None:
        from lan_streamer.ui_views.proxy import myanimelist_client

        if myanimelist_client.is_authenticated():
            self.myanimelist_status_label.setText("Status: Connected")
            self.myanimelist_status_label.setStyleSheet("color: #4caf50;")
            self.myanimelist_unlink_button.setVisible(True)
        else:
            self.myanimelist_status_label.setText("Status: Not connected")
            self.myanimelist_status_label.setStyleSheet("color: #e53935;")
            self.myanimelist_unlink_button.setVisible(False)

    @Slot(int)
    def _disconnect_signals(self) -> None:
        """Disconnect all controller and log signals to prevent use-after-free."""
        if self.controller is not None:
            with contextlib.suppress(Exception):
                self.controller.global_progress_updated.disconnect(
                    self._on_global_progress
                )
            with contextlib.suppress(Exception):
                self.controller.detail_progress_updated.disconnect(
                    self._on_detail_progress
                )
            with contextlib.suppress(Exception):
                self.controller.scan_completed.disconnect(self._on_scan_completed)
        if getattr(self, "_logging_connected", False):
            try:
                from lan_streamer.system.logging_handler import qt_log_handler

                qt_log_handler.emitter.log_emitted.disconnect(self._on_log_emitted)
            except RuntimeError, ImportError, SystemError:
                pass
            self._logging_connected = False
        if self._probe_worker is not None:
            with contextlib.suppress(Exception):
                self._probe_worker.requestInterruption()
                self._probe_worker.quit()
                self._probe_worker.wait(1000)
                self._probe_worker.deleteLater()
            self._probe_worker = None
        for worker in list(self._refresh_agent_workers):
            with contextlib.suppress(Exception):
                worker.requestInterruption()
                worker.quit()
                worker.wait(1000)
                worker.deleteLater()
        self._refresh_agent_workers.clear()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._disconnect_signals()
        super().closeEvent(event)

    def accept(self) -> None:
        self._disconnect_signals()
        super().accept()

    def reject(self) -> None:
        self._disconnect_signals()
        super().reject()

    @staticmethod
    def _settings_module() -> Any:
        import sys

        return sys.modules[__name__]
