"""Libraries, Combined View, and directory management tab for SettingsDialog."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from lan_streamer.ui_views.dialogs.settings_types import SettingsMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)


class SettingsLibrariesTabMixin(_Base):
    """Mixin for local Libraries & Combined View settings tabs."""

    def _build_libraries_tab(self) -> QWidget:
        libraries_tab: QWidget = QWidget()
        libraries_main_layout: QHBoxLayout = QHBoxLayout(libraries_tab)
        libraries_main_layout.setSpacing(15)
        libraries_main_layout.setContentsMargins(10, 10, 10, 10)

        # Left Column: Existing Library Setup
        left_column = QWidget()
        libraries_layout: QVBoxLayout = QVBoxLayout(left_column)
        libraries_layout.setContentsMargins(0, 0, 0, 0)
        libraries_layout.setSpacing(12)

        # Create Library Group
        create_layout: QHBoxLayout = QHBoxLayout()
        create_layout.addWidget(QLabel("New Library Name:"))
        self.library_name_input.setPlaceholderText("e.g. Movies, Documentaries")
        create_layout.addWidget(self.library_name_input)

        create_layout.addWidget(QLabel("Type:"))
        self.library_type_input.clear()
        self.library_type_input.addItems(["TV Shows", "Movies", "Anime"])
        create_layout.addWidget(self.library_type_input)

        add_library_button: QPushButton = QPushButton("Create Library")
        add_library_button.clicked.connect(self.add_staged_library)
        create_layout.addWidget(add_library_button)

        add_remote_library_button: QPushButton = QPushButton("Add Remote Library...")
        add_remote_library_button.setToolTip(
            "Directly add a library from a configured remote Scan Agent."
        )
        add_remote_library_button.clicked.connect(self.add_staged_remote_library)
        create_layout.addWidget(add_remote_library_button)
        libraries_layout.addLayout(create_layout)

        # Divider
        divider_frame: QFrame = QFrame()
        divider_frame.setFrameShape(QFrame.Shape.HLine)
        divider_frame.setFrameShadow(QFrame.Shadow.Sunken)
        libraries_layout.addWidget(divider_frame)

        # Select Library Group
        select_layout: QHBoxLayout = QHBoxLayout()
        select_layout.addWidget(QLabel("Configure Library:"))
        self.library_selector.setMinimumWidth(200)
        self.library_selector.currentTextChanged.connect(self._on_library_selected)
        select_layout.addWidget(self.library_selector)

        self.local_library_scan_button.setText("Scan Library")
        self.local_library_scan_button.clicked.connect(self.scan_selected_local_library)
        select_layout.addWidget(self.local_library_scan_button)

        rename_library_button: QPushButton = QPushButton("Rename Library...")
        rename_library_button.clicked.connect(self.rename_staged_library)
        select_layout.addWidget(rename_library_button)

        delete_library_button: QPushButton = QPushButton("Remove Library")
        delete_library_button.clicked.connect(self.remove_staged_library)
        select_layout.addWidget(delete_library_button)
        select_layout.addStretch()
        libraries_layout.addLayout(select_layout)

        type_layout: QHBoxLayout = QHBoxLayout()
        type_layout.addWidget(QLabel("Library Type:"))
        self.selected_library_type_combobox.clear()
        self.selected_library_type_combobox.addItems(["TV Shows", "Movies", "Anime"])
        self.selected_library_type_combobox.currentTextChanged.connect(
            self._on_selected_library_type_changed
        )
        type_layout.addWidget(self.selected_library_type_combobox)
        type_layout.addStretch()
        libraries_layout.addLayout(type_layout)

        self.show_future_episodes_checkbox.setText("Show future episodes")
        self.show_future_episodes_checkbox.stateChanged.connect(
            self._on_show_future_episodes_toggled
        )
        libraries_layout.addWidget(self.show_future_episodes_checkbox)

        self.anime_library_checkbox.setText("Anime Library")
        self.anime_library_checkbox.setToolTip(
            "Enable Anime Mode for MyAnimeList integration and better metadata matching."
        )
        self.anime_library_checkbox.stateChanged.connect(self._on_anime_library_toggled)
        libraries_layout.addWidget(self.anime_library_checkbox)

        # Mapped Directories List
        self.directory_list_label.setText("Root Directory:")
        libraries_layout.addWidget(self.directory_list_label)
        libraries_layout.addWidget(self.directory_list_widget)

        # Directory Operations
        dir_buttons_layout: QHBoxLayout = QHBoxLayout()
        add_dir_button: QPushButton = QPushButton("Add Directory...")
        add_dir_button.clicked.connect(self.add_staged_directory)
        dir_buttons_layout.addWidget(add_dir_button)

        add_remote_source_button: QPushButton = QPushButton("Add Remote Source...")
        add_remote_source_button.setToolTip(
            "Add a media source from a configured scan agent to this library."
        )
        add_remote_source_button.clicked.connect(self.add_staged_remote_source)
        dir_buttons_layout.addWidget(add_remote_source_button)

        toggle_archive_button: QPushButton = QPushButton("Toggle Active / Archive")
        toggle_archive_button.setToolTip(
            "Toggle between Active (frequently scanned) and Archive (rarely changing / skipped during periodic scans) mode."
        )
        toggle_archive_button.clicked.connect(self.toggle_staged_directory_archive_mode)
        dir_buttons_layout.addWidget(toggle_archive_button)

        remove_dir_button: QPushButton = QPushButton("Remove Selected Directory")
        remove_dir_button.clicked.connect(self.remove_staged_directory)
        dir_buttons_layout.addWidget(remove_dir_button)
        dir_buttons_layout.addStretch()
        libraries_layout.addLayout(dir_buttons_layout)

        libraries_main_layout.addWidget(left_column, 2)

        # Right Column: Scan Order Setup
        right_column = QWidget()
        right_layout = QVBoxLayout(right_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)

        right_layout.addWidget(QLabel("Library Scan Order (Left to Right):"))
        self.library_order_list_widget.currentTextChanged.connect(
            self._on_library_order_selected
        )
        right_layout.addWidget(self.library_order_list_widget)

        order_btns_layout = QHBoxLayout()
        move_up_order_btn = QPushButton("Move Up")
        move_up_order_btn.clicked.connect(self.move_library_order_up)
        move_down_order_btn = QPushButton("Move Down")
        move_down_order_btn.clicked.connect(self.move_library_order_down)
        order_btns_layout.addWidget(move_up_order_btn)
        order_btns_layout.addWidget(move_down_order_btn)
        right_layout.addLayout(order_btns_layout)

        libraries_main_layout.addWidget(right_column, 1)
        return libraries_tab

    def scan_selected_local_library(self) -> None:
        selected_library: str = self.library_selector.currentText().strip()
        if not selected_library or self.controller is None:
            return
        self._show_scan_progress_widgets()
        self.controller.trigger_scan(
            force_refresh=False,
            library_name=selected_library,
            run_pass1=True,
            run_pass2=True,
            chain_pass3=True,
            chain_cleanup=True,
        )

    def _build_combined_view_tab(self) -> QWidget:
        combined_tab: QWidget = QWidget()
        combined_tab_main_layout: QVBoxLayout = QVBoxLayout(combined_tab)
        combined_tab_main_layout.setContentsMargins(10, 10, 10, 10)
        combined_tab_main_layout.setSpacing(10)

        # Checkbox to enable/disable combined view
        combined_tab_main_layout.addWidget(self.enable_combined_view_checkbox)

        # Content container
        combined_content_widget = QWidget()
        combined_layout: QHBoxLayout = QHBoxLayout(combined_content_widget)
        combined_layout.setContentsMargins(0, 0, 0, 0)
        combined_layout.setSpacing(15)
        combined_tab_main_layout.addWidget(combined_content_widget)

        # Connect enable checkbox to setEnabled of the content container
        self.enable_combined_view_checkbox.toggled.connect(
            combined_content_widget.setEnabled
        )

        # Left Column: List and List Controls
        left_column = QWidget()
        left_layout = QVBoxLayout(left_column)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("Configure rows for Combined Library View:"))
        left_layout.addWidget(self.combined_views_list_widget)

        list_btn_layout = QHBoxLayout()
        move_up_btn = QPushButton("Move Up")
        move_up_btn.clicked.connect(self.move_combined_view_row_up)
        move_down_btn = QPushButton("Move Down")
        move_down_btn.clicked.connect(self.move_combined_view_row_down)
        remove_btn = QPushButton("Remove Row")
        remove_btn.clicked.connect(self.delete_combined_view_row)

        list_btn_layout.addWidget(move_up_btn)
        list_btn_layout.addWidget(move_down_btn)
        list_btn_layout.addWidget(remove_btn)
        left_layout.addLayout(list_btn_layout)

        add_row_btn = QPushButton("Add New Row")
        add_row_btn.clicked.connect(self.add_combined_view_row)
        left_layout.addWidget(add_row_btn)

        combined_layout.addWidget(left_column, 2)

        # Right Column: Properties Group
        properties_layout = QVBoxLayout(self.row_properties_group)
        properties_layout.setSpacing(10)

        properties_layout.addWidget(QLabel("Row Display Name:"))
        properties_layout.addWidget(self.row_name_input)
        self.row_name_input.textChanged.connect(self._on_row_property_changed)

        properties_layout.addWidget(self.row_enabled_checkbox)
        self.row_enabled_checkbox.stateChanged.connect(self._on_row_property_changed)

        # Sort and filter settings (all rows are now configured similarly to smart rows)
        properties_layout.addWidget(QLabel("Sort By:"))
        self.row_sort_selector.addItems(
            ["Alphabetical", "Recently Added", "Recently Aired", "Next Up"]
        )
        self.row_sort_selector.currentTextChanged.connect(self._on_row_property_changed)
        properties_layout.addWidget(self.row_sort_selector)

        properties_layout.addWidget(QLabel("Filter Mode:"))
        self.row_filter_selector.addItems(["All", "Watched", "Unwatched"])
        self.row_filter_selector.currentTextChanged.connect(
            self._on_row_property_changed
        )
        properties_layout.addWidget(self.row_filter_selector)

        # Max items setting
        properties_layout.addWidget(QLabel("Max Items:"))
        self.row_max_items_spinbox.setRange(1, 1000)
        self.row_max_items_spinbox.setValue(20)
        self.row_max_items_spinbox.valueChanged.connect(self._on_row_property_changed)
        properties_layout.addWidget(self.row_max_items_spinbox)

        # Libraries Checklist
        properties_layout.addWidget(
            QLabel("Aggregated Libraries (none checked = all):")
        )
        libs_widget = QWidget()
        libs_widget.setLayout(self.row_libraries_layout)
        self.row_libraries_container.setWidget(libs_widget)
        self.row_libraries_container.setWidgetResizable(True)
        self.row_libraries_container.setMinimumHeight(150)
        properties_layout.addWidget(self.row_libraries_container)

        properties_layout.addStretch()
        combined_layout.addWidget(self.row_properties_group, 3)

        self.combined_views_list_widget.currentRowChanged.connect(
            self._on_combined_view_selected
        )
        return combined_tab

    def _refresh_combined_views_list(self) -> None:
        self.combined_views_list_widget.blockSignals(True)
        current_idx = self.combined_views_list_widget.currentRow()
        self.combined_views_list_widget.clear()
        for _idx, row in enumerate(self.staged_combined_views):
            status = "Enabled" if row.get("enabled", True) else "Disabled"
            self.combined_views_list_widget.addItem(
                f"{row.get('name', 'Unnamed')} - {status}"
            )
        if current_idx >= 0 and current_idx < len(self.staged_combined_views):
            self.combined_views_list_widget.setCurrentRow(current_idx)
        elif self.staged_combined_views:
            self.combined_views_list_widget.setCurrentRow(0)
        self.combined_views_list_widget.blockSignals(False)
        self._on_combined_view_selected()

    def _get_default_row_name(self, row: dict[str, Any]) -> str:
        libs = row.get("libraries", [])
        lib_str = ", ".join(libs) if libs else "All Libraries"
        sort_str = row.get("sort_by", "Alphabetical")
        filter_str = row.get("filter_mode", "All")
        return f"{lib_str} - {sort_str} - {filter_str}"

    @Slot()
    def _on_combined_view_selected(self) -> None:
        row_idx = self.combined_views_list_widget.currentRow()
        if row_idx < 0 or row_idx >= len(self.staged_combined_views):
            self.row_properties_group.setEnabled(False)
            return

        self.row_properties_group.setEnabled(True)
        row = self.staged_combined_views[row_idx]

        self.row_name_input.blockSignals(True)
        self.row_enabled_checkbox.blockSignals(True)
        self.row_sort_selector.blockSignals(True)
        self.row_filter_selector.blockSignals(True)
        self.row_max_items_spinbox.blockSignals(True)

        self.row_name_input.setText(row.get("name", ""))
        self.row_enabled_checkbox.setChecked(row.get("enabled", True))

        self.row_sort_selector.setCurrentText(row.get("sort_by", "Alphabetical"))
        self.row_filter_selector.setCurrentText(row.get("filter_mode", "All"))
        self.row_max_items_spinbox.setValue(row.get("max_items", 20))

        self.row_name_input.blockSignals(False)
        self.row_enabled_checkbox.blockSignals(False)
        self.row_sort_selector.blockSignals(False)
        self.row_filter_selector.blockSignals(False)
        self.row_max_items_spinbox.blockSignals(False)

        # Clear libraries list layout
        while self.row_libraries_layout.count():
            layout_item = self.row_libraries_layout.takeAt(0)
            if layout_item is not None:
                w = layout_item.widget()
                if w is not None:
                    w.deleteLater()

        selected_libs = row.get("libraries", [])
        for lib_name in sorted(self.staged_libraries.keys()):
            cb = QCheckBox(lib_name)
            cb.setChecked(lib_name in selected_libs)
            cb.stateChanged.connect(self._on_row_library_toggled)
            self.row_libraries_layout.addWidget(cb)

    @Slot()
    def _on_row_property_changed(self) -> None:
        row_idx = self.combined_views_list_widget.currentRow()
        if row_idx < 0 or row_idx >= len(self.staged_combined_views):
            return

        row = self.staged_combined_views[row_idx]
        old_default = self._get_default_row_name(row)
        current_name = self.row_name_input.text().strip()

        row["enabled"] = self.row_enabled_checkbox.isChecked()
        row["sort_by"] = self.row_sort_selector.currentText()
        row["filter_mode"] = self.row_filter_selector.currentText()
        row["max_items"] = self.row_max_items_spinbox.value()

        new_default = self._get_default_row_name(row)
        if current_name in {"", old_default, "New Smart Row"}:
            row["name"] = new_default
            self.row_name_input.blockSignals(True)
            self.row_name_input.setText(new_default)
            self.row_name_input.blockSignals(False)
        else:
            row["name"] = current_name

        status = "Enabled" if row["enabled"] else "Disabled"
        item = self.combined_views_list_widget.item(row_idx)
        if item:
            item.setText(f"{row['name']} - {status}")

    @Slot()
    def _on_row_library_toggled(self) -> None:
        row_idx = self.combined_views_list_widget.currentRow()
        if row_idx < 0 or row_idx >= len(self.staged_combined_views):
            return
        row = self.staged_combined_views[row_idx]
        old_default = self._get_default_row_name(row)
        current_name = self.row_name_input.text().strip()

        selected_libs = []
        for i in range(self.row_libraries_layout.count()):
            layout_item = self.row_libraries_layout.itemAt(i)
            if layout_item is not None:
                widget = layout_item.widget()
                if isinstance(widget, QCheckBox) and widget.isChecked():
                    selected_libs.append(widget.text())
        row["libraries"] = selected_libs

        new_default = self._get_default_row_name(row)
        if current_name in {"", old_default, "New Smart Row"}:
            row["name"] = new_default
            self.row_name_input.blockSignals(True)
            self.row_name_input.setText(new_default)
            self.row_name_input.blockSignals(False)

            # Update item list text
            status = "Enabled" if row.get("enabled", True) else "Disabled"
            item = self.combined_views_list_widget.item(row_idx)
            if item:
                item.setText(f"{row['name']} - {status}")

    @Slot()
    def add_combined_view_row(self) -> None:
        new_row = {
            "enabled": True,
            "libraries": [],
            "sort_by": "Alphabetical",
            "filter_mode": "All",
            "max_items": 20,
        }
        new_row["name"] = self._get_default_row_name(new_row)
        self.staged_combined_views.append(new_row)
        logger.debug(f"Added combined view row: '{new_row['name']}'")
        self._refresh_combined_views_list()
        self.combined_views_list_widget.setCurrentRow(
            len(self.staged_combined_views) - 1
        )

    @Slot()
    def delete_combined_view_row(self) -> None:
        row_idx = self.combined_views_list_widget.currentRow()
        if row_idx < 0 or row_idx >= len(self.staged_combined_views):
            return
        deleted_name: str = self.staged_combined_views[row_idx].get("name", "Unnamed")
        del self.staged_combined_views[row_idx]
        logger.debug(f"Deleted combined view row at index {row_idx}: '{deleted_name}'")
        self._refresh_combined_views_list()

    @Slot()
    def move_combined_view_row_up(self) -> None:
        row_idx = self.combined_views_list_widget.currentRow()
        if row_idx <= 0 or row_idx >= len(self.staged_combined_views):
            return
        self.staged_combined_views[row_idx], self.staged_combined_views[row_idx - 1] = (
            self.staged_combined_views[row_idx - 1],
            self.staged_combined_views[row_idx],
        )
        logger.debug(f"Moved combined view row from index {row_idx} to {row_idx - 1}")
        self._refresh_combined_views_list()
        self.combined_views_list_widget.setCurrentRow(row_idx - 1)

    @Slot()
    def move_combined_view_row_down(self) -> None:
        row_idx = self.combined_views_list_widget.currentRow()
        if row_idx < 0 or row_idx >= len(self.staged_combined_views) - 1:
            return
        self.staged_combined_views[row_idx], self.staged_combined_views[row_idx + 1] = (
            self.staged_combined_views[row_idx + 1],
            self.staged_combined_views[row_idx],
        )
        logger.debug(f"Moved combined view row from index {row_idx} to {row_idx + 1}")
        self._refresh_combined_views_list()
        self.combined_views_list_widget.setCurrentRow(row_idx + 1)

    def _refresh_library_order_list(self) -> None:
        self.library_order_list_widget.blockSignals(True)
        current_selection: str = self.library_selector.currentText()
        current_idx = self.library_order_list_widget.currentRow()
        self.library_order_list_widget.clear()
        matching_row = -1
        for idx, lib_name in enumerate(self.staged_libraries):
            self.library_order_list_widget.addItem(lib_name)
            if lib_name == current_selection:
                matching_row = idx
        if matching_row >= 0:
            self.library_order_list_widget.setCurrentRow(matching_row)
        elif current_idx >= 0 and current_idx < len(self.staged_libraries):
            self.library_order_list_widget.setCurrentRow(current_idx)
        elif self.staged_libraries:
            self.library_order_list_widget.setCurrentRow(0)
        self.library_order_list_widget.blockSignals(False)

    @Slot(str)
    def _on_library_order_selected(self, library_name: str) -> None:
        if library_name and self.library_selector.currentText() != library_name:
            index = self.library_selector.findText(library_name)
            if index >= 0:
                self.library_selector.setCurrentIndex(index)

    @Slot()
    def move_library_order_up(self) -> None:
        row_idx = self.library_order_list_widget.currentRow()
        if row_idx <= 0 or row_idx >= len(self.staged_libraries):
            return

        keys = list(self.staged_libraries.keys())
        keys[row_idx], keys[row_idx - 1] = keys[row_idx - 1], keys[row_idx]

        new_staged = {}
        for key in keys:
            new_staged[key] = self.staged_libraries[key]
        self.staged_libraries = new_staged

        self._refresh_library_order_list()
        self.library_order_list_widget.setCurrentRow(row_idx - 1)

    @Slot()
    def move_library_order_down(self) -> None:
        row_idx = self.library_order_list_widget.currentRow()
        if row_idx < 0 or row_idx >= len(self.staged_libraries) - 1:
            return

        keys = list(self.staged_libraries.keys())
        keys[row_idx], keys[row_idx + 1] = keys[row_idx + 1], keys[row_idx]

        new_staged = {}
        for key in keys:
            new_staged[key] = self.staged_libraries[key]
        self.staged_libraries = new_staged

        self._refresh_library_order_list()
        self.library_order_list_widget.setCurrentRow(row_idx + 1)

    def _refresh_library_selector(self) -> None:
        current_selection: str = self.library_selector.currentText()
        self.library_selector.blockSignals(True)
        self.library_selector.clear()
        all_libraries: list[str] = list(self.staged_libraries.keys())
        self.library_selector.addItems(all_libraries)
        if current_selection in self.staged_libraries:
            self.library_selector.setCurrentText(current_selection)
        elif all_libraries:
            self.library_selector.setCurrentIndex(0)
        self.library_selector.blockSignals(False)

        if hasattr(self, "scan_target_library_combobox"):
            self.scan_target_library_combobox.blockSignals(True)
            current_target = self.scan_target_library_combobox.currentText()
            self.scan_target_library_combobox.clear()
            all_libraries_sorted = sorted(self.staged_libraries.keys())
            self.scan_target_library_combobox.addItems(all_libraries_sorted)
            if current_target in all_libraries_sorted:
                self.scan_target_library_combobox.setCurrentText(current_target)
            self.scan_target_library_combobox.blockSignals(False)

        self._refresh_directory_list()
        self._refresh_library_options()
        self._refresh_library_order_list()

    @Slot(str)
    def _on_library_selected(self, library_name: str) -> None:
        if library_name and self.library_order_list_widget.count() > 0:
            matching_items = self.library_order_list_widget.findItems(
                library_name, Qt.MatchFlag.MatchExactly
            )
            if (
                matching_items
                and self.library_order_list_widget.currentItem() != matching_items[0]
            ):
                self.library_order_list_widget.blockSignals(True)
                self.library_order_list_widget.setCurrentItem(matching_items[0])
                self.library_order_list_widget.blockSignals(False)
        self._refresh_directory_list()
        self._refresh_library_options()

    def _refresh_library_options(self) -> None:
        selected_library: str = self.library_selector.currentText()
        if selected_library in self.staged_libraries:
            library_configuration = self.staged_libraries[selected_library]
            library_type = library_configuration.get("type", "tv")
            self.directory_list_label.setText("Root Directory:")

            if hasattr(self, "selected_library_type_combobox"):
                self.selected_library_type_combobox.blockSignals(True)
                if library_type == "movie":
                    self.selected_library_type_combobox.setCurrentText("Movies")
                elif library_type == "anime":
                    self.selected_library_type_combobox.setCurrentText("Anime")
                else:
                    self.selected_library_type_combobox.setCurrentText("TV Shows")
                self.selected_library_type_combobox.blockSignals(False)

            if library_type in ("tv", "anime"):
                self.show_future_episodes_checkbox.setVisible(True)
                self.show_future_episodes_checkbox.blockSignals(True)
                self.show_future_episodes_checkbox.setChecked(
                    library_configuration.get("show_future_episodes", True)
                )
                self.show_future_episodes_checkbox.blockSignals(False)
                self.anime_library_checkbox.setVisible(True)
                self.anime_library_checkbox.blockSignals(True)
                self.anime_library_checkbox.setChecked(library_type == "anime")
                self.anime_library_checkbox.blockSignals(False)
            else:
                self.show_future_episodes_checkbox.setVisible(False)
                self.anime_library_checkbox.setVisible(False)
        else:
            self.show_future_episodes_checkbox.setVisible(False)
            self.anime_library_checkbox.setVisible(False)

    @Slot(str)
    def _on_selected_library_type_changed(self, new_type_text: str) -> None:
        selected_library: str = self.library_selector.currentText()
        if selected_library in self.staged_libraries:
            if new_type_text == "Movies":
                self.staged_libraries[selected_library]["type"] = "movie"
            elif new_type_text == "Anime":
                self.staged_libraries[selected_library]["type"] = "anime"
            else:
                self.staged_libraries[selected_library]["type"] = "tv"
            self._refresh_library_options()

    @Slot(int)
    def _on_show_future_episodes_toggled(self, state: int) -> None:
        selected_library: str = self.library_selector.currentText()
        if selected_library in self.staged_libraries:
            self.staged_libraries[selected_library]["show_future_episodes"] = (
                self.show_future_episodes_checkbox.isChecked()
            )

    def _refresh_directory_list(self) -> None:
        self.directory_list_widget.clear()
        selected_library: str = self.library_selector.currentText()
        if selected_library in self.staged_libraries:
            from lan_streamer.system.config import get_library_sources

            library_configuration = self.staged_libraries[selected_library]
            sources = get_library_sources(library_configuration)
            for source_entry in sources:
                source_type = source_entry.get("type", "local")
                if source_type == "local":
                    directory_path = str(source_entry.get("path", ""))
                    is_archive = bool(source_entry.get("is_archive", False))
                    mode_label = "[Archive]" if is_archive else "[Active]"
                    item = QListWidgetItem(f"{mode_label}  {directory_path}")
                    item.setData(Qt.ItemDataRole.UserRole, directory_path)
                    self.directory_list_widget.addItem(item)
                elif source_type == "agent":
                    agent_url = str(source_entry.get("agent_url", ""))
                    source_name = str(
                        source_entry.get("name")
                        or source_entry.get("source_identifier")
                        or source_entry.get("source_id")
                        or "Remote Source"
                    )
                    resolved_mounts: dict[str, str] = {}
                    agent_mounts = self.staged_scan_agents.get(agent_url, {}).get(
                        "mount_mappings", {}
                    )
                    source_mounts = source_entry.get("mount_mappings") or {}
                    library_mounts = library_configuration.get("mount_mappings", {})
                    remote_roots = [
                        str(root)
                        for root in (source_entry.get("remote_root_paths") or [])
                        if root
                    ]
                    for root in remote_roots:
                        local_mount = (
                            source_mounts.get(root)
                            or library_mounts.get(root)
                            or agent_mounts.get(root)
                        )
                        if local_mount:
                            resolved_mounts[root] = str(local_mount)
                    for root, local_mount in source_mounts.items():
                        if local_mount and root not in resolved_mounts:
                            resolved_mounts[str(root)] = str(local_mount)
                    if not resolved_mounts and not remote_roots:
                        for root, local_mount in library_mounts.items():
                            if local_mount:
                                resolved_mounts[str(root)] = str(local_mount)

                    mapped_paths = list(dict.fromkeys(resolved_mounts.values()))
                    mounts_suffix = (
                        f"  \u2192  {', '.join(mapped_paths)}" if mapped_paths else ""
                    )
                    item = QListWidgetItem(
                        f"[Remote Source]  {source_name} ({agent_url}){mounts_suffix}"
                    )
                    if resolved_mounts:
                        item.setToolTip(
                            "\n".join(
                                f"{remote_root} \u2192 {local_mount}"
                                for remote_root, local_mount in resolved_mounts.items()
                            )
                        )
                    item.setData(Qt.ItemDataRole.UserRole, source_entry)
                    self.directory_list_widget.addItem(item)

    @Slot()
    def toggle_staged_directory_archive_mode(self) -> None:
        selected_library: str = self.library_selector.currentText()
        selected_item: QListWidgetItem | None = self.directory_list_widget.currentItem()
        if not selected_library or selected_item is None:
            return

        item_data = selected_item.data(Qt.ItemDataRole.UserRole)
        if isinstance(item_data, dict) and item_data.get("type") == "agent":
            return

        directory_path: str = (
            item_data
            if isinstance(item_data, str)
            else (
                selected_item.text().split("  ", 1)[-1]
                if "  " in selected_item.text()
                else selected_item.text()
            )
        )
        library_configuration = self.staged_libraries[selected_library]
        archive_paths: list[str] = library_configuration.setdefault("archive_paths", [])
        if directory_path in archive_paths:
            archive_paths.remove(directory_path)
        else:
            archive_paths.append(directory_path)

        if "sources" in library_configuration:
            from lan_streamer.system.config import (
                get_library_sources,
                normalize_library_configuration,
            )

            sources = get_library_sources(library_configuration)
            for source in sources:
                if (
                    source.get("type") == "local"
                    and source.get("path") == directory_path
                ):
                    source["is_archive"] = directory_path in archive_paths
            library_configuration["sources"] = sources
            library_configuration.update(
                normalize_library_configuration(library_configuration)
            )

        current_row = self.directory_list_widget.currentRow()
        self._refresh_directory_list()
        if 0 <= current_row < self.directory_list_widget.count():
            self.directory_list_widget.setCurrentRow(current_row)

    def add_staged_library(self) -> None:
        """Adds a local media library to the staged configuration."""
        new_library_name: str = self.library_name_input.text().strip()
        new_library_type: str = "tv"
        if self.library_type_input.currentText() == "Movies":
            new_library_type = "movie"
        elif self.library_type_input.currentText() == "Anime":
            new_library_type = "anime"

        new_management_type: str = "local"
        if (
            hasattr(self, "library_management_type_input")
            and self.library_management_type_input.count() > 0
            and "Remote" in self.library_management_type_input.currentText()
        ):
            new_management_type = "remote"

        if not new_library_name:
            return
        if new_library_name in self.staged_libraries:
            self._settings_module().QMessageBox.warning(
                self,
                "Duplicate Library",
                f"Library '{new_library_name}' already exists.",
            )
            return

        self.staged_libraries[new_library_name] = {
            "type": new_library_type,
            "management_type": new_management_type,
            "paths": [],
            "archive_paths": [],
            "show_future_episodes": True,
            "group_collections_inline": False,
            "agent_url": "",
            "remote_library_id": "",
            "remote_root_path": "",
            "mount_mappings": {},
            "sources": [],
        }
        self.library_name_input.clear()
        self._refresh_library_selector()
        self.library_selector.setCurrentText(new_library_name)
        if new_management_type != "local":
            self._populate_remote_agents_tree()
        self._refresh_directory_list()
        logger.info(
            "Added %s library '%s' (type: %s) to staged configuration",
            new_management_type,
            new_library_name,
            new_library_type,
        )

    @Slot()
    def rename_staged_library(self) -> None:
        selected_library: str = self.library_selector.currentText()
        if not selected_library or selected_library not in self.staged_libraries:
            self._settings_module().QMessageBox.warning(
                self, "No Library Selected", "Please select a library to rename."
            )
            return

        new_library_name, confirmed = self._settings_module().QInputDialog.getText(
            self,
            "Rename Library",
            f"Enter new name for library '{selected_library}':",
            text=selected_library,
        )
        new_library_name = new_library_name.strip()
        if (
            not confirmed
            or not new_library_name
            or new_library_name == selected_library
        ):
            return

        if new_library_name in self.staged_libraries:
            self._settings_module().QMessageBox.warning(
                self,
                "Duplicate Library Name",
                f"A library named '{new_library_name}' already exists.",
            )
            return

        new_staged_libraries: dict[str, dict[str, Any]] = {}
        for key, value in self.staged_libraries.items():
            if key == selected_library:
                new_staged_libraries[new_library_name] = value
            else:
                new_staged_libraries[key] = value
        self.staged_libraries = new_staged_libraries

        original_library_name = None
        for original_name, current_name in list(self.renamed_libraries.items()):
            if current_name == selected_library:
                original_library_name = original_name
                break
        if original_library_name:
            self.renamed_libraries[original_library_name] = new_library_name
        else:
            self.renamed_libraries[selected_library] = new_library_name

        self._refresh_library_selector()
        self.library_selector.setCurrentText(new_library_name)
        logger.info(
            "Renamed staged library '%s' to '%s'",
            selected_library,
            new_library_name,
        )

    @Slot()
    def remove_staged_library(self) -> None:
        selected_library: str = self.library_selector.currentText()
        if not selected_library or selected_library not in self.staged_libraries:
            return

        original_library_name = None
        for original_name, current_name in list(self.renamed_libraries.items()):
            if current_name == selected_library:
                original_library_name = original_name
                break
        if original_library_name:
            del self.renamed_libraries[original_library_name]
            self.deleted_libraries.add(original_library_name)
        else:
            self.deleted_libraries.add(selected_library)

        del self.staged_libraries[selected_library]
        self._refresh_library_selector()
        logger.info(
            "Removed staged library '%s' (queued for database cleanup)",
            selected_library,
        )

    @Slot()
    def add_staged_directory(self) -> None:
        selected_library: str = self.library_selector.currentText()
        if not selected_library or selected_library not in self.staged_libraries:
            self._settings_module().QMessageBox.warning(
                self, "No Library Selected", "Please select or create a library first."
            )
            return

        chosen_directory: str = (
            self._settings_module().QFileDialog.getExistingDirectory(
                self, "Select Root Directory"
            )
        )
        if not chosen_directory:
            return

        library_configuration = self.staged_libraries[selected_library]
        existing_paths: list[str] = library_configuration.setdefault("paths", [])
        if chosen_directory in existing_paths:
            self._settings_module().QMessageBox.information(
                self,
                "Directory Already Added",
                f"Directory '{chosen_directory}' is already configured for this library.",
            )
            return

        existing_paths.append(chosen_directory)
        library_configuration["paths"] = existing_paths

        from lan_streamer.system.config import (
            get_library_sources,
            normalize_library_configuration,
        )

        sources = get_library_sources(library_configuration)
        already_in_sources = any(
            source.get("type") == "local" and source.get("path") == chosen_directory
            for source in sources
        )
        if not already_in_sources:
            sources.append(
                {"type": "local", "path": chosen_directory, "is_archive": False}
            )
            library_configuration["sources"] = sources

        library_configuration.update(
            normalize_library_configuration(library_configuration)
        )
        self._refresh_directory_list()
        logger.info(
            "Added root directory '%s' to staged library '%s'",
            chosen_directory,
            selected_library,
        )

    @Slot()
    def remove_staged_directory(self) -> None:
        selected_library: str = self.library_selector.currentText()
        selected_item: QListWidgetItem | None = self.directory_list_widget.currentItem()
        if not selected_library or selected_item is None:
            return

        item_data = selected_item.data(Qt.ItemDataRole.UserRole)
        library_configuration = self.staged_libraries[selected_library]

        if isinstance(item_data, dict) and item_data.get("type") == "agent":
            from lan_streamer.system.config import (
                get_library_sources,
                normalize_library_configuration,
            )

            sources = get_library_sources(library_configuration)
            sources = [
                source
                for source in sources
                if not (
                    source.get("type") == "agent"
                    and source.get("agent_url") == item_data.get("agent_url")
                    and (
                        source.get("source_identifier")
                        == item_data.get("source_identifier")
                        or source.get("source_id") == item_data.get("source_id")
                        or source.get("name") == item_data.get("name")
                    )
                )
            ]
            library_configuration["sources"] = sources
            library_configuration.update(
                normalize_library_configuration(library_configuration)
            )
            self._refresh_directory_list()
            self._populate_remote_agents_tree()
            return

        directory_path: str = (
            item_data
            if isinstance(item_data, str)
            else (
                selected_item.text().split("  ", 1)[-1]
                if "  " in selected_item.text()
                else selected_item.text()
            )
        )
        configured_paths: list[str] = library_configuration.get("paths", [])
        if directory_path in configured_paths:
            configured_paths.remove(directory_path)
            library_configuration["paths"] = configured_paths
        else:
            library_configuration["paths"] = []

        archive_paths: list[str] = library_configuration.get("archive_paths", [])
        if directory_path in archive_paths:
            archive_paths.remove(directory_path)
            library_configuration["archive_paths"] = archive_paths
        else:
            library_configuration["archive_paths"] = []

        if "sources" in library_configuration:
            from lan_streamer.system.config import (
                get_library_sources,
                normalize_library_configuration,
            )

            sources = get_library_sources(library_configuration)
            sources = [
                source
                for source in sources
                if not (
                    source.get("type") == "local"
                    and source.get("path") == directory_path
                )
            ]
            library_configuration["sources"] = sources
            library_configuration.update(
                normalize_library_configuration(library_configuration)
            )

        self._refresh_directory_list()

    def _on_anime_library_toggled(self, state: int) -> None:
        selected_library: str = self.library_selector.currentText()
        if selected_library in self.staged_libraries:
            lib_config = self.staged_libraries[selected_library]
            is_anime = self.anime_library_checkbox.isChecked()
            lib_config["type"] = "anime" if is_anime else "tv"
            self._refresh_library_options()
