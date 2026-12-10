"""Series bulk-rename preview and apply routes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from scan_agent.api.deps import get_database_session
from scan_agent.api.schemas import RenameRequest
from scan_agent.db.repository import get_rename_source

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

rename_router = APIRouter(tags=["rename"])

_DEFAULT_TEMPLATE = (
    "{SeriesTitle} - S{SeasonNumber:02d}E{EpisodeNumber:02d} - {EpisodeTitle}"
)


@rename_router.get("/services/rename/preview")
def rename_preview(
    session: Session = Depends(get_database_session),
    media_type: str = Query(default="series", pattern="^(series|movie)$"),
    media_id: int = Query(),
    template: str | None = Query(default=None, max_length=500),
) -> list[dict[str, Any]]:
    """Preview rename operations for a series without touching the disk."""
    if media_type != "series":
        raise HTTPException(
            status_code=501, detail="Movie renames are not supported yet"
        )
    source = get_rename_source(session, "series", media_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown series identifier")
    series_dict, _title = source
    file_template = template or _DEFAULT_TEMPLATE
    from lan_streamer.scanner.renamer import get_rename_preview

    return get_rename_preview(series_dict, file_template)


@rename_router.post("/services/rename/apply")
def rename_apply(
    payload: RenameRequest,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Apply (or dry-run) a rename operation for a series."""
    if payload.media_type != "series":
        raise HTTPException(
            status_code=501, detail="Movie renames are not supported yet"
        )
    source = get_rename_source(session, "series", payload.media_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown series identifier")
    series_dict, _title = source
    file_template = payload.template or _DEFAULT_TEMPLATE
    from lan_streamer.scanner.renamer import get_rename_preview, perform_rename

    previews = get_rename_preview(series_dict, file_template)
    if payload.dry_run:
        return {"dry_run": True, "previews": previews}
    results = perform_rename(previews)
    logger.info(
        "API applied rename for series %s (%s rename attempts)",
        payload.media_id,
        len(results),
    )
    return {"dry_run": False, "results": results}
