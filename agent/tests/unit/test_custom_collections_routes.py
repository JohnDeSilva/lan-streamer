"""Unit tests for remote scan agent custom collection API and repository."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from scan_agent.api.main import create_app
from scan_agent.config import AgentConfig
from scan_agent.db.models import Base, Library, Movie
from scan_agent.db.repository import load_library_dict

if TYPE_CHECKING:
    from pathlib import Path


def _build_client(tmp_path: Path) -> tuple[TestClient, object]:
    db_path = tmp_path / "agent_collections.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    config = AgentConfig(data_directory=tmp_path)
    app = create_app(agent_config=config, engine=engine)
    return TestClient(app), engine


def test_agent_custom_collections_crud_and_library_serialization(
    tmp_path: Path,
) -> None:
    client, engine = _build_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Movies", media_type="movie", root_path="/media/movies")
        session.add(lib)
        session.flush()
        movie = Movie(
            library_id=lib.id,
            folder_name="Dune (2021)",
            name="Dune",
            path="/media/movies/Dune (2021)/Dune.mkv",
        )
        session.add(movie)
        session.commit()
        movie_id = movie.id

    create_resp = client.post(
        "/api/v1/collections", json={"name": "Sci-Fi Picks", "overview": "Top picks"}
    )
    assert create_resp.status_code == 201
    collection_id = create_resp.json()["id"]

    assign_resp = client.put(
        "/api/v1/collections/movie",
        json={
            "movie_id": movie_id,
            "collection_names": ["Sci-Fi Picks", "4K Showcase"],
        },
    )
    assert assign_resp.status_code == 200
    assert {entry["name"] for entry in assign_resp.json()["custom_collections"]} == {
        "Sci-Fi Picks",
        "4K Showcase",
    }

    list_resp = client.get("/api/v1/collections")
    assert list_resp.status_code == 200
    collections = {entry["name"]: entry for entry in list_resp.json()["collections"]}
    assert collections["Sci-Fi Picks"]["movie_names"] == ["Dune"]
    assert collections["4K Showcase"]["movie_names"] == ["Dune"]

    with Session(engine) as session:
        loaded = load_library_dict(session, "Movies")
        assert {
            entry["name"] for entry in loaded["Dune (2021)"]["custom_collections"]
        } == {"Sci-Fi Picks", "4K Showcase"}

    delete_resp = client.delete(f"/api/v1/collections/{collection_id}")
    assert delete_resp.status_code == 200

    missing_delete = client.delete("/api/v1/collections/999999")
    assert missing_delete.status_code == 404
