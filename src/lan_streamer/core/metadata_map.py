"""Pure-Python TMDB metadata enrichment and cast/crew credit normalization."""

from __future__ import annotations

from typing import Any

CAST_JOB_TO_ROLE: dict[str, str] = {
    "Director": "director",
    "Writer": "writer",
    "Screenplay": "writer",
    "Story": "writer",
    "Producer": "producer",
    "Executive Producer": "producer",
    "Creator": "creator",
}


def map_tmdb_role(job: str, department: str = "") -> str:
    """Map a TMDB crew/cast job and department to our normalized role string."""
    if department == "Acting":
        return "actor"
    job_lower = job.lower()
    if job_lower == "director":
        return "director"
    if job_lower in ("writer", "screenplay", "story"):
        return "writer"
    if job_lower in ("producer", "executive producer", "co-producer"):
        return "producer"
    if job_lower == "creator":
        return "creator"
    return job_lower


def extract_tmdb_credits_entries(
    credits_data: dict[str, Any],
    *,
    max_cast: int = 20,
    max_crew: int = 10,
) -> list[tuple[dict[str, Any], str, str | None, str | None, int]]:
    """Extract normalized ``(member, role, character, job, sort_order)`` tuples from TMDB credits."""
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
        role = CAST_JOB_TO_ROLE.get(job)
        if role is None:
            continue
        raw_entries.append((member, role, None, job, crew_index))
        crew_index += 1

    return raw_entries


def _parse_year(date_str: str) -> int | None:
    if not date_str:
        return None
    try:
        return int(date_str[:4])
    except ValueError:
        return None


def extract_tmdb_series_enrichment(tmdb_item: dict[str, Any]) -> dict[str, Any]:
    """Extract display fields from a TMDB series payload."""
    first_air = tmdb_item.get("first_air_date") or ""
    last_air = tmdb_item.get("last_air_date") or ""
    return {
        "name": tmdb_item.get("name"),
        "overview": tmdb_item.get("overview"),
        "poster_path": tmdb_item.get("poster_path"),
        "backdrop_path": tmdb_item.get("backdrop_path"),
        "year": _parse_year(first_air),
        "status": tmdb_item.get("status"),
        "air_date_first": first_air or None,
        "air_date_last": last_air or None,
    }


def extract_tmdb_movie_enrichment(tmdb_item: dict[str, Any]) -> dict[str, Any]:
    """Extract display fields from a TMDB movie payload."""
    release = tmdb_item.get("release_date") or ""
    runtime = tmdb_item.get("runtime")
    return {
        "name": tmdb_item.get("title"),
        "overview": tmdb_item.get("overview"),
        "poster_path": tmdb_item.get("poster_path"),
        "backdrop_path": tmdb_item.get("backdrop_path"),
        "year": _parse_year(release),
        "runtime_seconds": int(runtime) * 60 if runtime else None,
    }
