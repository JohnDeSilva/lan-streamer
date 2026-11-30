"""Direct SQLite database inspection, query, edit, delete, and cleanup routes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from typing import cast as typing_cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import (
    MetaData,
    String,
    Table,
    asc,
    cast,
    desc,
    func,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy import delete as sqlalchemy_delete
from sqlalchemy.exc import SQLAlchemyError

from scan_agent.api.deps import get_database_session
from scan_agent.db.models import Episode, Movie, Season, Series
from scan_agent.db.repository import (
    _delete_polymorphic_children,
    cleanup_orphaned_records,
    delete_library,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

database_router = APIRouter(prefix="/database", tags=["database"])


class SqlQueryRequest(BaseModel):
    """Request payload for executing a raw SQL query."""

    sql: str = Field(..., min_length=1)


class RowUpdateRequest(BaseModel):
    """Request payload for updating a single row by primary key."""

    primary_key: dict[str, Any] = Field(..., min_length=1)
    updates: dict[str, Any] = Field(..., min_length=1)


class RowDeleteRequest(BaseModel):
    """Request payload for deleting a single row by primary key."""

    primary_key: dict[str, Any] = Field(..., min_length=1)


def _reflect_table(session: Session, table_name: str) -> Table:
    """Validate *table_name* against existing DB tables and return its reflected Table."""
    bind = session.get_bind()
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())
    if table_name not in existing_tables:
        raise HTTPException(status_code=404, detail=f"Unknown table '{table_name}'")
    metadata = MetaData()
    return Table(table_name, metadata, autoload_with=bind)


def _serialize_value(value: Any) -> Any:
    """Convert SQLite/Python values into JSON-safe primitives."""
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def _serialize_row(columns: list[str], row_values: Any) -> dict[str, Any]:
    """Convert a SQLAlchemy row/mapping into a JSON-safe dictionary."""
    return {
        column_name: _serialize_value(row_values[index])
        for index, column_name in enumerate(columns)
    }


def _build_primary_key_predicates(
    table: Table, primary_key_values: dict[str, Any]
) -> list[Any]:
    """Build SQLAlchemy WHERE predicates for *table*'s primary key columns."""
    primary_key_columns = [column.name for column in table.primary_key.columns]
    if not primary_key_columns:
        raise HTTPException(
            status_code=400,
            detail=f"Table '{table.name}' has no primary key",
        )
    predicates: list[Any] = []
    for column_name in primary_key_columns:
        if column_name not in primary_key_values:
            raise HTTPException(
                status_code=422,
                detail=f"Missing primary key column '{column_name}'",
            )
        predicates.append(table.c[column_name] == primary_key_values[column_name])
    return predicates


@database_router.get("/tables")
def list_database_tables(
    session: Session = Depends(get_database_session),
) -> list[dict[str, Any]]:
    """List all SQLite tables with their columns, primary keys, and row counts."""
    bind = session.get_bind()
    inspector = inspect(bind)
    table_names = sorted(inspector.get_table_names())
    tables_info: list[dict[str, Any]] = []
    for table_name in table_names:
        reflected = Table(table_name, MetaData(), autoload_with=bind)
        row_count = int(
            session.scalar(select(func.count()).select_from(reflected)) or 0
        )
        primary_key_names = {column.name for column in reflected.primary_key.columns}
        columns_info = [
            {
                "name": column.name,
                "type": str(column.type),
                "primary_key": column.name in primary_key_names,
                "nullable": bool(column.nullable),
            }
            for column in reflected.columns
        ]
        tables_info.append(
            {
                "name": table_name,
                "row_count": row_count,
                "columns": columns_info,
            }
        )
    return tables_info


@database_router.get("/tables/{table_name}/rows")
def list_table_rows(
    table_name: str,
    session: Session = Depends(get_database_session),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None),
    order_by: str | None = Query(default=None),
    order_dir: str = Query(default="asc", pattern="^(asc|desc)$"),
) -> dict[str, Any]:
    """Return paginated rows from *table_name* with optional search and sorting."""
    table = _reflect_table(session, table_name)
    column_names = [column.name for column in table.columns]
    primary_key_columns = [column.name for column in table.primary_key.columns]

    statement = select(table)
    count_statement = select(func.count()).select_from(table)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        search_predicates = [
            cast(column, String).ilike(pattern) for column in table.columns
        ]
        filter_clause = or_(*search_predicates)
        statement = statement.where(filter_clause)
        count_statement = count_statement.where(filter_clause)

    if order_by:
        if order_by not in table.c:
            raise HTTPException(status_code=422, detail=f"Unknown column '{order_by}'")
        sort_column = table.c[order_by]
        statement = statement.order_by(
            desc(sort_column) if order_dir == "desc" else asc(sort_column)
        )
    elif primary_key_columns:
        statement = statement.order_by(
            *(asc(table.c[column_name]) for column_name in primary_key_columns)
        )

    total_rows = int(session.scalar(count_statement) or 0)
    raw_rows = session.execute(statement.limit(limit).offset(offset)).all()
    serialized_rows = [_serialize_row(column_names, row) for row in raw_rows]

    return {
        "table": table_name,
        "columns": [
            {
                "name": column.name,
                "type": str(column.type),
                "primary_key": column.name in primary_key_columns,
                "nullable": bool(column.nullable),
            }
            for column in table.columns
        ],
        "primary_key": primary_key_columns,
        "rows": serialized_rows,
        "total": total_rows,
        "limit": limit,
        "offset": offset,
    }


@database_router.post("/query")
def execute_sql_query(
    payload: SqlQueryRequest,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Execute a raw SQL statement against the agent SQLite database."""
    sql_text = payload.sql.strip()
    if not sql_text:
        raise HTTPException(status_code=422, detail="SQL query cannot be empty")
    logger.info("Executing database console SQL: %s", sql_text)
    try:
        result = typing_cast("CursorResult[Any]", session.execute(text(sql_text)))
        if result.returns_rows:
            column_names = list(result.keys())
            raw_rows = result.fetchall()
            serialized_rows = [_serialize_row(column_names, row) for row in raw_rows]
            return {
                "columns": column_names,
                "rows": serialized_rows,
                "row_count": len(serialized_rows),
                "affected_rows": None,
            }
        session.flush()
        return {
            "columns": [],
            "rows": [],
            "row_count": 0,
            "affected_rows": int(result.rowcount or 0),
        }
    except SQLAlchemyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@database_router.patch("/tables/{table_name}/rows")
def update_table_row(
    table_name: str,
    payload: RowUpdateRequest,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Update columns of a single row identified by *primary_key*."""
    table = _reflect_table(session, table_name)
    predicates = _build_primary_key_predicates(table, payload.primary_key)
    primary_key_names = {column.name for column in table.primary_key.columns}

    filtered_updates: dict[str, Any] = {}
    for column_name, new_value in payload.updates.items():
        if column_name not in table.c:
            raise HTTPException(
                status_code=422, detail=f"Unknown column '{column_name}'"
            )
        if column_name in primary_key_names:
            continue
        filtered_updates[column_name] = new_value

    if not filtered_updates:
        raise HTTPException(status_code=422, detail="No editable columns provided")

    try:
        result = typing_cast(
            "CursorResult[Any]",
            session.execute(
                update(table).where(*predicates).values(**filtered_updates)
            ),
        )
        session.flush()
    except SQLAlchemyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    if not result.rowcount:
        raise HTTPException(status_code=404, detail="Row not found")

    logger.info(
        "Database console updated row in '%s' (%s): %s",
        table_name,
        payload.primary_key,
        list(filtered_updates.keys()),
    )
    column_names = [column.name for column in table.columns]
    refreshed_row = session.execute(select(table).where(*predicates)).first()
    return {
        "updated": int(result.rowcount),
        "row": _serialize_row(column_names, refreshed_row) if refreshed_row else None,
    }


@database_router.delete("/tables/{table_name}/rows")
def delete_table_row(
    table_name: str,
    payload: RowDeleteRequest,
    session: Session = Depends(get_database_session),
) -> dict[str, Any]:
    """Delete a single row identified by *primary_key*, cascading polymorphic children."""
    table = _reflect_table(session, table_name)
    predicates = _build_primary_key_predicates(table, payload.primary_key)

    if table_name == "libraries" and "id" in payload.primary_key:
        deleted = delete_library(session, int(payload.primary_key["id"]))
        if not deleted:
            raise HTTPException(status_code=404, detail="Row not found")
        return {"deleted": 1}

    if table_name == "series" and "id" in payload.primary_key:
        series_row = session.get(Series, int(payload.primary_key["id"]))
        if series_row is None:
            raise HTTPException(status_code=404, detail="Row not found")
        episode_identifiers = list(
            session.scalars(
                select(Episode.id)
                .join(Season, Episode.season_id == Season.id)
                .where(Season.series_id == series_row.id)
            ).all()
        )
        _delete_polymorphic_children(session, episode_identifiers, [])
        session.delete(series_row)
        session.flush()
        logger.info("Database console deleted series id=%s", series_row.id)
        return {"deleted": 1}

    if table_name == "seasons" and "id" in payload.primary_key:
        season_row = session.get(Season, int(payload.primary_key["id"]))
        if season_row is None:
            raise HTTPException(status_code=404, detail="Row not found")
        episode_identifiers = list(
            session.scalars(
                select(Episode.id).where(Episode.season_id == season_row.id)
            ).all()
        )
        _delete_polymorphic_children(session, episode_identifiers, [])
        session.delete(season_row)
        session.flush()
        logger.info("Database console deleted season id=%s", season_row.id)
        return {"deleted": 1}

    if table_name == "episodes" and "id" in payload.primary_key:
        episode_row = session.get(Episode, int(payload.primary_key["id"]))
        if episode_row is None:
            raise HTTPException(status_code=404, detail="Row not found")
        _delete_polymorphic_children(session, [episode_row.id], [])
        session.delete(episode_row)
        session.flush()
        logger.info("Database console deleted episode id=%s", episode_row.id)
        return {"deleted": 1}

    if table_name == "movies" and "id" in payload.primary_key:
        movie_row = session.get(Movie, int(payload.primary_key["id"]))
        if movie_row is None:
            raise HTTPException(status_code=404, detail="Row not found")
        _delete_polymorphic_children(session, [], [movie_row.id])
        session.delete(movie_row)
        session.flush()
        logger.info("Database console deleted movie id=%s", movie_row.id)
        return {"deleted": 1}

    result = typing_cast(
        "CursorResult[Any]",
        session.execute(sqlalchemy_delete(table).where(*predicates)),
    )
    session.flush()
    if not result.rowcount:
        raise HTTPException(status_code=404, detail="Row not found")
    logger.info(
        "Database console deleted row in '%s' (%s)", table_name, payload.primary_key
    )
    return {"deleted": int(result.rowcount)}


@database_router.post("/cleanup")
def run_database_cleanup(
    request: Request,
    session: Session = Depends(get_database_session),
) -> dict[str, int]:
    """Remove orphaned libraries, empty series/movies, and dangling media files."""
    agent_configuration = request.app.state.agent_config
    configured_library_names = {
        str(source.get("name", ""))
        for source in agent_configuration.sources.values()
        if source.get("name")
    }
    return cleanup_orphaned_records(session, configured_library_names)
