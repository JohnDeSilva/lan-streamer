import json
import logging
from typing import Any

from sqlalchemy import inspect as sqlalchemy_inspect
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from lan_streamer.db.connection import get_session
from lan_streamer.db.models import Episode, Movie, Season, Series
from lan_streamer.db.utils import natural_sort_key

logger = logging.getLogger("lan_streamer.db.orm_serialization")


def _build_episode_dict(episode: Episode) -> dict[str, Any]:
    """Maps a single Episode ORM row to its plain dictionary representation."""
    primary_mf = None
    if episode.media_files:
        if episode.default_path:
            for mf in episode.media_files:
                if mf.path == episode.default_path:
                    primary_mf = mf
                    break
        if not primary_mf:
            primary_mf = episode.media_files[0]

    # Playback/watch states
    watched = False
    last_played_at = 0
    last_played_position = 0
    if episode.playback_state:
        watched = bool(episode.playback_state.watched)
        last_played_at = episode.playback_state.last_played_at or 0
        last_played_position = episode.playback_state.last_played_position or 0

    # Technical specs
    video_codec = ""
    resolution = ""
    audio_tracks = []
    subtitle_tracks = []
    bit_rate = 0
    file_runtime = 0
    path = episode.default_path

    if primary_mf:
        if not path:
            path = primary_mf.path
        video_codec = primary_mf.video_codec or ""
        resolution = primary_mf.resolution or ""
        bit_rate = primary_mf.bit_rate or 0
        file_runtime = primary_mf.runtime or 0
        try:
            audio_tracks = (
                json.loads(primary_mf.audio_tracks) if primary_mf.audio_tracks else []
            )
        except json.JSONDecodeError, TypeError:
            audio_tracks = []
        try:
            subtitle_tracks = (
                json.loads(primary_mf.subtitle_tracks)
                if primary_mf.subtitle_tracks
                else []
            )
        except json.JSONDecodeError, TypeError:
            subtitle_tracks = []

    versions = []
    for mf in episode.media_files:
        try:
            audio = json.loads(mf.audio_tracks) if mf.audio_tracks else []
        except json.JSONDecodeError, TypeError:
            audio = []
        try:
            subs = json.loads(mf.subtitle_tracks) if mf.subtitle_tracks else []
        except json.JSONDecodeError, TypeError:
            subs = []
        versions.append(
            {
                "path": mf.path,
                "size_bytes": mf.size_bytes or 0,
                "video_type": mf.video_type or "",
                "video_codec": mf.video_codec or "",
                "resolution": mf.resolution or "",
                "bit_rate": mf.bit_rate or 0,
                "audio_tracks": audio,
                "subtitle_tracks": subs,
                "runtime": mf.runtime,
            }
        )

    return {
        "name": episode.name,
        "path": path,
        "jellyfin_id": episode.jellyfin_id,
        "tmdb_episode_identifier": episode.tmdb_episode_identifier,
        "tmdb_name": episode.tmdb_name,
        "tmdb_number": episode.tmdb_number,
        "episode_number": episode.tmdb_number,
        "myanimelist_anime_id": episode.myanimelist_anime_id,
        "myanimelist_episode_number": episode.myanimelist_episode_number,
        "watched": watched,
        "date_added": episode.date_added or 0,
        "air_date": episode.air_date or "",
        "runtime": episode.runtime or 0,
        "file_runtime": file_runtime,
        "last_played_at": last_played_at,
        "last_played_position": last_played_position,
        "video_codec": video_codec,
        "resolution": resolution,
        "audio_tracks": audio_tracks,
        "subtitle_tracks": subtitle_tracks,
        "bit_rate": bit_rate,
        "versions": versions,
        "default_path": episode.default_path or "",
    }


def _build_season_dict(season: Season) -> dict[str, Any]:
    """Maps a single Season ORM row (with its episodes) to a plain dict."""
    episodes = [_build_episode_dict(episode) for episode in season.episodes]
    episodes.sort(key=lambda x: natural_sort_key(x["name"]))
    return {
        "metadata": {
            "jellyfin_id": season.jellyfin_id,
            "poster_path": season.poster_path,
            "myanimelist_id": season.myanimelist_id,
        },
        "episodes": episodes,
    }


def _build_series_dict(series: Series) -> dict[str, Any]:
    """Maps a single Series ORM row (with seasons and episodes) to a plain dict."""
    seasons: dict[str, Any] = {}
    for season in series.seasons:
        if season.name is not None:
            seasons[season.name] = _build_season_dict(season)

    origin_libraries: list[str] = []
    if series.library_name:
        origin_libraries.append(series.library_name)
    if hasattr(series, "libraries"):
        for series_library in series.libraries:
            if series_library.library_name not in origin_libraries:
                origin_libraries.append(series_library.library_name)

    return {
        "metadata": {
            "jellyfin_id": series.jellyfin_id,
            "tmdb_identifier": series.tmdb_identifier,
            "poster_path": series.poster_path,
            "overview": series.overview,
            "tmdb_name": series.tmdb_name,
            "locked_metadata": bool(series.locked_metadata),
            "first_air_date": series.first_air_date or "",
            "tmdb_episode_group_id": series.tmdb_episode_group_id,
        },
        "seasons": seasons,
        "_origin_libraries": origin_libraries,
    }


def _build_movie_dict(movie: Movie) -> dict[str, Any]:
    """Maps a single Movie ORM row to its plain dictionary representation."""
    primary_mf = None
    if movie.media_files:
        if movie.default_path:
            for mf in movie.media_files:
                if mf.path == movie.default_path:
                    primary_mf = mf
                    break
        if not primary_mf:
            primary_mf = movie.media_files[0]

    # Playback/watch states
    watched = False
    last_played_position = 0
    last_played_at = 0
    if movie.playback_state:
        watched = bool(movie.playback_state.watched)
        last_played_position = movie.playback_state.last_played_position or 0
        last_played_at = movie.playback_state.last_played_at or 0

    # Technical specs
    video_codec = ""
    resolution = ""
    audio_tracks = []
    subtitle_tracks = []
    bit_rate = 0
    file_runtime = 0
    path = movie.default_path

    if primary_mf:
        if not path:
            path = primary_mf.path
        video_codec = primary_mf.video_codec or ""
        resolution = primary_mf.resolution or ""
        bit_rate = primary_mf.bit_rate or 0
        file_runtime = primary_mf.runtime or 0
        try:
            audio_tracks = (
                json.loads(primary_mf.audio_tracks) if primary_mf.audio_tracks else []
            )
        except json.JSONDecodeError, TypeError:
            audio_tracks = []
        try:
            subtitle_tracks = (
                json.loads(primary_mf.subtitle_tracks)
                if primary_mf.subtitle_tracks
                else []
            )
        except json.JSONDecodeError, TypeError:
            subtitle_tracks = []

    versions = []
    for mf in movie.media_files:
        try:
            audio = json.loads(mf.audio_tracks) if mf.audio_tracks else []
        except json.JSONDecodeError, TypeError:
            audio = []
        try:
            subs = json.loads(mf.subtitle_tracks) if mf.subtitle_tracks else []
        except json.JSONDecodeError, TypeError:
            subs = []
        versions.append(
            {
                "path": mf.path,
                "size_bytes": mf.size_bytes or 0,
                "video_type": mf.video_type or "",
                "video_codec": mf.video_codec or "",
                "resolution": mf.resolution or "",
                "bit_rate": mf.bit_rate or 0,
                "audio_tracks": audio,
                "subtitle_tracks": subs,
                "runtime": mf.runtime,
            }
        )

    origin_libraries: list[str] = []
    if movie.library_name:
        origin_libraries.append(movie.library_name)
    if hasattr(movie, "libraries"):
        for movie_library in movie.libraries:
            if movie_library.library_name not in origin_libraries:
                origin_libraries.append(movie_library.library_name)

    custom_collections: list[dict[str, Any]] = []
    if "custom_collection_items" not in sqlalchemy_inspect(movie).unloaded:
        sorted_collection_items = sorted(
            movie.custom_collection_items,
            key=lambda item: (item.sort_order or 0, item.id),
        )
        for collection_item in sorted_collection_items:
            if collection_item.collection is not None:
                custom_collections.append(
                    {
                        "id": collection_item.collection.id,
                        "name": collection_item.collection.name,
                        "poster_path": collection_item.collection.poster_path or "",
                        "sort_order": collection_item.sort_order,
                    }
                )

    return {
        "name": movie.name,
        "path": path,
        "jellyfin_id": movie.jellyfin_id,
        "tmdb_identifier": movie.tmdb_identifier,
        "poster_path": movie.poster_path,
        "overview": movie.overview,
        "tmdb_name": movie.tmdb_name,
        "locked_metadata": bool(movie.locked_metadata),
        "date_added": movie.date_added or 0,
        "myanimelist_anime_id": movie.myanimelist_anime_id,
        "runtime": movie.runtime or 0,
        "file_runtime": file_runtime,
        "rating": movie.rating or "",
        "genre": movie.genre or "",
        "year": movie.year or 0,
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
        "watched": watched,
        "last_played_position": last_played_position,
        "last_played_at": last_played_at,
        "video_codec": video_codec,
        "resolution": resolution,
        "audio_tracks": audio_tracks,
        "subtitle_tracks": subtitle_tracks,
        "bit_rate": bit_rate,
        "versions": versions,
        "default_path": movie.default_path or "",
        "_origin_libraries": origin_libraries,
    }


def update_episode_path(old_path: str, new_path: str) -> None:
    """Updates the file path for an episode in the database."""
    try:
        logger.debug(
            f"Executing DB update_episode_path: old_path={old_path}, new_path={new_path}"
        )
        logger.info(f"Updating episode path from {old_path} to {new_path}")
        with get_session() as session:
            from lan_streamer.db.models import MediaFile

            mf = session.scalars(
                select(MediaFile).where(MediaFile.path == old_path)
            ).first()
            if mf:
                mf.path = new_path
                for ep in mf.episodes:
                    if ep.default_path == old_path:
                        ep.default_path = new_path
                for mv in mf.movies:
                    if mv.default_path == old_path:
                        mv.default_path = new_path
                logger.debug(f"Updated MediaFile path to {new_path}")
            else:
                episode = session.scalars(
                    select(Episode).where(Episode.default_path == old_path)
                ).first()
                if episode:
                    episode.default_path = new_path
                    logger.debug(f"Updated Episode default_path to {new_path}")
                else:
                    logger.debug(f"No MediaFile or Episode found for path: {old_path}")
    except Exception:
        logger.exception(f"Error updating episode path from {old_path} to {new_path}")


def is_movie(path: str) -> bool:
    """Returns True if the given path corresponds to a movie in the database."""
    try:
        logger.debug(f"Executing DB is_movie check: path={path}")
        with get_session() as session:
            from lan_streamer.db.models import MediaFile

            movie = session.scalars(
                select(Movie).join(Movie.media_files).where(MediaFile.path == path)
            ).first()
            result = movie is not None
            logger.debug(f"is_movie query response for path={path}: {result}")
            return result
    except Exception:
        logger.exception(f"Error checking if path is movie: {path}")
        return False


def delete_series_record(library_name: str, series_name: str) -> None:
    """Deletes a series record from the database, or dissociates it from the library."""
    try:
        logger.debug(
            f"Executing DB delete_series_record: library={library_name}, series={series_name}"
        )
        logger.info(
            f"Deleting series '{series_name}' from library '{library_name}' in database"
        )
        with get_session() as session:
            from lan_streamer.db.models import SeriesLibrary

            series = session.scalars(
                select(Series)
                .join(Series.libraries, isouter=True)
                .where(
                    (Series.library_name == library_name)
                    | (SeriesLibrary.library_name == library_name),
                    Series.name == series_name,
                )
                .options(selectinload(Series.libraries))
            ).first()
            if series:
                other_libraries = [
                    series_library
                    for series_library in series.libraries
                    if series_library.library_name != library_name
                ]
                if other_libraries:
                    logger.info(
                        f"Dissociating series '{series_name}' from library '{library_name}'; "
                        f"it remains in {len(other_libraries)} other libraries"
                    )
                    for series_library in list(series.libraries):
                        if series_library.library_name == library_name:
                            session.delete(series_library)
                    if series.library_name == library_name:
                        series.library_name = other_libraries[0].library_name
                else:
                    session.delete(series)
                    logger.debug(
                        f"Deleted series '{series_name}' from library '{library_name}' successfully"
                    )
            else:
                logger.debug(
                    f"Series '{series_name}' not found for deletion in library '{library_name}'"
                )
    except Exception:
        logger.exception(f"Error deleting series '{series_name}'")


def delete_episode_record(path: str) -> None:
    """Deletes an episode record from the database."""
    try:
        logger.debug(f"Executing DB delete_episode_record: path={path}")
        logger.info(f"Deleting episode record for path: {path}")
        with get_session() as session:
            from lan_streamer.db.models import MediaFile

            episode = session.scalars(
                select(Episode).join(Episode.media_files).where(MediaFile.path == path)
            ).first()
            if episode:
                session.delete(episode)
                logger.debug(f"Deleted episode record for path: {path} successfully")
            else:
                logger.debug(f"Episode record not found for deletion for path: {path}")
    except Exception:
        logger.exception(f"Error deleting episode record for '{path}'")


def delete_movie_record(library_name: str, movie_name: str) -> None:
    """Deletes a movie record from the database, or dissociates it from the library."""
    try:
        logger.debug(
            f"Executing DB delete_movie_record: library={library_name}, movie={movie_name}"
        )
        logger.info(
            f"Deleting movie '{movie_name}' from library '{library_name}' in database"
        )
        with get_session() as session:
            from lan_streamer.db.models import MovieLibrary

            movie = session.scalars(
                select(Movie)
                .join(Movie.libraries, isouter=True)
                .where(
                    (Movie.library_name == library_name)
                    | (MovieLibrary.library_name == library_name),
                    Movie.name == movie_name,
                )
                .options(selectinload(Movie.libraries))
            ).first()
            if movie:
                other_libraries = [
                    movie_library
                    for movie_library in movie.libraries
                    if movie_library.library_name != library_name
                ]
                if other_libraries:
                    logger.info(
                        f"Dissociating movie '{movie_name}' from library '{library_name}'; "
                        f"it remains in {len(other_libraries)} other libraries"
                    )
                    for movie_library in list(movie.libraries):
                        if movie_library.library_name == library_name:
                            session.delete(movie_library)
                    if movie.library_name == library_name:
                        movie.library_name = other_libraries[0].library_name
                else:
                    session.delete(movie)
                    logger.debug(
                        f"Deleted movie '{movie_name}' from library '{library_name}' successfully"
                    )
            else:
                logger.debug(
                    f"Movie '{movie_name}' not found for deletion in library '{library_name}'"
                )
    except Exception:
        logger.exception(
            f"Error deleting movie '{movie_name}' from library '{library_name}'"
        )
