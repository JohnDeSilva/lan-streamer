import asyncio
import html
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPoint, QRect, Qt, Signal, Slot
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPolygon,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select

from lan_streamer.db.connection import get_session
from lan_streamer.db.models import Movie
from lan_streamer.scanner.versioning import (
    choose_active_version,
    get_version_score_key,
)
from lan_streamer.system.config import config
from lan_streamer.ui_views.proxy import QPixmap

if TYPE_CHECKING:
    from PySide6.QtGui import QPixmap as QtGuiPixmap

    from lan_streamer.ui_views.controller import Controller

logger = logging.getLogger(__name__)


class _BackdropHeroFrame(QFrame):
    """Hero container that renders a movie backdrop with a dark gradient overlay."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backdrop_pixmap: QtGuiPixmap | None = None
        self.setMinimumHeight(360)
        self.setStyleSheet(
            "_BackdropHeroFrame { border-radius: 12px; border: 1px solid #1E293B; }"
        )

    def set_backdrop_pixmap(self, pixmap: QtGuiPixmap | None) -> None:
        """Assign or clear the backdrop pixmap and trigger a repaint."""
        self._backdrop_pixmap = pixmap
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the scaled backdrop image behind a readable dark gradient."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        bounds = self.rect()

        painter.fillRect(bounds, QColor("#0F172A"))
        if self._backdrop_pixmap is not None and not self._backdrop_pixmap.isNull():
            scaled_backdrop = self._backdrop_pixmap.scaled(
                bounds.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            source_x = max(0, (scaled_backdrop.width() - bounds.width()) // 2)
            source_y = max(0, (scaled_backdrop.height() - bounds.height()) // 3)
            source_rect = QRect(source_x, source_y, bounds.width(), bounds.height())
            painter.drawPixmap(bounds, scaled_backdrop, source_rect)

        vertical_gradient = QLinearGradient(0, 0, 0, bounds.height())
        vertical_gradient.setColorAt(0.0, QColor(15, 23, 42, 130))
        vertical_gradient.setColorAt(0.55, QColor(15, 23, 42, 205))
        vertical_gradient.setColorAt(1.0, QColor(15, 23, 42, 248))
        painter.fillRect(bounds, vertical_gradient)

        horizontal_gradient = QLinearGradient(0, 0, bounds.width(), 0)
        horizontal_gradient.setColorAt(0.0, QColor(15, 23, 42, 215))
        horizontal_gradient.setColorAt(0.6, QColor(15, 23, 42, 110))
        horizontal_gradient.setColorAt(1.0, QColor(15, 23, 42, 40))
        painter.fillRect(bounds, horizontal_gradient)
        painter.end()
        super().paintEvent(event)


class MovieDetailView(QWidget):
    """
    Presents movie details, overview, artwork, and direct playback controls.
    Enforces strict typing and zero-abbreviation naming standard.
    """

    back_requested = Signal()

    def __init__(
        self, controller_instance: Controller, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.controller: Controller = controller_instance
        self.title_label: QLabel = QLabel()
        self.overview_label: QLabel = QLabel()
        self.poster_label: QLabel = QLabel()
        self.metadata_label: QLabel = QLabel()
        self._current_movie_name: str = ""
        self._current_movie_path: str = ""
        self._current_movie_db_id: str | None = None
        self._cached_movie_data_copy: dict[str, Any] | None = None
        self._loading_task_name: str | None = None
        self._collection_cache: dict[int, dict[str, Any]] = {}

        self._setup_ui()
        self.controller.movie_selected.connect(self.populate_movie_details)
        self.controller.library_loaded.connect(self.on_library_loaded)

    def _setup_ui(self) -> None:
        outer_layout: QVBoxLayout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        page_scroll = QScrollArea()
        page_scroll.setWidgetResizable(True)
        page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        page_scroll.setStyleSheet("QScrollArea { background: transparent; }")

        page_content = QWidget()
        main_layout: QVBoxLayout = QVBoxLayout(page_content)
        main_layout.setContentsMargins(20, 16, 20, 24)
        main_layout.setSpacing(18)

        self._hero_frame: _BackdropHeroFrame = self._build_hero_banner()
        main_layout.addWidget(self._hero_frame)

        self._cast_header, self._cast_scroll, self._cast_grid = (
            self._build_horizontal_strip("Cast & Crew", 205, 12)
        )
        main_layout.addWidget(self._cast_header)
        main_layout.addWidget(self._cast_scroll)

        self._related_header, self._related_scroll, self._related_grid = (
            self._build_horizontal_strip("Collection", 245, 14)
        )
        main_layout.addWidget(self._related_header)
        main_layout.addWidget(self._related_scroll)

        self._extra_collections_layout: QVBoxLayout = QVBoxLayout()
        self._extra_collections_layout.setContentsMargins(0, 0, 0, 0)
        self._extra_collections_layout.setSpacing(14)
        main_layout.addLayout(self._extra_collections_layout)

        main_layout.addStretch()
        page_scroll.setWidget(page_content)
        outer_layout.addWidget(page_scroll)

    def _build_horizontal_strip(
        self, title_text: str, scroll_height: int, card_spacing: int
    ) -> tuple[QLabel, QScrollArea, QHBoxLayout]:
        """Build a titled horizontal scroll strip for cast or related movie cards."""
        section_header = QLabel(title_text)
        section_header.setFont(QFont("Inter", 15, QFont.Weight.Bold))

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setFixedHeight(scroll_height)
        scroll_area.setStyleSheet("QScrollArea { background: transparent; }")
        scroll_content = QWidget()
        grid_layout = QHBoxLayout(scroll_content)
        grid_layout.setSpacing(card_spacing)
        grid_layout.setContentsMargins(0, 0, 0, 4)
        grid_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        scroll_area.setWidget(scroll_content)
        return section_header, scroll_area, grid_layout

    def _build_hero_banner(self) -> _BackdropHeroFrame:
        """Build the full-bleed backdrop hero banner with poster, pills, and actions."""
        hero_frame = _BackdropHeroFrame()
        hero_layout: QVBoxLayout = QVBoxLayout(hero_frame)
        hero_layout.setContentsMargins(20, 16, 20, 20)
        hero_layout.setSpacing(16)

        top_bar_layout: QHBoxLayout = QHBoxLayout()
        back_button: QPushButton = QPushButton("← Back to Library")
        back_button.clicked.connect(self.back_requested.emit)
        top_bar_layout.addWidget(back_button)
        top_bar_layout.addStretch()

        self._change_artwork_button: QPushButton = QPushButton("Change Artwork…")
        self._change_artwork_button.clicked.connect(self._open_poster_selector)
        top_bar_layout.addWidget(self._change_artwork_button)
        hero_layout.addLayout(top_bar_layout)

        header_layout: QHBoxLayout = QHBoxLayout()
        header_layout.setSpacing(24)

        self.poster_label.setFixedSize(210, 310)
        self.poster_label.setStyleSheet(
            "background-color: #1E293B; border: 1px solid #334155; border-radius: 8px;"
        )
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster_label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.poster_label.customContextMenuRequested.connect(
            self._on_poster_context_menu
        )
        self.poster_label.setToolTip("Right-click to change poster")
        header_layout.addWidget(self.poster_label, 0, Qt.AlignmentFlag.AlignBottom)

        info_layout: QVBoxLayout = QVBoxLayout()
        info_layout.setSpacing(10)
        info_layout.addStretch()

        self.title_label.setFont(QFont("Inter", 28, QFont.Weight.Bold))
        self.title_label.setStyleSheet("color: #F8FAFC; background: transparent;")
        self.title_label.setWordWrap(True)
        info_layout.addWidget(self.title_label)

        self.metadata_label.setFont(QFont("Inter", 12))
        self.metadata_label.setStyleSheet("color: #CBD5E1; background: transparent;")
        self.metadata_label.setWordWrap(True)
        self.metadata_label.setVisible(False)
        info_layout.addWidget(self.metadata_label)

        self._badges_layout: QHBoxLayout = QHBoxLayout()
        self._badges_layout.setSpacing(8)
        self._badges_layout.setContentsMargins(0, 0, 0, 2)
        info_layout.addLayout(self._badges_layout)

        self._director_label: QLabel = QLabel()
        self._director_label.setFont(QFont("Inter", 12))
        self._director_label.setStyleSheet("color: #94A3B8; background: transparent;")
        self._director_label.setVisible(False)
        info_layout.addWidget(self._director_label)

        self._extended_info_label: QLabel = QLabel()
        self._extended_info_label.setFont(QFont("Inter", 12))
        self._extended_info_label.setStyleSheet(
            "color: #94A3B8; background: transparent;"
        )
        self._extended_info_label.setTextFormat(Qt.TextFormat.RichText)
        self._extended_info_label.setOpenExternalLinks(True)
        self._extended_info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self._extended_info_label.setWordWrap(True)
        self._extended_info_label.setVisible(False)
        info_layout.addWidget(self._extended_info_label)

        self.overview_label.setFont(QFont("Inter", 13))
        self.overview_label.setStyleSheet("color: #E2E8F0; background: transparent;")
        self.overview_label.setWordWrap(True)
        self.overview_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        info_layout.addWidget(self.overview_label)

        self.resume_progress_bar: QProgressBar = QProgressBar()
        self.resume_progress_bar.setFixedHeight(5)
        self.resume_progress_bar.setMaximumWidth(380)
        self.resume_progress_bar.setTextVisible(False)
        self.resume_progress_bar.setStyleSheet(
            "QProgressBar { background-color: rgba(148, 163, 184, 0.25); border-radius: 2px; border: none; }"
            "QProgressBar::chunk { background-color: #38BDF8; border-radius: 2px; }"
        )
        self.resume_progress_bar.setVisible(False)
        info_layout.addWidget(self.resume_progress_bar)

        info_layout.addLayout(self._build_action_buttons())
        header_layout.addLayout(info_layout, 1)
        hero_layout.addLayout(header_layout)
        return hero_frame

    def _build_action_buttons(self) -> QHBoxLayout:
        """Build the primary action button row for the movie hero."""
        actions_layout = QHBoxLayout()
        actions_layout.setSpacing(10)

        self.play_button: QPushButton = QPushButton("Play Movie")
        self.play_button.setObjectName("accentButton")
        self.play_button.clicked.connect(self._on_play_clicked)
        actions_layout.addWidget(self.play_button)

        self.version_selector: QComboBox = QComboBox()
        self.version_selector.setObjectName("movieVersionSelector")
        self.version_selector.setMinimumWidth(220)
        self.version_selector.setMaximumWidth(380)
        self.version_selector.setStyleSheet(
            "QComboBox { background-color: rgba(30, 41, 59, 0.9); color: #E2E8F0; "
            "border: 1px solid rgba(148, 163, 184, 0.35); border-radius: 6px; "
            "padding: 6px 10px; font-size: 12px; }"
            "QComboBox::drop-down { border: none; }"
            "QComboBox QAbstractItemView { background-color: #0F172A; color: #E2E8F0; "
            "selection-background-color: #1D4ED8; }"
        )
        self.version_selector.setVisible(False)
        self.version_selector.currentIndexChanged.connect(self._on_version_selected)
        actions_layout.addWidget(self.version_selector)

        movie_details_button: QPushButton = QPushButton("Movie Details")
        movie_details_button.setObjectName("movieDetailsButton")
        movie_details_button.clicked.connect(
            lambda: self.controller.movie_details_requested.emit(
                self._current_movie_name, self._current_movie_path
            )
        )
        actions_layout.addWidget(movie_details_button)

        self.mark_watched_button: QPushButton = QPushButton("Mark as Watched")
        self.mark_watched_button.setObjectName("markMovieWatchedButton")
        self.mark_watched_button.clicked.connect(self._on_mark_watched_clicked)
        actions_layout.addWidget(self.mark_watched_button)

        self.trailers_button: QPushButton = QPushButton("Trailers")
        self.trailers_button.setObjectName("trailersButton")
        self.trailers_button.setIcon(self._create_youtube_icon())
        self.trailers_button.clicked.connect(self._on_trailers_clicked)
        actions_layout.addWidget(self.trailers_button)

        actions_layout.addStretch()
        return actions_layout

    def populate_movie_details(self, movie_name: str) -> None:
        if getattr(self.controller, "is_video_playing", False):
            return

        logger.info(f"Populating movie details for: '{movie_name}'")
        is_switching_movie = self._current_movie_name != movie_name
        self._current_movie_name = movie_name
        self._current_movie_db_id = None
        movie_record: dict[str, Any] = self.controller.cached_library_data.get(
            movie_name, {}
        )
        self._current_movie_path = movie_record.get("path", "")
        self._populate_version_selector(movie_record)

        movie_display_title: str = movie_record.get("tmdb_name") or movie_name
        self.title_label.setText(movie_display_title)
        self.overview_label.setText(
            movie_record.get("overview") or "No overview available."
        )

        is_watched: bool = bool(movie_record.get("watched", False))
        if is_watched:
            self.mark_watched_button.setText("Mark as Unwatched")
        else:
            self.mark_watched_button.setText("Mark as Watched")

        # Build metadata label details
        year: int | None = movie_record.get("year")
        runtime: int | None = movie_record.get("file_runtime") or movie_record.get(
            "runtime"
        )
        rating: str | None = movie_record.get("rating")
        genre: str | None = movie_record.get("genre")

        metadata_parts: list[str] = []
        if year:
            metadata_parts.append(str(year))
        if runtime:
            metadata_parts.append(f"{runtime} min")
        if rating:
            metadata_parts.append(f"★ {rating}")
        if genre:
            metadata_parts.append(genre)

        self.metadata_label.setText(" • ".join(metadata_parts))
        self._populate_badges(movie_record, year, runtime, rating, genre)
        self._populate_extended_info(movie_record)
        self._update_resume_progress(movie_record, runtime)

        if is_switching_movie:
            self._director_label.clear()
            self._director_label.setVisible(False)
            self._display_cast_section([])
        self._apply_backdrop(movie_record.get("backdrop_path"))
        self._display_related_movies_section(movie_name, movie_record)

        poster_path_string: str = movie_record.get("poster_path", "")
        pixmap_assigned: bool = False
        if poster_path_string:
            poster_path_object = Path(poster_path_string)
            if poster_path_object.is_file():
                pixmap_instance = QPixmap(str(poster_path_object))
                if not pixmap_instance.isNull():
                    self.poster_label.setPixmap(
                        pixmap_instance.scaled(
                            210,
                            310,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                    pixmap_assigned = True

        if not pixmap_assigned:
            logger.info(
                f"No poster loaded or file missing for movie: '{movie_name}', showing fallback"
            )
            self.poster_label.clear()
            self.poster_label.setText("No Poster")

        # Track the active movie data copy to prevent redundant updates
        import copy

        self._cached_movie_data_copy = (
            copy.deepcopy(movie_record) if movie_record else None
        )

        # Check if an asyncio event loop is running
        try:
            import asyncio

            asyncio.get_running_loop()
            has_event_loop = True
        except RuntimeError:
            has_event_loop = False

        if has_event_loop:
            if hasattr(self, "_loading_task_name") and self._loading_task_name:
                self.controller.async_task_manager.cancel_task(self._loading_task_name)
            self._loading_task_name = f"load_movie_details_{movie_name}"
            self.controller.async_task_manager.create_task(
                self._load_movie_details_async(movie_name), name=self._loading_task_name
            )
        else:
            logger.debug("No running event loop. Loading movie details synchronously.")
            movie_database_identifier = None
            cast_entries: list[dict[str, Any]] = []
            backdrop_path: str | None = None
            collection_details: dict[str, Any] | None = None
            try:
                movie_database_identifier, cast_entries = self._fetch_movie_db_and_cast(
                    movie_name
                )
                backdrop_path = self._fetch_movie_backdrop_path(movie_name)
                collection_details = self._fetch_collection_details(movie_record)
            except Exception:
                logger.exception(
                    "Error fetching DB identifier and cast for movie '%s'", movie_name
                )
            self._update_movie_ui(movie_name, movie_database_identifier, cast_entries)
            if backdrop_path:
                self._apply_backdrop(backdrop_path)
            if collection_details:
                self._display_related_movies_section(
                    movie_name, movie_record, collection_details
                )

    async def _load_movie_details_async(self, movie_name: str) -> None:
        # Debounce to prevent thread-pool accumulation

        await asyncio.sleep(0.05)

        movie_database_identifier: str | None = None
        cast_entries: list[dict[str, Any]] = []
        backdrop_path: str | None = None
        collection_details: dict[str, Any] | None = None
        movie_record = self.controller.cached_library_data.get(movie_name, {})
        try:
            movie_database_identifier, cast_entries = await asyncio.to_thread(
                self._fetch_movie_db_and_cast, movie_name
            )
            backdrop_path = await asyncio.to_thread(
                self._fetch_movie_backdrop_path, movie_name
            )
            collection_details = await asyncio.to_thread(
                self._fetch_collection_details, movie_record
            )
        except Exception:
            logger.exception(
                "Error fetching DB identifier and cast for movie '%s'", movie_name
            )
        self._update_movie_ui(movie_name, movie_database_identifier, cast_entries)
        if movie_name == self._current_movie_name:
            if backdrop_path:
                self._apply_backdrop(backdrop_path)
            if collection_details:
                self._display_related_movies_section(
                    movie_name, movie_record, collection_details
                )

    def _update_movie_ui(
        self,
        movie_name: str,
        movie_database_identifier: str | None,
        cast_entries: list[dict[str, Any]],
    ) -> None:
        if getattr(self.controller, "is_video_playing", False):
            return
        if self._current_movie_name and movie_name != self._current_movie_name:
            return
        self._current_movie_db_id = movie_database_identifier
        directors = [
            str(entry["name"])
            for entry in cast_entries
            if entry.get("role") == "director" and entry.get("name")
        ]
        if directors:
            self._director_label.setText(f"Directed by {', '.join(directors[:3])}")
            self._director_label.setVisible(True)
        else:
            self._director_label.setVisible(False)
        self._display_cast_section(cast_entries)

    def _resolve_target_library_name(self, movie_name: str) -> str:
        """Resolve the owning library name for DB lookups."""
        movie_record = self.controller.cached_library_data.get(movie_name, {})
        origin_libraries = movie_record.get("_origin_libraries") or []
        if origin_libraries:
            return str(origin_libraries[0])
        return self.controller.current_library_name

    def _fetch_movie_db_and_cast(
        self, movie_name: str
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """Fetch movie DB ID and cast/crew list (to be run in a background thread)."""
        from sqlalchemy.orm import joinedload

        from lan_streamer.db.models import MovieLibrary
        from lan_streamer.db.models_cast import MediaCast

        movie_database_identifier = None
        serialized_cast: list[dict[str, Any]] = []
        with get_session() as session:
            current_library_name = self._resolve_target_library_name(movie_name)
            statement = (
                select(Movie)
                .join(Movie.libraries, isouter=True)
                .where(
                    (Movie.library_name == current_library_name)
                    | (MovieLibrary.library_name == current_library_name),
                    Movie.name == movie_name,
                )
                .options(joinedload(Movie.media_cast).joinedload(MediaCast.person))
            )
            movie = session.execute(statement).unique().scalars().first()
            if movie is not None:
                movie_database_identifier = movie.id
                sorted_cast = sorted(
                    movie.media_cast,
                    key=lambda cast_member: cast_member.sort_order or 0,
                )
                for cast_entry in sorted_cast[:20]:
                    person = cast_entry.person
                    if not person:
                        continue
                    serialized_cast.append(
                        {
                            "person_id": person.id,
                            "name": person.name,
                            "profile_path": person.profile_path,
                            "character": cast_entry.character,
                            "role": cast_entry.role,
                        }
                    )
        if not serialized_cast:
            movie_record = self.controller.cached_library_data.get(movie_name, {})
            tmdb_identifier = str(movie_record.get("tmdb_identifier") or "").strip()
            if tmdb_identifier:
                from lan_streamer.services.metadata_cast import fetch_tmdb_cast_entries

                serialized_cast = fetch_tmdb_cast_entries(
                    tmdb_identifier,
                    media_type="movie",
                    media_title=movie_name,
                    library_name=self._resolve_target_library_name(movie_name),
                    poster_path=str(movie_record.get("poster_path") or ""),
                )
        return movie_database_identifier, serialized_cast

    def _fetch_movie_backdrop_path(self, movie_name: str) -> str | None:
        """Fetch the preferred local backdrop image path for a movie."""
        from sqlalchemy.orm import joinedload

        from lan_streamer.db.models import MovieLibrary

        with get_session() as session:
            current_library_name = self._resolve_target_library_name(movie_name)
            statement = (
                select(Movie)
                .join(Movie.libraries, isouter=True)
                .where(
                    (Movie.library_name == current_library_name)
                    | (MovieLibrary.library_name == current_library_name),
                    Movie.name == movie_name,
                )
                .options(joinedload(Movie.images))
            )
            movie = session.execute(statement).unique().scalars().first()
            if movie is None:
                return None
            backdrop_images = [
                image
                for image in movie.images
                if image.image_type == "backdrop" and image.local_path
            ]
            backdrop_images.sort(
                key=lambda image: (not image.is_selected, image.sort_order or 0)
            )
            for backdrop_image in backdrop_images:
                if (
                    backdrop_image.local_path
                    and Path(backdrop_image.local_path).is_file()
                ):
                    return backdrop_image.local_path
        return None

    def _on_poster_context_menu(self, position: QPoint) -> None:
        """Show context menu when the user right-clicks the movie poster."""
        menu = QMenu(self)
        change_poster_action = QAction("\U0001f5bc  Change Poster\u2026", self)
        change_poster_action.triggered.connect(self._open_poster_selector)
        menu.addAction(change_poster_action)
        menu.exec(self.poster_label.mapToGlobal(position))

    def _open_poster_selector(self) -> None:
        """Open PosterSelectorDialog for the current movie."""
        if not self._current_movie_name:
            return
        from lan_streamer.ui_views.dialogs.poster_selector import PosterSelectorDialog

        logger.info(
            "Opening PosterSelectorDialog for movie '%s'",
            self._current_movie_name,
        )
        dialog = PosterSelectorDialog(
            media_name=self._current_movie_name,
            media_kind="movie",
            parent=self,
        )
        dialog.poster_updated.connect(
            lambda new_path: self.populate_movie_details(self._current_movie_name)
        )
        dialog.exec()

    def _lookup_movie_id(self) -> str | None:
        """Query the database for the Movie UUID matching the current movie name."""
        if not self._current_movie_name:
            return None
        if self._current_movie_db_id is not None:
            return self._current_movie_db_id
        with get_session() as session:
            from lan_streamer.db.models import MovieLibrary

            current_library_name = self._resolve_target_library_name(
                self._current_movie_name
            )
            statement = (
                select(Movie)
                .join(Movie.libraries, isouter=True)
                .where(
                    (Movie.library_name == current_library_name)
                    | (MovieLibrary.library_name == current_library_name),
                    Movie.name == self._current_movie_name,
                )
            )
            movie = session.execute(statement).unique().scalars().first()
            if movie is not None:
                self._current_movie_db_id = movie.id
                return movie.id
        return None

    def _make_person_click_handler(self, person_id: str) -> Any:
        """Create a mouse press event handler for a cast member card."""

        def handler(event: object) -> None:
            self._on_cast_member_clicked(person_id)

        return handler

    def _on_cast_member_clicked(self, person_id: str) -> None:
        """Handle cast member card click."""
        logger.info("Cast member clicked in movie detail: %s", person_id)
        self.controller.select_cast_member(person_id)

    def _apply_backdrop(self, backdrop_path: str | None) -> None:
        """Load and apply a backdrop image to the hero banner if available."""
        if backdrop_path and Path(backdrop_path).is_file():
            pixmap = QPixmap(backdrop_path)
            if not pixmap.isNull():
                self._hero_frame.set_backdrop_pixmap(pixmap)
                return
        self._hero_frame.set_backdrop_pixmap(None)

    def _populate_badges(
        self,
        movie_record: dict[str, Any],
        year: int | None,
        runtime: int | None,
        rating: str | None,
        genre: str | None,
    ) -> None:
        """Render styled pill badges for year, runtime, rating, quality, and genres."""
        while self._badges_layout.count():
            item = self._badges_layout.takeAt(0)
            if item is not None:
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

        badge_texts: list[tuple[str, bool]] = []
        if year:
            badge_texts.append((str(year), False))
        content_rating = str(movie_record.get("content_rating") or "").strip()
        if content_rating:
            badge_texts.append((content_rating, False))
        if runtime:
            hours, minutes = divmod(int(runtime), 60)
            runtime_text = f"{hours}h {minutes}m" if hours else f"{minutes}m"
            badge_texts.append((runtime_text, False))
        if rating:
            badge_texts.append((f"★ {rating}", True))

        versions = movie_record.get("versions")
        if isinstance(versions, list) and versions:
            preferred_path = (
                self._current_movie_path
                or movie_record.get("default_path")
                or movie_record.get("path")
            )
            active_version = next(
                (
                    version
                    for version in versions
                    if isinstance(version, dict)
                    and version.get("path") == preferred_path
                ),
                choose_active_version(
                    [version for version in versions if isinstance(version, dict)],
                    preferred_path,
                ),
            )
            if isinstance(active_version, dict):
                resolution = active_version.get("resolution") or ""
                video_codec = active_version.get("video_codec") or ""
                quality_text = " ".join(
                    part for part in (str(resolution), str(video_codec).upper()) if part
                )
                if quality_text:
                    badge_texts.append((quality_text, False))

        if genre:
            for genre_part in str(genre).split(",")[:3]:
                cleaned_genre = genre_part.strip()
                if cleaned_genre:
                    badge_texts.append((cleaned_genre, False))

        for badge_text, is_accent in badge_texts:
            pill = QLabel(badge_text)
            if is_accent:
                pill.setStyleSheet(
                    "background-color: rgba(245, 158, 11, 0.18); color: #FBBF24; "
                    "border: 1px solid rgba(245, 158, 11, 0.4); border-radius: 10px; "
                    "padding: 3px 10px; font-size: 11px; font-weight: bold;"
                )
            else:
                pill.setStyleSheet(
                    "background-color: rgba(30, 41, 59, 0.85); color: #E2E8F0; "
                    "border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 10px; "
                    "padding: 3px 10px; font-size: 11px;"
                )
            self._badges_layout.addWidget(pill)
        self._badges_layout.addStretch()

    def _populate_extended_info(self, movie_record: dict[str, Any]) -> None:
        """Display status, origin country, budget, revenue, and external IMDb link."""
        info_parts: list[str] = []

        status = str(movie_record.get("status") or "").strip()
        if status:
            info_parts.append(f"Status: {html.escape(status)}")

        origin_country = str(movie_record.get("origin_country") or "").strip()
        if origin_country:
            info_parts.append(f"Country: {html.escape(origin_country)}")

        raw_budget = movie_record.get("budget")
        if raw_budget:
            try:
                budget_value = int(raw_budget)
            except TypeError, ValueError:
                budget_value = 0
            if budget_value > 0:
                info_parts.append(f"Budget: ${budget_value:,}")

        raw_revenue = movie_record.get("revenue")
        if raw_revenue:
            try:
                revenue_value = int(raw_revenue)
            except TypeError, ValueError:
                revenue_value = 0
            if revenue_value > 0:
                info_parts.append(f"Revenue: ${revenue_value:,}")

        imdb_identifier = str(movie_record.get("imdb_identifier") or "").strip()
        if imdb_identifier:
            escaped_imdb = html.escape(imdb_identifier)
            info_parts.append(
                f'<a href="https://www.imdb.com/title/{escaped_imdb}/" '
                'style="color: #F59E0B; text-decoration: none;">'
                f"IMDb: {escaped_imdb} ↗</a>"
            )

        if info_parts:
            self._extended_info_label.setText(" &nbsp;•&nbsp; ".join(info_parts))
            self._extended_info_label.setVisible(True)
        else:
            self._extended_info_label.clear()
            self._extended_info_label.setVisible(False)

    def _update_resume_progress(
        self, movie_record: dict[str, Any], runtime: int | None
    ) -> None:
        """Show resume progress bar and button label when playback position exists."""
        position_seconds = float(movie_record.get("last_played_position") or 0)
        if position_seconds <= 0 and self._current_movie_path:
            get_position = getattr(self.controller, "get_playback_position", None)
            if callable(get_position):
                try:
                    position_seconds = float(
                        get_position(self._current_movie_path) or 0
                    )
                except TypeError, ValueError, RuntimeError:
                    position_seconds = 0.0

        runtime_seconds = int(runtime) * 60 if runtime else 0
        if position_seconds > 10 and runtime_seconds > 0:
            percentage = max(
                1, min(99, int((position_seconds / runtime_seconds) * 100))
            )
            elapsed_minutes = max(1, int(position_seconds // 60))
            remaining_minutes = max(1, int((runtime_seconds - position_seconds) // 60))
            self.resume_progress_bar.setValue(percentage)
            self.resume_progress_bar.setToolTip(
                f"Watched {elapsed_minutes}m of {runtime_seconds // 60}m"
            )
            self.resume_progress_bar.setVisible(True)
            self.play_button.setText(f"Resume ({remaining_minutes}m left)")
        elif position_seconds > 10:
            elapsed_minutes = max(1, int(position_seconds // 60))
            self.resume_progress_bar.setVisible(False)
            self.play_button.setText(f"Resume ({elapsed_minutes}m in)")
        else:
            self.resume_progress_bar.setVisible(False)
            self.play_button.setText("Play Movie")

    def _make_related_movie_click_handler(self, related_movie_name: str) -> Any:
        """Create a click handler that navigates to a related movie."""

        def handler(event: object) -> None:
            logger.info("Related movie clicked: '%s'", related_movie_name)
            self.controller.selected_series_name = related_movie_name
            self.controller.movie_selected.emit(related_movie_name)

        return handler

    def _fetch_collection_details(
        self, movie_record: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Fetch TMDB collection details (cached) when the movie belongs to a collection."""
        raw_collection_id = movie_record.get("collection_identifier")
        if not raw_collection_id:
            return None
        try:
            collection_identifier = int(raw_collection_id)
        except TypeError, ValueError:
            return None
        if collection_identifier <= 0:
            return None
        if collection_identifier in self._collection_cache:
            return self._collection_cache[collection_identifier]

        from lan_streamer.providers.tmdb import tmdb_client

        details = tmdb_client.get_collection_details(collection_identifier)
        if isinstance(details, dict):
            self._collection_cache[collection_identifier] = details
            return details
        return None

    def _display_related_movies_section(
        self,
        current_movie_name: str,
        current_movie_record: dict[str, Any],
        collection_details: dict[str, Any] | None = None,
    ) -> None:
        """Populate collection strips (showing names and supporting multiple collections) or 'Recommended'."""
        while self._related_grid.count():
            item = self._related_grid.takeAt(0)
            if item is not None:
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

        while self._extra_collections_layout.count():
            extra_item = self._extra_collections_layout.takeAt(0)
            if extra_item is not None:
                extra_widget = extra_item.widget()
                if extra_widget is not None:
                    extra_widget.deleteLater()

        collection_sections: list[tuple[str, list[dict[str, Any]]]] = []

        collection_identifier = current_movie_record.get("collection_identifier")
        collection_name = str(current_movie_record.get("collection_name") or "").strip()

        if collection_identifier or collection_name:
            if collection_details is None and collection_identifier:
                try:
                    cached = self._collection_cache.get(int(collection_identifier))
                    if cached:
                        collection_details = cached
                except TypeError, ValueError:
                    collection_details = None

            tmdb_section = self._collect_tmdb_collection_cards(
                current_movie_name,
                current_movie_record,
                collection_identifier,
                collection_name,
                collection_details,
            )
            if tmdb_section is not None:
                collection_sections.append(tmdb_section)

        custom_collections = current_movie_record.get("custom_collections") or []
        if isinstance(custom_collections, list):
            seen_custom_names: set[str] = set()
            for entry in custom_collections:
                if not isinstance(entry, dict):
                    continue
                custom_name = str(entry.get("name") or "").strip()
                if not custom_name or custom_name.lower() in seen_custom_names:
                    continue
                seen_custom_names.add(custom_name.lower())
                custom_section = self._collect_custom_collection_cards(
                    current_movie_name, custom_name
                )
                if custom_section is not None:
                    collection_sections.append(custom_section)

        if collection_sections:
            first_title, first_cards = collection_sections[0]
            self._related_header.setText(first_title)
            self._related_header.setVisible(True)
            self._related_scroll.setVisible(True)
            for card_spec in first_cards:
                self._add_related_movie_card(**card_spec)

            for extra_title, extra_cards in collection_sections[1:]:
                extra_header, extra_scroll, extra_grid = self._build_horizontal_strip(
                    extra_title, 245, 14
                )
                for card_spec in extra_cards:
                    self._add_related_movie_card(**card_spec, target_layout=extra_grid)
                self._extra_collections_layout.addWidget(extra_header)
                self._extra_collections_layout.addWidget(extra_scroll)
            return

        self._populate_recommended_library_cards(
            current_movie_name, current_movie_record
        )

    def _collect_tmdb_collection_cards(
        self,
        current_movie_name: str,
        current_movie_record: dict[str, Any],
        collection_identifier: Any,
        collection_name: str,
        collection_details: dict[str, Any] | None,
    ) -> tuple[str, list[dict[str, Any]]] | None:
        """Build card specs for a movie's TMDB collection, or None if empty."""
        owned_by_tmdb: dict[str, tuple[str, dict[str, Any]]] = {}
        owned_collection_matches: list[tuple[int, str, dict[str, Any]]] = []

        for (
            candidate_name,
            candidate_record,
        ) in self.controller.cached_library_data.items():
            if candidate_name == current_movie_name or not isinstance(
                candidate_record, dict
            ):
                continue
            if "seasons" in candidate_record:
                continue
            candidate_tmdb = str(candidate_record.get("tmdb_identifier") or "").strip()
            if candidate_tmdb:
                owned_by_tmdb[candidate_tmdb] = (candidate_name, candidate_record)

            same_identifier = (
                bool(collection_identifier)
                and candidate_record.get("collection_identifier")
                == collection_identifier
            )
            same_name = (
                bool(collection_name)
                and str(candidate_record.get("collection_name") or "").strip().lower()
                == collection_name.lower()
            )
            if same_identifier or same_name:
                release_year = int(candidate_record.get("year") or 9999)
                owned_collection_matches.append(
                    (release_year, candidate_name, candidate_record)
                )

        current_tmdb = str(current_movie_record.get("tmdb_identifier") or "").strip()
        cards: list[dict[str, Any]] = []

        if collection_details and isinstance(collection_details.get("parts"), list):
            parts = sorted(
                collection_details["parts"],
                key=lambda part: str(part.get("release_date") or "9999-99-99"),
            )
            for part in parts:
                part_tmdb = str(part.get("id") or "").strip()
                if not part_tmdb or part_tmdb == current_tmdb:
                    continue
                owned_entry = owned_by_tmdb.get(part_tmdb)
                if owned_entry is not None:
                    library_name, library_record = owned_entry
                    cards.append(
                        {
                            "display_title": str(
                                library_record.get("tmdb_name") or library_name
                            ),
                            "poster_path": str(library_record.get("poster_path") or ""),
                            "library_movie_name": library_name,
                        }
                    )
                else:
                    part_title = str(part.get("title") or "Unknown")
                    part_year = str(part.get("release_date") or "").split("-")[0]
                    subtitle = (
                        f"{part_year} • Not in Library"
                        if part_year
                        else "Not in Library"
                    )
                    cards.append(
                        {
                            "display_title": part_title,
                            "poster_path": "",
                            "library_movie_name": None,
                            "subtitle": subtitle,
                        }
                    )
        elif owned_collection_matches:
            owned_collection_matches.sort(
                key=lambda entry: (entry[0], entry[1].lower())
            )
            for _, candidate_name, candidate_record in owned_collection_matches:
                cards.append(
                    {
                        "display_title": str(
                            candidate_record.get("tmdb_name") or candidate_name
                        ),
                        "poster_path": str(candidate_record.get("poster_path") or ""),
                        "library_movie_name": candidate_name,
                    }
                )

        if not cards:
            return None

        resolved_title = str(
            (
                collection_details.get("name")
                if isinstance(collection_details, dict)
                else ""
            )
            or collection_name
            or "Collection"
        ).strip()
        return resolved_title or "Collection", cards

    def _collect_custom_collection_cards(
        self, current_movie_name: str, custom_collection_name: str
    ) -> tuple[str, list[dict[str, Any]]] | None:
        """Build card specs for movies sharing *custom_collection_name*."""
        target_lower = custom_collection_name.strip().lower()
        matches: list[tuple[int, str, dict[str, Any]]] = []
        for (
            candidate_name,
            candidate_record,
        ) in self.controller.cached_library_data.items():
            if candidate_name == current_movie_name or not isinstance(
                candidate_record, dict
            ):
                continue
            if "seasons" in candidate_record:
                continue
            if any(
                str(entry.get("name") or "").strip().lower() == target_lower
                for entry in (candidate_record.get("custom_collections") or [])
                if isinstance(entry, dict)
            ):
                release_year = int(candidate_record.get("year") or 9999)
                matches.append((release_year, candidate_name, candidate_record))

        if not matches:
            return None

        matches.sort(key=lambda entry: (entry[0], entry[1].lower()))
        cards = [
            {
                "display_title": str(
                    candidate_record.get("tmdb_name") or candidate_name
                ),
                "poster_path": str(candidate_record.get("poster_path") or ""),
                "library_movie_name": candidate_name,
            }
            for _, candidate_name, candidate_record in matches
        ]
        return custom_collection_name.strip(), cards

    def _decode_related_movie_entries(self, raw_entries: Any) -> list[dict[str, Any]]:
        """Normalize a recommendations or similar_movies value into a list of dicts."""
        entries: list[Any] = []
        if isinstance(raw_entries, str) and raw_entries.strip():
            try:
                decoded = json.loads(raw_entries)
                if isinstance(decoded, list):
                    entries = decoded
            except ValueError:
                entries = []
        elif isinstance(raw_entries, list):
            entries = raw_entries
        return [entry for entry in entries if isinstance(entry, dict)]

    def _populate_recommended_library_cards(
        self,
        current_movie_name: str,
        current_movie_record: dict[str, Any],
    ) -> None:
        """Show recommended and similar movies that exist in the user's library."""
        owned_by_tmdb: dict[str, tuple[str, dict[str, Any]]] = {}
        for (
            candidate_name,
            candidate_record,
        ) in self.controller.cached_library_data.items():
            if candidate_name == current_movie_name or not isinstance(
                candidate_record, dict
            ):
                continue
            if "seasons" in candidate_record:
                continue
            candidate_tmdb = str(candidate_record.get("tmdb_identifier") or "").strip()
            if candidate_tmdb:
                owned_by_tmdb[candidate_tmdb] = (candidate_name, candidate_record)

        combined_entries = self._decode_related_movie_entries(
            current_movie_record.get("recommendations")
        ) + self._decode_related_movie_entries(
            current_movie_record.get("similar_movies")
        )

        seen_library_names: set[str] = set()
        matched_movies: list[tuple[str, dict[str, Any]]] = []
        for entry in combined_entries:
            entry_tmdb = str(entry.get("id") or "").strip()
            if not entry_tmdb:
                continue
            owned_entry = owned_by_tmdb.get(entry_tmdb)
            if owned_entry is None:
                continue
            library_name, library_record = owned_entry
            if library_name in seen_library_names:
                continue
            seen_library_names.add(library_name)
            matched_movies.append((library_name, library_record))
            if len(matched_movies) >= 12:
                break

        if not matched_movies:
            self._related_header.setVisible(False)
            self._related_scroll.setVisible(False)
            return

        self._related_header.setText("Recommended")
        self._related_header.setVisible(True)
        self._related_scroll.setVisible(True)
        for library_name, library_record in matched_movies:
            self._add_related_movie_card(
                display_title=str(library_record.get("tmdb_name") or library_name),
                poster_path=str(library_record.get("poster_path") or ""),
                library_movie_name=library_name,
            )

    def _add_related_movie_card(
        self,
        display_title: str,
        poster_path: str,
        library_movie_name: str | None,
        subtitle: str | None = None,
        target_layout: QHBoxLayout | None = None,
    ) -> None:
        """Create and append a card to the related/collection horizontal strip."""
        card = QFrame()
        card.setFixedSize(128, 224)
        if library_movie_name is not None:
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setStyleSheet(
                "QFrame { background-color: #1E293B; border-radius: 8px; border: 1px solid #334155; }"
                "QFrame:hover { border: 1px solid #38BDF8; }"
            )
        else:
            card.setStyleSheet(
                "QFrame { background-color: #151E2E; border-radius: 8px; border: 1px solid #1E293B; }"
            )
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(6, 6, 6, 6)
        card_layout.setSpacing(4)

        poster_label = QLabel()
        poster_label.setFixedSize(114, 158)
        poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        poster_label.setStyleSheet(
            "background-color: #0F172A; border-radius: 4px; border: none;"
        )
        poster_assigned = False
        if poster_path and Path(poster_path).is_file():
            pixmap = QPixmap(poster_path)
            if not pixmap.isNull():
                poster_label.setPixmap(
                    pixmap.scaled(
                        114,
                        158,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                poster_assigned = True
        if not poster_assigned:
            poster_label.setText("🎬")
        card_layout.addWidget(poster_label)

        title_label = QLabel(display_title)
        title_label.setWordWrap(True)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_color = "#E2E8F0" if library_movie_name is not None else "#94A3B8"
        title_label.setStyleSheet(
            f"color: {title_color}; font-size: 11px; font-weight: bold; border: none; background: transparent;"
        )
        card_layout.addWidget(title_label)

        if subtitle:
            subtitle_label = QLabel(subtitle)
            subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            subtitle_label.setStyleSheet(
                "color: #64748B; font-size: 9px; border: none; background: transparent;"
            )
            card_layout.addWidget(subtitle_label)

        if library_movie_name is not None:
            card.mousePressEvent = self._make_related_movie_click_handler(
                library_movie_name
            )
        (target_layout or self._related_grid).addWidget(card)

    def _display_cast_section(self, cast_entries: list[dict[str, Any]]) -> None:
        """Populate the cast grid for the current movie."""
        while self._cast_grid.count():
            item = self._cast_grid.takeAt(0)
            if item is not None:
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

        if not cast_entries:
            self._cast_header.setVisible(False)
            self._cast_scroll.setVisible(False)
            return

        self._cast_header.setVisible(True)
        self._cast_scroll.setVisible(True)

        for cast_entry in cast_entries:
            person_database_identifier = cast_entry["person_id"]
            person_name = cast_entry["name"]
            profile_path = cast_entry["profile_path"]
            character = cast_entry.get("character")
            role = cast_entry.get("role")

            card = QFrame()
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card.setFixedSize(116, 178)
            card.setStyleSheet(
                "QFrame { background-color: #16213E; border-radius: 8px; padding: 6px; border: 1px solid #1E293B; }"
                "QFrame:hover { border: 1px solid #38BDF8; }"
            )

            card_layout = QVBoxLayout(card)
            card_layout.setSpacing(4)
            card_layout.setContentsMargins(4, 4, 4, 4)

            photo = QLabel()
            photo.setFixedSize(72, 72)
            photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if profile_path and Path(profile_path).is_file():
                pixmap = QPixmap(profile_path)
                if not pixmap.isNull():
                    scaled_pixmap = pixmap.scaled(
                        72,
                        72,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    photo.setPixmap(scaled_pixmap)
                else:
                    photo.setText("🎭")
            else:
                photo.setText("🎭")
            photo.setStyleSheet(
                "background-color: #0F3460; border-radius: 6px; border: none;"
            )
            card_layout.addWidget(photo, 0, Qt.AlignmentFlag.AlignCenter)

            name_label = QLabel(person_name or "Unknown")
            name_label.setWordWrap(True)
            name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name_label.setStyleSheet(
                "color: #E2E8F0; font-weight: bold; font-size: 11px; border: none; background: transparent;"
            )
            card_layout.addWidget(name_label)

            subtitle = character or (
                role.capitalize() if role and role != "actor" else ""
            )
            if subtitle:
                character_label = QLabel(subtitle)
                character_label.setWordWrap(True)
                character_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                character_label.setStyleSheet(
                    "color: #94A3B8; font-size: 10px; border: none; background: transparent;"
                )
                card_layout.addWidget(character_label)

            if person_database_identifier:
                card.setCursor(Qt.CursorShape.PointingHandCursor)
                card.mousePressEvent = self._make_person_click_handler(
                    person_database_identifier
                )
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            self._cast_grid.addWidget(card)

    def _create_youtube_icon(self) -> QIcon:
        """Generates a custom YouTube icon using QPainter."""
        from PySide6.QtGui import QPixmap

        youtube_pixmap: QPixmap = QPixmap(24, 24)
        youtube_pixmap.fill(Qt.GlobalColor.transparent)

        painter_instance: QPainter = QPainter(youtube_pixmap)
        painter_instance.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Red YouTube background rounded rect
        painter_instance.setBrush(QColor("#FF0000"))
        painter_instance.setPen(Qt.PenStyle.NoPen)
        painter_instance.drawRoundedRect(2, 5, 20, 14, 4, 4)

        # White play button triangle
        painter_instance.setBrush(QColor("#FFFFFF"))
        triangle_polygon: QPolygon = QPolygon(
            [QPoint(10, 9), QPoint(10, 15), QPoint(15, 12)]
        )
        painter_instance.drawPolygon(triangle_polygon)
        painter_instance.end()

        return QIcon(youtube_pixmap)

    @Slot()
    def _on_trailers_clicked(self) -> None:
        display_title = self.title_label.text()
        if not display_title:
            return
        import urllib.parse
        import webbrowser

        search_query: str = f"{display_title} trailer"
        trailer_url: str = f"https://www.youtube.com/results?search_query={urllib.parse.quote(search_query)}"
        logger.info(f"Opening YouTube search for trailer: '{search_query}'")
        webbrowser.open(trailer_url)

    @Slot()
    def on_library_loaded(self) -> None:
        library_config = config.libraries.get(self.controller.current_library_name, {})
        is_movie = library_config.get("type", "tv") == "movie"
        if (
            is_movie
            and self.controller.selected_series_name
            and self.controller.selected_series_name
            in self.controller.cached_library_data
        ):
            new_data = self.controller.cached_library_data.get(
                self.controller.selected_series_name
            )
            is_scanning = False
            if hasattr(self.controller, "worker_manager") and hasattr(
                self.controller.worker_manager, "scan"
            ):
                is_scanning = self.controller.worker_manager.scan.is_running

            if is_scanning and (
                hasattr(self, "_cached_movie_data_copy")
                and self._cached_movie_data_copy == new_data
            ):
                return
            import copy

            self._cached_movie_data_copy = copy.deepcopy(new_data) if new_data else None
            self.populate_movie_details(self.controller.selected_series_name)
        elif (
            is_movie
            and self.controller.cached_library_data
            and self._current_movie_name
            and self._current_movie_name not in self.controller.cached_library_data
        ):
            self.back_requested.emit()

    @Slot()
    def _populate_version_selector(self, movie_record: dict[str, Any]) -> None:
        """Populate the hero version selector when a movie has multiple files."""
        self.version_selector.blockSignals(True)
        self.version_selector.clear()

        raw_versions = movie_record.get("versions") or []
        valid_versions = [
            version
            for version in raw_versions
            if isinstance(version, dict) and version.get("path")
        ]
        if len(valid_versions) <= 1:
            self.version_selector.setVisible(False)
            self.version_selector.blockSignals(False)
            return

        sorted_versions = sorted(
            valid_versions, key=get_version_score_key, reverse=True
        )
        preferred_path = (
            movie_record.get("default_path")
            or movie_record.get("path")
            or sorted_versions[0].get("path")
        )
        selected_index = 0
        for index, version in enumerate(sorted_versions):
            version_path = str(version.get("path") or "")
            resolution = str(version.get("resolution") or "Unknown")
            video_codec = str(version.get("video_codec") or "").upper()
            bit_rate_bps = version.get("bit_rate") or 0
            details: list[str] = [resolution]
            if video_codec and video_codec != "UNKNOWN":
                details.append(video_codec)
            if isinstance(bit_rate_bps, (int, float)) and bit_rate_bps > 0:
                details.append(f"{bit_rate_bps / 1_000_000:.1f} Mbps")
            label = f"{' • '.join(details)} — {Path(version_path).name}"
            self.version_selector.addItem(label, version_path)
            if version_path == preferred_path:
                selected_index = index

        self.version_selector.setCurrentIndex(selected_index)
        chosen_path = self.version_selector.itemData(selected_index)
        if isinstance(chosen_path, str) and chosen_path:
            self._current_movie_path = chosen_path
        self.version_selector.setVisible(True)
        self.version_selector.blockSignals(False)

    @Slot(int)
    def _on_version_selected(self, index: int) -> None:
        """Switch the active movie version when the user selects another file."""
        if index < 0 or not self._current_movie_name:
            return
        selected_path = self.version_selector.itemData(index)
        if not isinstance(selected_path, str) or not selected_path:
            return
        if selected_path == self._current_movie_path:
            return

        previous_path = self._current_movie_path
        self._current_movie_path = selected_path
        movie_record: dict[str, Any] = self.controller.cached_library_data.get(
            self._current_movie_name, {}
        )
        selected_version = next(
            (
                version
                for version in (movie_record.get("versions") or [])
                if isinstance(version, dict) and version.get("path") == selected_path
            ),
            None,
        )
        metadata_update: dict[str, Any] = {
            "default_path": selected_path,
            "path": selected_path,
        }
        if selected_version:
            for field in (
                "video_codec",
                "resolution",
                "bit_rate",
                "audio_tracks",
                "subtitle_tracks",
            ):
                if selected_version.get(field) is not None:
                    metadata_update[field] = selected_version.get(field)

        logger.info(
            "MovieDetailView switched version for '%s' to '%s'",
            self._current_movie_name,
            selected_path,
        )
        self.controller.update_movie_metadata(
            self._current_movie_name, previous_path, metadata_update
        )
        self._populate_badges(
            movie_record,
            movie_record.get("year"),
            movie_record.get("file_runtime") or movie_record.get("runtime"),
            movie_record.get("rating"),
            movie_record.get("genre"),
        )

    def _on_play_clicked(self) -> None:
        if self._current_movie_path:
            logger.info(
                f"Play Movie clicked for: '{self._current_movie_name}' (Path: {self._current_movie_path})"
            )
            self.controller.playback_requested.emit(self._current_movie_path)

    @Slot()
    def _on_mark_watched_clicked(self) -> None:
        if not self._current_movie_name:
            return
        movie_record = self.controller.cached_library_data.get(
            self._current_movie_name, {}
        )
        is_watched = bool(movie_record.get("watched", False))
        new_watched_state = not is_watched
        self.controller.mark_movie_watched(self._current_movie_name, new_watched_state)
        if new_watched_state:
            self.mark_watched_button.setText("Mark as Unwatched")
        else:
            self.mark_watched_button.setText("Mark as Watched")
        self.resume_progress_bar.setVisible(False)
        self.play_button.setText("Play Movie")
