"""Database queries for user-defined custom movie collections."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from lan_streamer.db.connection import get_session
from lan_streamer.db.models import (
    CustomCollection,
    CustomCollectionItem,
    Movie,
    MovieLibrary,
)

logger = logging.getLogger(__name__)


def get_all_custom_collections() -> list[dict[str, Any]]:
    """Return all custom collections ordered by name, with member movie names."""
    with get_session() as session:
        collections = session.scalars(
            select(CustomCollection)
            .options(
                selectinload(CustomCollection.items).selectinload(
                    CustomCollectionItem.movie
                )
            )
            .order_by(CustomCollection.name)
        ).all()

        results: list[dict[str, Any]] = []
        for collection in collections:
            sorted_items = sorted(
                collection.items,
                key=lambda item: (item.sort_order or 0, item.id),
            )
            movie_names = [
                item.movie.name
                for item in sorted_items
                if item.movie is not None and item.movie.name
            ]
            results.append(
                {
                    "id": collection.id,
                    "name": collection.name,
                    "overview": collection.overview or "",
                    "poster_path": collection.poster_path or "",
                    "created_at": collection.created_at,
                    "movie_names": movie_names,
                }
            )
        return results


def create_custom_collection(
    collection_name: str, overview: str = ""
) -> dict[str, Any]:
    """Create a custom collection or return the existing one with the same name."""
    cleaned_name = collection_name.strip()
    if not cleaned_name:
        raise ValueError("Collection name cannot be empty.")

    with get_session() as session:
        existing = session.scalar(
            select(CustomCollection).where(
                func.lower(CustomCollection.name) == cleaned_name.lower()
            )
        )
        if existing is not None:
            return {
                "id": existing.id,
                "name": existing.name,
                "overview": existing.overview or "",
                "poster_path": existing.poster_path or "",
                "created_at": existing.created_at,
            }

        collection = CustomCollection(
            name=cleaned_name,
            overview=overview.strip() or None,
            created_at=int(time.time()),
        )
        session.add(collection)
        session.commit()
        logger.info(
            "Created custom collection '%s' (id=%s)", cleaned_name, collection.id
        )
        return {
            "id": collection.id,
            "name": collection.name,
            "overview": collection.overview or "",
            "poster_path": collection.poster_path or "",
            "created_at": collection.created_at,
        }


def delete_custom_collection(collection_name_or_id: str) -> bool:
    """Delete a custom collection by ID or name. Returns True if deleted."""
    is_valid_uuid = False
    try:
        uuid.UUID(collection_name_or_id)
        is_valid_uuid = True
    except ValueError:
        is_valid_uuid = False

    with get_session() as session:
        if is_valid_uuid:
            collection = session.scalar(
                select(CustomCollection).where(
                    CustomCollection.id == collection_name_or_id
                )
            )
        else:
            collection = session.scalar(
                select(CustomCollection).where(
                    func.lower(CustomCollection.name) == collection_name_or_id.lower()
                )
            )
        if collection is None:
            return False
        logger.info(
            "Deleting custom collection '%s' (id=%s)", collection.name, collection.id
        )
        session.delete(collection)
        session.commit()
        return True


def set_custom_collection_poster(
    collection_name_or_id: str, poster_path: str
) -> dict[str, Any] | None:
    """Update ``poster_path`` for a custom collection matched by UUID or name."""
    is_valid_uuid = False
    try:
        uuid.UUID(collection_name_or_id)
        is_valid_uuid = True
    except ValueError:
        is_valid_uuid = False

    with get_session() as session:
        if is_valid_uuid:
            collection = session.scalar(
                select(CustomCollection).where(
                    CustomCollection.id == collection_name_or_id
                )
            )
        else:
            collection = session.scalar(
                select(CustomCollection).where(
                    func.lower(CustomCollection.name) == collection_name_or_id.lower()
                )
            )
        if collection is None:
            return None
        cleaned_path = poster_path.strip() or None
        collection.poster_path = cleaned_path
        session.commit()
        logger.info(
            "Updated custom collection '%s' (id=%s) poster_path to '%s'",
            collection.name,
            collection.id,
            cleaned_path,
        )
        return {
            "id": collection.id,
            "name": collection.name,
            "overview": collection.overview or "",
            "poster_path": collection.poster_path or "",
            "created_at": collection.created_at,
        }


def set_movie_custom_collections(
    movie_name: str,
    library_name: str,
    collection_names: list[str],
) -> list[dict[str, Any]]:
    """Replace the set of custom collections a movie belongs to."""
    cleaned_names: list[str] = []
    seen_lower: set[str] = set()
    for raw_name in collection_names:
        trimmed = raw_name.strip()
        if trimmed and trimmed.lower() not in seen_lower:
            seen_lower.add(trimmed.lower())
            cleaned_names.append(trimmed)

    with get_session() as session:
        movie = session.scalars(
            select(Movie)
            .join(Movie.libraries, isouter=True)
            .where(
                (Movie.library_name == library_name)
                | (MovieLibrary.library_name == library_name),
                Movie.name == movie_name,
            )
            .options(selectinload(Movie.custom_collection_items))
        ).first()
        if movie is None:
            logger.warning(
                "set_movie_custom_collections: movie '%s' in library '%s' not found",
                movie_name,
                library_name,
            )
            return []

        target_collections: list[CustomCollection] = []
        for target_name in cleaned_names:
            collection = session.scalar(
                select(CustomCollection).where(
                    func.lower(CustomCollection.name) == target_name.lower()
                )
            )
            if collection is None:
                collection = CustomCollection(
                    name=target_name,
                    created_at=int(time.time()),
                )
                session.add(collection)
                session.flush()
            target_collections.append(collection)

        target_ids = {collection.id for collection in target_collections}
        existing_by_collection_id = {
            item.collection_id: item for item in movie.custom_collection_items
        }

        for existing_collection_id, existing_item in list(
            existing_by_collection_id.items()
        ):
            if existing_collection_id not in target_ids:
                session.delete(existing_item)

        assigned: list[dict[str, Any]] = []
        for collection in target_collections:
            matched_item = existing_by_collection_id.get(collection.id)
            if matched_item is None:
                max_order = session.scalar(
                    select(
                        func.coalesce(func.max(CustomCollectionItem.sort_order), -1)
                    ).where(CustomCollectionItem.collection_id == collection.id)
                )
                next_order = int(max_order if max_order is not None else -1) + 1
                new_item = CustomCollectionItem(
                    collection_id=collection.id,
                    movie_id=movie.id,
                    sort_order=next_order,
                )
                session.add(new_item)
                assigned.append(
                    {
                        "id": collection.id,
                        "name": collection.name,
                        "sort_order": next_order,
                    }
                )
            else:
                assigned.append(
                    {
                        "id": collection.id,
                        "name": collection.name,
                        "sort_order": matched_item.sort_order,
                    }
                )

        session.commit()
        logger.info(
            "Updated custom collections for movie '%s': %s",
            movie_name,
            [entry["name"] for entry in assigned],
        )
        return assigned
