"""Custom movie collection routes for the remote scan agent."""

from __future__ import annotations

import base64
import binascii
import logging
import re
from pathlib import Path as FilePath
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field

from scan_agent.api.deps import get_database_session, get_progress_broker
from scan_agent.db.repository import (
    create_custom_collection,
    delete_custom_collection,
    list_custom_collections,
    set_custom_collection_poster,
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


class SetCollectionPosterRequest(BaseModel):
    """Payload for updating a custom collection's poster image."""

    model_config = ConfigDict(extra="ignore")

    collection_id: int | None = None
    collection_name: str | None = None
    filename: str = "poster.jpg"
    image_base64: str | None = None
    poster_path: str | None = None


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


@collections_router.put("/collections/poster")
def update_collection_poster(
    payload: SetCollectionPosterRequest,
    request: Request,
    session: Session = Depends(get_database_session),
    progress_broker: ProgressBroker = Depends(get_progress_broker),
) -> dict[str, Any]:
    """Set or upload a poster image for a custom collection."""
    resolved_poster_path = (payload.poster_path or "").strip()
    if payload.image_base64:
        try:
            image_bytes = base64.b64decode(payload.image_base64, validate=True)
        except (ValueError, binascii.Error) as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid base64 image payload: {error}",
            ) from error
        agent_config = request.app.state.agent_config
        images_dir = FilePath(agent_config.cache_directory) / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        raw_stem = payload.collection_name or str(payload.collection_id or "collection")
        safe_stem = (
            re.sub(r"[^A-Za-z0-9._-]+", "_", raw_stem).strip("_") or "collection"
        )
        suffix = FilePath(payload.filename or "poster.jpg").suffix.lower() or ".jpg"
        if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff"}:
            suffix = ".jpg"
        target_file = images_dir / f"collection_{safe_stem}{suffix}"
        target_file.write_bytes(image_bytes)
        resolved_poster_path = str(target_file)

    updated = set_custom_collection_poster(
        session,
        poster_path=resolved_poster_path,
        collection_id=payload.collection_id,
        collection_name=payload.collection_name,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Custom collection not found.",
        )
    progress_broker.publish(
        "metadata.updated",
        {"collection_id": updated.get("id"), "media_type": "movie"},
    )
    return updated
