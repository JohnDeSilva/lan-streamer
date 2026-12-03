"""Dialog for assigning a movie to one or more custom collections."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lan_streamer.ui_views.proxy import QMessageBox

if TYPE_CHECKING:
    from lan_streamer.ui_views.controller import Controller

logger = logging.getLogger(__name__)


class CollectionManagerDialog(QDialog):
    """Modal dialog allowing the user to assign/create/remove custom collections for a movie."""

    def __init__(
        self,
        controller: Controller,
        movie_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.movie_name = movie_name
        self._initial_collections: list[dict[str, Any]] = []
        self.setWindowTitle(f"Collections — {movie_name}")
        self.resize(440, 420)
        self._setup_ui()
        self._load_collections()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        header_label = QLabel(
            f"Select custom collections for <b>{self.movie_name}</b>:"
        )
        header_label.setWordWrap(True)
        layout.addWidget(header_label)

        self.collections_list = QListWidget()
        layout.addWidget(self.collections_list, 1)

        create_row = QHBoxLayout()
        self.new_collection_input = QLineEdit()
        self.new_collection_input.setPlaceholderText("New collection name...")
        self.new_collection_input.returnPressed.connect(self._on_add_new_clicked)
        create_row.addWidget(self.new_collection_input, 1)

        self.add_collection_button = QPushButton("Add")
        self.add_collection_button.clicked.connect(self._on_add_new_clicked)
        create_row.addWidget(self.add_collection_button)
        layout.addLayout(create_row)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #94A3B8; font-size: 12px;")
        layout.addWidget(self.status_label)

        buttons_row = QHBoxLayout()
        buttons_row.addStretch()

        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        buttons_row.addWidget(cancel_button)

        self.save_button = QPushButton("Save")
        self.save_button.setObjectName("accentButton")
        self.save_button.clicked.connect(self._on_save_clicked)
        buttons_row.addWidget(self.save_button)
        layout.addLayout(buttons_row)

    def _load_collections(self) -> None:
        self.status_label.setText("Loading collections...")
        self.save_button.setEnabled(False)
        self.controller.load_collections_for_movie_async(
            self.movie_name,
            on_loaded=self._populate_collections,
            on_error=self._on_load_error,
        )

    def _populate_collections(
        self,
        all_collections: list[dict[str, Any]],
        assigned_names: list[str],
    ) -> None:
        self._initial_collections = list(all_collections)
        assigned_lower = {name.strip().lower() for name in assigned_names if name}
        self.collections_list.clear()

        seen_lower: set[str] = set()
        for entry in all_collections:
            name = str(entry.get("name") or "").strip()
            if not name or name.lower() in seen_lower:
                continue
            seen_lower.add(name.lower())
            self._append_checkable_item(name, checked=name.lower() in assigned_lower)

        for name in assigned_names:
            cleaned = str(name or "").strip()
            if cleaned and cleaned.lower() not in seen_lower:
                seen_lower.add(cleaned.lower())
                self._append_checkable_item(cleaned, checked=True)

        self.status_label.setText("")
        self.save_button.setEnabled(True)

    def _append_checkable_item(self, collection_name: str, checked: bool) -> None:
        item = QListWidgetItem(collection_name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(
            Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        )
        self.collections_list.addItem(item)

    def _on_load_error(self, error_message: str) -> None:
        self.status_label.setText(f"Failed to load collections: {error_message}")
        self.save_button.setEnabled(True)

    @Slot()
    def _on_add_new_clicked(self) -> None:
        new_name = self.new_collection_input.text().strip()
        if not new_name:
            return
        for row_index in range(self.collections_list.count()):
            existing_item = self.collections_list.item(row_index)
            if (
                existing_item
                and existing_item.text().strip().lower() == new_name.lower()
            ):
                existing_item.setCheckState(Qt.CheckState.Checked)
                self.new_collection_input.clear()
                return
        self._append_checkable_item(new_name, checked=True)
        self.new_collection_input.clear()

    def get_selected_collection_names(self) -> list[str]:
        """Return the names of all checked collections in the list."""
        selected: list[str] = []
        for row_index in range(self.collections_list.count()):
            item = self.collections_list.item(row_index)
            if item and item.checkState() == Qt.CheckState.Checked:
                selected.append(item.text().strip())
        return selected

    @Slot()
    def _on_save_clicked(self) -> None:
        selected_names = self.get_selected_collection_names()
        self.save_button.setEnabled(False)
        self.status_label.setText("Saving collections...")
        self.controller.save_movie_custom_collections_async(
            self.movie_name,
            selected_names,
            on_saved=self._on_save_completed,
            on_error=self._on_save_error,
        )

    def _on_save_completed(self, updated_collections: list[dict[str, Any]]) -> None:
        logger.info(
            "Saved custom collections for '%s': %s",
            self.movie_name,
            [entry.get("name") for entry in updated_collections],
        )
        self.accept()

    def _on_save_error(self, error_message: str) -> None:
        self.save_button.setEnabled(True)
        self.status_label.setText("")
        QMessageBox.warning(
            self,
            "Collection Update Failed",
            f"Could not save custom collections:\n{error_message}",
        )
