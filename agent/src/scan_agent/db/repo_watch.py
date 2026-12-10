"""Playback watch-event recording, state queries, and live-watch preservation."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import selectinload

from scan_agent.db.models import (
    Episode,
    Library,
    MediaFile,
    Movie,
    Season,
    Series,
    WatchEvent,
)
from scan_agent.db.repo_queries import _is_episode_unaired, load_library_dict
from scan_agent.db.serializers import episode_to_dict, watch_event_to_dict

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _overlay_watch_fields(
    target_item: dict[str, Any], live_item: dict[str, Any]
) -> None:
    """Copy live watch/playback fields onto a scanned item's fields."""
    if "watched" in live_item:
        new_watched = bool(live_item.get("watched", False))
        old_watched = bool(target_item.get("watched", False))
        if old_watched != new_watched:
            logger.info(
                "preserve_live_watch_state overlaying watched %s -> %s for path=%s",
                old_watched,
                new_watched,
                target_item.get("path"),
            )
        target_item["watched"] = new_watched
    if "last_played_at" in live_item:
        target_item["last_played_at"] = live_item.get("last_played_at")
    if "last_played_position" in live_item:
        target_item["last_played_position"] = live_item.get("last_played_position")


def _find_live_episode(
    scanned_episode: dict[str, Any], live_episodes: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Locate the live DB episode matching a scanned episode."""
    scanned_path = scanned_episode.get("path")
    for live_episode in live_episodes:
        if scanned_path and live_episode.get("path") == scanned_path:
            return live_episode
    scanned_number = scanned_episode.get("episode_number")
    if scanned_number is not None:
        for live_episode in live_episodes:
            if live_episode.get("episode_number") == scanned_number:
                return live_episode
    return None


def _index_live_episodes_by_path(
    live_items: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Index all live episode dicts by primary and version file paths."""
    by_path: dict[str, dict[str, Any]] = {}
    for live_item in live_items.values():
        if not isinstance(live_item, dict):
            continue
        for live_season in (live_item.get("seasons") or {}).values():
            if not isinstance(live_season, dict):
                continue
            for live_episode in live_season.get("episodes", []):
                if not isinstance(live_episode, dict):
                    continue
                primary_path = live_episode.get("path")
                if primary_path:
                    by_path[str(primary_path)] = live_episode
                for version in live_episode.get("versions", []) or []:
                    if isinstance(version, dict) and version.get("path"):
                        by_path[str(version["path"])] = live_episode
    return by_path


def _index_live_movies_by_path(
    live_items: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Index all live movie dicts by primary and version file paths."""
    by_path: dict[str, dict[str, Any]] = {}
    for live_item in live_items.values():
        if not isinstance(live_item, dict) or "seasons" in live_item:
            continue
        primary_path = live_item.get("path")
        if primary_path:
            by_path[str(primary_path)] = live_item
        for version in live_item.get("versions", []) or []:
            if isinstance(version, dict) and version.get("path"):
                by_path[str(version["path"])] = live_item
    return by_path


def _find_live_item_by_paths(
    scanned_item: dict[str, Any],
    by_path: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Locate a live item dict matching *scanned_item* by primary or version path."""
    scanned_path = scanned_item.get("path")
    if scanned_path and str(scanned_path) in by_path:
        return by_path[str(scanned_path)]
    for version in scanned_item.get("versions", []) or []:
        if isinstance(version, dict) and version.get("path"):
            version_path = str(version["path"])
            if version_path in by_path:
                return by_path[version_path]
    return None


def preserve_live_watch_state(
    connection: Session,
    library: Library,
    scan_result: dict[str, Any],
) -> None:
    """Overlay live watch/playback state onto a freshly scanned library."""
    live_items = load_library_dict(connection, library.id)
    live_episodes_by_path = _index_live_episodes_by_path(live_items)
    live_movies_by_path = _index_live_movies_by_path(live_items)

    for folder_name, item_data in scan_result.items():
        if not isinstance(item_data, dict):
            continue
        live_item = live_items.get(folder_name)
        if "seasons" in item_data:
            live_seasons = (
                live_item.get("seasons", {}) if isinstance(live_item, dict) else {}
            )
            for season_name, season_data in item_data.get("seasons", {}).items():
                if not isinstance(season_data, dict):
                    continue
                live_season = live_seasons.get(season_name)
                live_episodes = (
                    live_season.get("episodes", [])
                    if isinstance(live_season, dict)
                    else []
                )
                for scanned_episode in season_data.get("episodes", []):
                    if not isinstance(scanned_episode, dict):
                        continue
                    live_episode = (
                        _find_live_episode(scanned_episode, live_episodes)
                        if live_episodes
                        else None
                    )
                    if live_episode is None:
                        live_episode = _find_live_item_by_paths(
                            scanned_episode, live_episodes_by_path
                        )
                    if live_episode is not None:
                        _overlay_watch_fields(scanned_episode, live_episode)
        else:
            if not isinstance(live_item, dict):
                live_item = _find_live_item_by_paths(item_data, live_movies_by_path)
            if isinstance(live_item, dict):
                _overlay_watch_fields(item_data, live_item)


def _resolve_media_target(
    connection: Session,
    model_cls: type[Episode | Movie],
    media_type: str,
    media_identifier: int | None,
    path: str | None,
) -> Any:
    """Resolve an Episode or Movie row by ID, primary path, or MediaFile path."""
    target = None
    if media_identifier is not None and media_identifier > 0:
        target = connection.get(model_cls, media_identifier)
    if target is None and path:
        target = connection.scalars(
            select(model_cls).where(model_cls.path == path)
        ).first()
        if target is None:
            media_file_row = connection.scalars(
                select(MediaFile).where(
                    MediaFile.path == path, MediaFile.media_type == media_type
                )
            ).first()
            if media_file_row and media_file_row.media_id:
                target = connection.get(model_cls, media_file_row.media_id)
    return target


def _apply_media_watch_fields(
    target: Episode | Movie,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> None:
    """Update watched flag, last_played_at, and resume_position_seconds on an item."""
    if watched is not None:
        target.watched = watched
    elif event == "complete":
        target.watched = True
    elif event == "unwatched":
        target.watched = False
    target.last_played_at = timestamp
    if position_seconds is not None:
        target.resume_position_seconds = position_seconds
    elif target.watched is False or event in ("complete", "unwatched"):
        target.resume_position_seconds = 0.0


def _apply_episode_watch_event(
    connection: Session,
    media_identifier: int | None,
    path: str | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Episode | None]:
    target_episode: Episode | None = _resolve_media_target(
        connection, Episode, "episode", media_identifier, path
    )
    if target_episode is not None:
        media_identifier = target_episode.id
        previous_watched = target_episode.watched
        _apply_media_watch_fields(
            target_episode, watched, event, position_seconds, timestamp
        )
        if previous_watched != target_episode.watched:
            logger.info(
                "Episode watch state changed: id=%s path=%s %s -> %s (event=%s)",
                target_episode.id,
                target_episode.path,
                previous_watched,
                target_episode.watched,
                event,
            )
        _recount_episode_watched(connection, target_episode)
    else:
        logger.warning(
            "Watch event did not match any episode (media_id=%s, path=%s, event=%s)",
            media_identifier,
            path,
            event,
        )
    return media_identifier, target_episode


def _apply_movie_watch_event(
    connection: Session,
    media_identifier: int | None,
    path: str | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Movie | None]:
    target_movie: Movie | None = _resolve_media_target(
        connection, Movie, "movie", media_identifier, path
    )
    if target_movie is not None:
        media_identifier = target_movie.id
        _apply_media_watch_fields(
            target_movie, watched, event, position_seconds, timestamp
        )
    else:
        logger.warning(
            "Watch event did not match any movie (media_id=%s, path=%s, event=%s)",
            media_identifier,
            path,
            event,
        )
    return media_identifier, target_movie


def _apply_watch_to_episode_list(
    episodes: list[Episode],
    watched_flag: bool,
    position_seconds: float | None,
    timestamp: float,
    today_iso: str,
) -> list[Episode]:
    """Apply a bulk watch/unwatch update to aired episodes in *episodes*."""
    affected: list[Episode] = []
    for episode_item in episodes:
        if watched_flag and _is_episode_unaired(episode_item, today_iso):
            continue
        episode_item.watched = watched_flag
        episode_item.last_played_at = timestamp
        if watched_flag and position_seconds is not None:
            episode_item.resume_position_seconds = position_seconds
        else:
            episode_item.resume_position_seconds = 0.0
        affected.append(episode_item)
    return affected


def _apply_season_watch_event(
    connection: Session,
    media_identifier: int | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Season | None, list[Episode]]:
    target_season: Season | None = None
    affected_episodes: list[Episode] = []
    if media_identifier is not None and media_identifier > 0:
        target_season = connection.get(Season, media_identifier)
    if target_season is not None:
        media_identifier = target_season.id
        season_watched = watched if watched is not None else (event == "complete")
        today_iso = datetime.now(UTC).date().isoformat()
        episodes_in_season = list(
            connection.scalars(
                select(Episode)
                .where(Episode.season_id == target_season.id)
                .options(selectinload(Episode.media_files))
            ).all()
        )
        affected_episodes = _apply_watch_to_episode_list(
            episodes_in_season, season_watched, position_seconds, timestamp, today_iso
        )
        target_season.watched_episode_count = sum(
            1 for episode in episodes_in_season if episode.watched
        )
        series_total = (
            connection.scalar(
                select(func.count(Episode.id))
                .join(Season, Season.id == Episode.season_id)
                .where(
                    Season.series_id == target_season.series_id,
                    Episode.watched.is_(True),
                )
            )
            or 0
        )
        connection.execute(
            update(Series)
            .where(Series.id == target_season.series_id)
            .values(watched_count=series_total)
        )
    return media_identifier, target_season, affected_episodes


def _apply_series_watch_event(
    connection: Session,
    media_identifier: int | None,
    watched: bool | None,
    event: str,
    position_seconds: float | None,
    timestamp: float,
) -> tuple[int | None, Series | None, list[Episode]]:
    target_series: Series | None = None
    affected_episodes: list[Episode] = []
    if media_identifier is not None and media_identifier > 0:
        target_series = connection.get(Series, media_identifier)
    if target_series is not None:
        media_identifier = target_series.id
        series_watched = watched if watched is not None else (event == "complete")
        today_iso = datetime.now(UTC).date().isoformat()
        seasons_in_series = connection.scalars(
            select(Season).where(Season.series_id == target_series.id)
        ).all()
        all_series_episodes: list[Episode] = []
        for season_item in seasons_in_series:
            season_episodes = list(
                connection.scalars(
                    select(Episode)
                    .where(Episode.season_id == season_item.id)
                    .options(selectinload(Episode.media_files))
                ).all()
            )
            all_series_episodes.extend(season_episodes)
            affected_episodes.extend(
                _apply_watch_to_episode_list(
                    season_episodes,
                    series_watched,
                    position_seconds,
                    timestamp,
                    today_iso,
                )
            )
            season_item.watched_episode_count = sum(
                1 for episode in season_episodes if episode.watched
            )
        target_series.watched_count = sum(
            1 for episode in all_series_episodes if episode.watched
        )
    return media_identifier, target_series, affected_episodes


def record_watch_event(
    connection: Session,
    media_type: str,
    media_identifier: int | None = None,
    event: str = "complete",
    position_seconds: float | None = None,
    client_id: str | None = None,
    path: str | None = None,
    watched: bool | None = None,
) -> dict[str, Any]:
    """Persist a playback watch event and update the watched state."""
    timestamp = time.time()
    target_episode: Episode | None = None
    target_movie: Movie | None = None
    target_season: Season | None = None
    target_series: Series | None = None
    affected_episodes: list[Episode] = []

    if media_type == "episode":
        media_identifier, target_episode = _apply_episode_watch_event(
            connection,
            media_identifier,
            path,
            watched,
            event,
            position_seconds,
            timestamp,
        )
    elif media_type == "movie":
        media_identifier, target_movie = _apply_movie_watch_event(
            connection,
            media_identifier,
            path,
            watched,
            event,
            position_seconds,
            timestamp,
        )
    elif media_type == "season":
        media_identifier, target_season, affected_episodes = _apply_season_watch_event(
            connection, media_identifier, watched, event, position_seconds, timestamp
        )
    elif media_type == "series":
        media_identifier, target_series, affected_episodes = _apply_series_watch_event(
            connection, media_identifier, watched, event, position_seconds, timestamp
        )

    matched = any(
        target is not None
        for target in (target_episode, target_movie, target_season, target_series)
    )
    if not matched:
        return {
            "id": 0,
            "media_type": media_type,
            "media_id": 0,
            "event": event,
            "position_seconds": position_seconds,
            "client_id": client_id,
            "timestamp": timestamp,
            "path": path,
            "watched": watched,
            "last_played_at": timestamp,
            "matched": False,
        }

    watch_event = WatchEvent(
        media_type=media_type,
        media_id=media_identifier or 0,
        event=event,
        position_seconds=position_seconds,
        client_id=client_id,
        timestamp=timestamp,
    )
    connection.add(watch_event)
    connection.flush()
    logger.info(
        "Recorded watch event media_type=%s media_id=%s event=%s path=%s watched=%s",
        media_type,
        media_identifier,
        event,
        path,
        watched,
    )
    result_dictionary = watch_event_to_dict(watch_event)
    result_dictionary["matched"] = True
    resolved_path: str | None = path
    resolved_watched: bool | None = watched
    resolved_last_played_at: float | None = timestamp
    resolved_position_seconds: float | None = position_seconds
    if target_episode is not None:
        if not resolved_path:
            resolved_path = target_episode.path
        resolved_watched = target_episode.watched
        resolved_last_played_at = target_episode.last_played_at
        resolved_position_seconds = target_episode.resume_position_seconds
    elif target_movie is not None:
        if not resolved_path:
            resolved_path = target_movie.path
        resolved_watched = target_movie.watched
        resolved_last_played_at = target_movie.last_played_at
        resolved_position_seconds = target_movie.resume_position_seconds
    elif target_season is not None:
        resolved_watched = len(
            affected_episodes
        ) > 0 and target_season.watched_episode_count >= len(affected_episodes)
        result_dictionary["watched_episode_count"] = target_season.watched_episode_count
        result_dictionary["episode_count"] = len(affected_episodes)
    elif target_series is not None:
        resolved_watched = len(
            affected_episodes
        ) > 0 and target_series.watched_count >= len(affected_episodes)
        result_dictionary["watched_count"] = target_series.watched_count
        result_dictionary["total_episodes"] = len(affected_episodes)

    result_dictionary["path"] = resolved_path
    result_dictionary["watched"] = resolved_watched
    result_dictionary["last_played_at"] = resolved_last_played_at
    result_dictionary["position_seconds"] = resolved_position_seconds
    if affected_episodes:
        result_dictionary["affected_episodes"] = [
            episode_to_dict(episode) for episode in affected_episodes
        ]
    mal_updates = _collect_mal_watch_updates(
        connection,
        target_episode=target_episode,
        target_movie=target_movie,
        affected_episodes=affected_episodes,
    )
    if mal_updates:
        result_dictionary["mal_updates"] = mal_updates
    jellyfin_updates = _collect_jellyfin_watch_updates(
        target_episode=target_episode,
        target_movie=target_movie,
        affected_episodes=affected_episodes,
        event=event,
        watched=watched,
    )
    if jellyfin_updates:
        result_dictionary["jellyfin_updates"] = jellyfin_updates
    return result_dictionary


def _collect_jellyfin_watch_updates(
    target_episode: Episode | None = None,
    target_movie: Movie | None = None,
    affected_episodes: list[Episode] | None = None,
    event: str = "complete",
    watched: bool | None = None,
) -> list[dict[str, Any]]:
    """Collect Jellyfin watched/unwatched updates for a watch event."""
    if watched is None and event not in ("complete", "unwatched"):
        return []

    updates: list[dict[str, Any]] = []
    if target_movie is not None:
        updates.append(
            {
                "media_type": "movie",
                "media_id": target_movie.id,
                "jellyfin_id": target_movie.jellyfin_id,
                "path": target_movie.path,
                "tmdb_episode_identifier": target_movie.tmdb_identifier,
                "movie_name": target_movie.name,
                "watched": bool(target_movie.watched),
            }
        )

    episodes_to_sync: list[Episode] = []
    if affected_episodes:
        episodes_to_sync.extend(affected_episodes)
    elif target_episode is not None:
        episodes_to_sync.append(target_episode)

    for episode in episodes_to_sync:
        series_name = (
            episode.season.series.name
            if episode.season is not None and episode.season.series is not None
            else None
        )
        updates.append(
            {
                "media_type": "episode",
                "media_id": episode.id,
                "jellyfin_id": episode.jellyfin_id,
                "path": episode.path,
                "tmdb_episode_identifier": episode.tmdb_episode_identifier,
                "series_name": series_name,
                "episode_name": episode.name,
                "watched": bool(episode.watched),
            }
        )

    if updates:
        logger.info("Collected %d Jellyfin watch update(s)", len(updates))
    return updates


def _collect_mal_watch_updates(
    connection: Session,
    target_episode: Episode | None = None,
    target_movie: Movie | None = None,
    affected_episodes: list[Episode] | None = None,
) -> dict[int, int]:
    """Compute MyAnimeList ``{anime_id: watched_episode_count}`` updates for watched items."""
    updates: dict[int, int] = {}

    if (
        target_movie is not None
        and target_movie.watched
        and target_movie.myanimelist_anime_id
    ):
        updates[int(target_movie.myanimelist_anime_id)] = 1

    anime_ids_to_check: set[int] = set()
    if target_episode is not None and target_episode.watched:
        anime_id = target_episode.myanimelist_anime_id or (
            target_episode.season.myanimelist_id if target_episode.season else None
        )
        if anime_id:
            anime_ids_to_check.add(int(anime_id))

    for episode in affected_episodes or []:
        if not episode.watched:
            continue
        anime_id = episode.myanimelist_anime_id or (
            episode.season.myanimelist_id if episode.season else None
        )
        if anime_id:
            anime_ids_to_check.add(int(anime_id))

    for anime_id in anime_ids_to_check:
        watched_episodes = connection.scalars(
            select(Episode)
            .join(Season, Season.id == Episode.season_id)
            .where(
                Episode.watched.is_(True),
                (Episode.myanimelist_anime_id == anime_id)
                | (
                    Episode.myanimelist_anime_id.is_(None)
                    & (Season.myanimelist_id == anime_id)
                ),
            )
        ).all()
        max_episode_number = 0
        for watched_episode in watched_episodes:
            episode_number = (
                watched_episode.myanimelist_episode_number
                or watched_episode.episode_number
                or 0
            )
            if episode_number > max_episode_number:
                max_episode_number = int(episode_number)
        if max_episode_number > 0:
            updates[anime_id] = max_episode_number

    if updates:
        logger.info("Collected MyAnimeList watch updates: %s", updates)
    elif (
        (target_episode is not None and target_episode.watched)
        or (target_movie is not None and target_movie.watched)
        or any(ep.watched for ep in (affected_episodes or []))
    ):
        logger.debug(
            "No MyAnimeList IDs mapped for watched item(s); skipping MAL update collection"
        )

    return updates


def _recount_episode_watched(connection: Session, episode: Episode) -> None:
    """Refresh a season's watched counter and the series watched count."""
    season = episode.season
    if season is None:
        return
    season.watched_episode_count = (
        connection.scalar(
            select(func.count(Episode.id)).where(
                Episode.season_id == season.id, Episode.watched.is_(True)
            )
        )
        or 0
    )
    series_total = (
        connection.scalar(
            select(func.count(Episode.id))
            .join(Season, Season.id == Episode.season_id)
            .where(Season.series_id == season.series_id, Episode.watched.is_(True))
        )
        or 0
    )
    connection.execute(
        update(Series)
        .where(Series.id == season.series_id)
        .values(watched_count=series_total)
    )


def list_watch_events(
    connection: Session,
    media_type: str,
    media_identifier: int,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Return recent watch events for a media item, newest first."""
    statement = (
        select(WatchEvent)
        .where(
            WatchEvent.media_type == media_type,
            WatchEvent.media_id == media_identifier,
        )
        .order_by(WatchEvent.timestamp.desc())
        .limit(limit)
    )
    return [watch_event_to_dict(event) for event in connection.scalars(statement).all()]


def _are_all_aired_episodes_watched(episodes: list[Episode]) -> bool:
    """Return True if there is at least one aired episode and all are watched."""
    today_iso = datetime.now(UTC).date().isoformat()
    aired = [ep for ep in episodes if not _is_episode_unaired(ep, today_iso)]
    return bool(aired) and all(ep.watched for ep in aired)


def get_watch_state(
    connection: Session, media_type: str, media_identifier: int
) -> dict[str, Any]:
    """Return the cumulative watch state for an episode, movie, season, or series."""
    watched = False
    position_seconds: float | None = None
    last_played_at: float | None = None
    if media_type == "episode":
        episode = connection.get(Episode, media_identifier)
        if episode is not None:
            watched = bool(episode.watched)
            position_seconds = episode.resume_position_seconds
            last_played_at = episode.last_played_at
    elif media_type == "movie":
        movie = connection.get(Movie, media_identifier)
        if movie is not None:
            watched = bool(movie.watched)
            position_seconds = movie.resume_position_seconds
            last_played_at = movie.last_played_at
    elif media_type == "season":
        season = connection.get(Season, media_identifier)
        if season is not None:
            episodes_in_season = list(
                connection.scalars(
                    select(Episode)
                    .where(Episode.season_id == season.id)
                    .options(selectinload(Episode.media_files))
                ).all()
            )
            watched = _are_all_aired_episodes_watched(episodes_in_season)
    elif media_type == "series":
        series = connection.get(Series, media_identifier)
        if series is not None:
            series_episodes = list(
                connection.scalars(
                    select(Episode)
                    .join(Season, Season.id == Episode.season_id)
                    .where(Season.series_id == series.id)
                    .options(selectinload(Episode.media_files))
                ).all()
            )
            watched = _are_all_aired_episodes_watched(series_episodes)
    recent = list_watch_events(connection, media_type, media_identifier, limit=1)
    event_count = (
        connection.scalar(
            select(func.count(WatchEvent.id)).where(
                WatchEvent.media_type == media_type,
                WatchEvent.media_id == media_identifier,
            )
        )
        or 0
    )
    return {
        "media_type": media_type,
        "media_id": media_identifier,
        "watched": watched,
        "position_seconds": position_seconds,
        "last_played_at": last_played_at,
        "last_event": recent[0]["event"] if recent else None,
        "event_count": int(event_count),
    }
