from typing import Any
from unittest.mock import patch

from sqlalchemy import text

from lan_streamer.db.connection import get_session
from lan_streamer.db.models import Episode, Movie, MovieLibrary, Season, Series
from lan_streamer.db.models_cast import MediaCast, Person
from lan_streamer.ui_views import Controller, MovieDetailView


def test_movie_detail_view(qtbot: Any) -> None:
    controller = Controller()
    controller.cached_library_data = {
        "Avatar (2009)": {
            "name": "Avatar (2009)",
            "path": "/movies/Avatar/video.mkv",
            "tmdb_name": "Avatar",
            "year": 2009,
            "runtime": 162,
            "rating": "7.9",
            "genre": "Action, Adventure",
            "overview": "Pandora space doc.",
            "poster_path": "/path/to/poster.jpg",
        }
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    with (
        patch("lan_streamer.ui_views.movie_detail.Path.is_file", return_value=True),
        patch("lan_streamer.ui_views.movie_detail.QPixmap") as mock_pixmap,
        patch.object(view.poster_label, "setPixmap") as mock_set_pixmap,
    ):
        mock_pixmap.return_value.isNull.return_value = False
        view.populate_movie_details("Avatar (2009)")
        mock_set_pixmap.assert_called_once()

    assert view.title_label.text() == "Avatar"
    assert view.metadata_label.text() == "2009 • 162 min • ★ 7.9 • Action, Adventure"
    assert view.overview_label.text() == "Pandora space doc."

    # Test playback requested signal emission
    emitted_paths = []
    controller.playback_requested.connect(emitted_paths.append)

    view.play_button.click()
    assert emitted_paths == ["/movies/Avatar/video.mkv"]

    # Test trailers button click
    with patch("webbrowser.open") as mock_open:
        view.trailers_button.click()
        opened_url = mock_open.call_args.args[0]
        assert "search_query=Avatar%20trailer" in opened_url
        assert opened_url.startswith("https://")

    # Test No Poster branch
    view.populate_movie_details("Non Existent Movie")
    assert view.poster_label.text() == "No Poster"


def test_movie_detail_cast_section(qtbot: Any) -> None:
    """Test that movie detail view displays cast members."""
    controller = Controller()
    controller.current_library_name = "Movies"
    controller.cached_library_data = {
        "Test Movie": {
            "name": "Test Movie",
            "path": "/movies/Test Movie/video.mkv",
            "tmdb_name": "Test Movie",
            "year": 2020,
            "overview": "A test movie.",
            "poster_path": "/path/to/poster.jpg",
        }
    }

    # Setup database
    with get_session() as cleanup_session:
        cleanup_session.execute(text("PRAGMA foreign_keys = OFF"))
        cleanup_session.execute(MediaCast.__table__.delete())
        cleanup_session.execute(Person.__table__.delete())
        cleanup_session.execute(Episode.__table__.delete())
        cleanup_session.execute(Season.__table__.delete())
        cleanup_session.execute(Movie.__table__.delete())
        cleanup_session.execute(Series.__table__.delete())
        cleanup_session.execute(text("PRAGMA foreign_keys = ON"))

    with get_session() as session:
        movie = Movie(library_name="Movies", name="Test Movie")
        session.add(movie)
        session.flush()

        person = Person(tmdb_identifier=12345, name="Test Actor")
        session.add(person)
        session.flush()

        cast_entry = MediaCast(
            person_id=person.id,
            movie_id=movie.id,
            role="actor",
            character="Main Character",
            sort_order=1,
        )
        session.add(cast_entry)
        session.commit()

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    with (
        patch("lan_streamer.ui_views.movie_detail.Path.is_file", return_value=True),
        patch("lan_streamer.ui_views.movie_detail.QPixmap") as mock_pixmap,
        patch.object(view.poster_label, "setPixmap"),
    ):
        mock_pixmap.return_value.isNull.return_value = False
        view.populate_movie_details("Test Movie")

    # Check that cast grid is populated
    assert view._cast_grid.count() > 0


def test_movie_detail_cast_via_junction_library(qtbot: Any) -> None:
    controller = Controller()
    controller.current_library_name = "Secondary Movies"
    controller.cached_library_data = {
        "Shared Movie": {
            "name": "Shared Movie",
            "path": "/movies/Shared Movie/video.mkv",
            "tmdb_name": "Shared Movie",
            "year": 2021,
            "overview": "A shared test movie.",
            "poster_path": "/path/to/poster.jpg",
        }
    }

    # Setup database
    with get_session() as cleanup_session:
        cleanup_session.execute(text("PRAGMA foreign_keys = OFF"))
        cleanup_session.execute(MediaCast.__table__.delete())
        cleanup_session.execute(Person.__table__.delete())
        cleanup_session.execute(MovieLibrary.__table__.delete())
        cleanup_session.execute(Episode.__table__.delete())
        cleanup_session.execute(Season.__table__.delete())
        cleanup_session.execute(Movie.__table__.delete())
        cleanup_session.execute(Series.__table__.delete())
        cleanup_session.execute(text("PRAGMA foreign_keys = ON"))

    with get_session() as session:
        movie = Movie(library_name="Primary Movies", name="Shared Movie")
        session.add(movie)
        session.flush()

        junction_link = MovieLibrary(movie_id=movie.id, library_name="Secondary Movies")
        session.add(junction_link)

        person = Person(tmdb_identifier=65432, name="Junction Movie Actor")
        session.add(person)
        session.flush()

        cast_entry = MediaCast(
            person_id=person.id,
            movie_id=movie.id,
            role="actor",
            character="Lead Role",
            sort_order=1,
        )
        session.add(cast_entry)
        session.commit()

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    with (
        patch("lan_streamer.ui_views.movie_detail.Path.is_file", return_value=True),
        patch("lan_streamer.ui_views.movie_detail.QPixmap") as mock_pixmap,
        patch.object(view.poster_label, "setPixmap"),
    ):
        mock_pixmap.return_value.isNull.return_value = False
        view.populate_movie_details("Shared Movie")

    assert view._cast_grid.count() > 0
    assert view._lookup_movie_id() == movie.id


def test_movie_detail_view_navigates_back_when_movie_removed(qtbot: Any) -> None:
    from lan_streamer.system.config import config

    controller = Controller()
    controller.current_library_name = "Movies"
    config.libraries["Movies"] = {"type": "movie"}
    controller.cached_library_data = {
        "Active Movie": {"name": "Active Movie"},
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view._current_movie_name = "Deleted Movie"

    back_requested = False

    def on_back_requested() -> None:
        nonlocal back_requested
        back_requested = True

    view.back_requested.connect(on_back_requested)

    # When library is reloaded without Deleted Movie
    view.on_library_loaded()
    assert back_requested is True


def test_movie_detail_view_handles_duplicate_movie_records(qtbot: Any) -> None:
    from lan_streamer.db.connection import get_session
    from lan_streamer.db.models import Movie, MovieLibrary

    controller = Controller()
    controller.current_library_name = "Movies"

    with get_session() as session:
        movie_1 = Movie(library_name="Movies", name="Duplicate Film")
        movie_2 = Movie(library_name="Movies", name="Duplicate Film")
        session.add_all([movie_1, movie_2])
        session.flush()
        junction_1 = MovieLibrary(movie_id=movie_1.id, library_name="Movies")
        junction_2 = MovieLibrary(movie_id=movie_2.id, library_name="Movies")
        session.add_all([junction_1, junction_2])
        session.commit()

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view._current_movie_name = "Duplicate Film"

    movie_identifier = view._lookup_movie_id()
    assert movie_identifier is not None

    fetched_id, cast_entries = view._fetch_movie_db_and_cast("Duplicate Film")
    assert fetched_id is not None
    assert isinstance(cast_entries, list)


def test_movie_detail_view_load_details_async_fault_tolerant(qtbot: Any) -> None:
    import asyncio

    controller = Controller()
    controller.current_library_name = "Movies"
    controller.cached_library_data = {
        "Failing Movie": {
            "name": "Failing Movie",
            "tmdb_name": "Failing Movie",
            "overview": "Overview text",
        }
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view._current_movie_name = "Failing Movie"

    with patch.object(
        view,
        "_fetch_movie_db_and_cast",
        side_effect=RuntimeError("Simulated DB error"),
    ):
        asyncio.run(view._load_movie_details_async("Failing Movie"))

    # UI update should still have executed without raising
    assert view._current_movie_name == "Failing Movie"


def test_movie_detail_view_mark_watched_toggle(qtbot: Any) -> None:
    controller = Controller()
    controller.cached_library_data = {
        "Avatar (2009)": {
            "name": "Avatar (2009)",
            "path": "/movies/Avatar/video.mkv",
            "tmdb_name": "Avatar",
            "watched": False,
        }
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view.populate_movie_details("Avatar (2009)")

    assert hasattr(view, "mark_watched_button")
    assert view.mark_watched_button.text() == "Mark as Watched"

    with patch.object(controller, "mark_movie_watched") as mock_mark_movie:
        view.mark_watched_button.click()
        mock_mark_movie.assert_called_once_with("Avatar (2009)", True)
        assert view.mark_watched_button.text() == "Mark as Unwatched"

    # Test toggling when initially watched
    controller.cached_library_data["Avatar (2009)"]["watched"] = True
    view.populate_movie_details("Avatar (2009)")
    assert view.mark_watched_button.text() == "Mark as Unwatched"

    with patch.object(controller, "mark_movie_watched") as mock_mark_movie:
        view.mark_watched_button.click()
        mock_mark_movie.assert_called_once_with("Avatar (2009)", False)
        assert view.mark_watched_button.text() == "Mark as Watched"


def test_movie_detail_badges_resume_and_related_movies(qtbot: Any) -> None:
    """Verify pill badges, resume progress bar, and 'Recommended' library navigation."""
    controller = Controller()
    controller.cached_library_data = {
        "Dune (2021)": {
            "name": "Dune (2021)",
            "path": "/movies/Dune.mkv",
            "tmdb_name": "Dune",
            "tmdb_identifier": "438631",
            "year": 2021,
            "runtime": 155,
            "rating": "8.0",
            "genre": "Sci-Fi, Adventure",
            "last_played_position": 3600,
            "versions": [{"resolution": "2160p", "video_codec": "hevc"}],
            "recommendations": [{"id": 329865, "title": "Arrival"}],
        },
        "Arrival (2016)": {
            "name": "Arrival (2016)",
            "path": "/movies/Arrival.mkv",
            "tmdb_name": "Arrival",
            "tmdb_identifier": "329865",
            "genre": "Sci-Fi, Drama",
        },
        "Some Series": {
            "name": "Some Series",
            "seasons": {"Season 1": {"episodes": []}},
        },
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view.populate_movie_details("Dune (2021)")

    # Pill badges rendered (excluding stretch item)
    badge_texts = [
        view._badges_layout.itemAt(i).widget().text()
        for i in range(view._badges_layout.count())
        if view._badges_layout.itemAt(i).widget() is not None
    ]
    assert "2021" in badge_texts
    assert "2h 35m" in badge_texts
    assert "★ 8.0" in badge_texts
    assert "2160p HEVC" in badge_texts
    assert "Sci-Fi" in badge_texts

    # Resume progress bar & button label
    assert not view.resume_progress_bar.isHidden()
    assert view.resume_progress_bar.value() > 0
    assert view.play_button.text().startswith("Resume (")

    # Recommended strip shows owned recommended/similar movies under "Recommended"
    assert view._related_header.text() == "Recommended"
    assert view._related_grid.count() == 1

    selected_movies: list[str] = []
    controller.movie_selected.connect(selected_movies.append)
    related_card = view._related_grid.itemAt(0).widget()
    assert related_card is not None
    related_card.mousePressEvent(None)
    assert selected_movies == ["Arrival (2016)"]

    # Resume fallback when runtime is unknown
    controller.cached_library_data["Arrival (2016)"]["last_played_position"] = 1800
    view.populate_movie_details("Arrival (2016)")
    assert view.resume_progress_bar.isHidden()
    assert view.play_button.text() == "Resume (30m in)"


def test_movie_detail_backdrop_and_director_credit(qtbot: Any, tmp_path: Any) -> None:
    """Verify backdrop image loading and director credit display from DB."""
    from PySide6.QtGui import QPixmap as RealQPixmap

    from lan_streamer.db.models_cast import MediaImage

    backdrop_file = tmp_path / "backdrop.png"
    pixmap = RealQPixmap(32, 18)
    pixmap.fill()
    assert pixmap.save(str(backdrop_file), "PNG")

    controller = Controller()
    controller.current_library_name = "Movies"
    controller.cached_library_data = {
        "Blade Runner 2049": {
            "name": "Blade Runner 2049",
            "path": "/movies/BR2049.mkv",
            "tmdb_name": "Blade Runner 2049",
        }
    }

    with get_session() as cleanup_session:
        cleanup_session.execute(text("PRAGMA foreign_keys = OFF"))
        cleanup_session.execute(MediaImage.__table__.delete())
        cleanup_session.execute(MediaCast.__table__.delete())
        cleanup_session.execute(Person.__table__.delete())
        cleanup_session.execute(Movie.__table__.delete())
        cleanup_session.execute(text("PRAGMA foreign_keys = ON"))

    with get_session() as session:
        movie = Movie(library_name="Movies", name="Blade Runner 2049")
        session.add(movie)
        session.flush()

        director = Person(tmdb_identifier=99999, name="Denis Villeneuve")
        session.add(director)
        session.flush()

        session.add(
            MediaCast(
                person_id=director.id,
                movie_id=movie.id,
                role="director",
                sort_order=0,
            )
        )
        session.add(
            MediaImage(
                movie_id=movie.id,
                image_type="backdrop",
                source="tmdb",
                local_path=str(backdrop_file),
                is_selected=True,
                sort_order=0,
            )
        )
        session.commit()

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view.show()
    view.populate_movie_details("Blade Runner 2049")
    qtbot.waitExposed(view)

    assert view._director_label.text() == "Directed by Denis Villeneuve"
    assert view._hero_frame._backdrop_pixmap is not None
    assert not view._hero_frame._backdrop_pixmap.isNull()


def test_movie_detail_shows_collection_instead_of_similar_movies(qtbot: Any) -> None:
    """Movies in a collection display their collection list instead of genre matches."""
    controller = Controller()
    controller.cached_library_data = {
        "Dune (2021)": {
            "name": "Dune (2021)",
            "path": "/movies/Dune.mkv",
            "tmdb_identifier": "438631",
            "tmdb_name": "Dune",
            "year": 2021,
            "genre": "Sci-Fi",
            "collection_identifier": 726871,
            "collection_name": "Dune Collection",
        },
        "Dune: Part Two (2024)": {
            "name": "Dune: Part Two (2024)",
            "path": "/movies/Dune2.mkv",
            "tmdb_identifier": "693134",
            "tmdb_name": "Dune: Part Two",
            "year": 2024,
            "genre": "Sci-Fi",
            "collection_identifier": 726871,
            "collection_name": "Dune Collection",
        },
        "Arrival (2016)": {
            "name": "Arrival (2016)",
            "path": "/movies/Arrival.mkv",
            "tmdb_identifier": "329865",
            "tmdb_name": "Arrival",
            "year": 2016,
            "genre": "Sci-Fi",
        },
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    # 1. Offline / unconfigured TMDB: shows owned collection movies, excludes Arrival
    with patch(
        "lan_streamer.providers.tmdb.tmdb_client.get_collection_details",
        return_value=None,
    ):
        view.populate_movie_details("Dune (2021)")

    assert view._related_header.text() == "Dune Collection"
    assert view._related_grid.count() == 1

    # 2. With TMDB collection details including an unowned part: shows owned + unowned
    view._collection_cache.clear()
    mock_collection = {
        "id": 726871,
        "name": "Dune Collection",
        "parts": [
            {"id": 438631, "title": "Dune", "release_date": "2021-09-15"},
            {"id": 693134, "title": "Dune: Part Two", "release_date": "2024-02-27"},
            {"id": 999999, "title": "Dune: Messiah", "release_date": "2026-12-18"},
        ],
    }
    with patch(
        "lan_streamer.providers.tmdb.tmdb_client.get_collection_details",
        return_value=mock_collection,
    ):
        view.populate_movie_details("Dune (2021)")

    assert view._related_header.text() == "Dune Collection"
    assert view._related_grid.count() == 2


def test_movie_detail_shows_custom_collection_when_no_tmdb_collection(
    qtbot: Any,
) -> None:
    """Standalone movies in a custom collection show that custom collection strip."""
    controller = Controller()
    controller.cached_library_data = {
        "Heat (1995)": {
            "name": "Heat (1995)",
            "path": "/movies/Heat.mkv",
            "tmdb_name": "Heat",
            "year": 1995,
            "genre": "Crime",
            "custom_collections": [
                {"id": "c1", "name": "4K Favorites", "sort_order": 0}
            ],
        },
        "Collateral (2004)": {
            "name": "Collateral (2004)",
            "path": "/movies/Collateral.mkv",
            "tmdb_name": "Collateral",
            "year": 2004,
            "genre": "Thriller",
            "custom_collections": [
                {"id": "c1", "name": "4K Favorites", "sort_order": 1}
            ],
        },
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view.populate_movie_details("Heat (1995)")

    assert view._related_header.text() == "4K Favorites"
    assert view._related_grid.count() == 1


def test_movie_detail_displays_multiple_collections(qtbot: Any) -> None:
    """Movies in both TMDB and multiple custom collections render a named strip for each."""
    controller = Controller()
    controller.cached_library_data = {
        "Heat (1995)": {
            "name": "Heat (1995)",
            "path": "/movies/Heat.mkv",
            "tmdb_name": "Heat",
            "tmdb_identifier": "949",
            "collection_identifier": 100,
            "collection_name": "Crime Saga",
            "year": 1995,
            "custom_collections": [
                {"id": "c1", "name": "4K Favorites", "sort_order": 0},
                {"id": "c2", "name": "Heist Night", "sort_order": 0},
            ],
        },
        "Heat 2 (2026)": {
            "name": "Heat 2 (2026)",
            "path": "/movies/Heat2.mkv",
            "tmdb_name": "Heat 2",
            "tmdb_identifier": "950",
            "collection_identifier": 100,
            "collection_name": "Crime Saga",
            "year": 2026,
        },
        "Collateral (2004)": {
            "name": "Collateral (2004)",
            "path": "/movies/Collateral.mkv",
            "tmdb_name": "Collateral",
            "year": 2004,
            "custom_collections": [
                {"id": "c1", "name": "4K Favorites", "sort_order": 1},
            ],
        },
        "Thief (1981)": {
            "name": "Thief (1981)",
            "path": "/movies/Thief.mkv",
            "tmdb_name": "Thief",
            "year": 1981,
            "custom_collections": [
                {"id": "c2", "name": "Heist Night", "sort_order": 1},
            ],
        },
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    with patch(
        "lan_streamer.providers.tmdb.tmdb_client.get_collection_details",
        return_value=None,
    ):
        view.populate_movie_details("Heat (1995)")

    assert view._related_header.text() == "Crime Saga"
    assert view._related_grid.count() == 1
    assert view._extra_collections_layout.count() == 4
    extra_headers = [
        view._extra_collections_layout.itemAt(i).widget().text() for i in (0, 2)
    ]
    assert extra_headers == ["4K Favorites", "Heist Night"]


def test_movie_detail_displays_extended_tmdb_fields_and_imdb_link(
    qtbot: Any,
) -> None:
    """MovieDetailView renders content rating, status, country, budget/revenue, IMDb link, and related strips."""
    controller = Controller()
    controller.cached_library_data = {
        "Arrival (2016)": {
            "name": "Arrival (2016)",
            "path": "/movies/Arrival.mkv",
            "tmdb_name": "Arrival",
            "tmdb_identifier": "329865",
            "year": 2016,
            "runtime": 116,
            "rating": "7.6",
            "genre": "Drama, Science Fiction",
            "content_rating": "PG-13",
            "status": "Released",
            "origin_country": "US, CA",
            "budget": 47000000,
            "revenue": 203388186,
            "imdb_identifier": "tt2543164",
            "recommendations": [
                {
                    "id": 335984,
                    "title": "Blade Runner 2049",
                    "release_date": "2017-10-04",
                    "vote_average": 7.6,
                },
                {
                    "id": 264660,
                    "title": "Ex Machina",
                    "release_date": "2015-01-21",
                    "vote_average": 7.6,
                },
            ],
            "similar_movies": [
                {
                    "id": 157336,
                    "title": "Interstellar",
                    "release_date": "2014-11-05",
                    "vote_average": 8.4,
                }
            ],
        },
        "Blade Runner 2049 (2017)": {
            "name": "Blade Runner 2049 (2017)",
            "path": "/movies/BladeRunner2049.mkv",
            "tmdb_name": "Blade Runner 2049",
            "tmdb_identifier": "335984",
            "year": 2017,
            "genre": "Science Fiction",
        },
        "Interstellar (2014)": {
            "name": "Interstellar (2014)",
            "path": "/movies/Interstellar.mkv",
            "tmdb_name": "Interstellar",
            "tmdb_identifier": "157336",
            "year": 2014,
            "genre": "Science Fiction",
        },
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)
    view.populate_movie_details("Arrival (2016)")

    badge_texts = [
        view._badges_layout.itemAt(index).widget().text()
        for index in range(view._badges_layout.count())
        if view._badges_layout.itemAt(index).widget() is not None
    ]
    assert "PG-13" in badge_texts

    assert not view._extended_info_label.isHidden()
    assert view._extended_info_label.openExternalLinks()
    extended_html = view._extended_info_label.text()
    assert "Status: Released" in extended_html
    assert "Country: US, CA" in extended_html
    assert "Budget: $47,000,000" in extended_html
    assert "Revenue: $203,388,186" in extended_html
    assert 'href="https://' in extended_html
    assert 'www.imdb.com/title/tt2543164/"' in extended_html
    assert "IMDb: tt2543164" in extended_html

    assert not view._related_header.isHidden()
    assert view._related_header.text() == "Recommended"
    # Ex Machina (264660) is not in library, so only Blade Runner 2049 & Interstellar appear
    assert view._related_grid.count() == 2

    selected_movies: list[str] = []
    controller.movie_selected.connect(selected_movies.append)
    recommended_owned_card = view._related_grid.itemAt(0).widget()
    assert recommended_owned_card is not None
    recommended_owned_card.mousePressEvent(None)
    assert selected_movies == ["Blade Runner 2049 (2017)"]

    view.populate_movie_details("Blade Runner 2049 (2017)")
    assert view._extended_info_label.isHidden()
    assert view._related_header.isHidden()
    assert view._related_scroll.isHidden()


def test_movie_detail_fetches_tmdb_cast_and_caches_profiles_for_remote_movie(
    qtbot: Any, tmp_path: Any
) -> None:
    """Remote/uncached movies fetch TMDB credits, cache profiles, and show Cast & Crew above Collection/Recommended."""
    controller = Controller()
    controller.current_library_name = "Remote Movies"
    controller.cached_library_data = {
        "Arrival (2016)": {
            "name": "Arrival (2016)",
            "path": "/movies/Arrival.mkv",
            "tmdb_name": "Arrival",
            "tmdb_identifier": "329865",
            "year": 2016,
            "recommendations": [{"id": 335984, "title": "Blade Runner 2049"}],
        },
        "Blade Runner 2049 (2017)": {
            "name": "Blade Runner 2049 (2017)",
            "path": "/movies/BladeRunner2049.mkv",
            "tmdb_name": "Blade Runner 2049",
            "tmdb_identifier": "335984",
        },
    }

    cached_profile_file = tmp_path / "tmdb_person_500.jpg"
    cached_profile_file.write_bytes(b"fake-image")

    mock_credits = {
        "crew": [
            {
                "id": 500,
                "name": "Denis Villeneuve",
                "job": "Director",
                "profile_path": "/dv.jpg",
            }
        ],
        "cast": [
            {
                "id": 9273,
                "name": "Amy Adams",
                "character": "Louise Banks",
                "order": 0,
                "profile_path": "/aa.jpg",
            }
        ],
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    with (
        patch(
            "lan_streamer.providers.tmdb.tmdb_client.is_configured", return_value=True
        ),
        patch(
            "lan_streamer.providers.tmdb.tmdb_client.get_movie_credits",
            return_value=mock_credits,
        ) as mock_get_credits,
        patch(
            "lan_streamer.providers.tmdb.tmdb_client.download_and_cache_profile",
            return_value=str(cached_profile_file),
        ) as mock_cache_profile,
    ):
        view.populate_movie_details("Arrival (2016)")

    mock_get_credits.assert_called_once_with(329865)
    assert mock_cache_profile.call_count == 2
    assert not view._cast_header.isHidden()
    assert view._cast_grid.count() == 2
    assert view._director_label.text() == "Directed by Denis Villeneuve"

    # Cast & Crew appears above the Collection / Recommended strip in the page layout
    main_layout = view._cast_header.parentWidget().layout()
    assert main_layout is not None
    assert main_layout.indexOf(view._cast_header) < main_layout.indexOf(
        view._related_header
    )


def test_movie_detail_version_selector_defaults_to_highest_res_and_switches(
    qtbot, tmp_path
) -> None:
    """MovieDetailView shows a version selector for multi-file movies and switches active file."""
    from unittest.mock import MagicMock

    path_1080 = str(tmp_path / "Inception.1080p.mkv")
    path_4k = str(tmp_path / "Inception.2160p.mkv")

    controller = MagicMock()
    controller.is_video_playing = False
    controller.current_library_name = "Movies"
    controller.cached_library_data = {
        "Inception (2010)": {
            "name": "Inception (2010)",
            "tmdb_name": "Inception",
            "path": path_4k,
            "resolution": "3840x2160",
            "video_codec": "hevc",
            "versions": [
                {
                    "path": path_1080,
                    "resolution": "1920x1080",
                    "video_codec": "h264",
                    "bit_rate": 8_000_000,
                },
                {
                    "path": path_4k,
                    "resolution": "3840x2160",
                    "video_codec": "hevc",
                    "bit_rate": 25_000_000,
                },
            ],
        }
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    with patch(
        "lan_streamer.providers.tmdb.tmdb_client.is_configured", return_value=False
    ):
        view.populate_movie_details("Inception (2010)")

    assert not view.version_selector.isHidden()
    assert view.version_selector.count() == 2
    assert view.version_selector.itemData(0) == path_4k
    assert view.version_selector.itemData(1) == path_1080
    assert view.version_selector.currentData() == path_4k
    assert view._current_movie_path == path_4k

    # Switch to 1080p version
    view.version_selector.setCurrentIndex(1)
    assert view._current_movie_path == path_1080
    controller.update_movie_metadata.assert_called_once()
    call_args = controller.update_movie_metadata.call_args[0]
    assert call_args[0] == "Inception (2010)"
    assert call_args[1] == path_4k
    assert call_args[2]["default_path"] == path_1080
    assert call_args[2]["path"] == path_1080
    assert call_args[2]["resolution"] == "1920x1080"

    # Clicking Play Movie requests playback of the newly selected 1080p file
    view._on_play_clicked()
    controller.playback_requested.emit.assert_called_with(path_1080)


def test_movie_detail_version_selector_hidden_for_single_file(qtbot, tmp_path) -> None:
    """MovieDetailView hides the version selector when a movie has only one file."""
    from unittest.mock import MagicMock

    path_1080 = str(tmp_path / "Inception.1080p.mkv")

    controller = MagicMock()
    controller.is_video_playing = False
    controller.current_library_name = "Movies"
    controller.cached_library_data = {
        "Inception (2010)": {
            "name": "Inception (2010)",
            "path": path_1080,
            "versions": [
                {
                    "path": path_1080,
                    "resolution": "1920x1080",
                    "video_codec": "h264",
                }
            ],
        }
    }

    view = MovieDetailView(controller)
    qtbot.addWidget(view)

    with patch(
        "lan_streamer.providers.tmdb.tmdb_client.is_configured", return_value=False
    ):
        view.populate_movie_details("Inception (2010)")

    assert view.version_selector.isHidden()
