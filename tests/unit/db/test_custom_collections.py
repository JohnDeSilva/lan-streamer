"""Unit tests for custom movie collection DB queries and CollectionManagerDialog."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from sqlalchemy import text

from lan_streamer.db.connection import get_session
from lan_streamer.db.models import CustomCollection, CustomCollectionItem, Movie
from lan_streamer.db.queries_collections import (
    create_custom_collection,
    delete_custom_collection,
    get_all_custom_collections,
    set_custom_collection_poster,
    set_movie_custom_collections,
)
from lan_streamer.ui_views import Controller
from lan_streamer.ui_views.dialogs.collection_manager import CollectionManagerDialog


def _clear_collection_tables() -> None:
    with get_session() as session:
        session.execute(text("PRAGMA foreign_keys = OFF"))
        session.execute(CustomCollectionItem.__table__.delete())
        session.execute(CustomCollection.__table__.delete())
        session.execute(Movie.__table__.delete())
        session.execute(text("PRAGMA foreign_keys = ON"))


def test_custom_collections_crud_and_many_to_many() -> None:
    _clear_collection_tables()
    with get_session() as session:
        movie_a = Movie(library_name="Movies", name="Dune")
        movie_b = Movie(library_name="Movies", name="Arrival")
        session.add_all([movie_a, movie_b])
        session.commit()

    created = create_custom_collection("4K Reference", overview="Demo discs")
    assert created["name"] == "4K Reference"
    # Idempotent on case-insensitive duplicate name
    duplicate = create_custom_collection("4k reference")
    assert duplicate["id"] == created["id"]

    assigned = set_movie_custom_collections(
        "Dune", "Movies", ["4K Reference", "Sci-Fi Favorites"]
    )
    assert {entry["name"] for entry in assigned} == {
        "4K Reference",
        "Sci-Fi Favorites",
    }

    set_movie_custom_collections("Arrival", "Movies", ["Sci-Fi Favorites"])

    all_collections = get_all_custom_collections()
    by_name = {entry["name"]: entry for entry in all_collections}
    assert by_name["4K Reference"]["movie_names"] == ["Dune"]
    assert by_name["Sci-Fi Favorites"]["movie_names"] == ["Dune", "Arrival"]

    # Remove one membership from Dune
    updated = set_movie_custom_collections("Dune", "Movies", ["Sci-Fi Favorites"])
    assert [entry["name"] for entry in updated] == ["Sci-Fi Favorites"]

    assert delete_custom_collection("4K Reference") is True
    assert delete_custom_collection("NonExistent") is False


def test_set_custom_collection_poster(tmp_path: Any) -> None:
    _clear_collection_tables()
    created = create_custom_collection("Noir Classics")
    poster_file = tmp_path / "noir.jpg"
    poster_file.write_bytes(b"jpg-bytes")

    updated = set_custom_collection_poster("Noir Classics", str(poster_file))
    assert updated is not None
    assert updated["id"] == created["id"]
    assert updated["poster_path"] == str(poster_file)

    assert set_custom_collection_poster("Missing Collection", str(poster_file)) is None


def test_collection_manager_dialog_workflow(qtbot: Any) -> None:
    _clear_collection_tables()
    with get_session() as session:
        session.add(Movie(library_name="Movies", name="Dune"))
        session.commit()

    create_custom_collection("Existing List")

    controller = Controller()
    controller.current_library_name = "Movies"
    controller.cached_library_data = {
        "Dune": {
            "name": "Dune",
            "path": "/movies/Dune.mkv",
            "custom_collections": [],
            "_origin_libraries": ["Movies"],
        }
    }

    with patch.object(controller._config, "libraries", {"Movies": {"type": "movie"}}):
        dialog = CollectionManagerDialog(controller, "Dune")
        qtbot.addWidget(dialog)

        assert dialog.collections_list.count() == 1
        assert dialog.collections_list.item(0).text() == "Existing List"

        # Add a brand new collection and check it
        dialog.new_collection_input.setText("Weekend Watch")
        dialog.add_collection_button.click()
        assert dialog.collections_list.count() == 2
        assert "Weekend Watch" in dialog.get_selected_collection_names()

        dialog.save_button.click()
        assert [
            entry["name"]
            for entry in controller.cached_library_data["Dune"]["custom_collections"]
        ] == ["Weekend Watch"]
