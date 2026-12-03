"""Custom movie collection routes for the remote scan agent."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, ConfigDict, Field

from scan_agent.api.deps import get_database_session, get_progress_broker
from scan_agent.db.repository import (
    create_custom_collection,
    delete_custom_collection,
    list_custom_collections,
    set_movie_custom_collections,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from scan_agent.scan.progress import ProgressBroker

logger = logging.getLogger(__name__)

collections_router = APIRouter(tags=["collections"])


class CreateCustomCollectionRequest(BaseModel):
    """Payload for creating a custom collection."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=200)
    overview: str = ""


class SetMovieCollectionsRequest(BaseModel):
    """Payload for replacing a movie's custom collection memberships."""

    model_config = ConfigDict(extra="ignore")

    collection_names: list[str] = Field(default_factory=list)
    movie_id: int | None = None
    movie_path: str | None = None
    movie_name: str | None = None


@collections_router.get("/collections")
def get_collections(
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """List all custom collections and their member movie names."""
    return {"collections": list_custom_collections(session)}


@collections_router.post("/collections", status_code=status.HTTP_201_CREATED)
def post_collection(
    payload: CreateCustomCollectionRequest,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Create a custom collection (or return an existing one with the same name)."""
    try:
        collection = create_custom_collection(
            session, payload.name, overview=payload.overview
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)
        ) from error
    return collection


@collections_router.delete("/collections/{collection_id}")
def remove_collection(
    collection_id: int = Path(ge=1),
    session: Session = Depends(get_database_session),
    progress_broker: ProgressBroker = Depends(get_progress_broker),
) -> dict[str, Any]:
    """Delete a custom collection by ID."""
    deleted = delete_custom_collection(session, collection_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Collection {collection_id} not found.",
        )
    progress_broker.publish("metadata.updated", {"collection_id": collection_id})
    return {"status": "deleted", "collection_id": collection_id}


@collections_router.put("/collections/movie")
def update_movie_collections(
    payload: SetMovieCollectionsRequest,
    session: Session = Depends(get_database_session),
    progress_broker: ProgressBroker = Depends(get_progress_broker),
) -> dict[str, Any]:
    """Set the custom collections for a movie (matched by ID, path, or name)."""
    result = set_movie_custom_collections(
        session,
        collection_names=payload.collection_names,
        movie_id=payload.movie_id,
        movie_path=payload.movie_path,
        movie_name=payload.movie_name,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target movie not found.",
        )
    progress_broker.publish(
        "metadata.updated",
        {"library_id": result.get("library_id"), "media_type": "movie"},
    )
    return result
