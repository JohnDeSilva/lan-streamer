"""Cast, crew, and person persistence operations."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, select

from scan_agent.db.models import MediaCast, Movie, Person, Series

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

_CAST_JOB_TO_ROLE: dict[str, str] = {
    "Director": "director",
    "Writer": "writer",
    "Screenplay": "writer",
    "Story": "writer",
    "Producer": "producer",
    "Executive Producer": "producer",
    "Creator": "creator",
}


def get_or_create_person(
    connection: Session,
    *,
    tmdb_identifier: int | None,
    name: str,
    profile_path: str | None = None,
) -> Person:
    """Return an existing :class:`Person` by TMDB ID or name, or create one."""
    person: Person | None = None
    if tmdb_identifier is not None:
        person = connection.scalar(
            select(Person).where(Person.tmdb_identifier == tmdb_identifier)
        )
    if person is None:
        person = connection.scalar(select(Person).where(Person.name == name))

    if person is not None:
        if profile_path and not person.profile_path:
            person.profile_path = profile_path
        if tmdb_identifier is not None and person.tmdb_identifier is None:
            person.tmdb_identifier = tmdb_identifier
        return person

    person = Person(
        tmdb_identifier=tmdb_identifier,
        name=name,
        profile_path=profile_path,
        updated_at=time.time(),
    )
    connection.add(person)
    connection.flush()
    return person


def sync_media_cast_from_tmdb_credits(
    connection: Session,
    credits_data: dict[str, Any],
    *,
    series_id: int | None = None,
    movie_id: int | None = None,
    profile_downloader: Any = None,
    max_cast: int = 20,
    max_crew: int = 10,
) -> int:
    """Replace and store TMDB credits in ``people`` and ``media_cast``."""
    if series_id is not None:
        connection.execute(delete(MediaCast).where(MediaCast.series_id == series_id))
    elif movie_id is not None:
        connection.execute(delete(MediaCast).where(MediaCast.movie_id == movie_id))
    else:
        return 0

    raw_entries: list[tuple[dict[str, Any], str, str | None, str | None, int]] = []
    for index, member in enumerate((credits_data.get("cast") or [])[:max_cast]):
        if isinstance(member, dict) and member.get("name"):
            raw_entries.append(
                (
                    member,
                    "actor",
                    member.get("character"),
                    None,
                    member.get("order", index),
                )
            )

    crew_index = 0
    for member in credits_data.get("crew") or []:
        if crew_index >= max_crew:
            break
        if not isinstance(member, dict) or not member.get("name"):
            continue
        job = str(member.get("job") or "")
        role = _CAST_JOB_TO_ROLE.get(job)
        if role is None:
            continue
        raw_entries.append((member, role, None, job, crew_index))
        crew_index += 1

    seen_keys: set[tuple[int, str, str]] = set()
    stored_count = 0
    for member, role, character, credit_job, sort_order in raw_entries:
        raw_tmdb_id = member.get("id")
        person_tmdb_id = int(raw_tmdb_id) if isinstance(raw_tmdb_id, int) else None
        raw_profile = str(member.get("profile_path") or "").strip()
        resolved_profile: str | None = raw_profile or None
        if raw_profile and callable(profile_downloader):
            downloaded = profile_downloader(raw_profile, person_tmdb_id)
            if downloaded:
                resolved_profile = str(downloaded)

        person = get_or_create_person(
            connection,
            tmdb_identifier=person_tmdb_id,
            name=str(member["name"]),
            profile_path=resolved_profile,
        )
        credit_id = str(member.get("credit_id") or "")
        dedup_key = (person.id, role, credit_id)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        connection.add(
            MediaCast(
                person_id=person.id,
                series_id=series_id,
                movie_id=movie_id,
                role=role,
                character=character,
                job=credit_job,
                department=member.get("department"),
                sort_order=int(sort_order) if isinstance(sort_order, int) else 0,
                tmdb_credit_id=credit_id or None,
            )
        )
        stored_count += 1

    connection.commit()
    return stored_count


def list_media_needing_cast(
    connection: Session, library_id: int, media_type: str
) -> list[tuple[int, int]]:
    """Return ``(db_id, tmdb_identifier)`` pairs for items without ``media_cast`` rows."""
    if media_type == "movie":
        rows = connection.execute(
            select(Movie.id, Movie.tmdb_identifier).where(
                Movie.library_id == library_id,
                Movie.tmdb_identifier.is_not(None),
                ~Movie.id.in_(
                    select(MediaCast.movie_id).where(MediaCast.movie_id.is_not(None))
                ),
            )
        ).all()
    else:
        rows = connection.execute(
            select(Series.id, Series.tmdb_identifier).where(
                Series.library_id == library_id,
                Series.tmdb_identifier.is_not(None),
                ~Series.id.in_(
                    select(MediaCast.series_id).where(MediaCast.series_id.is_not(None))
                ),
            )
        ).all()

    results: list[tuple[int, int]] = []
    for row_id, raw_tmdb in rows:
        try:
            if raw_tmdb is not None:
                results.append((row_id, int(raw_tmdb)))
        except TypeError, ValueError:
            continue
    return results
