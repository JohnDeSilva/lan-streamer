"""Unit tests for CollectionManagerDialog UI elements and interactions."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt

from lan_streamer.ui_views.dialogs.collection_manager import CollectionManagerDialog

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _make_controller(
    all_collections: list[dict[str, Any]] | None = None,
    assigned_names: list[str] | None = None,
    load_error: str | None = None,
) -> MagicMock:
    controller = MagicMock()

    def _load(
        movie_name: str,
        on_loaded: Any,
        on_error: Any,
    ) -> None:
        if load_error:
            on_error(load_error)
        else:
            on_loaded(all_collections or [], assigned_names or [])

    controller.load_collections_for_movie_async.side_effect = _load
    return controller


def test_collection_manager_populates_and_deduplicates(qtbot: QtBot) -> None:
    controller = _make_controller(
        all_collections=[
            {"id": 1, "name": "Favorites"},
            {"id": 2, "name": "favorites"},
            {"id": 3, "name": "Sci-Fi"},
        ],
        assigned_names=["Sci-Fi", "Action"],
    )
    dialog = CollectionManagerDialog(controller, "Inception")
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == "Collections — Inception"
    assert dialog.save_button.isEnabled() is True
    assert dialog.collections_list.count() == 3
    assert set(dialog.get_selected_collection_names()) == {"Sci-Fi", "Action"}


def test_collection_manager_add_new_and_existing_item(qtbot: QtBot) -> None:
    controller = _make_controller(
        all_collections=[{"id": 1, "name": "Favorites"}],
        assigned_names=[],
    )
    dialog = CollectionManagerDialog(controller, "Inception")
    qtbot.addWidget(dialog)

    # Blank input is ignored
    dialog.new_collection_input.setText("   ")
    dialog.add_collection_button.click()
    assert dialog.collections_list.count() == 1

    # Matching existing item checks it instead of duplicating
    dialog.new_collection_input.setText("favorites")
    dialog.add_collection_button.click()
    assert dialog.collections_list.count() == 1
    item = dialog.collections_list.item(0)
    assert item is not None
    assert item.checkState() == Qt.CheckState.Checked
    assert dialog.new_collection_input.text() == ""

    # New name appends checked item
    dialog.new_collection_input.setText("Noir")
    dialog.add_collection_button.click()
    assert dialog.collections_list.count() == 2
    assert set(dialog.get_selected_collection_names()) == {"Favorites", "Noir"}


def test_collection_manager_save_success_and_error(qtbot: QtBot) -> None:
    controller = _make_controller(
        all_collections=[{"id": 1, "name": "Favorites"}],
        assigned_names=["Favorites"],
    )

    def _save_success(
        movie_name: str,
        selected_names: list[str],
        on_saved: Any,
        on_error: Any,
    ) -> None:
        on_saved([{"id": 1, "name": name} for name in selected_names])

    controller.save_movie_custom_collections_async.side_effect = _save_success
    dialog = CollectionManagerDialog(controller, "Inception")
    qtbot.addWidget(dialog)

    accepted = []
    dialog.accepted.connect(lambda: accepted.append(True))
    dialog.save_button.click()
    assert accepted == [True]

    # Error path re-enables save button and shows warning
    def _save_error(
        movie_name: str,
        selected_names: list[str],
        on_saved: Any,
        on_error: Any,
    ) -> None:
        on_error("Network down")

    controller.save_movie_custom_collections_async.side_effect = _save_error
    error_dialog = CollectionManagerDialog(controller, "Inception")
    qtbot.addWidget(error_dialog)
    with patch("lan_streamer.ui_views.proxy.QMessageBox.warning") as mock_warn:
        error_dialog.save_button.click()
        mock_warn.assert_called_once()
    assert error_dialog.save_button.isEnabled() is True
    assert error_dialog.status_label.text() == ""


def test_collection_manager_load_error_shows_message(qtbot: QtBot) -> None:
    controller = _make_controller(load_error="Timeout")
    dialog = CollectionManagerDialog(controller, "Inception")
    qtbot.addWidget(dialog)

    assert dialog.save_button.isEnabled() is True
    assert "Failed to load collections: Timeout" in dialog.status_label.text()
