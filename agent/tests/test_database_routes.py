"""Tests for library deletion/rename DB sync and direct database explorer API."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.testclient import TestClient
from sqlalchemy import select

from scan_agent.api.main import create_app
from scan_agent.db.connection import get_session
from scan_agent.db.models import Episode, Library, MediaFile, Movie, Series
from scan_agent.db.repository import upsert_library

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.engine import Engine

    from scan_agent.config import AgentConfig


def _seed_tv_library(engine: Engine, name: str, root_path: str) -> None:
    """Populate a TV library with one series, one season, and one episode."""
    with get_session(engine) as session:
        upsert_library(
            session,
            {
                "name": name,
                "media_type": "tv",
                "root_path": root_path,
                "items": {
                    "Show A": {
                        "metadata": {"name": "Show A", "tmdb_identifier": "101"},
                        "seasons": {
                            "Season 01": {
                                "metadata": {"name": "Season 1"},
                                "episodes": [
                                    {
                                        "episode_number": 1,
                                        "name": "Pilot",
                                        "path": f"{root_path}/Show A/Season 01/S01E01.mkv",
                                        "versions": [
                                            {
                                                "path": f"{root_path}/Show A/Season 01/S01E01.mkv"
                                            }
                                        ],
                                    }
                                ],
                            }
                        },
                    }
                },
            },
        )


def test_delete_source_removes_library_and_polymorphic_records(
    agent_config: AgentConfig, database_engine: Engine, tmp_path: Path
) -> None:
    """Deleting a configured source removes its Library, Series, Episode, and MediaFile rows."""
    _seed_tv_library(database_engine, "TV Shows", str(tmp_path / "Shows"))
    application = create_app(agent_config=agent_config, engine=database_engine)
    with TestClient(application) as client:
        response = client.delete("/api/v1/sources/tv")
        assert response.status_code == 204

    with get_session(database_engine) as session:
        assert session.scalars(select(Library)).all() == []
        assert session.scalars(select(Series)).all() == []
        assert session.scalars(select(Episode)).all() == []
        assert session.scalars(select(MediaFile)).all() == []


def test_rename_source_updates_library_name_without_orphans(
    agent_config: AgentConfig, database_engine: Engine, tmp_path: Path
) -> None:
    """Renaming a source via PATCH updates the existing Library row in SQLite."""
    _seed_tv_library(database_engine, "TV Shows", str(tmp_path / "Shows"))
    application = create_app(agent_config=agent_config, engine=database_engine)
    with TestClient(application) as client:
        response = client.patch(
            "/api/v1/sources/tv",
            json={"name": "TV Archive"},
        )
        assert response.status_code == 200

    with get_session(database_engine) as session:
        libraries = session.scalars(select(Library)).all()
        assert len(libraries) == 1
        assert libraries[0].name == "TV Archive"


def test_database_explorer_list_search_update_delete_and_query(
    agent_config: AgentConfig, database_engine: Engine, tmp_path: Path
) -> None:
    """Database explorer endpoints support listing, searching, editing, deleting, and SQL."""
    _seed_tv_library(database_engine, "TV Shows", str(tmp_path / "Shows"))
    application = create_app(agent_config=agent_config, engine=database_engine)
    with TestClient(application) as client:
        tables_response = client.get("/api/v1/database/tables")
        assert tables_response.status_code == 200
        table_names = {entry["name"] for entry in tables_response.json()}
        assert {"libraries", "series", "episodes", "media_files"} <= table_names

        rows_response = client.get(
            "/api/v1/database/tables/series/rows",
            params={"search": "Show A"},
        )
        assert rows_response.status_code == 200
        rows_payload = rows_response.json()
        assert rows_payload["total"] == 1
        series_id = rows_payload["rows"][0]["id"]

        update_response = client.patch(
            "/api/v1/database/tables/series/rows",
            json={
                "primary_key": {"id": series_id},
                "updates": {"name": "Show A Renamed"},
            },
        )
        assert update_response.status_code == 200
        assert update_response.json()["row"]["name"] == "Show A Renamed"

        sql_select = client.post(
            "/api/v1/database/query",
            json={"sql": "SELECT id, name FROM series;"},
        )
        assert sql_select.status_code == 200
        assert sql_select.json()["rows"][0]["name"] == "Show A Renamed"

        sql_invalid = client.post(
            "/api/v1/database/query",
            json={"sql": "SELECT * FROM nonexistent_table;"},
        )
        assert sql_invalid.status_code == 400

        delete_response = client.request(
            "DELETE",
            "/api/v1/database/tables/series/rows",
            json={"primary_key": {"id": series_id}},
        )
        assert delete_response.status_code == 200
        assert delete_response.json()["deleted"] == 1

    with get_session(database_engine) as session:
        assert session.scalars(select(Series)).all() == []
        assert session.scalars(select(Episode)).all() == []
        assert session.scalars(select(MediaFile)).all() == []


def test_database_cleanup_removes_orphans(
    agent_config: AgentConfig, database_engine: Engine, tmp_path: Path
) -> None:
    """Cleanup removes unconfigured libraries, empty series/movies, and dangling media files."""
    _seed_tv_library(database_engine, "TV Shows", str(tmp_path / "Shows"))
    _seed_tv_library(database_engine, "Deleted Old Library", str(tmp_path / "Old"))
    with get_session(database_engine) as session:
        shows_library = session.scalars(
            select(Library).where(Library.name == "TV Shows")
        ).one()
        empty_series = Series(library_id=shows_library.id, folder_name="Empty Show")
        empty_movie = Movie(library_id=shows_library.id, folder_name="Empty Movie")
        dangling_file = MediaFile(
            media_type="episode",
            media_id=999999,
            path="/nonexistent/dangling.mkv",
        )
        session.add_all([empty_series, empty_movie, dangling_file])

    application = create_app(agent_config=agent_config, engine=database_engine)
    with TestClient(application) as client:
        cleanup_response = client.post("/api/v1/database/cleanup")
        assert cleanup_response.status_code == 200
        summary = cleanup_response.json()
        assert summary["deleted_libraries"] == 1
        assert summary["deleted_series"] == 1
        assert summary["deleted_movies"] == 1
        assert summary["deleted_media_files"] == 2

    with get_session(database_engine) as session:
        libraries = session.scalars(select(Library)).all()
        assert [library.name for library in libraries] == ["TV Shows"]
        series_rows = session.scalars(select(Series)).all()
        assert [series.folder_name for series in series_rows] == ["Show A"]
        assert session.scalars(select(Movie)).all() == []
