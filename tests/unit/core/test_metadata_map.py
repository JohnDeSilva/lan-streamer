"""Unit tests for pure-Python lan_streamer.core.metadata_map."""

from __future__ import annotations

from lan_streamer.core.metadata_map import (
    extract_tmdb_credits_entries,
    extract_tmdb_movie_enrichment,
    extract_tmdb_series_enrichment,
    map_tmdb_role,
)


def test_map_tmdb_role() -> None:
    assert map_tmdb_role("Actor", "Acting") == "actor"
    assert map_tmdb_role("Director", "Directing") == "director"
    assert map_tmdb_role("Screenplay", "Writing") == "writer"
    assert map_tmdb_role("Executive Producer", "Production") == "producer"
    assert map_tmdb_role("Creator", "Production") == "creator"
    assert map_tmdb_role("Editor", "Editing") == "editor"


def test_extract_tmdb_credits_entries_limits_and_filters() -> None:
    credits_payload = {
        "cast": [
            {"id": 1, "name": "Alice", "character": "Hero", "order": 0},
            {"id": 2, "name": ""},  # skipped
        ],
        "crew": [
            {"id": 3, "name": "Bob", "job": "Director"},
            {"id": 4, "name": "Carol", "job": "Best Boy"},  # unmapped, skipped
        ],
    }
    entries = extract_tmdb_credits_entries(credits_payload, max_cast=10, max_crew=5)
    assert len(entries) == 2
    assert entries[0][1] == "actor"
    assert entries[0][2] == "Hero"
    assert entries[1][1] == "director"
    assert entries[1][3] == "Director"


def test_extract_tmdb_enrichment_helpers() -> None:
    series = extract_tmdb_series_enrichment(
        {
            "name": "Dark",
            "overview": "Time travel",
            "poster_path": "/p.jpg",
            "backdrop_path": "/b.jpg",
            "first_air_date": "2017-12-01",
            "last_air_date": "2020-06-27",
            "status": "Ended",
        }
    )
    assert series["year"] == 2017
    assert series["air_date_first"] == "2017-12-01"

    movie = extract_tmdb_movie_enrichment(
        {
            "title": "Arrival",
            "overview": "Linguistics",
            "release_date": "2016-11-11",
            "runtime": 116,
        }
    )
    assert movie["name"] == "Arrival"
    assert movie["year"] == 2016
    assert movie["runtime_seconds"] == 6960
