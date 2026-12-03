"""SQLAlchemy engine and session management for the agent database."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from scan_agent.db.models import SCHEMA_VERSION, Base, SchemaVersion

if TYPE_CHECKING:
    from collections.abc import Generator

    from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

_session_factories: dict[int, sessionmaker[Session]] = {}


def create_engine_for_database(database_path: str | Path) -> Engine:
    """Create a SQLite engine for *database_path* with WAL pragmas.

    The parent directory is created when missing.
    """
    path = Path(database_path).expanduser().absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA synchronous = NORMAL")
        cursor.execute("PRAGMA busy_timeout = 5000")
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()

    logger.info("Created SQLite engine for %s", path)
    return engine


def get_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a cached sessionmaker bound to *engine*."""
    factory = _session_factories.get(id(engine))
    if factory is None:
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        _session_factories[id(engine)] = factory
    return factory


@contextmanager
def get_session(engine: Engine) -> Generator[Session]:
    """Yield a :class:`Session` bound to *engine*, committing on success.

    Rolls back and re-raises on any exception; always closes the session.
    """
    session = get_session_factory(engine)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _migrate_columns_if_missing(engine: Engine) -> None:
    """Ensure newly introduced columns exist in SQLite database tables."""
    try:
        with engine.begin() as connection_instance:
            cursor_seasons = connection_instance.exec_driver_sql(
                "PRAGMA table_info(seasons)"
            )
            existing_seasons_columns = {row[1] for row in cursor_seasons.fetchall()}
            if (
                existing_seasons_columns
                and "myanimelist_id" not in existing_seasons_columns
            ):
                connection_instance.exec_driver_sql(
                    "ALTER TABLE seasons ADD COLUMN myanimelist_id INTEGER"
                )
                logger.info("Migrated seasons table: added myanimelist_id column")

            cursor_episodes = connection_instance.exec_driver_sql(
                "PRAGMA table_info(episodes)"
            )
            existing_episodes_columns = {row[1] for row in cursor_episodes.fetchall()}
            if existing_episodes_columns:
                if "tmdb_episode_identifier" not in existing_episodes_columns:
                    connection_instance.exec_driver_sql(
                        "ALTER TABLE episodes ADD COLUMN tmdb_episode_identifier VARCHAR"
                    )
                    logger.info(
                        "Migrated episodes table: added tmdb_episode_identifier column"
                    )
                if "myanimelist_anime_id" not in existing_episodes_columns:
                    connection_instance.exec_driver_sql(
                        "ALTER TABLE episodes ADD COLUMN myanimelist_anime_id INTEGER"
                    )
                    logger.info(
                        "Migrated episodes table: added myanimelist_anime_id column"
                    )
                if "myanimelist_episode_number" not in existing_episodes_columns:
                    connection_instance.exec_driver_sql(
                        "ALTER TABLE episodes ADD COLUMN myanimelist_episode_number INTEGER"
                    )
                    logger.info(
                        "Migrated episodes table: added myanimelist_episode_number column"
                    )
                if "jellyfin_id" not in existing_episodes_columns:
                    connection_instance.exec_driver_sql(
                        "ALTER TABLE episodes ADD COLUMN jellyfin_id VARCHAR"
                    )
                    logger.info("Migrated episodes table: added jellyfin_id column")

            cursor_movies = connection_instance.exec_driver_sql(
                "PRAGMA table_info(movies)"
            )
            existing_movies_columns = {row[1] for row in cursor_movies.fetchall()}
            if (
                existing_movies_columns
                and "myanimelist_anime_id" not in existing_movies_columns
            ):
                connection_instance.exec_driver_sql(
                    "ALTER TABLE movies ADD COLUMN myanimelist_anime_id INTEGER"
                )
                logger.info("Migrated movies table: added myanimelist_anime_id column")
            if existing_movies_columns and "jellyfin_id" not in existing_movies_columns:
                connection_instance.exec_driver_sql(
                    "ALTER TABLE movies ADD COLUMN jellyfin_id VARCHAR"
                )
                logger.info("Migrated movies table: added jellyfin_id column")
            if (
                existing_movies_columns
                and "collection_identifier" not in existing_movies_columns
            ):
                connection_instance.exec_driver_sql(
                    "ALTER TABLE movies ADD COLUMN collection_identifier INTEGER"
                )
                logger.info("Migrated movies table: added collection_identifier column")
            if (
                existing_movies_columns
                and "collection_name" not in existing_movies_columns
            ):
                connection_instance.exec_driver_sql(
                    "ALTER TABLE movies ADD COLUMN collection_name VARCHAR"
                )
                logger.info("Migrated movies table: added collection_name column")
            if existing_movies_columns and "rating" not in existing_movies_columns:
                connection_instance.exec_driver_sql(
                    "ALTER TABLE movies ADD COLUMN rating VARCHAR"
                )
                logger.info("Migrated movies table: added rating column")
            if existing_movies_columns and "genre" not in existing_movies_columns:
                connection_instance.exec_driver_sql(
                    "ALTER TABLE movies ADD COLUMN genre VARCHAR"
                )
                logger.info("Migrated movies table: added genre column")
            for column_name, column_type in (
                ("imdb_identifier", "VARCHAR"),
                ("origin_country", "VARCHAR"),
                ("status", "VARCHAR"),
                ("budget", "INTEGER"),
                ("revenue", "INTEGER"),
                ("content_rating", "VARCHAR"),
                ("recommendations_json", "VARCHAR"),
                ("similar_movies_json", "VARCHAR"),
            ):
                if (
                    existing_movies_columns
                    and column_name not in existing_movies_columns
                ):
                    connection_instance.exec_driver_sql(
                        f"ALTER TABLE movies ADD COLUMN {column_name} {column_type}"
                    )
                    logger.info("Migrated movies table: added %s column", column_name)
            if existing_movies_columns:
                connection_instance.exec_driver_sql(
                    "UPDATE movies "
                    "SET year = CAST(strftime('%Y', date_added, 'unixepoch') AS INTEGER) "
                    "WHERE (year IS NULL OR year = 0) "
                    "AND date_added IS NOT NULL AND date_added > 0"
                )
    except (SQLAlchemyError, OSError) as migration_error:
        logger.warning(
            "Failed executing column auto-migration on agent database: %s",
            migration_error,
        )


def init_database(engine: Engine) -> None:
    """Create all tables and ensure the schema version row exists.

    Idempotent: safe to call on every boot.
    """
    Base.metadata.create_all(engine)
    _migrate_columns_if_missing(engine)
    with get_session(engine) as session:
        version_row = session.get(SchemaVersion, 1)
        if version_row is None:
            session.add(SchemaVersion(id=1, version=SCHEMA_VERSION))
            logger.info(
                "Initialised agent database at schema version %d", SCHEMA_VERSION
            )
        elif version_row.version != SCHEMA_VERSION:
            version_row.version = SCHEMA_VERSION
            logger.info(
                "Updated agent database schema version to %d",
                SCHEMA_VERSION,
            )
