from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedLayout, QWidget

from lan_streamer import __version__, db
from lan_streamer.playback import VideoPlayerWidget, play_video
from lan_streamer.system.config import config
from lan_streamer.ui_views import (
    CastDetailView,
    Controller,
    EpisodeDetailsDialog,
    EpisodeMatchDialog,
    JellyfinMatchDialog,
    LibraryGridView,
    MetadataMatchDialog,
    MovieDetailsDialog,
    MovieDetailView,
    RenamePreviewDialog,
    SeasonDetailView,
    SeriesDetailsDialog,
    SeriesDetailView,
    get_application_stylesheet,
)

logger: logging.Logger = logging.getLogger(__name__)


def setup_dark_theme(application_instance: QApplication) -> None:
    application_instance.setStyle("Fusion")

    dark_palette = QPalette()
    dark_palette.setColor(QPalette.ColorRole.Window, QColor(25, 25, 25))
    dark_palette.setColor(QPalette.ColorRole.WindowText, Qt.GlobalColor.white)
    dark_palette.setColor(QPalette.ColorRole.Base, QColor(30, 30, 30))
    dark_palette.setColor(QPalette.ColorRole.AlternateBase, QColor(40, 40, 40))
    dark_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(25, 25, 25))
    dark_palette.setColor(QPalette.ColorRole.ToolTipText, Qt.GlobalColor.white)
    dark_palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.white)
    dark_palette.setColor(QPalette.ColorRole.Button, QColor(42, 42, 42))
    dark_palette.setColor(QPalette.ColorRole.ButtonText, Qt.GlobalColor.white)
    dark_palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
    dark_palette.setColor(QPalette.ColorRole.Link, QColor(42, 130, 218))
    dark_palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
    dark_palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.black)

    application_instance.setPalette(dark_palette)
    application_instance.setStyleSheet(get_application_stylesheet())


async def main() -> None:
    import os

    _parse_cli_arguments()
    _handle_dry_run()

    _configure_qt_platform()
    await _setup_logging()

    from lan_streamer.system.backup import perform_scheduled_backups

    perform_scheduled_backups()

    logger.info("Initializing database...")
    db.init_db()
    logger.info("Loading settings from database...")
    config.load_from_db()

    logger.info("Initializing Qt Application...")
    application_instance = _initialize_application()
    application_instance.setFont(QFont("Inter", 14))

    main_window, stacked_layout = _create_main_window()

    logger.debug("Instantiating Controller and UI views...")
    controller = Controller()
    application_instance.aboutToQuit.connect(controller.worker_manager.stop_all)
    application_instance.aboutToQuit.connect(controller.async_task_manager.stop_all)
    application_instance.aboutToQuit.connect(controller.stop_agent_event_listeners)
    controller.start_agent_event_listeners()
    library_grid_view = LibraryGridView(controller)
    series_detail_view = SeriesDetailView(controller)
    movie_detail_view = MovieDetailView(controller)
    season_detail_view = SeasonDetailView(controller)
    cast_detail_view = CastDetailView()
    player_view = VideoPlayerWidget()
    player_view.controller = controller

    stacked_layout.addWidget(library_grid_view)  # index 0
    stacked_layout.addWidget(series_detail_view)  # index 1
    stacked_layout.addWidget(movie_detail_view)  # index 2
    stacked_layout.addWidget(season_detail_view)  # index 3
    stacked_layout.addWidget(cast_detail_view)  # index 4
    stacked_layout.addWidget(player_view)  # index 5

    previous_layout_index: list[int | None] = [None]
    _wire_navigation_signals(
        controller,
        stacked_layout,
        library_grid_view,
        series_detail_view,
        movie_detail_view,
        player_view,
        previous_layout_index,
    )
    _wire_dialog_signals(
        controller,
        stacked_layout,
        series_detail_view,
        movie_detail_view,
        main_window,
    )
    _wire_season_and_cast_signals(
        controller,
        stacked_layout,
        series_detail_view,
        movie_detail_view,
        season_detail_view,
        cast_detail_view,
    )

    controller.status_changed.connect(main_window.statusBar().showMessage)

    # Initialize library dropdown entries
    library_names_list = config.get_tab_names()
    logger.debug(f"Populating Library Grid View libraries: {library_names_list}")
    library_grid_view.populate_libraries(library_names_list)

    logger.info("Displaying Main Window. Starting Qt event loop.")
    main_window.show()

    if os.environ.get("LAN_STREAMER_TEST_RUN") == "1":
        _schedule_auto_shutdown(main_window)

    _check_startup_updates(main_window)

    # If running under a unit test (mocked QApplication), exit early to avoid blocking/hanging.
    if "mock" in type(application_instance).__name__.lower():
        logger.info(
            "Mock QApplication detected. Exiting main function immediately for testing."
        )
        return

    await _run_qt_event_loop(application_instance, main_window)


def _parse_cli_arguments() -> None:
    """Handle ``--version`` and ``--help`` CLI arguments before startup."""
    if len(sys.argv) > 1:
        if sys.argv[1] in ("--version", "-v", "-V"):
            print(f"lan-streamer {__version__}")
            sys.exit(0)
        elif any(argument in sys.argv for argument in ("--help", "-h")):
            print("Usage: lan-streamer [options]")
            print()
            print("Options:")
            print("  -c, --config PATH      Path to custom JSON configuration file.")
            print("  -v, -V, --version      Show version information and exit.")
            print("  -h, --help             Show this help message and exit.")
            sys.exit(0)


def _handle_dry_run() -> None:
    """Exit early when ``LAN_STREAMER_DRY_RUN`` is enabled (CI smoke test)."""
    import os

    if os.environ.get("LAN_STREAMER_DRY_RUN") != "1":
        return
    if not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app_inst = QApplication.instance()
    if app_inst is None:
        app_inst = QApplication(sys.argv)
    print(
        "LAN Streamer: Dry run verification successful. Qt application successfully initialized."
    )
    os._exit(0)


def _configure_qt_platform() -> None:
    """Force xcb backend on Wayland sessions when no platform is pre-set."""
    import os

    if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORM"):
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            os.environ["QT_QPA_PLATFORM"] = "xcb"


async def _setup_logging() -> None:
    """Configure console and file logging based on config settings."""
    import logging

    log_formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    root_logger = logging.getLogger()

    from lan_streamer.system.logging_handler import set_application_log_level

    set_application_log_level(config.log_level)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(log_formatter)
    root_logger.addHandler(console_handler)

    file_handlers: dict[str, logging.Handler] = {}

    def add_file_handler(
        logger_object: logging.Logger,
        filename: str,
        formatter: logging.Formatter,
        info_message: str | None = None,
    ) -> None:
        try:
            from logging.handlers import TimedRotatingFileHandler

            handler: logging.Handler
            if filename not in file_handlers:
                handler = TimedRotatingFileHandler(
                    filename,
                    when="midnight",
                    interval=1,
                    backupCount=config.max_log_retention_days,
                )
                handler.suffix = "%Y-%m-%d"
                handler.namer = lambda name: name.replace(".log.", "_") + ".log"
                handler.setFormatter(formatter)
                file_handlers[filename] = handler
            else:
                handler = file_handlers[filename]

            logger_object.addHandler(handler)
            if logger_object != logging.getLogger():
                logger_object.propagate = False
            if info_message:
                logging.info(info_message)  # noqa: LOG015
        except OSError, ValueError:
            logging.exception(f"Could not create log file {filename}")  # noqa: LOG015

    log_directory = Path(config.log_directory).expanduser().absolute()  # noqa: ASYNC240
    try:
        await asyncio.to_thread(log_directory.mkdir, parents=True, exist_ok=True)
    except OSError as exc:
        logging.warning(f"Could not create log directory {log_directory}: {exc}")  # noqa: LOG015

    try:
        import time

        cutoff = time.time() - (config.max_log_retention_days * 86400)
        for path_item in log_directory.glob("*.log*"):
            if path_item.is_file() and path_item.stat().st_mtime < cutoff:
                with contextlib.suppress(Exception):
                    path_item.unlink()
    except OSError as exc:
        logging.debug(f"Error cleaning old logs: {exc}")  # noqa: LOG015

    from lan_streamer.system.logging_handler import SERVICE_LOGGERS, setup_qt_logging

    if not config.divide_logs_by_service:
        add_file_handler(
            root_logger,
            str(log_directory / "lan-streamer.log"),
            log_formatter,
            f"Logging to {log_directory / 'lan-streamer.log'} (rotated daily)",
        )
    else:
        logging.info("Logging divided into individual service log files")  # noqa: LOG015
        # Map logger names to their respective file names
        logger_to_filename = {
            "lan_streamer.db": "db.log",
            "lan_streamer.backend": "backend.log",
            "lan_streamer.scanner": "scanner.log",
            "lan_streamer.jellyfin": "jellyfin.log",
            "lan_streamer.tmdb": "tmdb.log",
            "lan_streamer.player_widget": "player.log",
            "lan_streamer.player": "player.log",
            "lan_streamer.backup": "backup.log",
            "lan_streamer.opensubtitles": "opensubtitles.log",
            "lan_streamer.wakelock": "wakelock.log",
            "lan_streamer.ui_views": "ui.log",
            "lan_streamer.main": "ui.log",
            "lan_streamer.renamer": "renamer.log",
        }
        for logger_name in SERVICE_LOGGERS:
            filename = logger_to_filename.get(logger_name, "app.log")
            add_file_handler(
                logging.getLogger(logger_name),
                str(log_directory / filename),
                log_formatter,
            )

    setup_qt_logging(log_formatter)


def _initialize_application() -> QApplication:
    """Create (or reuse) the QApplication and apply the dark theme."""
    app_inst = QApplication.instance()
    if app_inst is None:
        app_inst = QApplication(sys.argv)
    application_instance = cast("QApplication", app_inst)
    setup_dark_theme(application_instance)
    return application_instance


def _create_main_window() -> tuple[QMainWindow, QStackedLayout]:
    """Create the main window with its stacked central layout."""
    main_window = QMainWindow()
    main_window.setWindowTitle(f"LAN Streamer v{__version__}")
    main_window.resize(1600, 1000)
    main_window.setMinimumSize(1200, 800)

    central_widget = QWidget()
    stacked_layout = QStackedLayout(central_widget)
    main_window.setCentralWidget(central_widget)
    return main_window, stacked_layout


def _wire_navigation_signals(
    controller: Controller,
    stacked_layout: QStackedLayout,
    library_grid_view: LibraryGridView,
    series_detail_view: SeriesDetailView,
    movie_detail_view: MovieDetailView,
    player_view: VideoPlayerWidget,
    previous_layout_index: list[int | None],
) -> None:
    """Wire view routing, back-navigation, and playback signals."""

    def on_series_selected(series_name: str) -> None:
        logger.info(f"Navigating to Series Detail View for series: '{series_name}'")
        if not getattr(controller, "is_video_playing", False):
            stacked_layout.setCurrentIndex(1)

    controller.series_selected.connect(on_series_selected)

    def on_movie_selected(movie_name: str) -> None:
        logger.info(f"Navigating to Movie Detail View for movie: '{movie_name}'")
        if not getattr(controller, "is_video_playing", False):
            stacked_layout.setCurrentIndex(2)

    controller.movie_selected.connect(on_movie_selected)

    def on_grid_back_requested() -> None:
        logger.info("Navigating back to Library Grid View")
        stacked_layout.setCurrentIndex(0)
        # If we navigated from the Combined View, restore it
        nav_flag = getattr(library_grid_view, "_navigate_back_to_combined", False)
        logger.info(
            f"Back-navigation: current_library='{controller.current_library_name}', "
            f"_navigate_back_to_combined={nav_flag}"
        )
        if nav_flag:
            logger.info("Restoring Combined View after back-navigation")
            controller.current_library_name = "Combined View"
            library_grid_view.populate_combined_view()
            library_grid_view._sync_library_selector("Combined View")
            library_grid_view._navigate_back_to_combined = False

    series_detail_view.back_requested.connect(on_grid_back_requested)
    movie_detail_view.back_requested.connect(on_grid_back_requested)

    def on_playback_requested(file_path: str) -> None:
        resolved_path = file_path
        if hasattr(controller, "resolve_playback_path"):
            path_result = controller.resolve_playback_path(file_path)
            if isinstance(path_result, str):
                resolved_path = path_result

        logger.info(
            f"Playback requested for: '{file_path}' (Resolved: '{resolved_path}', Embedded Player: {config.use_embedded_player})"
        )
        if config.use_embedded_player:
            if hasattr(controller, "set_video_playing"):
                controller.set_video_playing(True)
            previous_layout_index[0] = stacked_layout.currentIndex()
            stacked_layout.setCurrentIndex(5)
            player_view.play_video(resolved_path, canonical_media_path=file_path)
        else:
            try:
                play_video(resolved_path)
            except Exception:
                logger.exception(
                    f"Failed to launch external player for '{resolved_path}'"
                )

    controller.playback_requested.connect(on_playback_requested)

    def on_player_back_requested() -> None:
        logger.info("Playback exit requested, returning to previous details view")
        if hasattr(controller, "set_video_playing"):
            controller.set_video_playing(False)

        index = previous_layout_index[0]
        if not isinstance(index, int):
            library_config = config.libraries.get(controller.current_library_name, {})
            index = 2 if library_config.get("type") == "movie" else 1
        stacked_layout.setCurrentIndex(index)

    player_view.back_requested.connect(on_player_back_requested)

    def on_watched_marked(file_path: str) -> None:
        logger.info(f"Signal received: marking watched status on '{file_path}'")
        controller.mark_episode_watched(file_path, True)

    player_view.watched_marked.connect(on_watched_marked)

    def on_playback_position_updated(file_path: str, position_seconds: int) -> None:
        logger.info(
            f"Signal received: updating playback position for '{file_path}' to {position_seconds}s"
        )
        controller.update_playback_position(file_path, position_seconds)

    player_view.playback_position_updated.connect(on_playback_position_updated)


def _wire_dialog_signals(
    controller: Controller,
    stacked_layout: QStackedLayout,
    series_detail_view: SeriesDetailView,
    movie_detail_view: MovieDetailView,
    main_window: QMainWindow,
) -> None:
    """Wire modal dialog display signals from the controller."""

    def on_metadata_dialog_requested(series_name: str) -> None:
        logger.info(f"Opening Metadata Match Dialog for series: '{series_name}'")
        dialog_instance = MetadataMatchDialog(series_name, controller, main_window)
        dialog_instance.exec()

    controller.metadata_dialog_requested.connect(on_metadata_dialog_requested)

    def on_rename_dialog_requested(series_name: str) -> None:
        logger.info(f"Opening Rename Preview Dialog for series: '{series_name}'")
        dialog_instance = RenamePreviewDialog(series_name, controller, main_window)
        dialog_instance.exec()

    controller.rename_dialog_requested.connect(on_rename_dialog_requested)

    def on_jellyfin_dialog_requested(series_name: str) -> None:
        logger.info(f"Opening Jellyfin Match Dialog for series: '{series_name}'")
        dialog_instance = JellyfinMatchDialog(series_name, controller, main_window)
        dialog_instance.exec()

    controller.jellyfin_dialog_requested.connect(on_jellyfin_dialog_requested)

    def on_episode_metadata_dialog_requested(
        series_name: str, episode_path: str
    ) -> None:
        logger.info(
            f"Opening Episode Match Dialog for series '{series_name}', episode: '{episode_path}'"
        )
        dialog_instance = EpisodeMatchDialog(
            series_name, episode_path, controller, main_window
        )
        dialog_instance.exec()

    controller.episode_metadata_dialog_requested.connect(
        on_episode_metadata_dialog_requested
    )

    def on_episode_details_requested(series_name: str, episode_path: str) -> None:
        logger.info(
            f"Opening Episode Details Dialog for series '{series_name}', episode: '{episode_path}'"
        )
        dialog_instance = EpisodeDetailsDialog(
            series_name, episode_path, controller, main_window
        )
        dialog_instance.exec()

    controller.episode_details_requested.connect(on_episode_details_requested)

    def on_movie_details_requested(movie_name: str, movie_path: str) -> None:
        logger.info(
            f"Opening Movie Details Dialog for movie '{movie_name}', path: '{movie_path}'"
        )
        dialog_instance = MovieDetailsDialog(
            movie_name, movie_path, controller, main_window
        )
        dialog_instance.exec()

    controller.movie_details_requested.connect(on_movie_details_requested)

    def on_series_details_requested(series_name: str) -> None:
        logger.info(f"Opening Series Details Dialog for series: '{series_name}'")
        dialog_instance = SeriesDetailsDialog(series_name, controller, main_window)
        if dialog_instance.exec():
            if controller.selected_series_name == "":
                stacked_layout.setCurrentIndex(0)
            else:
                series_detail_view.populate_series_details(series_name)

    controller.series_details_requested.connect(on_series_details_requested)


def _wire_season_and_cast_signals(
    controller: Controller,
    stacked_layout: QStackedLayout,
    series_detail_view: SeriesDetailView,
    movie_detail_view: MovieDetailView,
    season_detail_view: SeasonDetailView,
    cast_detail_view: CastDetailView,
) -> None:
    """Wire season-detail, cast-detail, and filmography navigation signals."""

    def on_season_detail_requested(series_name: str, season_name: str) -> None:
        logger.info(
            "Navigating to Season Detail View for '%s' - '%s'",
            series_name,
            season_name,
        )
        season_detail_view.display_season(series_name, season_name)
        stacked_layout.setCurrentIndex(3)

    controller.season_detail_requested.connect(on_season_detail_requested)

    def on_season_detail_back() -> None:
        logger.info("Navigating back from Season Detail to Series Detail")
        if controller.selected_series_name:
            series_detail_view.populate_series_details(controller.selected_series_name)
        stacked_layout.setCurrentIndex(1)

    season_detail_view.back_requested.connect(on_season_detail_back)

    cast_detail_previous_index: list[int] = [1]

    def on_cast_member_selected(person_id: str) -> None:
        cast_detail_previous_index[0] = stacked_layout.currentIndex()
        logger.info(
            "Navigating to Cast Detail View for person: %s (from index %d)",
            person_id,
            cast_detail_previous_index[0],
        )
        cast_detail_view.display_person(person_id)
        stacked_layout.setCurrentIndex(4)

    controller.cast_member_selected.connect(on_cast_member_selected)

    def on_cast_detail_back() -> None:
        logger.info(
            "Navigating back from Cast Detail to previous view (index %d)",
            cast_detail_previous_index[0],
        )
        stacked_layout.setCurrentIndex(cast_detail_previous_index[0])

    cast_detail_view.back_requested.connect(on_cast_detail_back)

    # Wire filmography item click to navigate to series/movie detail
    def on_filmography_item_clicked(media_type: str, media_id: str) -> None:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        logger.info("Filmography item clicked: type=%s, id=%s", media_type, media_id)
        try:
            if media_id.startswith("remote:"):
                _, remote_library_name, remote_media_title = media_id.split(":", 2)
                remote_cache = controller._remote_library_memory_cache.get(
                    remote_library_name, {}
                )
                if remote_media_title in remote_cache:
                    controller.current_library_name = remote_library_name
                    controller.current_tab_name = remote_library_name
                    controller.cached_library_data = dict(remote_cache)
                if remote_media_title in controller.cached_library_data:
                    controller.selected_series_name = remote_media_title
                    if media_type == "series":
                        series_detail_view.populate_series_details(remote_media_title)
                        stacked_layout.setCurrentIndex(1)
                    else:
                        movie_detail_view.populate_movie_details(remote_media_title)
                        stacked_layout.setCurrentIndex(2)
                return

            with db.get_session() as session:
                if media_type == "series":
                    series_statement = (
                        select(db.Series)
                        .where(db.Series.id == media_id)
                        .options(
                            selectinload(db.Series.seasons)
                            .selectinload(db.Season.episodes)
                            .selectinload(db.Episode.media_files),
                            selectinload(db.Series.seasons)
                            .selectinload(db.Season.episodes)
                            .selectinload(db.Episode.playback_state),
                        )
                    )
                    series = session.scalar(series_statement)
                    if series is None or series.name is None:
                        return
                    series_name = series.name
                    if series_name not in controller.cached_library_data:
                        series_dict = db._build_series_dict(series)
                        controller.cached_library_data[series_name] = series_dict
                    controller.selected_series_name = series_name
                    series_detail_view.populate_series_details(series_name)
                    stacked_layout.setCurrentIndex(1)
                elif media_type == "movie":
                    movie_statement = (
                        select(db.Movie)
                        .where(db.Movie.id == media_id)
                        .options(
                            selectinload(db.Movie.media_files),
                            selectinload(db.Movie.playback_state),
                        )
                    )
                    movie = session.scalar(movie_statement)
                    if movie is None or movie.name is None:
                        return
                    movie_name = movie.name
                    if movie_name not in controller.cached_library_data:
                        movie_dict = db._build_movie_dict(movie)
                        controller.cached_library_data[movie_name] = movie_dict
                    controller.selected_series_name = movie_name
                    movie_detail_view.populate_movie_details(movie_name)
                    stacked_layout.setCurrentIndex(2)
        except Exception:
            logger.exception(
                "Error navigating to %s detail from filmography: id=%s",
                media_type,
                media_id,
            )

    cast_detail_view.media_item_clicked.connect(on_filmography_item_clicked)


def _schedule_auto_shutdown(main_window: QMainWindow) -> None:
    """Schedule an automatic window-close when running under test mode."""
    logger.info("Test run mode active. Scheduling automatic shutdown in 3 seconds...")

    async def auto_shutdown() -> None:
        await asyncio.sleep(3.0)
        logger.info(
            "Automatic shutdown timer fired. Hiding window to trigger shutdown..."
        )
        main_window.hide()

    auto_shutdown_task = asyncio.create_task(auto_shutdown())
    logger.info(f"Scheduled automatic shutdown task: {auto_shutdown_task}")


def _check_startup_updates(main_window: QMainWindow) -> None:
    """Run an asynchronous update check on startup when enabled."""
    import os

    if (
        config.check_for_updates_on_startup
        and "pytest" not in sys.modules
        and os.environ.get("LAN_STREAMER_TEST_RUN") != "1"
    ):
        logger.info("Checking for application updates on startup...")
        from lan_streamer.system.updater import UpdateCheckWorker
        from lan_streamer.ui_views.dialogs.update_dialog import UpdateDialog

        # Keep reference to prevent GC
        setattr(  # noqa: B010
            main_window,
            "startup_update_worker",
            UpdateCheckWorker(release_channel=config.update_release_channel),
        )
        worker = getattr(main_window, "startup_update_worker")  # noqa: B009

        def on_startup_check_finished(
            success: bool, release_info: dict, error_msg: str
        ) -> None:
            if success and release_info:
                logger.info(f"Update available on startup: {release_info['version']}")
                dialog = UpdateDialog(
                    current_version=__version__,
                    new_version=release_info["version"],
                    release_notes=release_info["release_notes"],
                    download_url=release_info["download_url"],
                    parent=main_window,
                )
                dialog.exec()
            elif not success:
                logger.warning(f"Startup update check failed: {error_msg}")
            else:
                logger.info("Application is up to date.")

        worker.finished.connect(on_startup_check_finished)
        worker.start()


async def _run_qt_event_loop(
    application_instance: QApplication, main_window: QMainWindow
) -> None:
    """Run the Qt event loop with asyncio integration via qasync."""
    import os

    try:
        import qasync  # noqa: F401

        logger.info("Starting Qt event loop with asyncio integration via qasync.")
        # Prevent Qt from auto-quitting when the window is hidden, giving async teardown time to run.
        application_instance.setQuitOnLastWindowClosed(False)

        # Under qasync, the event loop is already running. We just wait until the app exits.
        app_close_event = asyncio.Event()
        application_instance.aboutToQuit.connect(app_close_event.set)
        try:
            while main_window.isVisible() and not app_close_event.is_set():  # noqa: ASYNC110
                await asyncio.sleep(0.1)
        except RuntimeError:
            logger.warning(
                "Event loop was stopped while waiting for application close signal "
                "(expected during update-triggered shutdown)."
            )

        # Cancel and await any pending background tasks to ensure they shut down
        # promptly (especially during update-triggered shutdowns where the OS
        # installer/DMG needs the old app process to exit immediately).
        pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if pending:
            logger.info(f"Awaiting shutdown of {len(pending)} pending tasks...")
            for pending_task in pending:
                pending_task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True), timeout=1.0
                )
            except TimeoutError:
                logger.warning("Timeout waiting for pending tasks to shut down.")
            except RuntimeError:
                logger.warning(
                    "Event loop was stopped while awaiting pending tasks "
                    "(likely due to update-triggered shutdown)."
                )
            logger.info("All pending tasks shut down.")
        logger.info("Application teardown complete. Exiting process.")
        os._exit(0)

    except ImportError:
        logger.warning("qasync not available, falling back to synchronous event loop.")
        sys.exit(application_instance.exec())


def run_main() -> None:
    """Synchronous entry point for the async main function.

    Attempts to use qasync for asyncio-Qt event loop integration.
    Falls back to :func:`asyncio.run` if qasync is not available.
    """
    import os

    from PySide6.QtWidgets import QApplication

    if len(sys.argv) > 1:
        if sys.argv[1] in ("--version", "-v", "-V"):
            print(f"lan-streamer {__version__}")
            sys.exit(0)
        elif any(argument in sys.argv for argument in ("--help", "-h")):
            print("Usage: lan-streamer [options]")
            print()
            print("Options:")
            print("  -c, --config PATH      Path to custom JSON configuration file.")
            print("  -v, -V, --version      Show version information and exit.")
            print("  -h, --help             Show this help message and exit.")
            sys.exit(0)

    if os.environ.get("LAN_STREAMER_DRY_RUN") == "1":
        if not os.environ.get("QT_QPA_PLATFORM"):
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app_inst = QApplication.instance()
        if app_inst is None:
            app_inst = QApplication(sys.argv)
        print(
            "LAN Streamer: Dry run verification successful. Qt application successfully initialized."
        )
        os._exit(0)

    try:
        import qasync

        logger.info("Using qasync for asyncio-Qt event loop integration.")
        qasync.run(main())
    except RuntimeError:
        logger.warning(
            "qasync event loop terminated with RuntimeError "
            "(expected during update-triggered shutdown). Exiting."
        )
        os._exit(0)
    except ImportError:
        logger.warning("qasync not available; falling back to :func:`asyncio.run`.")
        asyncio.run(main())


if __name__ == "__main__":
    run_main()
