"""SQLAlchemy 2.0 ORM models for the scan agent database.

Schema follows ``agent/docs/ARCHITECTURE.md`` section 4.3. Two additions:

- ``SchemaVersion`` — single-row schema version marker (MVP migration
  discipline, no Alembic yet).
- ``ScannedDirectory`` — mirrors the desktop table of the same name. The
  reused scanner's pass 1/pass 2 call ``lan_streamer.db.get_directory_mtime``
  / ``save_directory_mtime`` unguarded; those helpers query this table
  through the desktop session (bound to our ``database_path``), so the table
  must exist in the agent schema or every season scan raises and is skipped.
"""

from __future__ import annotations

import time

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    and_,  # noqa: F401  (resolved from this namespace by relationship string)
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    foreign,  # noqa: F401  (resolved from this namespace by relationship string)
    mapped_column,
    relationship,
)

SCHEMA_VERSION = 2


class Base(DeclarativeBase):
    """Declarative base for all agent ORM models."""


class Library(Base):
    """A media library root: either TV series or movies."""

    __tablename__ = "libraries"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    media_type: Mapped[str] = mapped_column(
        String, nullable=False
    )  # "tv" | "anime" | "movie"
    root_path: Mapped[str] = mapped_column(String, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    series: Mapped[list[Series]] = relationship(
        back_populates="library", cascade="all, delete-orphan", passive_deletes=True
    )
    movies: Mapped[list[Movie]] = relationship(
        back_populates="library", cascade="all, delete-orphan", passive_deletes=True
    )


# MediaSource is the preferred conceptual model alias for Library
MediaSource = Library


class Series(Base):
    """A television series belonging to a library."""

    __tablename__ = "series"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    library_id: Mapped[int] = mapped_column(
        ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False, index=True
    )
    folder_name: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str | None] = mapped_column(String)
    overview: Mapped[str | None] = mapped_column(String)
    poster_path: Mapped[str | None] = mapped_column(String)
    backdrop_path: Mapped[str | None] = mapped_column(String)
    tmdb_identifier: Mapped[str | None] = mapped_column(String)
    year: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str | None] = mapped_column(String)
    air_date_first: Mapped[str | None] = mapped_column(String)
    air_date_last: Mapped[str | None] = mapped_column(String)
    locked_metadata: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    last_modified: Mapped[float | None] = mapped_column(Float)
    date_added: Mapped[float | None] = mapped_column(Float)
    watched_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    path: Mapped[str | None] = mapped_column(String)

    library: Mapped[Library] = relationship(back_populates="series")
    seasons: Mapped[list[Season]] = relationship(
        back_populates="series",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Season.season_number",
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="series",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.series_id",
        order_by="MediaCast.sort_order",
    )

    __table_args__ = (
        UniqueConstraint("library_id", "folder_name", name="uq_series_library_folder"),
    )


class Season(Base):
    """A season of a series."""

    __tablename__ = "seasons"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    season_number: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str | None] = mapped_column(String)
    overview: Mapped[str | None] = mapped_column(String)
    poster_path: Mapped[str | None] = mapped_column(String)
    tmdb_identifier: Mapped[str | None] = mapped_column(String)
    myanimelist_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    air_date: Mapped[str | None] = mapped_column(String)
    watched_episode_count: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    episode_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    series: Mapped[Series] = relationship(back_populates="seasons")
    episodes: Mapped[list[Episode]] = relationship(
        back_populates="season",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Episode.episode_number",
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="season",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.season_id",
        order_by="MediaCast.sort_order",
    )

    __table_args__ = (
        UniqueConstraint("series_id", "season_number", name="uq_seasons_series_number"),
    )


class Episode(Base):
    """A single episode of a season."""

    __tablename__ = "episodes"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(
        ForeignKey("seasons.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_number: Mapped[int | None] = mapped_column(Integer)
    tmdb_number: Mapped[int | None] = mapped_column(Integer)
    tmdb_episode_identifier: Mapped[str | None] = mapped_column(String, nullable=True)
    myanimelist_anime_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    myanimelist_episode_number: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    jellyfin_id: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str | None] = mapped_column(String)
    overview: Mapped[str | None] = mapped_column(String)
    path: Mapped[str | None] = mapped_column(String)
    runtime_seconds: Mapped[int | None] = mapped_column(Integer)
    air_date: Mapped[str | None] = mapped_column(String)
    is_missing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    watched: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_played_at: Mapped[float | None] = mapped_column(Float)
    resume_position_seconds: Mapped[float | None] = mapped_column(Float)

    season: Mapped[Season] = relationship(back_populates="episodes")
    media_files: Mapped[list[MediaFile]] = relationship(
        "MediaFile",
        primaryjoin=(
            "and_(MediaFile.media_id == foreign(Episode.id), "
            "MediaFile.media_type == 'episode')"
        ),
        viewonly=True,
        uselist=True,
        order_by="MediaFile.path",
    )
    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="episode",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="MediaCast.episode_id",
        order_by="MediaCast.sort_order",
    )

    __table_args__ = (
        UniqueConstraint(
            "season_id", "episode_number", name="uq_episodes_season_number"
        ),
    )


class Movie(Base):
    """A movie belonging to a library."""

    __tablename__ = "movies"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    library_id: Mapped[int] = mapped_column(
        ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False, index=True
    )
    folder_name: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str | None] = mapped_column(String)
    overview: Mapped[str | None] = mapped_column(String)
    poster_path: Mapped[str | None] = mapped_column(String)
    backdrop_path: Mapped[str | None] = mapped_column(String)
    tmdb_identifier: Mapped[str | None] = mapped_column(String)
    myanimelist_anime_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    jellyfin_id: Mapped[str | None] = mapped_column(String, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer)
    rating: Mapped[str | None] = mapped_column(String, nullable=True)
    genre: Mapped[str | None] = mapped_column(String, nullable=True)
    collection_identifier: Mapped[int | None] = mapped_column(Integer, nullable=True)
    collection_name: Mapped[str | None] = mapped_column(String, nullable=True)
    imdb_identifier: Mapped[str | None] = mapped_column(String, nullable=True)
    origin_country: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str | None] = mapped_column(String, nullable=True)
    budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revenue: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_rating: Mapped[str | None] = mapped_column(String, nullable=True)
    recommendations_json: Mapped[str | None] = mapped_column(String, nullable=True)
    similar_movies_json: Mapped[str | None] = mapped_column(String, nullable=True)
    runtime_seconds: Mapped[int | None] = mapped_column(Integer)
    path: Mapped[str | None] = mapped_column(String)
    locked_metadata: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    last_modified: Mapped[float | None] = mapped_column(Float)
    date_added: Mapped[float | None] = mapped_column(Float)
    watched: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_played_at: Mapped[float | None] = mapped_column(Float)
    resume_position_seconds: Mapped[float | None] = mapped_column(Float)

    library: Mapped[Library] = relationship(back_populates="movies")
    media_files: Mapped[list[MediaFile]] = relationship(
        "MediaFile",
        primaryjoin=(
            "and_(MediaFile.media_id == foreign(Movie.id), "
            "MediaFile.media_type == 'movie')"
        ),
        viewonly=True,
        uselist=True,
        order_by="MediaFile.path",
    )
    custom_collection_items: Mapped[list[CustomCollectionItem]] = relationship(
        "CustomCollectionItem",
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
        order_by="MediaCast.sort_order",
    )

    __table_args__ = (
        UniqueConstraint("library_id", "folder_name", name="uq_movies_library_folder"),
    )


class MediaFile(Base):
    """One physical video file (one version) for an episode or movie.

    Polymorphic ownership: ``media_type`` is ``"episode"`` or ``"movie"`` and
    ``media_id`` references the owning row's primary key. No database foreign
    key is possible for a polymorphic reference; the repository manages
    lifecycle explicitly.
    """

    __tablename__ = "media_files"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String, nullable=False, index=True)
    media_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    path: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    codec: Mapped[str | None] = mapped_column(String)
    resolution: Mapped[str | None] = mapped_column(String)
    container: Mapped[str | None] = mapped_column(String)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Subtitle(Base):
    """A subtitle file attached to an episode or movie."""

    __tablename__ = "subtitles"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String, nullable=False, index=True)
    media_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    path: Mapped[str] = mapped_column(String, nullable=False)
    language: Mapped[str | None] = mapped_column(String)
    forced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider: Mapped[str | None] = mapped_column(String)
    downloaded_at: Mapped[float | None] = mapped_column(Float)


class ScanJob(Base):
    """A scan job record: pending, running, cancelled, done, or error."""

    __tablename__ = "scan_jobs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    library_id: Mapped[int | None] = mapped_column(
        ForeignKey("libraries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    pass_number: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    started_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
    finished_at: Mapped[float | None] = mapped_column(Float)
    stats_json: Mapped[str | None] = mapped_column(String)
    error_text: Mapped[str | None] = mapped_column(String)


class WatchEvent(Base):
    """A playback watch event posted by a desktop client."""

    __tablename__ = "watch_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String, nullable=False, index=True)
    media_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    event: Mapped[str] = mapped_column(String, nullable=False)  # play|stop|complete
    position_seconds: Mapped[float | None] = mapped_column(Float)
    client_id: Mapped[str | None] = mapped_column(String)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)


class SchemaVersion(Base):
    """Single-row schema version marker (id is always 1)."""

    __tablename__ = "schema_version"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)


class ScannedDirectory(Base):
    """Last-scanned mtime per directory, consumed by the reused scanner."""

    __tablename__ = "scanned_directories"

    path: Mapped[str] = mapped_column(String, primary_key=True)
    last_scanned_mtime: Mapped[float] = mapped_column(Float, nullable=False)


class CustomCollection(Base):
    """User-defined movie collection supporting many-to-many membership."""

    __tablename__ = "custom_collections"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    overview: Mapped[str | None] = mapped_column(String, nullable=True)
    poster_path: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)

    items: Mapped[list[CustomCollectionItem]] = relationship(
        "CustomCollectionItem",
        back_populates="collection",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CustomCollectionItem(Base):
    """Junction entry linking a :class:`CustomCollection` to a :class:`Movie`."""

    __tablename__ = "custom_collection_items"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    collection_id: Mapped[int] = mapped_column(
        ForeignKey("custom_collections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    movie_id: Mapped[int] = mapped_column(
        ForeignKey("movies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    collection: Mapped[CustomCollection] = relationship(
        "CustomCollection", back_populates="items"
    )
    movie: Mapped[Movie] = relationship(
        "Movie", back_populates="custom_collection_items"
    )

    __table_args__ = (
        UniqueConstraint(
            "collection_id", "movie_id", name="uq_agent_custom_collection_item"
        ),
    )


class Person(Base):
    """Person record (actor, director, crew member) in the agent database."""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tmdb_identifier: Mapped[int | None] = mapped_column(
        Integer, unique=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    profile_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    biography: Mapped[str | None] = mapped_column(String, nullable=True)
    birth_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    death_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    place_of_birth: Mapped[str | None] = mapped_column(String(255), nullable=True)
    also_known_as: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)

    media_cast: Mapped[list[MediaCast]] = relationship(
        "MediaCast",
        back_populates="person",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("idx_agent_people_tmdb_identifier", "tmdb_identifier"),
        Index("idx_agent_people_name", "name"),
    )


class MediaCast(Base):
    """Cast/crew assignment linking a :class:`Person` to a series, season, episode, or movie."""

    __tablename__ = "media_cast"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    series_id: Mapped[int | None] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    season_id: Mapped[int | None] = mapped_column(
        ForeignKey("seasons.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    movie_id: Mapped[int | None] = mapped_column(
        ForeignKey("movies.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    character: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job: Mapped[str | None] = mapped_column(String(255), nullable=True)
    department: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tmdb_credit_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    person: Mapped[Person] = relationship("Person", back_populates="media_cast")
    series: Mapped[Series | None] = relationship(
        "Series", back_populates="media_cast", foreign_keys=[series_id]
    )
    season: Mapped[Season | None] = relationship(
        "Season", back_populates="media_cast", foreign_keys=[season_id]
    )
    episode: Mapped[Episode | None] = relationship(
        "Episode", back_populates="media_cast", foreign_keys=[episode_id]
    )
    movie: Mapped[Movie | None] = relationship(
        "Movie", back_populates="media_cast", foreign_keys=[movie_id]
    )

    __table_args__ = (
        UniqueConstraint(
            "person_id",
            "series_id",
            "role",
            "tmdb_credit_id",
            name="uq_agent_media_cast_person_series",
        ),
        UniqueConstraint(
            "person_id",
            "movie_id",
            "role",
            "tmdb_credit_id",
            name="uq_agent_media_cast_person_movie",
        ),
    )
