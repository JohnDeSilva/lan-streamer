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
            rating="7.8",
            genre="Science Fiction, Adventure",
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
        assert loaded["Dune (2021)"]["genre"] == "Science Fiction, Adventure"
        assert loaded["Dune (2021)"]["rating"] == "7.8"

    delete_resp = client.delete(f"/api/v1/collections/{collection_id}")
    assert delete_resp.status_code == 200

    missing_delete = client.delete("/api/v1/collections/999999")
    assert missing_delete.status_code == 404


def test_agent_custom_collection_poster_upload_and_serialization(
    tmp_path: Path,
) -> None:
    import base64

    client, engine = _build_client(tmp_path)

    with Session(engine) as session:
        lib = Library(name="Movies", media_type="movie", root_path="/media/movies")
        session.add(lib)
        session.flush()
        movie = Movie(
            library_id=lib.id,
            folder_name="Blade Runner (1982)",
            name="Blade Runner",
            path="/media/movies/Blade Runner (1982)/Blade Runner.mkv",
        )
        session.add(movie)
        session.commit()
        movie_id = movie.id

    client.put(
        "/api/v1/collections/movie",
        json={"movie_id": movie_id, "collection_names": ["Cyberpunk"]},
    )

    sample_bytes = b"fake-png-image-bytes"
    poster_resp = client.put(
        "/api/v1/collections/poster",
        json={
            "collection_name": "Cyberpunk",
            "filename": "cyberpunk.png",
            "image_base64": base64.b64encode(sample_bytes).decode("ascii"),
        },
    )
    assert poster_resp.status_code == 200
    saved_poster_path = poster_resp.json()["poster_path"]
    assert saved_poster_path.endswith("collection_Cyberpunk.png")

    with Session(engine) as session:
        loaded = load_library_dict(session, "Movies")
        assert (
            loaded["Blade Runner (1982)"]["custom_collections"][0]["poster_path"]
            == saved_poster_path
        )


def test_agent_movie_extended_tmdb_fields_persistence_and_load(tmp_path):
    """Agent repository persists and loads extended TMDB movie fields."""
    from scan_agent.db.models import Base, Movie
    from scan_agent.db.repository import load_library_dict, upsert_library

    database_path = tmp_path / "agent_extended_movie_fields.db"
    engine = create_engine(f"sqlite:///{database_path}")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        scan_payload = {
            "Arrival (2016)": {
                "path": "/media/movies/Arrival (2016)/Arrival.mkv",
                "versions": [{"path": "/media/movies/Arrival (2016)/Arrival.mkv"}],
                "name": "Arrival",
                "year": 2016,
                "tmdb_identifier": "329865",
                "genre": "Drama, Science Fiction",
                "rating": "7.6",
                "imdb_identifier": "tt2543164",
                "origin_country": "US, CA",
                "status": "Released",
                "budget": 47000000,
                "revenue": 203388186,
                "content_rating": "PG-13",
                "recommendations": [
                    {
                        "id": 335984,
                        "title": "Blade Runner 2049",
                        "release_date": "2017-10-04",
                        "poster_path": "/poster.jpg",
                        "vote_average": 7.6,
                    }
                ],
                "similar_movies": [
                    {
                        "id": 157336,
                        "title": "Interstellar",
                        "release_date": "2014-11-05",
                        "poster_path": "/interstellar.jpg",
                        "vote_average": 8.4,
                    }
                ],
            }
        }
        upsert_library(
            session,
            {
                "name": "Movies",
                "media_type": "movie",
                "root_path": "/media/movies",
                "items": scan_payload,
            },
        )
        session.commit()

    with Session(engine) as session:
        stored_movie = (
            session.query(Movie).filter_by(folder_name="Arrival (2016)").one()
        )
        assert stored_movie.imdb_identifier == "tt2543164"
        assert stored_movie.origin_country == "US, CA"
        assert stored_movie.status == "Released"
        assert stored_movie.budget == 47000000
        assert stored_movie.revenue == 203388186
        assert stored_movie.content_rating == "PG-13"

        loaded = load_library_dict(session, "Movies")
        movie_entry = loaded["Arrival (2016)"]
        assert movie_entry["imdb_identifier"] == "tt2543164"
        assert movie_entry["origin_country"] == "US, CA"
        assert movie_entry["status"] == "Released"
        assert movie_entry["budget"] == 47000000
        assert movie_entry["revenue"] == 203388186
        assert movie_entry["content_rating"] == "PG-13"
        assert len(movie_entry["recommendations"]) == 1
        assert movie_entry["recommendations"][0]["title"] == "Blade Runner 2049"
        assert len(movie_entry["similar_movies"]) == 1
        assert movie_entry["similar_movies"][0]["title"] == "Interstellar"
