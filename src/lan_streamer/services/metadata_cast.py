"""Service layer for fetching and storing cast/crew metadata from TMDB."""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from lan_streamer.db.connection import get_session
from lan_streamer.db.models import Movie, Series
from lan_streamer.db.models_cast import MediaCast
from lan_streamer.db.queries_cast import (
    delete_cast_for_media,
    get_or_create_person,
)
from lan_streamer.providers.tmdb import tmdb_client

logger = logging.getLogger(__name__)


def _lookup_series_id(tmdb_identifier: str) -> str | None:
    """Look up the DB UUID for a series by its TMDB identifier."""
    with get_session() as session:
        statement = select(Series).where(Series.tmdb_identifier == tmdb_identifier)
        series = session.execute(statement).unique().scalars().first()
        if series is None:
            logger.warning("Series with TMDB ID '%s' not found in DB", tmdb_identifier)
            return None
        return series.id


def _lookup_movie_id(tmdb_identifier: str) -> str | None:
    """Look up the DB UUID for a movie by its TMDB identifier."""
    with get_session() as session:
        statement = select(Movie).where(Movie.tmdb_identifier == tmdb_identifier)
        movie = session.execute(statement).unique().scalars().first()
        if movie is None:
            logger.warning("Movie with TMDB ID '%s' not found in DB", tmdb_identifier)
            return None
        return movie.id


def _map_tmdb_role(job: str, department: str) -> str:
    """Map TMDB job/department to our role field."""
    if department == "Acting":
        return "actor"
    job_lower = job.lower()
    if job_lower == "director":
        return "director"
    if job_lower in ("writer", "screenplay", "story"):
        return "writer"
    if job_lower in ("producer", "executive producer", "co-producer"):
        return "producer"
    return job_lower


def _fetch_and_store_credits_for_media(
    media_id: str,
    credits_data: dict[str, Any],
    series_id: str | None = None,
    season_id: str | None = None,
    episode_id: str | None = None,
    movie_id: str | None = None,
) -> None:
    """Store TMDB credits data into the media_cast table."""
    cast_list: list[dict[str, Any]] = credits_data.get("cast", [])
    crew_list: list[dict[str, Any]] = credits_data.get("crew", [])

    stored_count = 0
    inserted_keys = set()

    with get_session() as session:
        for credit in cast_list:
            tmdb_person_id = credit.get("id")
            if not tmdb_person_id:
                continue
            person_name = credit.get("name", "Unknown")
            profile_path = credit.get("profile_path", "") or ""
            character = credit.get("character", "") or ""
            credit_id = credit.get("credit_id", "") or ""
            sort_order = credit.get("order", 0)

            if profile_path:
                local_profile = tmdb_client.download_and_cache_profile(
                    profile_path, tmdb_person_id
                )
            else:
                local_profile = ""

            person = get_or_create_person(
                tmdb_identifier=tmdb_person_id,
                name=person_name,
                profile_path=local_profile or None,
                session=session,
            )

            # Deduplicate within the same run/media
            key = (person.id, "actor", credit_id or "")
            if key in inserted_keys:
                continue
            inserted_keys.add(key)

            cast_entry = MediaCast(
                person_id=person.id,
                series_id=series_id,
                season_id=season_id,
                episode_id=episode_id,
                movie_id=movie_id,
                role="actor",
                character=character or None,
                department="Acting",
                sort_order=sort_order,
                tmdb_credit_id=credit_id or None,
            )
            session.add(cast_entry)
            stored_count += 1

        for credit in crew_list:
            tmdb_person_id = credit.get("id")
            if not tmdb_person_id:
                continue
            person_name = credit.get("name", "Unknown")
            profile_path = credit.get("profile_path", "") or ""
            job = credit.get("job", "") or ""
            department = credit.get("department", "") or ""
            credit_id = credit.get("credit_id", "") or ""

            if profile_path:
                local_profile = tmdb_client.download_and_cache_profile(
                    profile_path, tmdb_person_id
                )
            else:
                local_profile = ""

            person = get_or_create_person(
                tmdb_identifier=tmdb_person_id,
                name=person_name,
                profile_path=local_profile or None,
                session=session,
            )

            role = _map_tmdb_role(job, department)

            # Deduplicate within the same run/media
            key = (person.id, role, credit_id or "")
            if key in inserted_keys:
                continue
            inserted_keys.add(key)

            cast_entry = MediaCast(
                person_id=person.id,
                series_id=series_id,
                season_id=season_id,
                episode_id=episode_id,
                movie_id=movie_id,
                role=role,
                job=job or None,
                department=department or None,
                sort_order=999,
                tmdb_credit_id=credit_id or None,
            )
            session.add(cast_entry)
            stored_count += 1

        session.commit()

    logger.info(
        "Stored %d cast/crew entries for media (series=%s, movie=%s)",
        stored_count,
        series_id,
        movie_id,
    )


def fetch_and_store_series_credits(series_id: str, tmdb_identifier: int) -> None:
    """Fetch series credits from TMDB and store in database."""
    logger.info(
        "Fetching series credits for TMDB ID %s (DB series %s)",
        tmdb_identifier,
        series_id,
    )
    delete_cast_for_media(series_id=series_id)
    credits_data = tmdb_client.get_series_credits(tmdb_identifier)
    if not credits_data:
        logger.warning("No credits data returned for series %s", tmdb_identifier)
        return
    _fetch_and_store_credits_for_media(
        media_id=series_id,
        credits_data=credits_data,
        series_id=series_id,
    )


def fetch_and_store_movie_credits(movie_id: str, tmdb_identifier: int) -> None:
    """Fetch movie credits from TMDB and store in database."""
    logger.info(
        "Fetching movie credits for TMDB ID %s (DB movie %s)",
        tmdb_identifier,
        movie_id,
    )
    delete_cast_for_media(movie_id=movie_id)
    credits_data = tmdb_client.get_movie_credits(tmdb_identifier)
    if not credits_data:
        logger.warning("No credits data returned for movie %s", tmdb_identifier)
        return
    _fetch_and_store_credits_for_media(
        media_id=movie_id,
        credits_data=credits_data,
        movie_id=movie_id,
    )


def fetch_and_store_episode_credits(
    episode_id: str,
    series_tmdb_id: int,
    season_number: int,
    episode_number: int,
) -> None:
    """Fetch episode credits from TMDB and store in database."""
    logger.info(
        "Fetching episode credits for S%02dE%02d of series %s (DB episode %s)",
        season_number,
        episode_number,
        series_tmdb_id,
        episode_id,
    )
    credits_data = tmdb_client.get_episode_credits(
        series_tmdb_id, season_number, episode_number
    )
    if not credits_data:
        logger.debug("No credits data for episode %s", episode_id)
        return
    delete_cast_for_media(episode_id=episode_id)
    _fetch_and_store_credits_for_media(
        media_id=episode_id,
        credits_data=credits_data,
        episode_id=episode_id,
    )


def fetch_tmdb_cast_entries(
    tmdb_identifier: str,
    media_type: str = "movie",
    media_title: str = "",
    library_name: str = "",
    poster_path: str = "",
) -> list[dict[str, Any]]:
    """Fetch cast/crew credits directly from TMDB and persist them to the cast table."""
    stored_media_type = "movie" if media_type == "movie" else "series"
    if library_name and media_title:
        try:
            from sqlalchemy.orm import joinedload

            with get_session() as session:
                statement = (
                    select(MediaCast)
                    .where(
                        MediaCast.library_name == library_name,
                        MediaCast.media_type == stored_media_type,
                        MediaCast.media_title == media_title,
                    )
                    .options(joinedload(MediaCast.person))
                    .order_by(MediaCast.sort_order)
                )
                cached_rows = list(session.execute(statement).unique().scalars().all())
                if cached_rows:
                    return [
                        {
                            "person_id": row.person.id,
                            "name": row.person.name,
                            "profile_path": row.person.profile_path,
                            "character": row.character,
                            "role": row.role,
                        }
                        for row in cached_rows[:20]
                        if row.person is not None
                    ]
        except SQLAlchemyError:
            logger.debug(
                "Skipping cached remote cast lookup for '%s' (%s)",
                media_title,
                library_name,
            )

    if not tmdb_client.is_configured():
        return []
    try:
        numeric_identifier = int(tmdb_identifier)
    except ValueError:
        return []

    credits_payload = (
        tmdb_client.get_movie_credits(numeric_identifier)
        if media_type == "movie"
        else tmdb_client.get_series_credits(numeric_identifier)
    )
    if not isinstance(credits_payload, dict) or not credits_payload:
        return []

    role_map = {
        "Director": "director",
        "Writer": "writer",
        "Screenplay": "writer",
        "Producer": "producer",
        "Executive Producer": "producer",
    }
    raw_entries: list[tuple[int, str, str, str | None, str, int]] = []
    seen_keys: set[tuple[int, str]] = set()
    sort_index = 0

    for crew_member in credits_payload.get("crew") or []:
        if not isinstance(crew_member, dict):
            continue
        role = role_map.get(str(crew_member.get("job") or ""))
        person_tmdb_identifier = crew_member.get("id")
        if not role or not person_tmdb_identifier:
            continue
        dedup_key = (int(person_tmdb_identifier), role)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        remote_profile_path = str(crew_member.get("profile_path") or "")
        local_profile_path = (
            tmdb_client.download_and_cache_profile(
                remote_profile_path, int(person_tmdb_identifier)
            )
            if remote_profile_path
            else ""
        )
        raw_entries.append(
            (
                int(person_tmdb_identifier),
                str(crew_member.get("name") or "Unknown"),
                local_profile_path,
                None,
                role,
                sort_index,
            )
        )
        sort_index += 1
        if len(raw_entries) >= 5:
            break

    raw_cast = sorted(
        (
            item
            for item in (credits_payload.get("cast") or [])
            if isinstance(item, dict) and item.get("id")
        ),
        key=lambda item: item.get("order") or 9999,
    )
    for cast_member in raw_cast:
        if len(raw_entries) >= 20:
            break
        person_tmdb_identifier = int(cast_member["id"])
        dedup_key = (person_tmdb_identifier, "actor")
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        remote_profile_path = str(cast_member.get("profile_path") or "")
        local_profile_path = (
            tmdb_client.download_and_cache_profile(
                remote_profile_path, person_tmdb_identifier
            )
            if remote_profile_path
            else ""
        )
        raw_entries.append(
            (
                person_tmdb_identifier,
                str(cast_member.get("name") or "Unknown"),
                local_profile_path,
                cast_member.get("character"),
                "actor",
                sort_index,
            )
        )
        sort_index += 1

    entries: list[dict[str, Any]] = []
    for (
        person_tmdb_identifier,
        person_name,
        local_profile_path,
        character_name,
        role,
        order_index,
    ) in raw_entries:
        person_identifier: str | None = None
        try:
            person = get_or_create_person(
                tmdb_identifier=person_tmdb_identifier,
                name=person_name,
                profile_path=local_profile_path or None,
            )
            person_identifier = person.id
        except SQLAlchemyError:
            logger.debug(
                "Could not persist Person record for '%s' (%s)",
                person_name,
                person_tmdb_identifier,
            )
        entries.append(
            {
                "person_id": person_identifier,
                "name": person_name,
                "profile_path": local_profile_path or None,
                "character": character_name,
                "role": role,
                "_sort_order": order_index,
            }
        )

    if library_name and media_title and entries:
        try:
            with get_session() as session:
                for entry in entries:
                    if not entry["person_id"]:
                        continue
                    session.add(
                        MediaCast(
                            person_id=entry["person_id"],
                            library_name=library_name,
                            media_type=stored_media_type,
                            media_title=media_title,
                            media_tmdb_identifier=tmdb_identifier,
                            poster_path=poster_path or None,
                            role=entry["role"],
                            character=entry["character"],
                            sort_order=entry["_sort_order"],
                        )
                    )
        except SQLAlchemyError:
            logger.debug(
                "Could not persist remote MediaCast rows for '%s' (%s)",
                media_title,
                library_name,
            )

    for entry in entries:
        entry.pop("_sort_order", None)

    return entries
