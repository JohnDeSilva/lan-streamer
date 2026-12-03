"""Unit tests for scan agent Person and MediaCast storage and serialization."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from scan_agent.config import AgentConfig, install_into_lan_streamer
from scan_agent.db.models import Base, Library, Movie, Series
from scan_agent.db.repository import (
    list_media_needing_cast,
    load_library_dict,
    sync_media_cast_from_tmdb_credits,
)
from scan_agent.scan.orchestrator import ScanOrchestrator
from scan_agent.scan.progress import ProgressBroker

if TYPE_CHECKING:
    from pathlib import Path


def test_agent_cast_persistence_and_serialization(tmp_path: Path) -> None:
    install_into_lan_streamer(AgentConfig(data_directory=tmp_path))
    engine = create_engine(f"sqlite:///{tmp_path / 'agent_cast.db'}")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        movie_lib = Library(name="Movies", media_type="movie", root_path="/movies")
        tv_lib = Library(name="TV", media_type="tv", root_path="/tv")
        session.add_all([movie_lib, tv_lib])
        session.flush()

        movie = Movie(
            library_id=movie_lib.id,
            folder_name="Dune (2021)",
            name="Dune",
            tmdb_identifier="438631",
            path="/movies/Dune (2021)/Dune.mkv",
        )
        series = Series(
            library_id=tv_lib.id,
            folder_name="Severance",
            name="Severance",
            tmdb_identifier="95396",
            path="/tv/Severance",
        )
        session.add_all([movie, series])
        session.commit()

        assert list_media_needing_cast(session, movie_lib.id, "movie") == [
            (movie.id, 438631)
        ]
        assert list_media_needing_cast(session, tv_lib.id, "tv") == [(series.id, 95396)]

        credits_payload = {
            "cast": [
                {
                    "id": 1190668,
                    "name": "Timothée Chalamet",
                    "character": "Paul Atreides",
                    "profile_path": "/tc.jpg",
                    "order": 0,
                    "credit_id": "cred_1",
                }
            ],
            "crew": [
                {
                    "id": 137427,
                    "name": "Denis Villeneuve",
                    "job": "Director",
                    "department": "Directing",
                    "profile_path": "/dv.jpg",
                    "credit_id": "cred_2",
                }
            ],
        }
        stored_movie = sync_media_cast_from_tmdb_credits(
            session, credits_payload, movie_id=movie.id
        )
        assert stored_movie == 2
        assert list_media_needing_cast(session, movie_lib.id, "movie") == []

        stored_series = sync_media_cast_from_tmdb_credits(
            session, credits_payload, series_id=series.id
        )
        assert stored_series == 2
        assert list_media_needing_cast(session, tv_lib.id, "tv") == []

        loaded_movies = load_library_dict(session, "Movies")
        movie_cast = loaded_movies["Dune (2021)"]["cast"]
        assert len(movie_cast) == 2
        assert movie_cast[0]["name"] == "Timothée Chalamet"
        assert movie_cast[0]["role"] == "actor"
        assert movie_cast[0]["character"] == "Paul Atreides"
        assert movie_cast[1]["name"] == "Denis Villeneuve"
        assert movie_cast[1]["role"] == "director"

        loaded_tv = load_library_dict(session, "TV")
        tv_cast = loaded_tv["Severance"]["cast"]
        assert len(tv_cast) == 2


def test_agent_orchestrator_populate_missing_cast(tmp_path: Path) -> None:
    agent_config = AgentConfig(data_directory=tmp_path)
    install_into_lan_streamer(agent_config)
    engine = create_engine(f"sqlite:///{tmp_path / 'agent_orch_cast.db'}")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        lib = Library(name="Movies", media_type="movie", root_path="/movies")
        session.add(lib)
        session.flush()
        movie = Movie(
            library_id=lib.id,
            folder_name="Arrival (2016)",
            name="Arrival",
            tmdb_identifier="329865",
            path="/movies/Arrival (2016)/Arrival.mkv",
        )
        session.add(movie)
        session.commit()
        lib_id = lib.id

    orchestrator = ScanOrchestrator(
        agent_config=agent_config, engine=engine, progress_broker=ProgressBroker()
    )
    with (
        patch(
            "lan_streamer.providers.tmdb.tmdb_client.is_configured",
            return_value=True,
        ),
        patch(
            "lan_streamer.providers.tmdb.tmdb_client.get_movie_credits",
            return_value={
                "cast": [
                    {
                        "id": 9273,
                        "name": "Amy Adams",
                        "character": "Louise Banks",
                        "profile_path": "/aa.jpg",
                        "order": 0,
                        "credit_id": "c_aa",
                    }
                ],
                "crew": [],
            },
        ),
        patch(
            "lan_streamer.providers.tmdb.tmdb_client.download_and_cache_profile",
            return_value=str(tmp_path / "aa.jpg"),
        ),
    ):
        orchestrator._populate_missing_cast(lib_id, "movie")

    with Session(engine) as session:
        loaded = load_library_dict(session, "Movies")
        assert loaded["Arrival (2016)"]["cast"][0]["name"] == "Amy Adams"
        assert loaded["Arrival (2016)"]["cast"][0]["profile_path"] == str(
            tmp_path / "aa.jpg"
        )


def test_agent_metadata_match_refreshes_cast(tmp_path: Path) -> None:
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from scan_agent.api.main import create_app

    agent_config = AgentConfig(data_directory=tmp_path)
    engine = create_engine(f"sqlite:///{tmp_path / 'agent_match_cast.db'}")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        lib = Library(name="Movies", media_type="movie", root_path="/movies")
        session.add(lib)
        session.flush()
        movie = Movie(
            library_id=lib.id,
            folder_name="Heat (1995)",
            name="Heat",
            path="/movies/Heat (1995)/Heat.mkv",
        )
        session.add(movie)
        session.commit()
        movie_id = movie.id

    app = create_app(agent_config=agent_config, engine=engine)
    client = TestClient(app)

    mock_tmdb = MagicMock()
    mock_tmdb.is_configured.return_value = True
    mock_tmdb.get_movie_by_id.return_value = {
        "id": 949,
        "title": "Heat",
        "overview": "Master criminal.",
        "release_date": "1995-12-15",
    }
    mock_tmdb.get_movie_credits.return_value = {
        "cast": [
            {
                "id": 1158,
                "name": "Al Pacino",
                "character": "Lt. Vincent Hanna",
                "profile_path": "/ap.jpg",
                "order": 0,
                "credit_id": "c_ap",
            }
        ],
        "crew": [],
    }
    mock_tmdb.download_and_cache_profile.return_value = str(tmp_path / "ap.jpg")

    with patch("scan_agent.api.routes_services._tmdb_client", return_value=mock_tmdb):
        resp = client.post(
            f"/api/v1/services/metadata/movie/{movie_id}/match",
            json={"tmdb_identifier": "949"},
        )
    assert resp.status_code == 202

    with Session(engine) as session:
        loaded = load_library_dict(session, "Movies")
        assert loaded["Heat (1995)"]["cast"][0]["name"] == "Al Pacino"
        assert loaded["Heat (1995)"]["cast"][0]["character"] == "Lt. Vincent Hanna"
