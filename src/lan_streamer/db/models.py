from __future__ import annotations

import enum
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lan_streamer.db.models_cast import MediaCast, MediaImage
from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    TypeDecorator,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


def _new_uuid_str() -> str:
    """Generate a new UUID4 as a standard string."""
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    """SQLAlchemy declarative base class for database models."""


class UUIDBLOB(TypeDecorator):
    """Platform-independent UUID type stored as 16-byte BLOB/LargeBinary,
    but exposed as standard canonical UUID hex string in Python/application code.
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> bytes | None:
        if value is None:
            return None
        if isinstance(value, bytes):
            if len(value) == 16:
                return value
            return value
        if isinstance(value, uuid.UUID):
            return value.bytes
        try:
            return uuid.UUID(value).bytes
        except ValueError, TypeError, AttributeError:
            return value

    def process_result_value(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, bytes) and len(value) == 16:
            return str(uuid.UUID(bytes=value))
        return value


class SecretType(enum.StrEnum):
    """Enumeration of supported external-service secret types."""

    JELLYFIN = "jellyfin"
    TMDB = "tmdb"
    MYANIMELIST = "myanimelist"
    OPENSUBTITLES = "opensubtitles"


class EncryptedString(TypeDecorator):
    """SQLAlchemy TypeDecorator that encrypts text on write to the database
    and decrypts it on read back from the database.
    """

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        from lan_streamer.system.encryption import encrypt_secret

        return encrypt_secret(value)

    def process_result_value(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        from lan_streamer.system.encryption import decrypt_secret

        # Support unencrypted legacy / seeded data transparently
        if value.strip().startswith("{"):
            return value
        try:
            return decrypt_secret(value)
        except ValueError, TypeError:
            return value


class AppSecret(Base):
    """Stores service credentials as opaque JSON blobs, one row per service.

    Each row is keyed by a generated UUID primary key and a unique ``secret_type``
    string (one of the ``SecretType`` enum values).  All fields for a given service
    are serialised together into the ``secret`` JSON column so that adding new
    fields never requires a schema migration.
    """

    __tablename__ = "app_secrets"

    secret_uuid: Mapped[str] = mapped_column(
        UUIDBLOB, primary_key=True, default=_new_uuid_str
    )
    secret_type: Mapped[str] = mapped_column(String, nullable=False)
    secret: Mapped[str | None] = mapped_column(EncryptedString, default="{}")

    __table_args__ = (UniqueConstraint("secret_type", name="uq_app_secrets_type"),)


class AppConfig(Base):
    """Key/value store for non-secret application configuration.

    The ``type`` column carries a short hint used by the query helpers to
    coerce the stored text back to the correct Python type on read:
    ``'str'``, ``'int'``, ``'float'``, ``'bool'``, or ``'json'``.
    """

    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str | None] = mapped_column(String)
    type: Mapped[str] = mapped_column(String, default="str")


class Series(Base):
    """Database model representing a television series, containing references to seasons and metadata."""

    __tablename__ = "series"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    library_name: Mapped[str | None] = mapped_column(String)
    name: Mapped[str | None] = mapped_column(String)
    jellyfin_id: Mapped[str | None] = mapped_column(String)
    tmdb_identifier: Mapped[str | None] = mapped_column(String)
    poster_path: Mapped[str | None] = mapped_column(String)
    overview: Mapped[str | None] = mapped_column(String)
    tmdb_name: Mapped[str | None] = mapped_column(String)
    locked_metadata: Mapped[bool | None] = mapped_column(Boolean, default=False)
    first_air_date: Mapped[str | None] = mapped_column(String)
    rating: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    genre: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    tmdb_episode_group_id: Mapped[str | None] = mapped_column(String)
    # Per-series user preferences
    pref_hide_missing_future: Mapped[bool | None] = mapped_column(
        Boolean, default=False
    )
    pref_display_group_id: Mapped[str | None] = mapped_column(String, default=None)

    seasons: Mapped[list[Season]] = relationship(
        "Season",
        back_populates="series",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="series",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.series_id",
    )
    images: Mapped[list[MediaImage]] = relationship(
        "MediaImage",
        back_populates="series",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaImage.series_id",
    )
    libraries: Mapped[list[SeriesLibrary]] = relationship(
        "SeriesLibrary",
        back_populates="series",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("ix_series_tmdb_identifier", "tmdb_identifier"),
        Index("ix_series_name", "name"),
    )


class Season(Base):
    """Database model representing a specific season of a television series."""

    __tablename__ = "seasons"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    series_id: Mapped[str | None] = mapped_column(
        UUIDBLOB, ForeignKey("series.id", ondelete="CASCADE")
    )
    name: Mapped[str | None] = mapped_column(String)
    jellyfin_id: Mapped[str | None] = mapped_column(String)
    poster_path: Mapped[str | None] = mapped_column(String)
    myanimelist_id: Mapped[int | None] = mapped_column(Integer)
    series_name: Mapped[str | None] = mapped_column(String)

    series: Mapped[Series | None] = relationship("Series", back_populates="seasons")
    episodes: Mapped[list[Episode]] = relationship(
        "Episode",
        back_populates="season",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="season",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.season_id",
    )

    __table_args__ = (
        UniqueConstraint("series_id", "name", name="uq_seasons_series_id_name"),
        Index("idx_seasons_series_id", "series_id"),
    )


class CompatibilityMixin:
    """Mixin to provide backward-compatible properties and initialization logic for Episode and Movie."""

    id: Mapped[str]
    media_files: Mapped[list[MediaFile]]
    default_path: Mapped[str | None]
    playback_state: Mapped[PlaybackState | None]

    def __init__(self, **kwargs: Any) -> None:
        self._pending_media_attrs: dict[str, Any] = {}
        self._pending_playback_attrs: dict[str, Any] = {}
        super().__init__(**kwargs)

    def _flush_pending_to(self, mf: MediaFile) -> None:
        """Apply any buffered media attributes onto a real MediaFile."""
        pending = getattr(self, "_pending_media_attrs", None)
        if pending:
            for attr, val in pending.items():
                setattr(mf, attr, val)
            pending.clear()

    def _ensure_playback_state(self) -> PlaybackState:
        if not self.playback_state:
            from lan_streamer.db.models import PlaybackState

            if not self.id:
                self.id = _new_uuid_str()
            if hasattr(self, "season_id"):  # Episode
                self.playback_state = PlaybackState(episode_id=self.id)
            else:  # Movie
                self.playback_state = PlaybackState(movie_id=self.id)

            pending_pb = getattr(self, "_pending_playback_attrs", None)
            if pending_pb:
                for attr, val in pending_pb.items():
                    setattr(self.playback_state, attr, val)
                pending_pb.clear()
        return self.playback_state

    def _set_media_attr(self, attr: str, value: Any) -> None:
        """Set a media attribute on the first MediaFile, or buffer it if none exists."""
        if self.media_files:
            setattr(self.media_files[0], attr, value)
        else:
            if (
                not hasattr(self, "_pending_media_attrs")
                or self._pending_media_attrs is None
            ):
                self._pending_media_attrs = {}
            self._pending_media_attrs[attr] = value

    def _get_media_attr(self, attr: str) -> Any:
        """Read a media attribute from the first MediaFile, or from the pending buffer."""
        if self.media_files:
            return getattr(self.media_files[0], attr)
        pending = getattr(self, "_pending_media_attrs", None)
        if pending:
            return pending.get(attr)
        return None

    def _get_playback_attr(self, attr: str, default: Any) -> Any:
        if self.playback_state:
            return getattr(self.playback_state, attr)
        pending_pb = getattr(self, "_pending_playback_attrs", None)
        if pending_pb:
            return pending_pb.get(attr, default)
        return default

    def _set_playback_attr(self, attr: str, value: Any) -> None:
        if self.playback_state:
            setattr(self.playback_state, attr, value)
        else:
            if (
                not hasattr(self, "_pending_playback_attrs")
                or self._pending_playback_attrs is None
            ):
                self._pending_playback_attrs = {}
            self._pending_playback_attrs[attr] = value

    @property
    def path(self) -> str | None:
        if self.default_path:
            return self.default_path
        if self.media_files:
            return self.media_files[0].path
        return None

    @path.setter
    def path(self, value: str | None) -> None:
        if value == self.path:
            return
        self.default_path = value
        if value:
            exists = False
            for mf in self.media_files:
                if mf.path == value:
                    exists = True
                    self._flush_pending_to(mf)
                    break
            if not exists:
                mf = MediaFile(path=value)
                self._flush_pending_to(mf)
                self.media_files.append(mf)
        else:
            self.media_files.clear()

    @property
    def watched(self) -> bool:
        return self._get_playback_attr("watched", False)

    @watched.setter
    def watched(self, value: bool) -> None:
        self._ensure_playback_state()
        self._set_playback_attr("watched", value)

    @property
    def last_played_position(self) -> int:
        return self._get_playback_attr("last_played_position", 0)

    @last_played_position.setter
    def last_played_position(self, value: int) -> None:
        self._ensure_playback_state()
        self._set_playback_attr("last_played_position", value)

    @property
    def last_played_at(self) -> int:
        return self._get_playback_attr("last_played_at", 0)

    @last_played_at.setter
    def last_played_at(self, value: int) -> None:
        self._ensure_playback_state()
        self._set_playback_attr("last_played_at", value)

    @property
    def resolution(self) -> str | None:
        return self._get_media_attr("resolution")

    @resolution.setter
    def resolution(self, value: str | None) -> None:
        self._set_media_attr("resolution", value)

    @property
    def video_codec(self) -> str | None:
        return self._get_media_attr("video_codec")

    @video_codec.setter
    def video_codec(self, value: str | None) -> None:
        self._set_media_attr("video_codec", value)

    @property
    def audio_tracks(self) -> str | None:
        return self._get_media_attr("audio_tracks")

    @audio_tracks.setter
    def audio_tracks(self, value: str | None) -> None:
        self._set_media_attr("audio_tracks", value)

    @property
    def subtitle_tracks(self) -> str | None:
        return self._get_media_attr("subtitle_tracks")

    @subtitle_tracks.setter
    def subtitle_tracks(self, value: str | None) -> None:
        self._set_media_attr("subtitle_tracks", value)

    @property
    def bit_rate(self) -> int | None:
        return self._get_media_attr("bit_rate")

    @bit_rate.setter
    def bit_rate(self, value: int | None) -> None:
        self._set_media_attr("bit_rate", value)

    @property
    def file_runtime(self) -> int | None:
        return self._get_media_attr("runtime")

    @file_runtime.setter
    def file_runtime(self, value: int | None) -> None:
        self._set_media_attr("runtime", value)


class Episode(CompatibilityMixin, Base):
    """Database model representing a single television show episode, including technical video characteristics and watch status."""

    __tablename__ = "episodes"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    season_id: Mapped[str | None] = mapped_column(
        UUIDBLOB, ForeignKey("seasons.id", ondelete="CASCADE")
    )
    name: Mapped[str | None] = mapped_column(String)
    jellyfin_id: Mapped[str | None] = mapped_column(String)
    tmdb_episode_identifier: Mapped[str | None] = mapped_column(String)
    tmdb_name: Mapped[str | None] = mapped_column(String)
    tmdb_number: Mapped[int | None] = mapped_column(Integer)
    date_added: Mapped[int | None] = mapped_column(Integer, default=0)
    air_date: Mapped[str | None] = mapped_column(String)
    runtime: Mapped[int | None] = mapped_column(Integer)
    myanimelist_anime_id: Mapped[int | None] = mapped_column(Integer)
    myanimelist_episode_number: Mapped[int | None] = mapped_column(Integer)
    default_path: Mapped[str | None] = mapped_column(String)
    series_name: Mapped[str | None] = mapped_column(String)
    season_name: Mapped[str | None] = mapped_column(String)

    season: Mapped[Season | None] = relationship("Season", back_populates="episodes")
    media_files: Mapped[list[MediaFile]] = relationship(
        "MediaFile",
        secondary="metadata_file_mappings",
        back_populates="episodes",
        passive_deletes=True,
        overlaps="media_files,episodes,movies,file_mappings",
    )
    playback_state: Mapped[PlaybackState | None] = relationship(
        "PlaybackState",
        back_populates="episode",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="episode",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.episode_id",
    )
    file_mappings: Mapped[list[MetadataFileMapping]] = relationship(
        "MetadataFileMapping",
        back_populates="episode",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="media_files",
    )

    __table_args__ = (
        UniqueConstraint("season_id", "name", name="uq_episodes_season_id_name"),
        Index("idx_episodes_jellyfin_id", "jellyfin_id"),
        Index("idx_episodes_season_id", "season_id"),
    )


class Movie(CompatibilityMixin, Base):
    """Database model representing a movie, including technical properties and watch status."""

    __tablename__ = "movies"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    library_name: Mapped[str | None] = mapped_column(String)
    name: Mapped[str | None] = mapped_column(String)
    jellyfin_id: Mapped[str | None] = mapped_column(String)
    tmdb_identifier: Mapped[str | None] = mapped_column(String)
    poster_path: Mapped[str | None] = mapped_column(String)
    overview: Mapped[str | None] = mapped_column(String)
    tmdb_name: Mapped[str | None] = mapped_column(String)
    locked_metadata: Mapped[bool | None] = mapped_column(Boolean, default=False)
    date_added: Mapped[int | None] = mapped_column(Integer, default=0)
    myanimelist_anime_id: Mapped[int | None] = mapped_column(Integer)
    runtime: Mapped[int | None] = mapped_column(Integer)
    rating: Mapped[str | None] = mapped_column(String)
    genre: Mapped[str | None] = mapped_column(String)
    year: Mapped[int | None] = mapped_column(Integer)
    collection_identifier: Mapped[int | None] = mapped_column(Integer)
    collection_name: Mapped[str | None] = mapped_column(String)
    imdb_identifier: Mapped[str | None] = mapped_column(String)
    origin_country: Mapped[str | None] = mapped_column(String)
    status: Mapped[str | None] = mapped_column(String)
    budget: Mapped[int | None] = mapped_column(Integer)
    revenue: Mapped[int | None] = mapped_column(Integer)
    content_rating: Mapped[str | None] = mapped_column(String)
    recommendations_json: Mapped[str | None] = mapped_column(String)
    similar_movies_json: Mapped[str | None] = mapped_column(String)
    default_path: Mapped[str | None] = mapped_column(String)

    media_files: Mapped[list[MediaFile]] = relationship(
        "MediaFile",
        secondary="metadata_file_mappings",
        back_populates="movies",
        passive_deletes=True,
        overlaps="media_files,episodes,movies,file_mappings",
    )
    playback_state: Mapped[PlaybackState | None] = relationship(
        "PlaybackState",
        back_populates="movie",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="movie",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.movie_id",
    )
    images: Mapped[list[MediaImage]] = relationship(
        "MediaImage",
        back_populates="movie",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaImage.movie_id",
    )
    file_mappings: Mapped[list[MetadataFileMapping]] = relationship(
        "MetadataFileMapping",
        back_populates="movie",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="media_files",
    )

    libraries: Mapped[list[MovieLibrary]] = relationship(
        "MovieLibrary",
        back_populates="movie",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    custom_collection_items: Mapped[list[CustomCollectionItem]] = relationship(
        "CustomCollectionItem",
        back_populates="movie",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("idx_movies_jellyfin_id", "jellyfin_id"),
        Index("ix_movies_tmdb_identifier", "tmdb_identifier"),
        Index("ix_movies_name", "name"),
    )


class MediaFile(Base):
    """Database model representing a physical media file mapped to an episode or movie."""

    __tablename__ = "media_files"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    path: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    video_type: Mapped[str | None] = mapped_column(String)
    video_codec: Mapped[str | None] = mapped_column(String)
    resolution: Mapped[str | None] = mapped_column(String)
    bit_rate: Mapped[int | None] = mapped_column(Integer)
    audio_tracks: Mapped[str | None] = mapped_column(String)
    subtitle_tracks: Mapped[str | None] = mapped_column(String)
    runtime: Mapped[int | None] = mapped_column(Integer)

    episodes: Mapped[list[Episode]] = relationship(
        "Episode",
        secondary="metadata_file_mappings",
        back_populates="media_files",
        passive_deletes=True,
        overlaps="media_files,episodes,movies,file_mappings",
    )
    movies: Mapped[list[Movie]] = relationship(
        "Movie",
        secondary="metadata_file_mappings",
        back_populates="media_files",
        passive_deletes=True,
        overlaps="media_files,episodes,movies,file_mappings",
    )
    file_mappings: Mapped[list[MetadataFileMapping]] = relationship(
        "MetadataFileMapping",
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="episodes,movies",
    )
    # playback_state relationship removed, as playback state is now coupled to creative metadata.


class MetadataFileMapping(Base):
    """Many-to-many relationship mapping table between MediaFile and Episode or Movie."""

    __tablename__ = "metadata_file_mappings"
    __mapper_args__ = {"confirm_deleted_rows": False}  # noqa: RUF012

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    media_file_id: Mapped[str] = mapped_column(
        UUIDBLOB, ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False
    )
    episode_id: Mapped[str | None] = mapped_column(
        UUIDBLOB, ForeignKey("episodes.id", ondelete="CASCADE"), nullable=True
    )
    movie_id: Mapped[str | None] = mapped_column(
        UUIDBLOB, ForeignKey("movies.id", ondelete="CASCADE"), nullable=True
    )
    file_path: Mapped[str | None] = mapped_column(String)
    series_name: Mapped[str | None] = mapped_column(String)
    season_name: Mapped[str | None] = mapped_column(String)
    episode_name: Mapped[str | None] = mapped_column(String)
    movie_name: Mapped[str | None] = mapped_column(String)

    episode: Mapped[Episode | None] = relationship(
        "Episode",
        back_populates="file_mappings",
        overlaps="media_files,episodes",
    )
    movie: Mapped[Movie | None] = relationship(
        "Movie",
        back_populates="file_mappings",
        overlaps="media_files,movies",
    )
    media_file: Mapped[MediaFile] = relationship(
        "MediaFile",
        back_populates="file_mappings",
        overlaps="media_files,episodes,movies",
    )

    __table_args__ = (
        UniqueConstraint(
            "media_file_id", "episode_id", "movie_id", name="uq_metadata_file_mappings"
        ),
        Index("idx_metadata_file_mappings_episode", "episode_id", "media_file_id"),
        Index("idx_metadata_file_mappings_movie", "movie_id", "media_file_id"),
    )


class SeriesLibrary(Base):
    """Junction table mapping a television series to the libraries that contain its media files."""

    __tablename__ = "series_libraries"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    series_id: Mapped[str] = mapped_column(
        UUIDBLOB,
        ForeignKey("series.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    library_name: Mapped[str] = mapped_column(String, nullable=False, index=True)

    series: Mapped[Series] = relationship("Series", back_populates="libraries")

    __table_args__ = (
        UniqueConstraint(
            "series_id",
            "library_name",
            name="uq_series_libraries_series_id_library_name",
        ),
    )


class MovieLibrary(Base):
    """Junction table mapping a movie to the libraries that contain its media files."""

    __tablename__ = "movie_libraries"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    movie_id: Mapped[str] = mapped_column(
        UUIDBLOB,
        ForeignKey("movies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    library_name: Mapped[str] = mapped_column(String, nullable=False, index=True)

    movie: Mapped[Movie] = relationship("Movie", back_populates="libraries")

    __table_args__ = (
        UniqueConstraint(
            "movie_id", "library_name", name="uq_movie_libraries_movie_id_library_name"
        ),
    )


class PlaybackState(Base):
    """Tracks playback/watch state for an episode or movie metadata record."""

    __tablename__ = "playback_states"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    episode_id: Mapped[str | None] = mapped_column(
        UUIDBLOB,
        ForeignKey("episodes.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
    )
    movie_id: Mapped[str | None] = mapped_column(
        UUIDBLOB,
        ForeignKey("movies.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
    )
    watched: Mapped[bool] = mapped_column(Boolean, default=False)
    last_played_position: Mapped[int] = mapped_column(Integer, default=0)
    last_played_at: Mapped[int] = mapped_column(Integer, default=0)
    series_name: Mapped[str | None] = mapped_column(String)
    season_name: Mapped[str | None] = mapped_column(String)
    episode_name: Mapped[str | None] = mapped_column(String)
    movie_name: Mapped[str | None] = mapped_column(String)

    episode: Mapped[Episode | None] = relationship(
        "Episode", back_populates="playback_state"
    )
    movie: Mapped[Movie | None] = relationship("Movie", back_populates="playback_state")


class SmartRowCache(Base):
    """Caches pre-computed smart row results for fast combined view rendering.

    Each row represents one item in one smart row configuration.
    The config_hash uniquely identifies a specific (libraries, sort_by, filter_mode)
    combination. Items are ordered by sort_order within each config_hash group.

    Foreign keys to ``series`` and ``movies`` provide live display data (name,
    poster_path, library_name), while computed aggregation fields (watched_count,
    date_added, etc.) avoid expensive recalculations on every render.
    """

    __tablename__ = "smart_row_cache"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    config_hash: Mapped[str] = mapped_column(String, nullable=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    item_type: Mapped[str] = mapped_column(
        String, nullable=False
    )  # "series", "season", "movie"

    series_id: Mapped[str | None] = mapped_column(
        UUIDBLOB,
        ForeignKey("series.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    movie_id: Mapped[str | None] = mapped_column(
        UUIDBLOB,
        ForeignKey("movies.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    season_name: Mapped[str | None] = mapped_column(String)
    date_added: Mapped[int] = mapped_column(Integer, default=0)
    air_date: Mapped[str | None] = mapped_column(String)
    watched_count: Mapped[int] = mapped_column(Integer, default=0)
    total_count: Mapped[int] = mapped_column(Integer, default=1)
    last_played_at: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[int] = mapped_column(Integer, default=0)

    series: Mapped[Series | None] = relationship(
        "Series",
        lazy="joined",
        foreign_keys=[series_id],
    )
    movie: Mapped[Movie | None] = relationship(
        "Movie",
        lazy="joined",
        foreign_keys=[movie_id],
    )

    __table_args__ = (Index("idx_smart_row_cache_config", "config_hash", "sort_order"),)


class ScannedDirectory(Base):
    """Stores the last scanned directory mtimes to minimize unnecessary scans."""

    __tablename__ = "scanned_directories"

    path: Mapped[str] = mapped_column(String, primary_key=True)
    last_scanned_mtime: Mapped[float] = mapped_column(Float, nullable=False)


class WatchSyncOutbox(Base):
    """Persistent outbox queue for outbound remote scan-agent watch-state updates."""

    __tablename__ = "watch_sync_outbox"
    __table_args__ = (
        UniqueConstraint(
            "agent_url",
            "remote_path",
            name="uq_watch_sync_outbox_agent_path",
        ),
        Index("ix_watch_sync_outbox_due", "agent_url", "next_retry_at"),
    )

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    agent_url: Mapped[str] = mapped_column(String, nullable=False, index=True)
    media_type: Mapped[str] = mapped_column(String, nullable=False, default="episode")
    remote_path: Mapped[str] = mapped_column(String, nullable=False)
    local_path: Mapped[str | None] = mapped_column(String, nullable=True)
    event: Mapped[str] = mapped_column(String, nullable=False)
    watched: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    position_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)


@event.listens_for(Season, "before_insert")
@event.listens_for(Season, "before_update")
def receive_before_insert_update_season(
    mapper: Any, connection: Any, target: Season
) -> None:
    from sqlalchemy.orm import object_session

    session = object_session(target)
    if not session:
        return
    if target.series_id:
        series = session.get(Series, target.series_id)
        if series:
            target.series_name = series.name


@event.listens_for(Episode, "before_insert")
@event.listens_for(Episode, "before_update")
def receive_before_insert_update_episode(
    mapper: Any, connection: Any, target: Episode
) -> None:
    from sqlalchemy.orm import object_session

    session = object_session(target)
    if not session:
        return
    if target.season_id:
        season = session.get(Season, target.season_id)
        if season:
            target.season_name = season.name
            if season.series_id:
                series = session.get(Series, season.series_id)
                if series:
                    target.series_name = series.name


@event.listens_for(PlaybackState, "before_insert")
@event.listens_for(PlaybackState, "before_update")
def receive_before_insert_update_playback_state(
    mapper: Any, connection: Any, target: PlaybackState
) -> None:
    from sqlalchemy.orm import object_session

    session = object_session(target)
    if not session:
        return
    if target.episode_id:
        episode = session.get(Episode, target.episode_id)
        if episode:
            target.episode_name = episode.name
            if episode.season_id:
                season = session.get(Season, episode.season_id)
                if season:
                    target.season_name = season.name
                    if season.series_id:
                        series = session.get(Series, season.series_id)
                        if series:
                            target.series_name = series.name
    elif target.movie_id:
        movie = session.get(Movie, target.movie_id)
        if movie:
            target.movie_name = movie.name


@event.listens_for(MetadataFileMapping, "before_insert")
@event.listens_for(MetadataFileMapping, "before_update")
def receive_before_insert_update_file_mapping(
    mapper: Any, connection: Any, target: MetadataFileMapping
) -> None:
    from sqlalchemy.orm import object_session

    session = object_session(target)
    if not session:
        return
    if target.media_file_id:
        media_file = session.get(MediaFile, target.media_file_id)
        if media_file:
            target.file_path = media_file.path
    if target.episode_id:
        episode = session.get(Episode, target.episode_id)
        if episode:
            target.episode_name = episode.name
            if episode.season_id:
                season = session.get(Season, episode.season_id)
                if season:
                    target.season_name = season.name
                    if season.series_id:
                        series = session.get(Series, season.series_id)
                        if series:
                            target.series_name = series.name
    elif target.movie_id:
        movie = session.get(Movie, target.movie_id)
        if movie:
            target.movie_name = movie.name


class CustomCollection(Base):
    """User-defined movie collection supporting many-to-many membership."""

    __tablename__ = "custom_collections"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    overview: Mapped[str | None] = mapped_column(String, nullable=True)
    poster_path: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    items: Mapped[list[CustomCollectionItem]] = relationship(
        "CustomCollectionItem",
        back_populates="collection",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CustomCollectionItem(Base):
    """Junction entry linking a :class:`CustomCollection` to a :class:`Movie`."""

    __tablename__ = "custom_collection_items"

    id: Mapped[str] = mapped_column(UUIDBLOB, primary_key=True, default=_new_uuid_str)
    collection_id: Mapped[str] = mapped_column(
        UUIDBLOB,
        ForeignKey("custom_collections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    movie_id: Mapped[str] = mapped_column(
        UUIDBLOB,
        ForeignKey("movies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    collection: Mapped[CustomCollection] = relationship(
        "CustomCollection", back_populates="items"
    )
    movie: Mapped[Movie] = relationship(
        "Movie", back_populates="custom_collection_items"
    )

    __table_args__ = (
        UniqueConstraint("collection_id", "movie_id", name="uq_custom_collection_item"),
    )
