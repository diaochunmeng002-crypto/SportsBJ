from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "events.db"
WEB_DIR = BASE_DIR / "web"

app = FastAPI(title="SportsBJ API", version="1.0.0")
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

SORT_OPTIONS = {
    "date_desc": "match_date_start DESC, source_order ASC, id ASC",
    "date_asc": "match_date_start ASC, source_order ASC, id ASC",
    "name_asc": "match_name COLLATE NOCASE ASC, source_order ASC",
    "scale_desc": (
        "CAST(NULLIF(match_scale, '') AS INTEGER) DESC, "
        "source_order ASC, id ASC"
    ),
}

LIST_COLUMNS = (
    "id",
    "match_name",
    "match_date_start",
    "match_date_end",
    "match_sport_name",
    "match_category_name",
    "match_level_name",
    "match_scale",
)

SEARCH_COLUMNS = (
    "id",
    "match_name",
    "match_sport_name",
    "match_category_name",
    "match_level_name",
    "match_run_status",
    "stadium",
    "host_unit",
    "match_organizer",
    "match_co_organizer",
    "brief_introduction",
    "match_rules",
)


def ensure_ignored_table() -> None:
    connection = sqlite3.connect(DB_PATH, timeout=5)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ignored_events (
              event_id TEXT PRIMARY KEY,
              ignored_at TEXT NOT NULL
            )
            """
        )
        connection.commit()
    finally:
        connection.close()


ensure_ignored_table()


def open_database() -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_filters(
    *,
    keyword: str,
    level: str,
    status: str,
    sport: str,
    start_date: str,
    end_date: str,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    parameters: list[Any] = []

    if keyword:
        pattern = f"%{escape_like(keyword)}%"
        search = " OR ".join(
            f"{column} LIKE ? ESCAPE '\\'" for column in SEARCH_COLUMNS
        )
        clauses.append(f"({search})")
        parameters.extend([pattern] * len(SEARCH_COLUMNS))

    exact_filters = (
        ("match_level", level),
        ("match_run_status", status),
        ("match_sport_name", sport),
    )
    for column, value in exact_filters:
        if value:
            clauses.append(f"{column} = ?")
            parameters.append(value)

    if start_date:
        clauses.append("match_date_start >= ?")
        parameters.append(start_date)

    if end_date:
        clauses.append("match_date_end <= ?")
        parameters.append(end_date)

    return clauses, parameters


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    connection = open_database()
    try:
        total = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    finally:
        connection.close()

    return {"status": "ok", "total": total}


@app.get("/api/filters")
def filters() -> dict[str, Any]:
    connection = open_database()
    try:
        total = connection.execute(
            """
            SELECT COUNT(*)
            FROM events
            LEFT JOIN ignored_events AS ignored ON ignored.event_id = events.id
            WHERE ignored.event_id IS NULL
            """
        ).fetchone()[0]
        levels = connection.execute(
            """
            SELECT match_level AS value, match_level_name AS label, COUNT(*) AS count
            FROM events
            LEFT JOIN ignored_events AS ignored ON ignored.event_id = events.id
            WHERE ignored.event_id IS NULL
              AND match_level IS NOT NULL AND match_level != ''
            GROUP BY match_level, match_level_name
            ORDER BY CAST(match_level AS INTEGER)
            """
        ).fetchall()
        statuses = connection.execute(
            """
            SELECT match_run_status AS value, COUNT(*) AS count
            FROM events
            LEFT JOIN ignored_events AS ignored ON ignored.event_id = events.id
            WHERE ignored.event_id IS NULL
              AND match_run_status IS NOT NULL AND match_run_status != ''
            GROUP BY match_run_status
            ORDER BY count DESC, match_run_status
            """
        ).fetchall()
        sports = connection.execute(
            """
            SELECT match_sport_name AS value, COUNT(*) AS count
            FROM events
            LEFT JOIN ignored_events AS ignored ON ignored.event_id = events.id
            WHERE ignored.event_id IS NULL
              AND match_sport_name IS NOT NULL AND match_sport_name != ''
            GROUP BY match_sport_name
            ORDER BY count DESC, match_sport_name
            """
        ).fetchall()
    finally:
        connection.close()

    return {
        "total": total,
        "levels": [dict(row) for row in levels],
        "statuses": [dict(row) for row in statuses],
        "sports": [dict(row) for row in sports],
    }


@app.get("/api/events")
def events(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    keyword: str = Query("", max_length=100),
    level: str = Query(""),
    status: str = Query(""),
    sport: str = Query(""),
    start_date: str = Query(""),
    end_date: str = Query(""),
    sort: str = Query("date_desc"),
    include_ignored: bool = Query(False),
) -> dict[str, Any]:
    if sort not in SORT_OPTIONS:
        raise HTTPException(status_code=400, detail="不支持的排序方式")

    clauses, parameters = build_filters(
        keyword=keyword.strip(),
        level=level.strip(),
        status=status.strip(),
        sport=sport.strip(),
        start_date=start_date.strip(),
        end_date=end_date.strip(),
    )
    if not include_ignored:
        clauses.append("ignored.event_id IS NULL")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order_by = SORT_OPTIONS[sort]
    offset = (page - 1) * page_size
    from_clause = (
        "FROM events "
        "LEFT JOIN ignored_events AS ignored ON ignored.event_id = events.id"
    )

    connection = open_database()
    try:
        total = connection.execute(
            f"SELECT COUNT(*) {from_clause} {where}",
            parameters,
        ).fetchone()[0]
        rows = connection.execute(
            f"""
            SELECT {", ".join(LIST_COLUMNS)},
                   CASE WHEN ignored.event_id IS NULL THEN 0 ELSE 1 END AS is_ignored
            {from_clause}
            {where}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            [*parameters, page_size, offset],
        ).fetchall()
    finally:
        connection.close()

    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": math.ceil(total / page_size) if total else 0,
        "sort": sort,
        "records": [dict(row) for row in rows],
    }


@app.get("/api/events/{event_id}")
def event_detail(event_id: str) -> dict[str, Any]:
    connection = open_database()
    try:
        row = connection.execute(
            "SELECT * FROM events WHERE id = ?",
            (event_id,),
        ).fetchone()
        is_ignored = bool(
            connection.execute(
                "SELECT 1 FROM ignored_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        )
    finally:
        connection.close()

    if row is None:
        raise HTTPException(status_code=404, detail="赛事不存在")

    item = dict(row)
    for field in ("addresses_json", "match_imgs_json", "match_files_json"):
        raw = item.pop(field, None)
        try:
            item[field.removesuffix("_json")] = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            item[field.removesuffix("_json")] = []

    item.pop("raw_json", None)
    item.pop("detail_raw_json", None)
    item["source_url"] = (
        "https://www.bjcac.org.cn/details"
        f"?id={event_id}&type=1&columnId=847&columnPid=720"
    )
    item["is_ignored"] = is_ignored
    return item


@app.post("/api/events/{event_id}/ignore")
def ignore_event(event_id: str) -> dict[str, Any]:
    connection = sqlite3.connect(DB_PATH, timeout=5)
    try:
        exists = connection.execute(
            "SELECT 1 FROM events WHERE id = ?",
            (event_id,),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="赛事不存在")

        connection.execute(
            """
            INSERT INTO ignored_events (event_id, ignored_at)
            VALUES (?, ?)
            ON CONFLICT(event_id) DO UPDATE SET ignored_at = excluded.ignored_at
            """,
            (event_id, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        connection.commit()
    finally:
        connection.close()

    return {"id": event_id, "is_ignored": True}


@app.delete("/api/events/{event_id}/ignore")
def unignore_event(event_id: str) -> dict[str, Any]:
    connection = sqlite3.connect(DB_PATH, timeout=5)
    try:
        exists = connection.execute(
            "SELECT 1 FROM events WHERE id = ?",
            (event_id,),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="赛事不存在")

        connection.execute(
            "DELETE FROM ignored_events WHERE event_id = ?",
            (event_id,),
        )
        connection.commit()
    finally:
        connection.close()

    return {"id": event_id, "is_ignored": False}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8080)
