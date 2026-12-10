"""Custom movie collection persistence and assignment operations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from scan_agent.db.models import CustomCollection, CustomCollectionItem, Movie

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def list_custom_collections(connection: Session) -> list[dict[str, Any]]:
    """Return all custom collections with their member movie names."""
    collections = connection.scalars(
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
            item.movie.name or item.movie.folder_name
            for item in sorted_items
            if item.movie is not None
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
    connection: Session, name: str, overview: str = ""
) -> dict[str, Any]:
    """Create a custom collection or return the existing one with matching name."""
    cleaned_name = name.strip()
    if not cleaned_name:
        raise ValueError("Collection name cannot be empty.")

    existing = connection.scalar(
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
    )
    connection.add(collection)
    connection.commit()
    connection.refresh(collection)
    return {
        "id": collection.id,
        "name": collection.name,
        "overview": collection.overview or "",
        "poster_path": collection.poster_path or "",
        "created_at": collection.created_at,
    }


def delete_custom_collection(connection: Session, collection_id: int) -> bool:
    """Delete a custom collection by ID. Returns True if deleted."""
    collection = connection.get(CustomCollection, collection_id)
    if collection is None:
        return False
    connection.delete(collection)
    connection.commit()
    return True


def set_custom_collection_poster(
    connection: Session,
    poster_path: str,
    collection_id: int | None = None,
    collection_name: str | None = None,
) -> dict[str, Any] | None:
    """Update the ``poster_path`` on a custom collection matched by ID or name."""
    collection: CustomCollection | None = None
    if collection_id is not None:
        collection = connection.get(CustomCollection, collection_id)
    if collection is None and collection_name:
        cleaned_name = collection_name.strip()
        if cleaned_name:
            collection = connection.scalar(
                select(CustomCollection).where(
                    func.lower(CustomCollection.name) == cleaned_name.lower()
                )
            )
    if collection is None:
        return None
    collection.poster_path = poster_path.strip() or None
    connection.commit()
    connection.refresh(collection)
    return {
        "id": collection.id,
        "name": collection.name,
        "overview": collection.overview or "",
        "poster_path": collection.poster_path or "",
        "created_at": collection.created_at,
    }


def set_movie_custom_collections(
    connection: Session,
    collection_names: list[str],
    movie_id: int | None = None,
    movie_path: str | None = None,
    movie_name: str | None = None,
) -> dict[str, Any] | None:
    """Replace the custom collections assigned to a movie on the agent."""
    movie: Movie | None = None
    if movie_id is not None:
        movie = connection.scalar(
            select(Movie)
            .where(Movie.id == movie_id)
            .options(selectinload(Movie.custom_collection_items))
        )
    if movie is None and movie_path:
        movie = connection.scalar(
            select(Movie)
            .where(Movie.path == movie_path)
            .options(selectinload(Movie.custom_collection_items))
        )
    if movie is None and movie_name:
        movie = connection.scalar(
            select(Movie)
            .where((Movie.name == movie_name) | (Movie.folder_name == movie_name))
            .options(selectinload(Movie.custom_collection_items))
        )
    if movie is None:
        return None

    cleaned_names: list[str] = []
    seen_lower: set[str] = set()
    for raw_name in collection_names:
        trimmed = raw_name.strip()
        if trimmed and trimmed.lower() not in seen_lower:
            seen_lower.add(trimmed.lower())
            cleaned_names.append(trimmed)

    target_collections: list[CustomCollection] = []
    for target_name in cleaned_names:
        collection = connection.scalar(
            select(CustomCollection).where(
                func.lower(CustomCollection.name) == target_name.lower()
            )
        )
        if collection is None:
            collection = CustomCollection(name=target_name)
            connection.add(collection)
            connection.flush()
        target_collections.append(collection)

    target_ids = {collection.id for collection in target_collections}
    existing_by_id = {
        item.collection_id: item for item in movie.custom_collection_items
    }
    for existing_id, existing_item in list(existing_by_id.items()):
        if existing_id not in target_ids:
            connection.delete(existing_item)

    assigned: list[dict[str, Any]] = []
    for collection in target_collections:
        matched_item = existing_by_id.get(collection.id)
        if matched_item is None:
            max_order = connection.scalar(
                select(
                    func.coalesce(func.max(CustomCollectionItem.sort_order), -1)
                ).where(CustomCollectionItem.collection_id == collection.id)
            )
            next_order = int(max_order if max_order is not None else -1) + 1
            connection.add(
                CustomCollectionItem(
                    collection_id=collection.id,
                    movie_id=movie.id,
                    sort_order=next_order,
                )
            )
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

    connection.commit()
    return {
        "movie_id": movie.id,
        "library_id": movie.library_id,
        "custom_collections": assigned,
    }
