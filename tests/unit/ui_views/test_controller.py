import asyncio
from typing import Any, ClassVar
from unittest.mock import ANY, MagicMock, patch

import pytest

from lan_streamer.backend import MetadataApplyWorker as MetadataApplyWorker_real
from lan_streamer.ui_views import Controller


@pytest.fixture
def sample_library_dictionary() -> dict[str, Any]:
    return {
        "Cosmos": {
            "metadata": {
                "overview": "Space exploration documentary.",
                "poster_path": "/path/to/poster.jpg",
                "first_air_date": "1980-09-28",
                "tmdb_name": "Cosmos: A Personal Voyage",
                "locked_metadata": False,
            },
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "name": "test_video.mkv",
                            "path": "/path/to/test_video.mkv",
                            "watched": False,
                            "tmdb_number": 1,
                            "tmdb_name": "The Shores of the Cosmic Ocean",
                            "date_added": 1000,
                            "air_date": "1980-09-28",
                            "runtime": 60,
                        },
                        {
                            "name": "ep2.mkv",
                            "path": "/media/Cosmos/Season 1/ep2.mkv",
                            "watched": True,
                            "tmdb_number": 2,
                            "tmdb_name": "One Voice in the Cosmic Fugue",
                            "date_added": 2000,
                            "air_date": "1980-10-05",
                            "runtime": 59,
                        },
                    ]
                }
            },
        }
    }


@pytest.fixture
def mock_controller(mock_db_save):
    mock_config = MagicMock()
    mock_config.libraries = {"test_lib": {"type": "tv", "paths": ["/media/tv"]}}
    mock_config.sort_mode = "Alphabetical"
    mock_config.sort_descending = False
    mock_config.filter_out_watched = False
    from lan_streamer import db as _real_db

    controller = Controller(
        config=mock_config,
        db=_real_db,
        jellyfin_client=MagicMock(),
        tmdb_client=MagicMock(),
    )
    controller.cached_library_data = {
        "Test Show": {
            "metadata": {
                "tmdb_identifier": "12345",
                "tmdb_name": "Test Show",
                "overview": "Show overview",
                "locked_metadata": False,
            },
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "path": "/media/tv/Test Show/Season 1/S01E01.mkv",
                            "name": "Pilot",
                            "tmdb_number": 1,
                            "air_date": "2020-01-01",
                        }
                    ]
                }
            },
        },
        "Test Movie": {
            "path": "/media/movies/Test Movie.mkv",
            "tmdb_identifier": "54321",
            "tmdb_name": "Test Movie",
            "locked_metadata": False,
        },
    }
    controller.current_library_name = "test_lib"
    controller.selected_series_name = "Test Show"
    return controller


def test_controller_metrics_caching(sample_library_dictionary: dict[str, Any]) -> None:
    controller_instance = Controller(
        config=MagicMock(),
        db=MagicMock(),
        jellyfin_client=MagicMock(),
        tmdb_client=MagicMock(),
    )
    controller_instance.cached_library_data = sample_library_dictionary
    controller_instance._cache_series_metrics()

    metrics_dictionary: dict[str, Any] = sample_library_dictionary["Cosmos"]["metrics"]
    assert metrics_dictionary["total_episodes"] == 2
    assert metrics_dictionary["watched_episodes"] == 1
    assert metrics_dictionary["max_date_added"] == 2000
    assert metrics_dictionary["max_air_date"] == "1980-10-05"


def test_controller_library_selection(
    sample_library_dictionary: dict[str, Any],
) -> None:
    controller_instance = Controller()
    with patch("lan_streamer.db.load_library", return_value=sample_library_dictionary):
        loaded_signals_emitted: list[bool] = []
        controller_instance.library_loaded.connect(
            lambda: loaded_signals_emitted.append(True)
        )

        controller_instance.select_library("Main Media")
        assert controller_instance.current_library_name == "Main Media"
        assert len(loaded_signals_emitted) == 1
        assert "Cosmos" in controller_instance.cached_library_data


def test_controller_sorting_and_filtering() -> None:
    mock_config = MagicMock()
    mock_config.sort_mode = "Alphabetical"
    mock_config.sort_descending = False
    mock_config.filter_out_watched = False
    controller_instance = Controller(
        config=mock_config,
        db=MagicMock(),
        jellyfin_client=MagicMock(),
        tmdb_client=MagicMock(),
    )
    loaded_signals_emitted: list[bool] = []
    controller_instance.library_loaded.connect(
        lambda: loaded_signals_emitted.append(True)
    )

    target_mode: str = (
        "Recently Aired"
        if controller_instance.sort_mode == "Recently Added"
        else "Recently Added"
    )
    controller_instance.set_sort_mode(target_mode)
    assert controller_instance.sort_mode == target_mode
    assert mock_config.sort_mode == target_mode
    assert len(loaded_signals_emitted) == 1

    initial_filter: bool = controller_instance.filter_out_watched
    controller_instance.set_filter_out_watched(not initial_filter)
    assert controller_instance.filter_out_watched is not initial_filter
    assert mock_config.filter_out_watched is not initial_filter
    assert len(loaded_signals_emitted) == 2


def test_controller_triggers() -> None:
    mock_config = MagicMock()
    mock_config.libraries = {"Test Lib": {"type": "tv", "paths": ["/path/to/media"]}}
    controller_instance = Controller(
        config=mock_config,
        db=MagicMock(),
        jellyfin_client=MagicMock(),
        tmdb_client=MagicMock(),
    )
    controller_instance.current_library_name = "Test Lib"

    with patch("lan_streamer.ui_views.controller.AsyncScanWorker") as mock_scan:
        controller_instance.trigger_scan(force_refresh=True)
        mock_scan.assert_called_once()
        mock_scan.return_value.start.assert_called_once()


def test_controller_jellyfin_sync_triggers() -> None:
    mock_jellyfin = MagicMock()
    mock_jellyfin.is_configured.return_value = True
    controller_instance = Controller(
        config=MagicMock(),
        db=MagicMock(),
        jellyfin_client=mock_jellyfin,
        tmdb_client=MagicMock(),
    )
    with patch("lan_streamer.ui_views.controller.JellyfinPullWorker") as mock_pull:
        controller_instance.trigger_jellyfin_pull()
        mock_pull.assert_called_once()

    with patch("lan_streamer.ui_views.controller.JellyfinPushWorker") as mock_push:
        controller_instance.trigger_jellyfin_push()
        mock_push.assert_called_once()


def test_controller_worker_slots(sample_library_dictionary: dict[str, Any]) -> None:
    controller_instance = Controller()
    controller_instance.current_library_name = "Cosmos"
    controller_instance.selected_series_name = "Cosmos"
    controller_instance.cached_library_data = sample_library_dictionary

    with patch("lan_streamer.db.save_library") as mock_save:
        controller_instance._on_scan_finished(sample_library_dictionary)
        mock_save.assert_called_once()

    with patch("lan_streamer.ui_views.Controller.select_library") as mock_select:
        controller_instance._on_cleanup_finished({"series": 1})
        mock_select.assert_called_once_with("Cosmos", reset_selection=False)

    with patch("lan_streamer.ui_views.Controller.select_library") as mock_select:
        controller_instance._on_pull_finished(5)
        mock_select.assert_called_once_with("Cosmos", reset_selection=False)

    controller_instance._on_push_finished(10)
    controller_instance._on_worker_error("Test Worker Exception")


def test_controller_scan_unavailable_directories(
    sample_library_dictionary: dict[str, Any],
) -> None:
    controller_instance = Controller()
    controller_instance.current_library_name = "Cosmos"
    controller_instance.selected_series_name = "Cosmos"
    controller_instance.cached_library_data = sample_library_dictionary

    # Mock ScanWorker
    mock_scan_worker = MagicMock()
    mock_scan_worker.unavailable_directories = [
        "/unavailable/path/1",
        "/unavailable/path/2",
    ]
    controller_instance.worker_manager.scan._instance = mock_scan_worker

    status_emitted: list[str] = []
    controller_instance.status_changed.connect(status_emitted.append)

    with patch("lan_streamer.db.save_library"):
        controller_instance._on_scan_finished(sample_library_dictionary)

    assert status_emitted == [
        "root directory /unavailable/path/1 is unavailable check connection to /unavailable/path/1",
        "root directory /unavailable/path/2 is unavailable check connection to /unavailable/path/2",
    ]


def test_controller_scan_all_unavailable_directories() -> None:
    controller_instance = Controller()
    controller_instance.current_library_name = "Cosmos"

    mock_scan_all_worker = MagicMock()
    mock_scan_all_worker.unavailable_directories = ["/unavailable/all/1"]
    controller_instance.worker_manager.scan_all._instance = mock_scan_all_worker

    status_emitted: list[str] = []
    controller_instance.status_changed.connect(status_emitted.append)

    with patch.object(controller_instance, "select_library"):
        controller_instance._on_scan_all_finished()

    assert status_emitted == [
        "root directory /unavailable/all/1 is unavailable check connection to /unavailable/all/1",
    ]


def test_controller_scan_all_uses_changed_libraries() -> None:
    """_on_scan_all_finished passes changed_libraries to rebuild_for_libraries."""
    controller_instance = Controller()
    controller_instance.current_library_name = "Cosmos"

    mock_scan_all_worker = MagicMock()
    mock_scan_all_worker.unavailable_directories = []
    mock_scan_all_worker.changed_libraries = {"Cosmos", "TV Shows"}
    controller_instance.worker_manager.scan_all._instance = mock_scan_all_worker

    controller_instance._config.libraries = {
        "Movies": {},
        "Cosmos": {},
        "TV Shows": {},
        "Anime": {},
    }

    with (
        patch.object(controller_instance, "select_library"),
        patch.object(
            controller_instance._smart_row_service,
            "rebuild_for_libraries",
            return_value=[],
        ) as mock_rebuild,
    ):
        controller_instance._on_scan_all_finished()

    # Only changed libraries should be passed, not all 4 config libraries
    mock_rebuild.assert_called_once()
    rebuild_arg = mock_rebuild.call_args[0][0]
    assert set(rebuild_arg) == {"Cosmos", "TV Shows"}


def test_controller_scan_all_fallback_to_all_when_no_changed_libraries() -> None:
    """When changed_libraries is empty, _on_scan_all_finished falls back to all config libraries."""
    controller_instance = Controller()
    controller_instance.current_library_name = "Cosmos"

    mock_scan_all_worker = MagicMock()
    mock_scan_all_worker.unavailable_directories = []
    mock_scan_all_worker.changed_libraries = set()
    controller_instance.worker_manager.scan_all._instance = mock_scan_all_worker

    controller_instance._config.libraries = {
        "Movies": {},
        "Cosmos": {},
        "TV Shows": {},
        "Anime": {},
    }

    with (
        patch.object(controller_instance, "select_library"),
        patch.object(
            controller_instance._smart_row_service,
            "rebuild_for_libraries",
            return_value=[],
        ) as mock_rebuild,
    ):
        controller_instance._on_scan_all_finished()

    mock_rebuild.assert_called_once()
    rebuild_arg = mock_rebuild.call_args[0][0]
    assert set(rebuild_arg) == {"Movies", "Cosmos", "TV Shows", "Anime"}


def test_controller_scan_all_fallback_to_all_when_worker_missing_attr() -> None:
    """When worker lacks changed_libraries attr (old worker), fall back to all config libraries."""
    controller_instance = Controller()
    controller_instance.current_library_name = "Cosmos"

    # Worker without changed_libraries attribute (simulates old worker code)
    class MockWorkerWithoutChangedLibraries:
        unavailable_directories: ClassVar[list[str]] = []

    mock_scan_all_worker = MockWorkerWithoutChangedLibraries()
    controller_instance.worker_manager.scan_all._instance = mock_scan_all_worker  # type: ignore[assignment]

    controller_instance._config.libraries = {
        "Movies": {},
        "Cosmos": {},
    }

    with (
        patch.object(controller_instance, "select_library"),
        patch.object(
            controller_instance._smart_row_service,
            "rebuild_for_libraries",
            return_value=[],
        ) as mock_rebuild,
    ):
        controller_instance._on_scan_all_finished()

    mock_rebuild.assert_called_once()
    rebuild_arg = mock_rebuild.call_args[0][0]
    assert set(rebuild_arg) == {"Movies", "Cosmos"}


def test_controller_partial_scan_updates() -> None:
    controller_instance = Controller()
    controller_instance.current_library_name = "TestCinematic"
    partial_library = {"Avatar": {"metadata": {"poster_path": "/avatar.jpg"}}}
    mock_slot = MagicMock()
    controller_instance.library_loaded.connect(mock_slot)
    controller_instance._on_scan_partial(partial_library)
    assert controller_instance.cached_library_data == partial_library
    mock_slot.assert_called_once()


def test_controller_file_system_monitoring(
    sample_library_dictionary: dict[str, Any], tmp_path: Any
) -> None:
    mock_config = MagicMock()
    mock_config.libraries = {}
    controller_instance = Controller(
        config=mock_config,
        db=MagicMock(),
        jellyfin_client=MagicMock(),
        tmdb_client=MagicMock(),
    )
    media_directory = tmp_path / "cinematic_roots"
    media_directory.mkdir()
    directory_path_string = str(media_directory)

    mock_config.libraries["ActiveMonitoredLib"] = {
        "type": "tv",
        "paths": [directory_path_string],
    }

    with patch("lan_streamer.db.load_library", return_value=sample_library_dictionary):
        controller_instance.select_library("ActiveMonitoredLib")
        assert (
            directory_path_string
            in controller_instance.file_system_watcher.directories()
        )

        # Test concurrency protection
        mock_scan = MagicMock()
        mock_scan._is_async_worker = True
        controller_instance.worker_manager.scan._instance = mock_scan
        controller_instance.current_library_name = "ActiveMonitoredLib"

        with patch(
            "lan_streamer.ui_views.controller.AsyncScanWorker"
        ) as mock_worker_constructor:
            controller_instance.trigger_scan(force_refresh=False)
            mock_worker_constructor.assert_not_called()


def test_controller_update_file_system_watcher_with_event_loop(tmp_path) -> None:
    """Verify that file system watcher updates directories via async task when event loop is running."""
    event_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(event_loop)
    try:
        mock_config = MagicMock()
        valid_directory = tmp_path / "valid_watch_dir"
        valid_directory.mkdir()
        non_existent_directory = tmp_path / "non_existent_dir"
        mock_config.libraries = {
            "AsyncWatchLib": {
                "paths": [str(valid_directory), str(non_existent_directory)],
            }
        }
        controller_instance = Controller(config=mock_config)
        controller_instance._update_file_system_watcher(["AsyncWatchLib"])

        event_loop.run_until_complete(asyncio.sleep(0.05))

        watcher_directories = controller_instance.file_system_watcher.directories()
        assert str(valid_directory) in watcher_directories
        assert str(non_existent_directory) not in watcher_directories
    finally:
        for pending_task in asyncio.all_tasks(event_loop):
            pending_task.cancel()
        event_loop.run_until_complete(
            asyncio.gather(*asyncio.all_tasks(event_loop), return_exceptions=True)
        )
        event_loop.close()
        asyncio.set_event_loop(None)


def test_controller_update_file_system_watcher_without_event_loop(tmp_path) -> None:
    """Verify that file system watcher updates directories synchronously when no event loop is running."""
    mock_config = MagicMock()
    valid_directory = tmp_path / "sync_watch_dir"
    valid_directory.mkdir()
    non_existent_directory = tmp_path / "sync_missing_dir"
    mock_config.libraries = {
        "SyncWatchLib": {
            "paths": [str(valid_directory), str(non_existent_directory)],
        }
    }
    controller_instance = Controller(config=mock_config)
    controller_instance._update_file_system_watcher(["SyncWatchLib"])

    watcher_directories = controller_instance.file_system_watcher.directories()
    assert str(valid_directory) in watcher_directories
    assert str(non_existent_directory) not in watcher_directories


def test_controller_global_triggers() -> None:
    controller_instance = Controller()
    controller_instance.current_library_name = "CosmosLib"

    with patch(
        "lan_streamer.ui_views.controller.ScanAllLibrariesWorker"
    ) as mock_scan_all:
        controller_instance.trigger_scan_all(force_refresh=True)
        mock_scan_all.assert_called_once_with(
            async_task_manager=ANY,
            force_refresh=True,
            run_pass1=True,
            run_pass2=True,
            scan_archive_roots=True,
        )
        mock_scan_all.return_value.start.assert_called_once()

        # Test concurrency protection
        mock_worker = MagicMock()
        mock_worker._is_async_worker = True
        controller_instance.worker_manager.scan_all._instance = mock_worker
        controller_instance.trigger_scan_all(force_refresh=False)
        assert mock_scan_all.call_count == 1

        # Test finished callback
        with (
            patch.object(controller_instance, "select_library") as mock_select,
            patch.object(
                controller_instance, "trigger_runtime_extraction"
            ) as mock_extract,
        ):
            controller_instance._on_scan_all_finished()
            mock_select.assert_called_once_with("CosmosLib", reset_selection=False)
            mock_extract.assert_called_once()


def test_controller_toggle_series_lock(mock_controller, mock_db_save):
    mock_save, mock_movie_save = mock_db_save

    # Test TV lock
    mock_controller.toggle_series_lock("Test Show", True)
    assert (
        mock_controller.cached_library_data["Test Show"]["metadata"]["locked_metadata"]
        is True
    )
    mock_save.assert_called_once()

    # Test TV unlock
    mock_controller.toggle_series_lock("Test Show", False)
    assert (
        mock_controller.cached_library_data["Test Show"]["metadata"]["locked_metadata"]
        is False
    )

    # Test Movie lock (type="movie")
    mock_controller._config.libraries["test_lib"]["type"] = "movie"
    mock_controller.toggle_series_lock("Test Movie", True)
    assert mock_controller.cached_library_data["Test Movie"]["locked_metadata"] is True
    mock_movie_save.assert_called_once()


def test_controller_trigger_series_refresh(mock_controller):
    with patch("lan_streamer.backend.RefreshSeriesWorker") as mock_worker_class:
        mock_controller.trigger_series_refresh("Test Show")
        mock_worker_class.return_value.start.assert_called_once()


def test_controller_refresh_episode_metadata(mock_controller, mock_db_save):
    mock_save, _ = mock_db_save

    mock_tmdb = mock_controller._tmdb_client
    mock_tmdb.get_episodes.return_value = [
        {
            "episode_number": 1,
            "name": "Fresh Episode Title",
            "overview": "Fresh Episode Overview",
            "air_date": "2020-01-01",
            "runtime": 45,
        }
    ]

    mock_controller.refresh_episode_metadata(
        "Test Show", "/media/tv/Test Show/Season 1/S01E01.mkv"
    )

    ep = mock_controller.cached_library_data["Test Show"]["seasons"]["Season 1"][
        "episodes"
    ][0]
    assert ep["name"] == "Fresh Episode Title"
    assert ep["overview"] == "Fresh Episode Overview"
    assert ep["runtime"] == 45
    mock_save.assert_called_once()


def test_controller_embed_metadata_series_trigger(mock_controller):
    with patch("lan_streamer.backend.SeriesMetadataEmbedWorker") as mock_worker_class:
        mock_controller.embed_metadata_series("Test Show")
        mock_worker_class.return_value.start.assert_called_once()


def test_controller_update_series_name(mock_controller):
    mock_controller.cached_library_data["Cosmos"] = {
        "metadata": {"tmdb_name": "Cosmos"},
        "seasons": {},
    }
    with patch("lan_streamer.db.save_library") as mock_save:
        mock_controller.update_series_name("Cosmos", "New Cosmos")
        mock_save.assert_called_once()
        assert "New Cosmos" in mock_controller.cached_library_data
        assert "Cosmos" not in mock_controller.cached_library_data


def test_controller_update_movie_metadata(mock_controller):
    mock_controller.cached_library_data["Movie 1"] = {"path": "/m1"}
    with patch("lan_streamer.db.save_library") as mock_save:
        mock_controller.update_movie_metadata(
            "Movie 1", "/m1", {"tmdb_name": "New Movie"}
        )
        mock_save.assert_called_once()
        assert (
            mock_controller.cached_library_data["Movie 1"]["tmdb_name"] == "New Movie"
        )


def test_controller_update_metadata_match_syncs_with_episode_groups(
    mock_controller, mock_db_save
) -> None:
    mock_save, _ = mock_db_save

    # Make the episode name/path parseable as S01E01
    ep = mock_controller.cached_library_data["Test Show"]["seasons"]["Season 1"][
        "episodes"
    ][0]
    ep["name"] = "S01E01.mkv"

    # Mock TV Episode Group details
    mock_group_details = {
        "id": "group-id-123",
        "name": "TVDB Seasons",
        "groups": [
            {
                "name": "Season 1",
                "order": 1,
                "episodes": [
                    {
                        "id": "ep-sync-999",
                        "name": "Synced Episode Name",
                        "order": 0,  # Group order is 0 (first ep)
                        "season_number": 1,
                        "episode_number": 10,  # Absolute number
                        "air_date": "2020-01-02",
                        "runtime": 50,
                    }
                ],
            }
        ],
    }

    mock_tmdb = mock_controller._tmdb_client
    mock_tmdb.get_season_based_episode_group.return_value = mock_group_details

    with patch.object(MetadataApplyWorker_real, "start", lambda self: self.run()):
        mock_controller.apply_metadata_match(
            "Test Show",
            {"id": "999", "name": "Matched Show Title", "first_air_date": "2020-01-01"},
        )

    mock_tmdb.get_season_based_episode_group.assert_called_once_with("999")
    mock_tmdb.get_episodes.assert_not_called()

    updated_ep = mock_controller.cached_library_data["Test Show"]["seasons"][
        "Season 1"
    ]["episodes"][0]
    assert updated_ep["tmdb_episode_identifier"] == "ep-sync-999"
    assert updated_ep["tmdb_name"] == "Synced Episode Name"
    assert updated_ep["runtime"] == 50
    assert updated_ep["tmdb_number"] == 1
    mock_save.assert_called_once()


def test_controller_delete_series(mock_controller) -> None:
    mock_controller.cached_library_data = {"DeleteShow": {}}
    mock_controller.current_library_name = "test_lib"

    with (
        patch("lan_streamer.db.delete_series_record") as mock_db_delete,
        patch.object(mock_controller, "select_library") as mock_select,
    ):
        mock_controller.delete_series("DeleteShow")
        mock_db_delete.assert_called_once_with("test_lib", "DeleteShow")
        mock_select.assert_called_once_with("test_lib", reset_selection=True)


def test_controller_delete_episode(mock_controller) -> None:
    mock_controller.current_library_name = "test_lib"

    with (
        patch("lan_streamer.db.delete_episode_record") as mock_db_delete,
        patch.object(mock_controller, "select_library") as mock_select,
    ):
        mock_controller.delete_episode("/path/to/ep.mkv")
        mock_db_delete.assert_called_once_with("/path/to/ep.mkv")
        mock_select.assert_called_once_with("test_lib", reset_selection=False)


# ------------------------------------------------------------------
# Constructor fallback tests
# ------------------------------------------------------------------


def test_controller_fallback_to_default_clients() -> None:
    """When dependencies are None, Controller falls back to default globals."""
    c = Controller(tmdb_client=None, jellyfin_client=None, config=None, db=None)
    assert c._tmdb_client is not None
    assert c._jellyfin_client is not None
    assert c._config is not None
    assert c._db is not None
    assert callable(getattr(c._tmdb_client, "get_episodes", None))
    assert callable(getattr(c._jellyfin_client, "is_configured", None))


def test_controller_scan_and_update_flow_isolation(mock_controller) -> None:
    """Verify that scan_and_update chain passes flow-local data through callbacks."""
    mock_controller.trigger_runtime_extraction = MagicMock()
    mock_controller._running_pass3_after_scan = True

    seasons = {"season1"}
    movies = {"movie1"}
    mock_controller._on_scan_and_update_cleanup_finished({}, seasons, movies)

    mock_controller.trigger_runtime_extraction.assert_called_once_with(seasons, movies)


# ------------------------------------------------------------------
# BUG-08: scan_completed must be emitted even when rebuild_for_libraries raises
# ------------------------------------------------------------------


def test_scan_all_emits_scan_completed_on_cache_rebuild_error() -> None:
    """BUG-08: scan_completed must fire when rebuild_for_libraries raises."""
    controller_instance = Controller()
    controller_instance.current_library_name = "TV"

    mock_scan_all_worker = MagicMock()
    mock_scan_all_worker.unavailable_directories = []
    mock_scan_all_worker.changed_libraries = {"TV"}
    controller_instance.worker_manager.scan_all._instance = mock_scan_all_worker

    scan_completed_emitted = MagicMock()
    controller_instance.scan_completed.connect(scan_completed_emitted)

    with (
        patch.object(controller_instance, "select_library"),
        patch.object(
            controller_instance._smart_row_service,
            "rebuild_for_libraries",
            side_effect=Exception("Simulated DB error during cache rebuild"),
        ),
    ):
        controller_instance._on_scan_all_finished()

    scan_completed_emitted.assert_called_once()


# ------------------------------------------------------------------
# BUG-12: PostScanWorker with _skip_scan_completed must not emit scan_completed
# ------------------------------------------------------------------


def test_post_scan_worker_skip_scan_completed_done_callback() -> None:
    """BUG-12: _skip_scan_completed=True prevents PostScanWorker done from
    emitting scan_completed (avoids double-emit on scan-and-update path)."""
    with patch("lan_streamer.ui_views.controller.QFileSystemWatcher"):
        controller = Controller()
    controller.current_library_name = "test_lib"

    mock_worker_instance = MagicMock()
    mock_worker_instance.start = MagicMock()
    mock_worker_instance.finished = MagicMock()
    mock_worker_instance.finished.connect = MagicMock()
    mock_worker_instance.error = MagicMock()
    mock_worker_instance.error.connect = MagicMock()
    mock_worker_class = MagicMock(return_value=mock_worker_instance)

    mock_scan_worker = MagicMock()
    mock_scan_worker.changed_season_ids = set()
    mock_scan_worker.changed_movie_ids = set()
    mock_scan_worker.unavailable_directories = []
    controller.worker_manager.scan._instance = mock_scan_worker

    mock_module = MagicMock()
    mock_module.PostScanWorker = mock_worker_class

    scan_completed_emitted = MagicMock()
    controller.scan_completed.connect(scan_completed_emitted)

    with patch.dict(
        "sys.modules", {"lan_streamer.backend.post_scan_worker": mock_module}
    ):
        controller._on_scan_finished({"test_series": {}}, _skip_scan_completed=True)

    # Extract the done callback from the finished.connect call
    done_callback = mock_worker_instance.finished.connect.call_args[0][0]
    # Invoke done callback with sample result containing changed hashes
    done_callback({"changed_hashes": ["hash1"]})

    # scan_completed must NOT be emitted by the PostScanWorker done path
    scan_completed_emitted.assert_not_called()


def test_post_scan_worker_skip_scan_completed_error_callback() -> None:
    """BUG-12: _skip_scan_completed=True prevents PostScanWorker error from
    emitting scan_completed (avoids double-emit on scan-and-update path)."""
    with patch("lan_streamer.ui_views.controller.QFileSystemWatcher"):
        controller = Controller()
    controller.current_library_name = "test_lib"

    mock_worker_instance = MagicMock()
    mock_worker_instance.start = MagicMock()
    mock_worker_instance.finished = MagicMock()
    mock_worker_instance.finished.connect = MagicMock()
    mock_worker_instance.error = MagicMock()
    mock_worker_instance.error.connect = MagicMock()
    mock_worker_class = MagicMock(return_value=mock_worker_instance)

    mock_scan_worker = MagicMock()
    mock_scan_worker.changed_season_ids = set()
    mock_scan_worker.changed_movie_ids = set()
    mock_scan_worker.unavailable_directories = []
    controller.worker_manager.scan._instance = mock_scan_worker

    mock_module = MagicMock()
    mock_module.PostScanWorker = mock_worker_class

    scan_completed_emitted = MagicMock()
    controller.scan_completed.connect(scan_completed_emitted)

    # Simulate _doing_scan_and_update=False to check that the
    # _skip_scan_completed flag (not the _doing_scan_and_update flag) is
    # the one preventing emission.
    controller._doing_scan_and_update = False

    with patch.dict(
        "sys.modules", {"lan_streamer.backend.post_scan_worker": mock_module}
    ):
        controller._on_scan_finished({"test_series": {}}, _skip_scan_completed=True)

    # Extract the error callback from the error.connect call
    error_callback = mock_worker_instance.error.connect.call_args[0][0]
    error_callback("Simulated error")

    # scan_completed must NOT be emitted even though _doing_scan_and_update is False
    scan_completed_emitted.assert_not_called()


def test_post_scan_worker_no_skip_scan_completed_emits_on_finished() -> None:
    """BUG-12: _skip_scan_completed=False (default) allows normal
    scan_completed emission from PostScanWorker done path."""
    with patch("lan_streamer.ui_views.controller.QFileSystemWatcher"):
        controller = Controller()
    controller.current_library_name = "test_lib"
    controller._doing_scan_and_update = False
    controller._running_pass3_after_scan = False

    mock_worker_instance = MagicMock()
    mock_worker_instance.start = MagicMock()
    mock_worker_instance.finished = MagicMock()
    mock_worker_instance.finished.connect = MagicMock()
    mock_worker_instance.error = MagicMock()
    mock_worker_instance.error.connect = MagicMock()
    mock_worker_class = MagicMock(return_value=mock_worker_instance)

    mock_scan_worker = MagicMock()
    mock_scan_worker.changed_season_ids = set()
    mock_scan_worker.changed_movie_ids = set()
    mock_scan_worker.unavailable_directories = []
    controller.worker_manager.scan._instance = mock_scan_worker

    mock_module = MagicMock()
    mock_module.PostScanWorker = mock_worker_class

    scan_completed_emitted = MagicMock()
    controller.scan_completed.connect(scan_completed_emitted)

    with patch.dict(
        "sys.modules", {"lan_streamer.backend.post_scan_worker": mock_module}
    ):
        controller._on_scan_finished({"test_series": {}}, _skip_scan_completed=False)

    # Invoke done callback
    done_callback = mock_worker_instance.finished.connect.call_args[0][0]
    done_callback({"changed_hashes": []})

    # scan_completed MUST be emitted (normal path)
    scan_completed_emitted.assert_called_once()


class TestControllerSearchMedia:
    """Tests for Controller.search_media."""

    def test_search_media_delegates_to_db(self, mock_controller) -> None:
        """search_media should delegate to db.search_media_names."""
        controller = mock_controller
        controller._db.search_media_names = MagicMock(
            return_value=[{"name": "Result", "type": "series"}]
        )

        result = controller.search_media("Test Query", ["MyLib"])

        controller._db.search_media_names.assert_called_once_with(
            "Test Query", ["MyLib"]
        )
        assert result == [{"name": "Result", "type": "series"}]

    def test_search_media_returns_empty_on_db_error(self, mock_controller) -> None:
        """search_media should return [] when the db call raises."""
        controller = mock_controller
        controller._db.search_media_names = MagicMock(
            side_effect=Exception("DB connection lost")
        )

        result = controller.search_media("Bad Query")

        assert result == []

    def test_search_media_calls_with_none_libraries(self, mock_controller) -> None:
        """search_media should pass library_names=None when searching all."""
        controller = mock_controller
        controller._db.search_media_names = MagicMock(return_value=[])

        controller.search_media("Any")

        controller._db.search_media_names.assert_called_once_with("Any", None)

    def test_search_media_searches_remote_memory_cache(self, mock_controller) -> None:
        """search_media should include series and movies from remote memory cache."""
        controller = mock_controller
        controller._db.search_media_names = MagicMock(return_value=[])
        controller._config.libraries = {
            "RemoteTV": {"type": "tv", "management_type": "remote"},
            "RemoteMovies": {"type": "movie", "management_type": "remote"},
        }
        controller._remote_library_memory_cache = {
            "RemoteTV": {
                "Solaris Show": {
                    "seasons": {"Season 1": {}},
                    "metadata": {"poster_path": "/cache/solaris.jpg"},
                },
            },
            "RemoteMovies": {
                "Solaris Movie": {
                    "type": "movie",
                    "poster_path": "/cache/solaris_movie.jpg",
                },
            },
        }

        all_results = controller.search_media("solaris")
        assert all_results == [
            {
                "name": "Solaris Movie",
                "library_name": "RemoteMovies",
                "poster_path": "/cache/solaris_movie.jpg",
                "type": "movie",
            },
            {
                "name": "Solaris Show",
                "library_name": "RemoteTV",
                "poster_path": "/cache/solaris.jpg",
                "type": "series",
            },
        ]

        scoped_results = controller.search_media("solaris", ["RemoteTV"])
        assert scoped_results == [
            {
                "name": "Solaris Show",
                "library_name": "RemoteTV",
                "poster_path": "/cache/solaris.jpg",
                "type": "series",
            }
        ]

    def test_search_media_merges_deduplicates_and_sorts_db_and_remote(
        self, mock_controller
    ) -> None:
        """search_media should merge DB and remote results, deduplicate, and rank."""
        controller = mock_controller
        controller._db.search_media_names = MagicMock(
            return_value=[
                {
                    "name": "Star Trek",
                    "library_name": "LocalTV",
                    "poster_path": "/local/trek.jpg",
                    "type": "series",
                },
                {
                    "name": "Star Wars",
                    "library_name": "HybridTV",
                    "poster_path": "/local/wars.jpg",
                    "type": "series",
                },
            ]
        )
        controller._config.libraries = {
            "HybridTV": {"type": "tv", "management_type": "hybrid"},
            "RemoteTV": {"type": "tv", "management_type": "remote"},
        }
        controller._remote_library_memory_cache = {
            "HybridTV": {
                "Star Wars": {
                    "seasons": {"Season 1": {}},
                    "poster_path": "/remote/wars.jpg",
                }
            },
            "RemoteTV": {
                "Star": {
                    "seasons": {"Season 1": {}},
                    "poster_path": "/remote/star.jpg",
                },
                "All Star": {
                    "seasons": {"Season 1": {}},
                    "poster_path": "/remote/allstar.jpg",
                },
            },
        }

        results = controller.search_media("star")

        assert [item["name"] for item in results] == [
            "Star",
            "Star Trek",
            "Star Wars",
            "All Star",
        ]

    def test_search_media_remote_ignores_short_query(self, mock_controller) -> None:
        """search_media should not return remote matches for queries < 2 chars."""
        controller = mock_controller
        controller._db.search_media_names = MagicMock(return_value=[])
        controller._remote_library_memory_cache = {
            "RemoteTV": {"Avatar": {"seasons": {}}}
        }

        assert controller.search_media("a") == []


def test_controller_resolve_playback_path(mock_controller, tmp_path) -> None:
    local_mount = tmp_path / "mount_tv"
    local_mount.mkdir()
    video_file = local_mount / "episode.mkv"
    video_file.write_text("dummy")

    mock_controller._config.libraries = {
        "NAS TV": {
            "management_type": "remote",
            "mount_mappings": {"/storage/tv": str(local_mount)},
        }
    }
    mock_controller.current_library_name = "NAS TV"

    resolved = mock_controller.resolve_playback_path("/storage/tv/episode.mkv")
    assert resolved == str(video_file)


def test_controller_sync_remote_library(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-tv-1",
        }
    }
    remote_data = {"Show A": {"name": "Show A", "seasons": {}}}
    from lan_streamer.backend.remote_sync_worker import (
        sync_remote_library_from_agent,
    )

    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_library_items",
        return_value=remote_data,
    ) as mock_fetch:
        mock_controller._db.save_library = MagicMock()
        result = sync_remote_library_from_agent(
            "Remote TV",
            mock_controller._config.libraries["Remote TV"],
            mock_controller._db,
        )
        assert result["success"] is True
        assert result["items"] == 1
        assert result["items_data"] == remote_data
        mock_fetch.assert_called_once_with("http://127.0.0.1:8800", "remote-tv-1")
        mock_controller._db.save_library.assert_not_called()


def test_controller_sync_remote_library_missing_agent_url(mock_controller) -> None:
    from lan_streamer.backend.remote_sync_worker import (
        sync_remote_library_from_agent,
    )

    result = sync_remote_library_from_agent("Remote TV", {}, mock_controller._db)
    assert result["success"] is False
    assert result["error"] == "No agent URL configured"


def test_controller_sync_remote_library_fetch_failure(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
        }
    }
    from lan_streamer.backend.remote_sync_worker import (
        sync_remote_library_from_agent,
    )
    from lan_streamer.services.scan_agent_client import ScanAgentConnectionError

    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_library_items",
        side_effect=ScanAgentConnectionError("agent unreachable"),
    ):
        result = sync_remote_library_from_agent(
            "Remote TV",
            mock_controller._config.libraries["Remote TV"],
            mock_controller._db,
        )
    assert result["success"] is False
    assert "agent unreachable" in result["error"]
    mock_controller._db.save_library.assert_not_called()


def test_controller_sync_remote_library_downloads_movie_and_season_posters(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "hybrid",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
        },
        "Remote Movies": {
            "management_type": "hybrid",
            "type": "movie",
            "agent_url": "http://127.0.0.1:8800",
        },
    }
    remote_tv_content = {
        "Show A": {
            "name": "Show A",
            "metadata": {"poster_path": "/remote/show.jpg"},
            "seasons": {
                "Season 1": {"metadata": {"poster_path": "/remote/season.jpg"}}
            },
        }
    }
    remote_movie_content = {
        "Movie A": {"name": "Movie A", "poster_path": "/remote/movie.jpg"}
    }
    from lan_streamer.backend.remote_sync_worker import (
        sync_remote_library_from_agent,
    )

    with (
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_library_items",
            side_effect=lambda agent_url, identifier: (
                remote_tv_content if identifier == "Remote TV" else remote_movie_content
            ),
        ),
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.download_poster",
            side_effect=lambda agent_url, poster_path: f"/local-cache{poster_path}",
        ),
    ):
        tv_result = sync_remote_library_from_agent(
            "Remote TV",
            mock_controller._config.libraries["Remote TV"],
            mock_controller._db,
        )
        assert tv_result["success"] is True
        assert (
            remote_tv_content["Show A"]["metadata"]["poster_path"]
            == "/local-cache/remote/show.jpg"
        )
        assert (
            remote_tv_content["Show A"]["seasons"]["Season 1"]["metadata"][
                "poster_path"
            ]
            == "/local-cache/remote/season.jpg"
        )

        movie_result = sync_remote_library_from_agent(
            "Remote Movies",
            mock_controller._config.libraries["Remote Movies"],
            mock_controller._db,
        )
        assert movie_result["success"] is True
        assert (
            remote_movie_content["Movie A"]["poster_path"]
            == "/local-cache/remote/movie.jpg"
        )
    mock_controller._db.save_library.assert_called_once()
    mock_controller._db.save_movie_library.assert_called_once()


def test_controller_sync_remote_library_queues_background_worker(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-tv-1",
        }
    }
    with patch.object(mock_controller, "_queue_remote_sync") as mock_queue:
        assert (
            mock_controller.sync_remote_library("Remote TV", emit_signal=False) is True
        )
        mock_queue.assert_called_once_with("Remote TV", emit_signal=False)


def test_controller_sync_remote_library_non_remote_returns_false(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Local TV": {"management_type": "local", "type": "tv", "paths": []}
    }
    with patch.object(mock_controller, "_queue_remote_sync") as mock_queue:
        assert mock_controller.sync_remote_library("Local TV") is False
        mock_queue.assert_not_called()


def test_controller_remote_sync_queues_deduplicate(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
        }
    }
    with patch.object(mock_controller, "_drain_remote_sync_queue") as mock_drain:
        mock_controller._queue_remote_sync("Remote TV", emit_signal=False)
        mock_controller._queue_remote_sync("Remote TV", emit_signal=True)
        mock_drain.assert_called_once()
    assert list(mock_controller._remote_sync_queue) == ["Remote TV"]
    assert mock_controller._remote_sync_emit_signal["Remote TV"] is False
    assert "Remote TV" in mock_controller._remote_sync_scheduled


def test_controller_remote_sync_finished_success_reloads_tab(
    mock_controller,
) -> None:
    mock_controller.current_tab_name = "Remote TV"
    mock_controller._config.get_tab_libraries = MagicMock(return_value=["Remote TV"])
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
        }
    }
    loaded_signal_received: list[bool] = []
    mock_controller.library_loaded.connect(lambda: loaded_signal_received.append(True))
    mock_controller._queue_remote_sync("Remote TV", emit_signal=True)

    with patch.object(mock_controller, "_load_tab_library_data") as mock_load:
        mock_controller._on_remote_sync_finished(
            {"library_name": "Remote TV", "success": True, "items": 3},
            "Remote TV",
        )
    mock_load.assert_called_once_with(["Remote TV"], trigger_remote_sync=False)
    assert loaded_signal_received == [True]
    assert "Remote TV" not in mock_controller._remote_sync_scheduled


def test_controller_remote_sync_finished_failure_no_reload(mock_controller) -> None:
    mock_controller.current_tab_name = "Remote TV"
    mock_controller._config.get_tab_libraries = MagicMock(return_value=["Remote TV"])
    with patch.object(mock_controller, "_reload_current_tab_data") as mock_reload:
        mock_controller._on_remote_sync_finished(
            {
                "library_name": "Remote TV",
                "success": False,
                "items": 0,
                "error": "boom",
            },
            "Remote TV",
        )
    mock_reload.assert_not_called()
    assert "Remote TV" not in mock_controller._remote_sync_scheduled


def test_controller_switch_library_auto_syncs_remote_when_empty(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-tv-1",
        }
    }
    mock_controller._db.load_library = MagicMock(return_value={})
    with patch.object(mock_controller, "_queue_remote_sync") as mock_queue:
        mock_controller.select_library("Remote TV")
        mock_queue.assert_called_once_with("Remote TV", emit_signal=True)


def test_controller_trigger_scan_remote_library(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-tv-1",
        }
    }
    mock_controller.current_library_name = "Remote TV"
    with patch.object(mock_controller, "_queue_remote_sync") as mock_queue:
        mock_controller.trigger_scan()
        mock_queue.assert_called_once_with(
            "Remote TV",
            emit_signal=True,
            success_message=("Remote library 'Remote TV' synced successfully."),
            failure_message=("Failed to sync remote library 'Remote TV'."),
            emit_scan_completed=True,
        )


def test_controller_select_tab_consolidates_multiple_libraries(
    mock_controller,
) -> None:
    mock_controller._config.get_tab_libraries = MagicMock(
        return_value=["Local Anime", "Remote Anime"]
    )
    mock_controller._config.libraries = {
        "Local Anime": {"type": "tv", "paths": []},
        "Remote Anime": {"type": "tv", "paths": []},
    }

    local_library_content = {
        "Steins;Gate": {
            "metadata": {"tmdb_id": 9999, "title": "Steins;Gate"},
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "name": "Episode 1",
                            "episode_number": 1,
                            "path": "/media/local/s01e01.mkv",
                            "watched": False,
                            "versions": [{"path": "/media/local/s01e01.mkv"}],
                        }
                    ]
                }
            },
        }
    }
    remote_library_content = {
        "Steins;Gate": {
            "metadata": {"tmdb_id": 9999, "title": "Steins;Gate"},
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "name": "Episode 2",
                            "episode_number": 2,
                            "path": "/media/remote/s01e02.mkv",
                            "watched": True,
                            "versions": [{"path": "/media/remote/s01e02.mkv"}],
                        }
                    ]
                }
            },
        }
    }

    def mock_load(library_name: str) -> dict[str, Any]:
        if library_name == "Local Anime":
            return local_library_content
        if library_name == "Remote Anime":
            return remote_library_content
        return {}

    mock_controller._db.load_library = MagicMock(side_effect=mock_load)

    mock_controller.select_tab("Anime")

    assert mock_controller.current_tab_name == "Anime"
    assert "Steins;Gate" in mock_controller.cached_library_data
    steins_gate = mock_controller.cached_library_data["Steins;Gate"]
    season_one_episodes = steins_gate["seasons"]["Season 1"]["episodes"]
    assert len(season_one_episodes) == 2
    assert set(steins_gate["_origin_libraries"]) == {"Local Anime", "Remote Anime"}


def test_controller_mark_series_watched_with_origin_libraries(
    mock_controller,
) -> None:
    series_record = {
        "_origin_libraries": ["Anime Local", "Anime Remote"],
        "seasons": {
            "Season 1": {
                "episodes": [
                    {
                        "name": "Ep1",
                        "path": "/path/ep1.mkv",
                        "watched": False,
                        "versions": [],
                    },
                    {
                        "name": "Ep2",
                        "path": "/path/ep2.mkv",
                        "watched": False,
                        "versions": [],
                    },
                ]
            }
        },
    }
    mock_controller.cached_library_data = {"Steins;Gate": series_record}
    mock_controller._smart_row_service.rebuild_for_libraries = MagicMock(
        return_value=[]
    )

    with patch.object(
        mock_controller._db, "update_series_watched_status"
    ) as mock_update_series:
        mock_controller.mark_series_watched("Steins;Gate")

    assert mock_update_series.call_count == 2
    called_library_names = [
        call_argument[0][0] for call_argument in mock_update_series.call_args_list
    ]
    assert "Anime Local" in called_library_names
    assert "Anime Remote" in called_library_names
    assert series_record["seasons"]["Season 1"]["episodes"][0]["watched"] is True


def test_controller_mark_season_watched_with_origin_libraries(
    mock_controller,
) -> None:
    series_record = {
        "_origin_libraries": ["Anime Local", "Anime Remote"],
        "seasons": {
            "Season 1": {
                "episodes": [
                    {
                        "name": "Ep1",
                        "path": "/path/ep1.mkv",
                        "watched": False,
                        "versions": [],
                    },
                ]
            }
        },
    }
    mock_controller.cached_library_data = {"Steins;Gate": series_record}
    mock_controller._smart_row_service.rebuild_for_libraries = MagicMock(
        return_value=[]
    )

    with patch.object(
        mock_controller._db, "update_season_watched_status"
    ) as mock_update_season:
        mock_controller.mark_season_watched("Steins;Gate", "Season 1", watched=True)

    assert mock_update_season.call_count == 2
    called_library_names = [
        call_argument[0][0] for call_argument in mock_update_season.call_args_list
    ]
    assert "Anime Local" in called_library_names
    assert "Anime Remote" in called_library_names
    assert series_record["seasons"]["Season 1"]["episodes"][0]["watched"] is True


def test_controller_mark_movie_watched_with_origin_libraries(
    mock_controller,
) -> None:
    movie_record = {
        "name": "Spirited Away",
        "path": "/movies/spirited_away.mkv",
        "watched": False,
        "versions": [{"path": "/movies/spirited_away_1080p.mkv"}],
        "_origin_libraries": ["Anime Movies Local", "Anime Movies Remote"],
    }
    mock_controller.cached_library_data = {"Spirited Away": movie_record}
    mock_controller._smart_row_service.rebuild_for_libraries = MagicMock(
        return_value=["test_hash"]
    )
    mock_controller.smart_rows_updated = MagicMock()
    mock_controller._sync_watched_to_agents = MagicMock()

    with (
        patch.object(
            mock_controller._db, "update_movie_watched_status"
        ) as mock_update_movie,
        patch.object(
            mock_controller._db, "update_episode_watched_status"
        ) as mock_update_episode,
    ):
        mock_controller.mark_movie_watched("Spirited Away", watched=True)

    assert mock_update_movie.call_count == 2
    called_library_names = [
        call_argument[0][0] for call_argument in mock_update_movie.call_args_list
    ]
    assert "Anime Movies Local" in called_library_names
    assert "Anime Movies Remote" in called_library_names

    called_paths = [
        call_argument[0][0] for call_argument in mock_update_episode.call_args_list
    ]
    assert "/movies/spirited_away.mkv" in called_paths
    assert "/movies/spirited_away_1080p.mkv" in called_paths

    assert movie_record["watched"] is True
    assert movie_record["last_played_at"] > 0
    mock_controller._smart_row_service.rebuild_for_libraries.assert_called_once_with(
        ["Anime Movies Local", "Anime Movies Remote"]
    )
    mock_controller.smart_rows_updated.emit.assert_called_once_with(["test_hash"])
    mock_controller._sync_watched_to_agents.assert_called_once_with(
        ["/movies/spirited_away.mkv", "/movies/spirited_away_1080p.mkv"],
        True,
        ["Anime Movies Local", "Anime Movies Remote"],
        media_type="movie",
    )

    # Now mark unwatched
    mock_controller.mark_movie_watched("Spirited Away", watched=False)
    assert movie_record["watched"] is False
    assert movie_record["last_played_position"] == 0


def test_controller_trigger_scan_target_library(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Anime Local": {
            "management_type": "local",
            "type": "tv",
            "paths": ["/media/anime"],
        }
    }
    mock_controller.worker_manager.scan.start = MagicMock()

    mock_controller.trigger_scan(library_name="Anime Local")

    mock_controller.worker_manager.scan.start.assert_called_once()


def test_controller_trigger_scan_and_update_target_library(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Anime Local": {
            "management_type": "local",
            "type": "tv",
            "paths": ["/media/anime"],
        }
    }
    mock_controller._db.load_library = MagicMock(return_value={})
    mock_controller.worker_manager.scan.start = MagicMock()

    mock_controller.trigger_scan_and_update(library_name="Anime Local")

    mock_controller.worker_manager.scan.start.assert_called_once()


def test_controller_trigger_cleanup_target_library(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Anime Local": {
            "management_type": "local",
            "type": "tv",
            "paths": ["/media/anime"],
        }
    }
    mock_controller.worker_manager.cleanup_global.start = MagicMock()

    mock_controller.trigger_cleanup(library_name="Anime Local")

    mock_controller.worker_manager.cleanup_global.start.assert_called_once()


def test_controller_select_tab_syncs_remote_movie_library(mock_controller) -> None:
    mock_controller._config.get_tab_libraries = MagicMock(
        return_value=["Remote Movies"]
    )
    mock_controller._config.libraries = {
        "Remote Movies": {
            "management_type": "remote",
            "type": "movie",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-movies-1",
        }
    }

    remote_movie_content = {
        "Inception": {
            "name": "Inception",
            "path": "/media/remote/inception.mkv",
            "year": 2010,
            "watched": False,
            "versions": [{"path": "/media/remote/inception.mkv"}],
        }
    }

    # Initially empty in local database
    db_contents: dict[str, Any] = {}

    def mock_load_movie(name: str) -> dict[str, Any]:
        return dict(db_contents)

    def mock_save_movie(name: str, payload: dict[str, Any]) -> None:
        db_contents.update(payload)

    mock_controller._db.load_movie_library = MagicMock(side_effect=mock_load_movie)
    mock_controller._db.save_movie_library = MagicMock(side_effect=mock_save_movie)

    from lan_streamer.backend.remote_sync_worker import (
        sync_remote_library_from_agent,
    )

    with (
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_library_items",
            return_value=remote_movie_content,
        ) as mock_fetch_items,
        patch.object(mock_controller, "_drain_remote_sync_queue") as mock_drain,
    ):
        loaded_signal_received: list[bool] = []
        mock_controller.library_loaded.connect(
            lambda: loaded_signal_received.append(True)
        )

        mock_controller.select_tab("Remote Movies")
        # The sync is queued, not fetched synchronously on the UI thread.
        mock_fetch_items.assert_not_called()
        mock_drain.assert_called_once()
        assert "Inception" not in mock_controller.cached_library_data

        sync_result = sync_remote_library_from_agent(
            "Remote Movies",
            mock_controller._config.libraries["Remote Movies"],
            mock_controller._db,
        )
        assert sync_result["success"] is True
        mock_controller._on_remote_sync_finished(sync_result, "Remote Movies")

        assert "Inception" in mock_controller.cached_library_data
        inception_data = mock_controller.cached_library_data["Inception"]
        assert inception_data["metrics"]["total_episodes"] == 1
        assert "seasons" not in inception_data
        assert len(loaded_signal_received) == 2


def test_controller_select_tab_syncs_remote_tv_library(mock_controller) -> None:
    mock_controller._config.get_tab_libraries = MagicMock(return_value=["Remote TV"])
    mock_controller._config.libraries = {
        "Remote TV": {
            "management_type": "remote",
            "type": "tv",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-tv-1",
        }
    }

    remote_tv_content = {
        "Steins;Gate": {
            "name": "Steins;Gate",
            "metadata": {"tmdb_identifier": 9999},
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "name": "Episode 1",
                            "path": "/media/remote/s01e01.mkv",
                            "episode_number": 1,
                            "tmdb_number": 1,
                            "watched": False,
                            "versions": [{"path": "/media/remote/s01e01.mkv"}],
                        }
                    ]
                }
            },
        }
    }

    db_contents: dict[str, Any] = {}

    def mock_load_tv(name: str) -> dict[str, Any]:
        return dict(db_contents)

    def mock_save_tv(name: str, payload: dict[str, Any]) -> None:
        db_contents.update(payload)

    mock_controller._db.load_library = MagicMock(side_effect=mock_load_tv)
    mock_controller._db.save_library = MagicMock(side_effect=mock_save_tv)

    from lan_streamer.backend.remote_sync_worker import (
        sync_remote_library_from_agent,
    )

    with (
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_library_items",
            return_value=remote_tv_content,
        ) as mock_fetch_items,
        patch.object(mock_controller, "_drain_remote_sync_queue") as mock_drain,
    ):
        loaded_signal_received: list[bool] = []
        mock_controller.library_loaded.connect(
            lambda: loaded_signal_received.append(True)
        )

        mock_controller.select_tab("Remote TV")
        # The sync is queued, not fetched synchronously on the UI thread.
        mock_fetch_items.assert_not_called()
        mock_drain.assert_called_once()
        assert "Steins;Gate" not in mock_controller.cached_library_data

        sync_result = sync_remote_library_from_agent(
            "Remote TV",
            mock_controller._config.libraries["Remote TV"],
            mock_controller._db,
        )
        assert sync_result["success"] is True
        mock_controller._on_remote_sync_finished(sync_result, "Remote TV")

        assert "Steins;Gate" in mock_controller.cached_library_data
        series_data = mock_controller.cached_library_data["Steins;Gate"]
        assert series_data["metrics"]["total_episodes"] == 1
        assert "seasons" in series_data
        assert len(loaded_signal_received) == 2


def test_controller_trigger_scan_hybrid_library_queues_remote_and_starts_local_worker(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Hybrid TV": {
            "type": "tv",
            "management_type": "hybrid",
            "paths": ["/media/local/tv"],
            "sources": [
                {"type": "local", "path": "/media/local/tv"},
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "source_id": "remote-tv-1",
                },
            ],
        }
    }
    with (
        patch.object(mock_controller, "_queue_remote_sync") as mock_queue,
        patch.object(mock_controller.worker_manager.scan, "start") as mock_scan_start,
    ):
        mock_controller.trigger_scan(library_name="Hybrid TV")
        mock_queue.assert_called_once_with(
            "Hybrid TV",
            emit_signal=True,
            success_message="Remote library 'Hybrid TV' synced successfully.",
            failure_message="Failed to sync remote library 'Hybrid TV'.",
            emit_scan_completed=False,
        )
        mock_scan_start.assert_called_once()


def test_controller_sync_remote_library_with_sources_list(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Hybrid TV": {
            "type": "tv",
            "sources": [
                {"type": "local", "path": "/media/local/tv"},
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "source_id": "remote-tv-1",
                },
            ],
        }
    }
    with patch.object(mock_controller, "_queue_remote_sync") as mock_queue:
        result = mock_controller.sync_remote_library("Hybrid TV", emit_signal=False)
        assert result is True
        mock_queue.assert_called_once_with("Hybrid TV", emit_signal=False)


def test_mark_episode_watched_invokes_agent_sync(mock_controller) -> None:
    episode_path = "/media/tv/Test Show/Season 1/S01E01.mkv"
    with patch.object(mock_controller, "_sync_watched_to_agents") as mock_sync:
        mock_controller.mark_episode_watched(episode_path, True)
        mock_sync.assert_called_once_with([episode_path], True)


def test_sync_watched_to_agents_records_event(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Agent Lib": {
            "type": "tv",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/media": "/Volumes/media"},
                }
            ],
        }
    }
    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event"
    ) as mock_record:
        mock_controller._sync_watched_to_agents(
            ["/Volumes/media/Show/S01E01.mkv"], True
        )
        mock_record.assert_called_once_with(
            agent_url="http://127.0.0.1:8800",
            media_type="episode",
            path="/mnt/media/Show/S01E01.mkv",
            event="complete",
            watched=True,
        )


def test_sync_episode_metadata_mappings_to_agents(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Agent Lib": {
            "type": "tv",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/media": "/Volumes/media"},
                }
            ],
        }
    }
    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.apply_manual_metadata_mappings"
    ) as mock_apply:
        mock_controller.sync_episode_metadata_mappings_to_agents(
            "Agent Lib",
            [
                {
                    "path": "/Volumes/media/Show/S01E01.mkv",
                    "tmdb_episode_identifier": "100",
                }
            ],
        )
        mock_apply.assert_called_once_with(
            agent_url="http://127.0.0.1:8800",
            episode_mappings=[
                {"path": "/mnt/media/Show/S01E01.mkv", "tmdb_episode_identifier": "100"}
            ],
        )


def test_sync_watched_to_agents_records_event_for_movie(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Movie Lib": {
            "type": "movie",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/movies": "/Volumes/movies"},
                }
            ],
        }
    }
    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event"
    ) as mock_record:
        mock_controller._sync_watched_to_agents(
            ["/Volumes/movies/Film.mkv"], True, media_type="movie"
        )
        mock_record.assert_called_once_with(
            agent_url="http://127.0.0.1:8800",
            media_type="movie",
            path="/mnt/movies/Film.mkv",
            event="complete",
            watched=True,
        )


def test_update_playback_position_syncs_to_agents_and_updates_cache(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Agent Lib": {
            "type": "tv",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/media": "/Volumes/media"},
                }
            ],
        }
    }
    mock_controller.cached_library_data = {
        "Show A": {
            "name": "Show A",
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "path": "/Volumes/media/Show/S01E01.mkv",
                            "name": "Pilot",
                            "last_played_position": 0,
                        }
                    ]
                }
            },
        }
    }
    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event"
    ) as mock_record:
        mock_controller.update_playback_position("/Volumes/media/Show/S01E01.mkv", 540)
        episode = mock_controller.cached_library_data["Show A"]["seasons"]["Season 1"][
            "episodes"
        ][0]
        assert episode["last_played_position"] == 540
        assert episode.get("last_played_at", 0) > 0

        mock_record.assert_called_once_with(
            agent_url="http://127.0.0.1:8800",
            media_type="episode",
            path="/mnt/media/Show/S01E01.mkv",
            event="stop",
            position_seconds=540.0,
        )


def test_find_agent_sources_and_remotes_for_path_ignores_unrelated_paths(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Remote Lib": {
            "type": "tv",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/media": "/Volumes/media"},
                }
            ],
        },
        "Local Lib": {
            "type": "tv",
            "sources": [{"type": "local", "path": "/Users/john/Videos"}],
        },
    }

    # Unrelated local path must not be sent to agent
    assert (
        mock_controller._find_agent_sources_and_remotes_for_path(
            "/Users/john/Videos/random.mp4"
        )
        == []
    )

    # Local mounted path matches and converts
    assert mock_controller._find_agent_sources_and_remotes_for_path(
        "/Volumes/media/Show/S01E01.mkv"
    ) == [("http://127.0.0.1:8800", "/mnt/media/Show/S01E01.mkv")]

    # Remote path matches directly
    assert mock_controller._find_agent_sources_and_remotes_for_path(
        "/mnt/media/Show/S01E01.mkv"
    ) == [("http://127.0.0.1:8800", "/mnt/media/Show/S01E01.mkv")]

    # Multi-root remote path outside mount_mappings falls back to raw path
    assert mock_controller._find_agent_sources_and_remotes_for_path(
        "/mnt/anime/Show/S01E01.mkv"
    ) == [("http://127.0.0.1:8800", "/mnt/anime/Show/S01E01.mkv")]


def test_update_playback_position_matches_with_mount_mapping_fallback(
    mock_controller,
) -> None:
    mock_controller._config.libraries = {
        "Movie Lib": {
            "type": "movie",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/movies": "/Volumes/movies"},
                }
            ],
        }
    }
    # Cache stores the remote path
    mock_controller.cached_library_data = {
        "Feature Film": {
            "name": "Feature Film",
            "type": "movie",
            "path": "/mnt/movies/Feature.Film.mkv",
            "last_played_position": 0,
        }
    }
    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event"
    ) as mock_record:
        # Player emits the resolved local path
        mock_controller.update_playback_position(
            "/Volumes/movies/Feature.Film.mkv", 1200
        )
        movie_entry = mock_controller.cached_library_data["Feature Film"]
        assert movie_entry["last_played_position"] == 1200

        mock_record.assert_called_once_with(
            agent_url="http://127.0.0.1:8800",
            media_type="movie",
            path="/mnt/movies/Feature.Film.mkv",
            event="stop",
            position_seconds=1200.0,
        )


def test_update_playback_position_cancels_superseded_task(mock_controller) -> None:
    mock_controller._config.libraries = {
        "Agent Lib": {
            "type": "tv",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "mount_mappings": {"/mnt/media": "/Volumes/media"},
                }
            ],
        }
    }
    mock_controller.cached_library_data = {
        "Show A": {
            "name": "Show A",
            "seasons": {
                "Season 1": {
                    "episodes": [
                        {
                            "path": "/mnt/media/Show/S01E01.mkv",
                            "last_played_position": 0,
                        }
                    ]
                }
            },
        }
    }

    mock_task = MagicMock()
    mock_task.done.return_value = False
    mock_controller._pending_position_sync_tasks["/mnt/media/Show/S01E01.mkv"] = (
        mock_task
    )

    with patch(
        "lan_streamer.services.scan_agent_client.scan_agent_client.record_watch_event"
    ):
        mock_controller.update_playback_position("/mnt/media/Show/S01E01.mkv", 600)
        mock_task.cancel.assert_called_once()


def test_controller_trigger_series_refresh_dispatches_to_remote_agent(
    mock_controller,
) -> None:
    """Refreshing a movie or series in a pure remote library refreshes it on the agent."""
    mock_controller._config.libraries = {
        "Remote Movies": {
            "type": "movie",
            "management_type": "remote",
            "agent_url": "http://127.0.0.1:8800",
            "remote_library_id": "remote-movies-1",
            "sources": [
                {
                    "type": "agent",
                    "agent_url": "http://127.0.0.1:8800",
                    "source_id": "remote-movies-1",
                }
            ],
        }
    }
    mock_controller.current_library_name = "Remote Movies"
    mock_controller.cached_library_data = {
        "Heat (1995)": {
            "name": "Heat (1995)",
            "tmdb_identifier": "949",
            "path": "/movies/Heat (1995)/Heat.mkv",
        }
    }

    with (
        patch.object(mock_controller.worker_manager.refresh, "start") as mock_local,
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.match_metadata"
        ) as mock_match,
        patch.object(mock_controller, "_queue_remote_sync") as mock_sync,
    ):
        mock_controller.trigger_series_refresh("Heat (1995)")

    mock_local.assert_not_called()
    mock_match.assert_called_once()
    mock_sync.assert_called_once_with("Remote Movies")
