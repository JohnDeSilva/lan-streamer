"""Advanced, Management, Updates, and Logs tabs for SettingsDialog."""

from __future__ import annotations

import html
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer, Slot
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lan_streamer import __version__

if TYPE_CHECKING:
    from lan_streamer.ui_views.dialogs.settings_types import SettingsMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)


class SettingsSystemTabMixin(_Base):
    """Mixin for Advanced, Management, Updates, and Logs settings tabs."""

    def _build_advanced_tab(self) -> QWidget:
        advanced_tab: QWidget = QWidget()
        advanced_layout: QVBoxLayout = QVBoxLayout(advanced_tab)
        advanced_layout.setSpacing(15)
        advanced_layout.setContentsMargins(10, 10, 10, 10)

        advanced_layout.addWidget(self._build_database_group())
        advanced_layout.addWidget(self._build_log_group())
        advanced_layout.addWidget(self._build_config_group())
        advanced_layout.addWidget(self._build_updates_group())
        advanced_layout.addStretch()
        return advanced_tab

    def _build_database_group(self) -> QFrame:
        db_frame: QFrame = QFrame()
        db_frame.setObjectName("dbGroupFrame")
        db_frame.setStyleSheet(
            "QFrame#dbGroupFrame { background-color: #222222; border: 1px solid #333333; border-radius: 8px; }"
        )
        db_group_layout: QGridLayout = QGridLayout(db_frame)
        db_group_layout.setContentsMargins(15, 15, 15, 15)
        db_group_layout.setSpacing(10)
        db_group_layout.setColumnStretch(1, 1)

        db_title: QLabel = QLabel("Database Settings")
        db_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #2a82da;")
        db_group_layout.addWidget(db_title, 0, 0, 1, 3)

        db_path_label: QLabel = QLabel("Database File Path:")
        db_group_layout.addWidget(db_path_label, 1, 0)
        db_group_layout.addWidget(self.db_path_input, 1, 1)
        browse_db_button: QPushButton = QPushButton("Browse File...")
        browse_db_button.clicked.connect(self.browse_database_path)
        db_group_layout.addWidget(browse_db_button, 1, 2)

        db_freq_label: QLabel = QLabel("Database Backup Freq (Days):")
        db_group_layout.addWidget(db_freq_label, 2, 0)
        self.database_backup_frequency_input.setToolTip(
            "Setting this to 0 backs up every time the application starts"
        )
        db_group_layout.addWidget(self.database_backup_frequency_input, 2, 1)

        db_ret_label: QLabel = QLabel("Database Backup Retention (Days):")
        db_group_layout.addWidget(db_ret_label, 3, 0)
        db_group_layout.addWidget(self.database_backup_retention_input, 3, 1)

        restore_database_button: QPushButton = QPushButton("Restore Database...")
        restore_database_button.clicked.connect(self.trigger_restore_database)
        db_group_layout.addWidget(restore_database_button, 4, 1)

        return db_frame

    def _build_log_group(self) -> QFrame:
        logs_frame: QFrame = QFrame()
        logs_frame.setObjectName("logsGroupFrame")
        logs_frame.setStyleSheet(
            "QFrame#logsGroupFrame { background-color: #222222; border: 1px solid #333333; border-radius: 8px; }"
        )
        logs_group_layout: QGridLayout = QGridLayout(logs_frame)
        logs_group_layout.setContentsMargins(15, 15, 15, 15)
        logs_group_layout.setSpacing(10)
        logs_group_layout.setColumnStretch(1, 1)

        logs_title: QLabel = QLabel("Log Settings")
        logs_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #2a82da;")
        logs_group_layout.addWidget(logs_title, 0, 0, 1, 3)

        log_dir_label: QLabel = QLabel("Logs Directory:")
        logs_group_layout.addWidget(log_dir_label, 1, 0)
        logs_group_layout.addWidget(self.log_dir_input, 1, 1)
        browse_log_button: QPushButton = QPushButton("Browse Folder...")
        browse_log_button.clicked.connect(self.browse_log_directory)
        logs_group_layout.addWidget(browse_log_button, 1, 2)

        log_level_label: QLabel = QLabel("Log Level:")
        logs_group_layout.addWidget(log_level_label, 2, 0)
        self.log_level_selector.addItems(
            ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        )
        logs_group_layout.addWidget(self.log_level_selector, 2, 1)

        log_saving_label: QLabel = QLabel("Log Saving Mode (Restart Required):")
        logs_group_layout.addWidget(log_saving_label, 3, 0)
        self.log_saving_mode_selector.addItems(
            ["Single Global File", "Divided Service Logs"]
        )
        logs_group_layout.addWidget(self.log_saving_mode_selector, 3, 1)

        log_ret_label: QLabel = QLabel("Max Log Retention Days:")
        logs_group_layout.addWidget(log_ret_label, 4, 0)
        logs_group_layout.addWidget(self.log_retention_input, 4, 1)

        return logs_frame

    def _build_config_group(self) -> QFrame:
        config_frame: QFrame = QFrame()
        config_frame.setObjectName("configGroupFrame")
        config_frame.setStyleSheet(
            "QFrame#configGroupFrame { background-color: #222222; border: 1px solid #333333; border-radius: 8px; }"
        )
        config_group_layout: QGridLayout = QGridLayout(config_frame)
        config_group_layout.setContentsMargins(15, 15, 15, 15)
        config_group_layout.setSpacing(10)
        config_group_layout.setColumnStretch(1, 1)

        config_title: QLabel = QLabel("Configuration & System Backup Settings")
        config_title.setStyleSheet(
            "font-size: 15px; font-weight: bold; color: #2a82da;"
        )
        config_group_layout.addWidget(config_title, 0, 0, 1, 3)

        backup_dir_label: QLabel = QLabel("Backup Directory:")
        config_group_layout.addWidget(backup_dir_label, 1, 0)
        config_group_layout.addWidget(self.backup_directory_input, 1, 1)
        browse_backup_button: QPushButton = QPushButton("Browse Folder...")
        browse_backup_button.clicked.connect(self.browse_backup_directory)
        config_group_layout.addWidget(browse_backup_button, 1, 2)

        config_freq_label: QLabel = QLabel("Config Backup Freq (Days):")
        config_group_layout.addWidget(config_freq_label, 2, 0)
        self.config_backup_frequency_input.setToolTip(
            "Setting this to 0 backs up every time the application starts"
        )
        config_group_layout.addWidget(self.config_backup_frequency_input, 2, 1)

        config_ret_label: QLabel = QLabel("Config Backup Retention (Days):")
        config_group_layout.addWidget(config_ret_label, 3, 0)
        config_group_layout.addWidget(self.config_backup_retention_input, 3, 1)

        restore_config_button: QPushButton = QPushButton("Restore Config...")
        restore_config_button.clicked.connect(self.trigger_restore_config)
        config_group_layout.addWidget(restore_config_button, 4, 1)

        return config_frame

    def _build_updates_group(self) -> QFrame:
        updates_frame: QFrame = QFrame()
        updates_frame.setObjectName("updatesGroupFrame")
        updates_frame.setStyleSheet(
            "QFrame#updatesGroupFrame { background-color: #222222; border: 1px solid #333333; border-radius: 8px; }"
        )
        updates_group_layout: QGridLayout = QGridLayout(updates_frame)
        updates_group_layout.setContentsMargins(15, 15, 15, 15)
        updates_group_layout.setSpacing(10)
        updates_group_layout.setColumnStretch(1, 1)

        updates_title: QLabel = QLabel("Application Updates")
        updates_title.setStyleSheet(
            "font-size: 15px; font-weight: bold; color: #2a82da;"
        )
        updates_group_layout.addWidget(updates_title, 0, 0, 1, 3)

        updates_group_layout.addWidget(self.check_updates_startup_checkbox, 1, 0, 1, 3)

        updates_channel_label: QLabel = QLabel("Update Channel:")
        updates_group_layout.addWidget(updates_channel_label, 2, 0, 1, 1)
        updates_group_layout.addWidget(self.update_release_channel_selector, 2, 1, 1, 1)

        self.check_updates_now_button: QPushButton = QPushButton(
            "Check for Updates Now"
        )
        self.check_updates_now_button.clicked.connect(self.trigger_manual_update_check)
        updates_group_layout.addWidget(self.check_updates_now_button, 3, 0, 1, 1)

        return updates_frame

    def _build_management_tab(self) -> QWidget:
        management_tab: QWidget = QWidget()
        management_layout: QVBoxLayout = QVBoxLayout(management_tab)
        management_layout.setSpacing(15)

        target_layout: QHBoxLayout = QHBoxLayout()
        target_layout.addWidget(QLabel("Target Library for Scanning:"))
        self.scan_target_library_combobox.setMinimumWidth(220)
        target_layout.addWidget(self.scan_target_library_combobox)
        target_layout.addStretch()
        management_layout.addLayout(target_layout)

        self.scan_files_button: QPushButton = QPushButton("Scan Files")
        self.scan_files_button.setStyleSheet(
            "QPushButton {"
            "    background-color: #2a82da;"
            "    color: #ffffff;"
            "    font-size: 16px;"
            "    font-weight: bold;"
            "    padding: 12px 24px;"
            "    border: none;"
            "    border-radius: 6px;"
            "}"
            "QPushButton:hover {"
            "    background-color: #3592ea;"
            "}"
            "QPushButton:pressed {"
            "    background-color: #1a62ba;"
            "}"
            "QPushButton:disabled {"
            "    background-color: #3a3a3a;"
            "    color: #888888;"
            "}"
        )
        self.scan_files_button.clicked.connect(self.trigger_full_scan_files)
        management_layout.addWidget(self.scan_files_button)

        # Individual scan passes group
        self.passes_frame: QFrame = QFrame()
        self.passes_frame.setStyleSheet(
            "QFrame { background-color: #222222; border: 1px solid #333333; border-radius: 6px; }"
        )
        passes_layout: QVBoxLayout = QVBoxLayout(self.passes_frame)
        passes_layout.setSpacing(10)

        passes_title = QLabel("Individual Scan Passes")
        passes_title.setStyleSheet(
            "font-size: 14px; font-weight: bold; color: #e2e8f0; border: none;"
        )
        passes_layout.addWidget(passes_title)

        pass1_row: QHBoxLayout = QHBoxLayout()
        self.pass1_button: QPushButton = QPushButton("File Scan")
        self.pass1_button.clicked.connect(self.trigger_pass1_scan)
        pass1_row.addWidget(self.pass1_button)
        self.force_file_scan_checkbox: QCheckBox = QCheckBox("Force re-scan")
        pass1_row.addWidget(self.force_file_scan_checkbox)
        passes_layout.addLayout(pass1_row)

        pass2_row: QHBoxLayout = QHBoxLayout()
        self.pass2_button: QPushButton = QPushButton("Metadata Resolution")
        self.pass2_button.clicked.connect(self.trigger_pass2_scan)
        pass2_row.addWidget(self.pass2_button)
        self.force_metadata_checkbox: QCheckBox = QCheckBox("Force re-fetch ")
        pass2_row.addWidget(self.force_metadata_checkbox)
        passes_layout.addLayout(pass2_row)

        pass3_row: QHBoxLayout = QHBoxLayout()
        self.pass3_button: QPushButton = QPushButton("Runtime Extraction")
        self.pass3_button.clicked.connect(self.trigger_pass3_scan)
        pass3_row.addWidget(self.pass3_button)
        self.force_runtime_checkbox: QCheckBox = QCheckBox("Force re-extract")
        pass3_row.addWidget(self.force_runtime_checkbox)
        passes_layout.addLayout(pass3_row)

        self.cleanup_button: QPushButton = QPushButton("Garbage Cleanup")
        self.cleanup_button.clicked.connect(self.trigger_garbage_cleanup)
        passes_layout.addWidget(self.cleanup_button)

        management_layout.addWidget(self.passes_frame)

        # Scheduled scanning group
        self.scheduled_scan_frame: QFrame = QFrame()
        self.scheduled_scan_frame.setStyleSheet(
            "QFrame { background-color: #222222; border: 1px solid #333333; border-radius: 6px; }"
        )
        scheduled_scan_layout: QVBoxLayout = QVBoxLayout(self.scheduled_scan_frame)
        scheduled_scan_layout.setSpacing(10)

        scheduled_scan_title = QLabel("Scheduled Background Scanning")
        scheduled_scan_title.setStyleSheet(
            "font-size: 14px; font-weight: bold; color: #e2e8f0; border: none;"
        )
        scheduled_scan_layout.addWidget(scheduled_scan_title)

        scheduled_scan_layout.addWidget(self.auto_scan_checkbox)

        interval_row: QHBoxLayout = QHBoxLayout()
        interval_row.addWidget(QLabel("Scan interval:"))
        interval_row.addWidget(self.scan_interval_spinbox)
        interval_row.addStretch()
        scheduled_scan_layout.addLayout(interval_row)

        concurrency_row: QHBoxLayout = QHBoxLayout()
        concurrency_row.addWidget(QLabel("Scanner concurrency:"))
        concurrency_row.addWidget(self.scan_concurrency_spinbox)
        concurrency_row.addStretch()
        scheduled_scan_layout.addLayout(concurrency_row)
        scheduled_scan_layout.addWidget(self.scan_concurrency_warning_label)

        management_layout.addWidget(self.scheduled_scan_frame)

        # Watch history sync buttons
        self.pull_watch_history_button: QPushButton = QPushButton("Pull Watch History")
        self.pull_watch_history_button.clicked.connect(
            self.trigger_global_jellyfin_pull
        )
        management_layout.addWidget(self.pull_watch_history_button)

        self.push_watch_history_button: QPushButton = QPushButton("Push Watch History")
        self.push_watch_history_button.clicked.connect(
            self.trigger_global_jellyfin_push
        )
        management_layout.addWidget(self.push_watch_history_button)

        management_layout.addSpacing(10)
        management_layout.addWidget(QLabel("Global Operation Progress:"))
        management_layout.addWidget(self.global_progress_bar)
        management_layout.addSpacing(4)
        self.scan_detail_label: QLabel = QLabel("Scan Detail:")
        management_layout.addWidget(self.scan_detail_label)
        management_layout.addWidget(self.scan_progress_tree)
        management_layout.addWidget(self.scan_report_display, 1)

        management_layout.addStretch()
        return management_tab

    def _build_logs_tab(self) -> QWidget:
        logs_tab: QWidget = QWidget()
        logs_layout: QVBoxLayout = QVBoxLayout(logs_tab)
        logs_layout.setSpacing(10)
        logs_layout.setContentsMargins(10, 10, 10, 10)

        # Control panel layout
        control_layout: QHBoxLayout = QHBoxLayout()
        control_layout.setSpacing(10)

        control_layout.addWidget(QLabel("Min Level:"))
        self.log_level_filter.clear()
        self.log_level_filter.addItems(
            ["All", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        )
        self.log_level_filter.setCurrentText("INFO")
        self.log_level_filter.currentTextChanged.connect(self._on_log_filter_changed)
        control_layout.addWidget(self.log_level_filter)

        control_layout.addWidget(QLabel("Filter Text:"))
        self.log_search_input.setPlaceholderText("Search logs...")
        self.log_search_input.textChanged.connect(self._on_log_filter_changed)
        control_layout.addWidget(self.log_search_input)

        self.log_autoscroll_checkbox.setText("Auto-scroll")
        self.log_autoscroll_checkbox.setChecked(True)
        control_layout.addWidget(self.log_autoscroll_checkbox)

        clear_logs_button: QPushButton = QPushButton("Clear View")
        clear_logs_button.clicked.connect(self._clear_log_view)
        control_layout.addWidget(clear_logs_button)

        copy_logs_button: QPushButton = QPushButton("Copy All")
        copy_logs_button.clicked.connect(self._copy_logs_to_clipboard)
        control_layout.addWidget(copy_logs_button)

        export_logs_button: QPushButton = QPushButton("Export Logs")
        export_logs_button.clicked.connect(self._export_logs)
        control_layout.addWidget(export_logs_button)

        logs_layout.addLayout(control_layout)

        # PlainTextEdit display configuration
        self.log_display.setReadOnly(True)
        log_font: QFont = QFont("Courier New", 10)
        log_font.setStyleHint(QFont.StyleHint.Monospace)
        self.log_display.setFont(log_font)
        self.log_display.setStyleSheet(
            """
            QPlainTextEdit {
                background-color: #121212;
                color: #dcdcdc;
                border: 1px solid #333333;
                border-radius: 6px;
                padding: 10px;
            }
            """
        )
        logs_layout.addWidget(self.log_display)
        return logs_tab

    def browse_database_path(self) -> None:
        chosen_file, _ = self._settings_module().QFileDialog.getSaveFileName(
            self,
            "Select Database File",
            self.db_path_input.text(),
            "Database Files (*.db);;All Files (*)",
        )
        if chosen_file:
            self.db_path_input.setText(chosen_file)

    @Slot()
    def browse_log_directory(self) -> None:
        chosen_dir: str = self._settings_module().QFileDialog.getExistingDirectory(
            self, "Select Log Directory", self.log_dir_input.text()
        )
        if chosen_dir:
            self.log_dir_input.setText(chosen_dir)

    def browse_backup_directory(self) -> None:
        chosen_directory: str = (
            self._settings_module().QFileDialog.getExistingDirectory(
                self, "Select Backup Directory", self.backup_directory_input.text()
            )
        )
        if chosen_directory:
            self.backup_directory_input.setText(chosen_directory)

    @Slot()
    def trigger_restore_config(self) -> None:
        chosen_file, _ = self._settings_module().QFileDialog.getOpenFileName(
            self,
            "Select Configuration Backup to Restore",
            self.backup_directory_input.text(),
            "JSON Files (*.json);;All Files (*)",
        )
        if chosen_file:
            from lan_streamer.system.backup import restore_config_backup

            success: bool = restore_config_backup(chosen_file)
            if success:
                self._settings_module().QMessageBox.information(
                    self,
                    "Restore Successful",
                    "Configuration successfully restored and reloaded.",
                )
                self._load_config()
            else:
                self._settings_module().QMessageBox.critical(
                    self,
                    "Restore Failed",
                    "Failed to restore configuration. Ensure the file is valid.",
                )

    @Slot()
    def trigger_restore_database(self) -> None:
        chosen_file, _ = self._settings_module().QFileDialog.getOpenFileName(
            self,
            "Select Database Backup to Restore",
            self.backup_directory_input.text(),
            "Database Files (*.db);;All Files (*)",
        )
        if chosen_file:
            from lan_streamer.system.backup import restore_database_backup

            success: bool = restore_database_backup(chosen_file)
            if success:
                self._settings_module().QMessageBox.information(
                    self,
                    "Restore Successful",
                    "Database successfully restored from backup.",
                )
            else:
                self._settings_module().QMessageBox.critical(
                    self,
                    "Restore Failed",
                    "Failed to restore database. Ensure the file is uncorrupted.",
                )

    @Slot(str, int, int)
    def _on_global_progress(
        self, library_name: str, completed_count: int, total_count: int
    ) -> None:
        self.global_progress_bar.setVisible(True)
        self.global_progress_bar.mark_library_done(library_name)

    @Slot(str, dict)
    def _on_detail_progress(self, event: str, payload: dict[str, Any]) -> None:
        """Routes granular scan events to the SegmentedProgressBar and ScanProgressTree."""
        library = payload.get("library", "")
        root = payload.get("root", "")
        folder = payload.get("folder", "")
        season = payload.get("season", "")
        file_path = payload.get("file", "")

        if event == "init_tree":
            tree = payload.get("tree", {})
            library_order = payload.get("library_order") or list(
                self.staged_libraries.keys()
            )
            self.global_progress_bar.init_from_tree(
                tree, library_order, self.staged_libraries
            )
            self.scan_progress_tree.init_from_tree(
                tree, library_order, self.staged_libraries
            )
            self.global_progress_bar.setVisible(True)
            if self._scan_running:
                self.scan_progress_tree.setVisible(False)
                self.scan_report_display.setVisible(True)
            else:
                self.scan_progress_tree.setVisible(True)
                self.scan_report_display.setVisible(False)

        elif event == "start_library":
            self.global_progress_bar.mark_library_active(library)
            self.scan_progress_tree.mark_library_active(library)

        elif event == "finish_library":
            self.global_progress_bar.mark_library_done(library)
            self.scan_progress_tree.mark_library_done(library)

        elif event == "fail_library":
            self.global_progress_bar.mark_library_failed(library)
            self.scan_progress_tree.mark_library_failed(library)

        elif event == "start_folder":
            self.global_progress_bar.advance_root(root)
            self.scan_progress_tree.mark_folder_active(library, root, folder)

        elif event == "finish_folder":
            skipped = payload.get("skipped", False)
            self.scan_progress_tree.mark_folder_done(
                library, root, folder, skipped=skipped
            )

        elif event == "start_season":
            self.scan_progress_tree.mark_season_active(library, folder, season)

        elif event == "finish_season":
            self.scan_progress_tree.mark_season_done(library, folder, season)

        elif event == "start_file":
            self.scan_progress_tree.mark_file_active(file_path, library, folder, season)

        elif event == "finish_file":
            self.scan_progress_tree.mark_file_done(file_path)

        elif event == "start_offline_scan":
            self.global_progress_bar.set_current_pass(1)

        elif event == "start_metadata_resolution":
            self.global_progress_bar.set_current_pass(2)

        elif event == "runtime_extraction_progress":
            completed = payload.get("completed", 0)
            total = payload.get("total", 0)
            self.global_progress_bar.set_pass3_progress(completed, total)

    @Slot()
    def _on_scan_completed(self) -> None:
        self._scan_running = False
        self.scan_report_display.moveCursor(QTextCursor.MoveOperation.End)
        self.scan_report_display.insertPlainText("\n*** SCAN COMPLETED ***\n")
        self.scan_files_button.setVisible(True)
        self.passes_frame.setVisible(True)
        self.pull_watch_history_button.setVisible(True)
        self.push_watch_history_button.setVisible(True)
        self.scan_detail_label.setText("Scan Detail:")

    def _show_scan_progress_widgets(self) -> None:
        self.scan_progress_tree.reset()
        self.scan_progress_tree.setVisible(False)
        self.scan_report_display.clear()
        self.scan_report_display.setVisible(True)
        self.global_progress_bar.setVisible(True)
        self._scan_running = True
        self.current_scan_logs = []
        self._appended_report_lines = set()
        self.scan_files_button.setVisible(False)
        self.passes_frame.setVisible(False)
        self.pull_watch_history_button.setVisible(False)
        self.push_watch_history_button.setVisible(False)
        self.scan_detail_label.setText("Scan Report:")

    @Slot()
    def trigger_full_scan_files(self) -> None:
        if self.controller is not None:
            target_library: str = (
                self.scan_target_library_combobox.currentText().strip()
            )
            self._show_scan_progress_widgets()
            if target_library:
                self.controller.trigger_scan(
                    force_refresh=False,
                    library_name=target_library,
                    run_pass1=True,
                    run_pass2=True,
                    chain_pass3=True,
                    chain_cleanup=True,
                )
            else:
                self.controller.trigger_scan_all(
                    force_refresh=False,
                    run_pass1=True,
                    run_pass2=True,
                    chain_pass3=True,
                    chain_cleanup=True,
                )

    @Slot()
    def trigger_pass1_scan(self) -> None:
        if self.controller is not None:
            target_library: str = (
                self.scan_target_library_combobox.currentText().strip()
            )
            self._show_scan_progress_widgets()
            force_refresh = self.force_file_scan_checkbox.isChecked()
            if target_library:
                self.controller.trigger_scan(
                    force_refresh=force_refresh,
                    library_name=target_library,
                    run_pass1=True,
                    run_pass2=False,
                    chain_pass3=False,
                    chain_cleanup=False,
                )
            else:
                self.controller.trigger_scan_all(
                    force_refresh=force_refresh,
                    run_pass1=True,
                    run_pass2=False,
                    chain_pass3=False,
                    chain_cleanup=False,
                )

    @Slot()
    def trigger_pass2_scan(self) -> None:
        if self.controller is not None:
            target_library: str = (
                self.scan_target_library_combobox.currentText().strip()
            )
            self._show_scan_progress_widgets()
            force_refresh = self.force_metadata_checkbox.isChecked()
            if target_library:
                self.controller.trigger_scan(
                    force_refresh=force_refresh,
                    library_name=target_library,
                    run_pass1=False,
                    run_pass2=True,
                    chain_pass3=False,
                    chain_cleanup=False,
                )
            else:
                self.controller.trigger_scan_all(
                    force_refresh=force_refresh,
                    run_pass1=False,
                    run_pass2=True,
                    chain_pass3=False,
                    chain_cleanup=False,
                )

    @Slot()
    def trigger_pass3_scan(self) -> None:
        if self.controller is not None:
            self._show_scan_progress_widgets()
            force_refresh = self.force_runtime_checkbox.isChecked()
            self.controller.trigger_runtime_extraction(force_refresh=force_refresh)

    @Slot()
    def trigger_garbage_cleanup(self) -> None:
        if self.controller is not None:
            target_library: str = (
                self.scan_target_library_combobox.currentText().strip()
            )
            self._show_scan_progress_widgets()
            if target_library:
                self.controller.trigger_cleanup(library_name=target_library)
            else:
                self.controller.trigger_global_cleanup()

    @Slot()
    def trigger_global_jellyfin_pull(self) -> None:
        if self.controller is not None:
            self.global_progress_bar.setVisible(True)
            self.controller.trigger_jellyfin_pull()
            QTimer.singleShot(
                2000,
                lambda: self._complete_jellyfin_progress("Jellyfin pull completed."),
            )

    @Slot()
    def trigger_global_jellyfin_push(self) -> None:
        if self.controller is not None:
            self.global_progress_bar.setVisible(True)
            self.controller.trigger_jellyfin_push()
            QTimer.singleShot(
                2000,
                lambda: self._complete_jellyfin_progress("Jellyfin push completed."),
            )

    def _complete_jellyfin_progress(self, message_text: str) -> None:
        pass  # Segmented bar has no text format; completion is driven by mark_library_done

    @Slot()
    def trigger_manual_update_check(self) -> None:
        logger.info("Manual update check triggered")
        self.check_updates_now_button.setEnabled(False)
        self.check_updates_now_button.setText("Checking...")

        self.update_check_worker = self._settings_module().UpdateCheckWorker(
            release_channel=self._settings_module().config.update_release_channel
        )

        def on_check_finished(
            success: bool, release_info: dict, error_msg: str
        ) -> None:
            self.check_updates_now_button.setEnabled(True)
            self.check_updates_now_button.setText("Check for Updates Now")

            if success:
                if release_info:
                    dialog = self._settings_module().UpdateDialog(
                        current_version=__version__,
                        new_version=release_info["version"],
                        release_notes=release_info["release_notes"],
                        download_url=release_info["download_url"],
                        parent=self,
                    )
                    dialog.exec()
                else:
                    self._settings_module().QMessageBox.information(
                        self,
                        "No Updates",
                        "You are running the latest version of LAN Streamer.",
                    )
            else:
                self._settings_module().QMessageBox.warning(
                    self,
                    "Update Check Failed",
                    f"Could not check for updates:\n{error_msg}",
                )

        self.update_check_worker.finished.connect(on_check_finished)
        self.update_check_worker.start()

    @Slot(str)
    def _on_log_filter_changed(self, text: str) -> None:
        self._refresh_log_display()

    @Slot()
    def _clear_log_view(self) -> None:
        self.all_log_records.clear()
        self._refresh_log_display()

    @Slot()
    def _copy_logs_to_clipboard(self) -> None:
        from PySide6.QtWidgets import QApplication

        log_text: str = "\n".join(
            [formatted_message for formatted_message, _ in self.all_log_records]
        )
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(log_text)

    @Slot()
    def _export_logs(self) -> None:
        log_dir = self._settings_module().Path(
            self._settings_module().config.log_directory
        )
        if not log_dir.is_dir():
            self._settings_module().QMessageBox.warning(
                self,
                "Export Failed",
                f"Log directory does not exist or is not a directory: {log_dir}",
            )
            return

        log_files = [f for f in log_dir.glob("*.log*") if f.is_file()]
        if not log_files:
            self._settings_module().QMessageBox.warning(
                self,
                "Export Failed",
                f"No log files found in the log directory: {log_dir}",
            )
            return

        try:
            home_dir = self._settings_module().Path.home()
            timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            zip_filename = f"lan_streamer_logs_{timestamp}.zip"
            zip_filepath = home_dir / zip_filename

            with self._settings_module().zipfile.ZipFile(
                zip_filepath, "w", self._settings_module().zipfile.ZIP_DEFLATED
            ) as zip_file:
                for file_path in log_files:
                    zip_file.write(file_path, arcname=file_path.name)

            self._settings_module().QMessageBox.information(
                self,
                "Export Successful",
                f"Logs successfully exported to:\n{zip_filepath}",
            )
        except (OSError, ValueError, self._settings_module().zipfile.BadZipFile) as e:
            self._settings_module().QMessageBox.critical(
                self,
                "Export Error",
                f"An error occurred while exporting logs:\n{e}",
            )

    def _refresh_log_display(self) -> None:
        self.log_display.clear()
        search_term: str = self.log_search_input.text().strip().lower()
        selected_level: str = self.log_level_filter.currentText()
        level_threshold: int = self._get_level_value(selected_level)
        matching_lines: list[str] = []
        for formatted_message, level_name in self.all_log_records:
            record_level_val: int = self._get_level_value(level_name)
            if record_level_val < level_threshold:
                continue
            if search_term and search_term not in formatted_message.lower():
                continue
            html_line: str = self._format_log_to_html(formatted_message, level_name)
            matching_lines.append(html_line)
        self.log_display.appendHtml("<br>".join(matching_lines))
        if self.log_autoscroll_checkbox.isChecked():
            self._scroll_to_bottom()

    def _get_level_value(self, level_name: str) -> int:
        levels: dict[str, int] = {
            "DEBUG": 10,
            "INFO": 20,
            "WARNING": 30,
            "ERROR": 40,
            "CRITICAL": 50,
        }
        return levels.get(level_name.upper(), 0)

    def _format_log_to_html(self, message: str, level_name: str) -> str:
        escaped_message: str = html.escape(message)
        colors: dict[str, str] = {
            "DEBUG": "#7f8c8d",
            "INFO": "#2ecc71",
            "WARNING": "#f1c40f",
            "ERROR": "#e74c3c",
            "CRITICAL": "#e74c3c; font-weight: bold; background-color: #2c3e50;",
        }
        color: str = colors.get(level_name.upper(), "#ffffff")
        level_tag: str = f"[{level_name}]"
        colored_tag: str = (
            f'<span style="color: {color}; font-weight: bold;">{level_tag}</span>'
        )
        return escaped_message.replace(level_tag, colored_tag, 1)

    @Slot(str, str)
    def _on_log_emitted(self, formatted_message: str, level_name: str) -> None:
        self.all_log_records.append((formatted_message, level_name))
        if len(self.all_log_records) > 1000:
            self.all_log_records.pop(0)

        if self._scan_running:

            def is_separator(text: str) -> bool:
                stripped = text.strip()
                if not stripped:
                    return True
                return all(c in "=-*_" for c in stripped)

            if "[SCAN_REPORT]" in formatted_message:
                idx = formatted_message.index("[SCAN_REPORT]")
                content = formatted_message[idx + len("[SCAN_REPORT]") :]
                content = content.removeprefix(" ")
                if is_separator(content) or content not in self._appended_report_lines:
                    if not is_separator(content):
                        self._appended_report_lines.add(content)
                    self.scan_report_display.moveCursor(QTextCursor.MoveOperation.End)
                    self.scan_report_display.insertPlainText(content + "\n")
                    self.current_scan_logs.append(formatted_message)
                else:
                    # Repeated content (e.g. same stats value in multiple
                    # sections) — still show it but don't add to dedup set
                    # so identical values in PASS 2 or TOTAL are not hidden.
                    self.scan_report_display.moveCursor(QTextCursor.MoveOperation.End)
                    self.scan_report_display.insertPlainText(content + "\n")
            elif "[SCAN_ISSUE]" in formatted_message:
                idx = formatted_message.index("[SCAN_ISSUE]")
                content = (
                    "ISSUE: " + formatted_message[idx + len("[SCAN_ISSUE]") :].strip()
                )
                if is_separator(content) or content not in self._appended_report_lines:
                    if not is_separator(content):
                        self._appended_report_lines.add(content)
                    self.scan_report_display.moveCursor(QTextCursor.MoveOperation.End)
                    self.scan_report_display.insertPlainText(content + "\n")
                    self.current_scan_logs.append(formatted_message)

        search_term: str = self.log_search_input.text().strip().lower()
        selected_level: str = self.log_level_filter.currentText()
        level_threshold: int = self._get_level_value(selected_level)
        record_level_val: int = self._get_level_value(level_name)
        if record_level_val >= level_threshold and (
            not search_term or search_term in formatted_message.lower()
        ):
            html_line: str = self._format_log_to_html(formatted_message, level_name)
            self.log_display.appendHtml(html_line)
            if self.log_autoscroll_checkbox.isChecked():
                self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        self.log_display.moveCursor(QTextCursor.MoveOperation.End)
