"""Read-only library, series, episode, movie, and scan-job queries."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, cast

from lan_streamer.core.media_rules import is_episode_unaired
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from scan_agent.db.models import (
    CustomCollectionItem,
    Episode,
    Library,
    MediaCast,
    MediaFile,
    Movie,
    ScanJob,
    Season,
    Series,
)
from scan_agent.db.repo_media_files import (
    _media_file_to_version,
    _season_name_from_number,
)
from scan_agent.db.repo_upsert import get_library
from scan_agent.db.serializers import (
    episode_to_dict,
    movie_to_dict,
    scan_job_to_dict,
    series_to_dict,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _is_episode_unaired(episode: Episode, today_iso: str | None = None) -> bool:
    """Return True when an episode has a future air date or is an undated placeholder."""
    return is_episode_unaired(
        episode.air_date,
        has_media_files=bool(episode.media_files),
        has_path=bool(episode.path),
        is_missing=bool(episode.is_missing),
        today_iso=today_iso,
    )


def _matches_series_watch_status(series: Series, watch_status: str) -> bool:
    """Return True when *series* satisfies the requested *watch_status* filter."""
    aired_episodes = [
        episode
        for season in series.seasons
        for episode in season.episodes
        if not _is_episode_unaired(episode)
    ]
    total_episodes = len(aired_episodes)
    watched_episodes = sum(1 for episode in aired_episodes if episode.watched)
    if watch_status == "watched":
        return total_episodes > 0 and watched_episodes >= total_episodes
    if watch_status == "in_progress":
        return 0 < watched_episodes < total_episodes
    if watch_status == "unwatched":
        return watched_episodes == 0
    return True


def list_series(
    connection: Session,
    library_identifier: str | int | None = None,
    library_type: str | None = None,
    query: str | None = None,
    sort: str | None = None,
    watch_status: str | None = None,
) -> list[dict[str, Any]]:
    """List series as plain dicts, optionally filtered and sorted.

    *sort* is one of ``"name"`` (default), ``"date_added"`` or ``"year"``.
    *watch_status* is one of ``"watched"``, ``"in_progress"``, or ``"unwatched"``.
    """
    statement = (
        select(Series)
        .options(selectinload(Series.seasons).selectinload(Season.episodes))
        .where(
            Series.seasons.any(
                Season.episodes.any(
                    or_(
                        and_(Episode.path.isnot(None), Episode.path != ""),
                        Episode.media_files.any(),
                    )
                )
            )
        )
    )
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        if library_type is not None and library.media_type != library_type:
            return []
        statement = statement.where(Series.library_id == library.id)
    elif library_type is not None:
        statement = statement.join(Series.library).where(
            Library.media_type == library_type
        )
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            or_(Series.name.ilike(pattern), Series.folder_name.ilike(pattern))
        )
    sort_column = {
        "name": Series.name,
        "date_added": Series.date_added,
        "year": Series.year,
    }.get(sort or "name", Series.name)
    statement = statement.order_by(sort_column)
    series_rows = connection.scalars(statement).all()
    if watch_status:
        series_rows = [
            series
            for series in series_rows
            if _matches_series_watch_status(series, watch_status)
        ]
    return [series_to_dict(series) for series in series_rows]


def get_series(connection: Session, series_identifier: int) -> dict[str, Any] | None:
    """Return a single series (with nested seasons/episodes) as a dict."""
    series = connection.scalars(
        select(Series)
        .where(Series.id == series_identifier)
        .options(
            selectinload(Series.seasons)
            .selectinload(Season.episodes)
            .selectinload(Episode.media_files)
        )
    ).first()
    return series_to_dict(series) if series is not None else None


def list_episodes(
    connection: Session,
    library_type: str | None = None,
    library_identifier: str | int | None = None,
    query: str | None = None,
    watched: bool | None = None,
    sort: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """List episodes, optionally filtered by library type, library ID, query, and watched state.

    Includes parent series, season, and library metadata.
    """
    statement = (
        select(Episode)
        .join(Episode.season)
        .join(Season.series)
        .join(Series.library)
        .options(
            joinedload(Episode.season)
            .joinedload(Season.series)
            .joinedload(Series.library),
            selectinload(Episode.media_files),
        )
    )
    if library_type is not None:
        statement = statement.where(Library.media_type == library_type)
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        statement = statement.where(Library.id == library.id)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            or_(
                Episode.name.ilike(pattern),
                Episode.path.ilike(pattern),
                Series.name.ilike(pattern),
                Series.folder_name.ilike(pattern),
            )
        )
    if watched is not None:
        statement = statement.where(Episode.watched == watched)

    if sort == "name_desc":
        statement = statement.order_by(
            Series.name.desc(),
            Season.season_number.desc(),
            Episode.episode_number.desc(),
        )
    elif sort in ("air_date_desc", "date_added_desc"):
        statement = statement.order_by(
            Episode.air_date.desc().nulls_last(),
            Series.name.asc(),
            Episode.episode_number.asc(),
        )
    else:
        statement = statement.order_by(
            Series.name.asc(),
            Season.season_number.asc(),
            Episode.episode_number.asc(),
        )

    statement = statement.limit(limit).offset(offset)
    episodes = connection.scalars(statement).all()

    results: list[dict[str, Any]] = []
    for episode in episodes:
        serialized_episode = episode_to_dict(episode)
        season = episode.season
        if season is not None:
            serialized_episode["season_number"] = season.season_number
            series = season.series
            if series is not None:
                serialized_episode["series_id"] = series.id
                serialized_episode["series_name"] = series.name or series.folder_name
                serialized_episode["poster_path"] = (
                    season.poster_path or series.poster_path
                )
                library = series.library
                if library is not None:
                    serialized_episode["library_id"] = library.id
                    serialized_episode["library_name"] = library.name
                    serialized_episode["library_type"] = library.media_type
        results.append(serialized_episode)
    return results


def list_movies(
    connection: Session,
    library_identifier: str | int | None = None,
    query: str | None = None,
    sort: str | None = None,
    watch_status: str | None = None,
) -> list[dict[str, Any]]:
    """List movies as plain dicts, optionally filtered and sorted."""
    statement = select(Movie)
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        statement = statement.where(Movie.library_id == library.id)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            or_(Movie.name.ilike(pattern), Movie.folder_name.ilike(pattern))
        )
    if watch_status == "watched":
        statement = statement.where(Movie.watched.is_(True))
    elif watch_status == "in_progress":
        statement = statement.where(
            and_(
                Movie.watched.is_(False),
                Movie.resume_position_seconds.isnot(None),
                Movie.resume_position_seconds > 0,
            )
        )
    elif watch_status == "unwatched":
        statement = statement.where(
            and_(
                Movie.watched.is_(False),
                or_(
                    Movie.resume_position_seconds.is_(None),
                    Movie.resume_position_seconds <= 0,
                ),
            )
        )
    sort_column = {
        "name": Movie.name,
        "date_added": Movie.date_added,
        "year": Movie.year,
    }.get(sort or "name", Movie.name)
    statement = statement.order_by(sort_column)
    movies = connection.scalars(statement).all()
    return [movie_to_dict(movie) for movie in movies]


def get_movie(connection: Session, movie_identifier: int) -> dict[str, Any] | None:
    """Return a single movie (with media files) as a dict."""
    movie = connection.scalars(
        select(Movie).where(Movie.id == movie_identifier)
    ).first()
    return movie_to_dict(movie) if movie is not None else None


def list_scan_jobs(
    connection: Session,
    library_identifier: str | int | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """List scan jobs newest-first as plain dicts."""
    statement = select(ScanJob).order_by(ScanJob.started_at.desc())
    if library_identifier is not None:
        library = get_library(connection, library_identifier)
        if library is None:
            return []
        statement = statement.where(ScanJob.library_id == library.id)
    if limit is not None:
        statement = statement.limit(limit)
    return [scan_job_to_dict(job) for job in connection.scalars(statement).all()]


def _serialize_media_cast(instance: Series | Movie) -> list[dict[str, Any]]:
    """Serialize loaded ``media_cast`` rows on a :class:`Series` or :class:`Movie`."""
    from sqlalchemy import inspect as sqlalchemy_inspect

    inspected_state = cast("Any", sqlalchemy_inspect(instance))
    if "media_cast" in inspected_state.unloaded:
        return []
    sorted_cast = sorted(
        instance.media_cast,
        key=lambda cast_row: (cast_row.sort_order or 0, cast_row.id),
    )
    serialized: list[dict[str, Any]] = []
    for cast_row in sorted_cast:
        person = cast_row.person
        if person is None:
            continue
        serialized.append(
            {
                "person_id": person.id,
                "tmdb_identifier": person.tmdb_identifier,
                "name": person.name,
                "profile_path": person.profile_path or "",
                "role": cast_row.role,
                "character": cast_row.character or "",
                "job": cast_row.job or "",
                "department": cast_row.department or "",
                "sort_order": cast_row.sort_order,
                "tmdb_credit_id": cast_row.tmdb_credit_id or "",
            }
        )
    return serialized


def _series_to_scanner_dict(series: Series) -> dict[str, Any]:
    """Convert a :class:`Series` row into the scanner's series dict shape."""
    seasons: dict[str, Any] = {}
    for season in series.seasons:
        season_name = season.name or _season_name_from_number(season.season_number)
        seasons[season_name] = {
            "metadata": {
                "jellyfin_id": None,
                "tmdb_identifier": season.tmdb_identifier,
                "poster_path": season.poster_path,
                "myanimelist_id": season.myanimelist_id,
                "season_directory_path": "",
                "last_scanned_mtime": None,
            },
            "episodes": [
                _episode_to_scanner_dict(episode) for episode in season.episodes
            ],
        }
    return {
        "id": series.id,
        "name": series.name or series.folder_name,
        "path": series.path,
        "metadata": {
            "id": series.id,
            "jellyfin_id": None,
            "tmdb_identifier": series.tmdb_identifier,
            "poster_path": series.poster_path,
            "backdrop_path": series.backdrop_path,
            "overview": series.overview,
            "tmdb_name": series.name,
            "locked_metadata": series.locked_metadata,
            "first_air_date": series.air_date_first,
            "tmdb_episode_group_id": None,
            "status": series.status,
            "year": series.year,
            "air_date_first": series.air_date_first,
            "air_date_last": series.air_date_last,
            "genre": None,
            "network": None,
            "rating": None,
            "runtime": None,
            "myanimelist_id": None,
            "date_added": series.date_added,
            "last_scanned_mtime": series.last_modified,
        },
        "seasons": seasons,
        "cast": _serialize_media_cast(series),
        "tmdb_identifier": series.tmdb_identifier,
        "jellyfin_id": None,
        "myanimelist_id": None,
    }


def _episode_to_scanner_dict(episode: Episode) -> dict[str, Any]:
    """Convert an :class:`Episode` row into the scanner's episode dict shape."""
    versions = [
        _media_file_to_version(media_file) for media_file in episode.media_files
    ]
    primary_path = episode.path or (versions[0]["path"] if versions else None)
    return {
        "name": episode.name,
        "overview": episode.overview,
        "path": primary_path,
        "episode_number": episode.episode_number,
        "jellyfin_id": episode.jellyfin_id,
        "tmdb_episode_identifier": episode.tmdb_episode_identifier,
        "tmdb_name": episode.name,
        "tmdb_number": episode.tmdb_number,
        "myanimelist_anime_id": episode.myanimelist_anime_id,
        "myanimelist_episode_number": episode.myanimelist_episode_number,
        "watched": episode.watched,
        "date_added": 0,
        "air_date": episode.air_date or "",
        "runtime": episode.runtime_seconds,
        "file_runtime": episode.runtime_seconds,
        "last_played_at": episode.last_played_at,
        "last_played_position": episode.resume_position_seconds,
        "video_codec": versions[0].get("video_codec") if versions else None,
        "resolution": versions[0].get("resolution") if versions else None,
        "audio_tracks": [],
        "subtitle_tracks": [],
        "bit_rate": None,
        "versions": versions,
        "default_path": episode.path or "",
    }


def _movie_to_scanner_dict(movie: Movie) -> dict[str, Any]:
    """Convert a :class:`Movie` row into the scanner's movie dict shape."""
    from sqlalchemy import inspect as sqlalchemy_inspect

    versions = [_media_file_to_version(media_file) for media_file in movie.media_files]
    custom_collections: list[dict[str, Any]] = []
    if "custom_collection_items" not in sqlalchemy_inspect(movie).unloaded:
        sorted_items = sorted(
            movie.custom_collection_items,
            key=lambda item: (item.sort_order or 0, item.id),
        )
        for item in sorted_items:
            if item.collection is not None:
                custom_collections.append(
                    {
                        "id": item.collection.id,
                        "name": item.collection.name,
                        "poster_path": item.collection.poster_path or "",
                        "sort_order": item.sort_order,
                    }
                )
    return {
        "id": movie.id,
        "name": movie.name or movie.folder_name,
        "path": movie.path or (versions[0]["path"] if versions else None),
        "jellyfin_id": movie.jellyfin_id,
        "tmdb_identifier": movie.tmdb_identifier,
        "poster_path": movie.poster_path,
        "overview": movie.overview,
        "tmdb_name": movie.name,
        "locked_metadata": movie.locked_metadata,
        "date_added": movie.date_added or 0,
        "myanimelist_anime_id": movie.myanimelist_anime_id,
        "runtime": movie.runtime_seconds,
        "file_runtime": movie.runtime_seconds,
        "rating": movie.rating or "",
        "genre": movie.genre or "",
        "year": movie.year,
        "collection_identifier": movie.collection_identifier,
        "collection_name": movie.collection_name or "",
        "imdb_identifier": movie.imdb_identifier or "",
        "origin_country": movie.origin_country or "",
        "status": movie.status or "",
        "budget": movie.budget or 0,
        "revenue": movie.revenue or 0,
        "content_rating": movie.content_rating or "",
        "recommendations": json.loads(movie.recommendations_json)
        if movie.recommendations_json
        else [],
        "similar_movies": json.loads(movie.similar_movies_json)
        if movie.similar_movies_json
        else [],
        "custom_collections": custom_collections,
        "cast": _serialize_media_cast(movie),
        "watched": movie.watched,
        "last_played_position": movie.resume_position_seconds,
        "last_played_at": movie.last_played_at,
        "video_codec": next(
            (v.get("video_codec") for v in versions if v.get("path") == movie.path),
            versions[0].get("video_codec") if versions else None,
        ),
        "resolution": next(
            (v.get("resolution") for v in versions if v.get("path") == movie.path),
            versions[0].get("resolution") if versions else None,
        ),
        "audio_tracks": [],
        "subtitle_tracks": [],
        "bit_rate": None,
        "versions": versions,
        "default_path": "",
    }


def load_library_dict(
    connection: Session,
    library_identifier: str | int,
) -> dict[str, Any]:
    """Load a library as the scanner's ``existing_library`` dictionary shape.

    Keys are series/movie folder names; values mirror the desktop
    ``orm_serialization`` dicts so the reused scanner can match existing
    records by path and preserve watched/version data across scans.
    """
    library = get_library(connection, library_identifier)
    if library is None:
        return {}
    if library.media_type == "movie":
        movies = connection.scalars(
            select(Movie)
            .where(Movie.library_id == library.id)
            .options(
                selectinload(Movie.media_files),
                selectinload(Movie.custom_collection_items).selectinload(
                    CustomCollectionItem.collection
                ),
                selectinload(Movie.media_cast).selectinload(MediaCast.person),
            )
        ).all()
        return {movie.folder_name: _movie_to_scanner_dict(movie) for movie in movies}
    series_rows = connection.scalars(
        select(Series)
        .where(Series.library_id == library.id)
        .options(
            selectinload(Series.seasons)
            .selectinload(Season.episodes)
            .selectinload(Episode.media_files),
            selectinload(Series.media_cast).selectinload(MediaCast.person),
        )
    ).all()
    from lan_streamer.scanner.core import merge_series_data

    exported_series: dict[str, Any] = {}
    for series in series_rows:
        series_dict = _series_to_scanner_dict(series)
        if series.folder_name in exported_series:
            exported_series[series.folder_name] = merge_series_data(
                exported_series[series.folder_name], series_dict
            )
        else:
            exported_series[series.folder_name] = series_dict
    return exported_series


def count_library_items(connection: Session) -> dict[str, int]:
    """Return aggregate item counts per library for dashboard endpoints."""
    series_count = connection.scalar(select(func.count(Series.id))) or 0
    movie_count = connection.scalar(select(func.count(Movie.id))) or 0
    episode_count = connection.scalar(select(func.count(Episode.id))) or 0
    return {
        "series": int(series_count),
        "movies": int(movie_count),
        "episodes": int(episode_count),
    }


def count_items_per_library(connection: Session) -> dict[str, dict[str, int]]:
    """Return series/movie/episode/media_file counts grouped by library name."""
    series_rows = connection.execute(
        select(Library.name, func.count(Series.id))
        .outerjoin(Series, Series.library_id == Library.id)
        .group_by(Library.id)
    )
    movie_rows = connection.execute(
        select(Library.name, func.count(Movie.id))
        .outerjoin(Movie, Movie.library_id == Library.id)
        .group_by(Library.id)
    )
    episode_rows = connection.execute(
        select(Library.name, func.count(Episode.id))
        .select_from(Library)
        .outerjoin(Series, Series.library_id == Library.id)
        .outerjoin(Season, Season.series_id == Series.id)
        .outerjoin(Episode, Episode.season_id == Season.id)
        .group_by(Library.id)
    )
    movie_file_rows = connection.execute(
        select(Library.name, func.count(MediaFile.id))
        .select_from(Library)
        .outerjoin(Movie, Movie.library_id == Library.id)
        .outerjoin(
            MediaFile,
            and_(MediaFile.media_type == "movie", MediaFile.media_id == Movie.id),
        )
        .group_by(Library.id)
    )
    episode_file_rows = connection.execute(
        select(Library.name, func.count(MediaFile.id))
        .select_from(Library)
        .outerjoin(Series, Series.library_id == Library.id)
        .outerjoin(Season, Season.series_id == Series.id)
        .outerjoin(Episode, Episode.season_id == Season.id)
        .outerjoin(
            MediaFile,
            and_(MediaFile.media_type == "episode", MediaFile.media_id == Episode.id),
        )
        .group_by(Library.id)
    )
    series_counts = {name: int(count) for name, count in series_rows}
    movie_counts = {name: int(count) for name, count in movie_rows}
    episode_counts = {name: int(count) for name, count in episode_rows}
    movie_file_counts = {name: int(count) for name, count in movie_file_rows}
    episode_file_counts = {name: int(count) for name, count in episode_file_rows}
    library_names = (
        set(series_counts)
        | set(movie_counts)
        | set(episode_counts)
        | set(movie_file_counts)
        | set(episode_file_counts)
    )
    return {
        name: {
            "series": int(series_counts.get(name, 0)),
            "movies": int(movie_counts.get(name, 0)),
            "episodes": int(episode_counts.get(name, 0)),
            "media_files": int(movie_file_counts.get(name, 0))
            + int(episode_file_counts.get(name, 0)),
        }
        for name in sorted(library_names)
    }
