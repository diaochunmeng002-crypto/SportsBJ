from __future__ import annotations

import html
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

API_BASE = "https://www.bjcac.org.cn/api"
DB_PATH = Path(__file__).resolve().with_name("events.db")
PAGE_SIZE = 12
DELAY_SECONDS = 0.2
DATE_OVERRIDES = {
    "7639": ("2000-01-01", "2000-01-01"),
}

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY,
  source_page INTEGER NOT NULL,
  source_order INTEGER NOT NULL,
  match_name TEXT,
  match_year TEXT,
  match_date_start TEXT,
  match_date_end TEXT,
  match_run_status TEXT,
  match_sport TEXT,
  match_sport_name TEXT,
  match_category TEXT,
  match_category_name TEXT,
  match_level TEXT,
  match_level_name TEXT,
  match_scale TEXT,
  match_organizer TEXT,
  match_co_organizer TEXT,
  host_unit TEXT,
  register_date_start TEXT,
  register_date_end TEXT,
  stadium TEXT,
  addresses_json TEXT,
  raw_json TEXT NOT NULL,
  brief_introduction_html TEXT,
  brief_introduction TEXT,
  match_rules_html TEXT,
  match_rules TEXT,
  match_imgs_json TEXT,
  rules_files TEXT,
  info_files TEXT,
  match_files_json TEXT,
  detail_raw_json TEXT,
  detail_fetched_at TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ignored_events (
  event_id TEXT PRIMARY KEY,
  ignored_at TEXT NOT NULL
)
"""

UPSERT_EVENT_SQL = """
INSERT INTO events (
  id, source_page, source_order,
  match_name, match_year, match_date_start, match_date_end,
  match_run_status, match_sport, match_sport_name, match_category,
  match_category_name, match_level, match_level_name, match_scale,
  match_organizer, match_co_organizer, host_unit,
  register_date_start, register_date_end, stadium, addresses_json,
  raw_json, first_seen_at, last_seen_at
) VALUES (
  ?, ?, ?,
  ?, ?, ?, ?,
  ?, ?, ?, ?,
  ?, ?, ?, ?,
  ?, ?, ?,
  ?, ?, ?, ?,
  ?, ?, ?
)
ON CONFLICT(id) DO UPDATE SET
  source_page = excluded.source_page,
  source_order = excluded.source_order,
  match_name = excluded.match_name,
  match_year = excluded.match_year,
  match_date_start = excluded.match_date_start,
  match_date_end = excluded.match_date_end,
  match_run_status = excluded.match_run_status,
  match_sport = excluded.match_sport,
  match_sport_name = excluded.match_sport_name,
  match_category = excluded.match_category,
  match_category_name = excluded.match_category_name,
  match_level = excluded.match_level,
  match_level_name = excluded.match_level_name,
  match_scale = excluded.match_scale,
  match_organizer = excluded.match_organizer,
  match_co_organizer = excluded.match_co_organizer,
  host_unit = excluded.host_unit,
  register_date_start = excluded.register_date_start,
  register_date_end = excluded.register_date_end,
  stadium = excluded.stadium,
  addresses_json = excluded.addresses_json,
  raw_json = excluded.raw_json,
  last_seen_at = excluded.last_seen_at
"""

UPDATE_DETAIL_SQL = """
UPDATE events SET
  brief_introduction_html = ?,
  brief_introduction = ?,
  match_rules_html = ?,
  match_rules = ?,
  match_imgs_json = ?,
  rules_files = ?,
  info_files = ?,
  match_files_json = ?,
  detail_raw_json = ?,
  detail_fetched_at = ?
WHERE id = ?
"""

UPDATE_NORMALIZED_FROM_DETAIL_SQL = """
UPDATE events SET
  match_name = COALESCE(NULLIF(?, ''), match_name),
  match_date_start = COALESCE(NULLIF(?, ''), match_date_start),
  match_date_end = COALESCE(NULLIF(?, ''), match_date_end),
  match_run_status = COALESCE(NULLIF(?, ''), match_run_status),
  match_sport = COALESCE(NULLIF(?, ''), match_sport),
  match_sport_name = COALESCE(NULLIF(?, ''), match_sport_name),
  match_category = COALESCE(NULLIF(?, ''), match_category),
  match_category_name = COALESCE(NULLIF(?, ''), match_category_name),
  match_level = COALESCE(NULLIF(?, ''), match_level),
  match_level_name = COALESCE(NULLIF(?, ''), match_level_name),
  match_scale = COALESCE(NULLIF(?, ''), match_scale),
  match_organizer = COALESCE(NULLIF(?, ''), match_organizer),
  match_co_organizer = COALESCE(NULLIF(?, ''), match_co_organizer),
  host_unit = COALESCE(NULLIF(?, ''), host_unit),
  stadium = COALESCE(NULLIF(?, ''), stadium),
  addresses_json = COALESCE(NULLIF(?, ''), addresses_json)
WHERE id = ?
"""


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def html_to_text(value: str | None) -> str:
    if not value:
        return ""

    text = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1>",
        "",
        str(value),
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(r"<img\b[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<li\b[^>]*>", "• ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"</(?:p|div|li|tr|h[1-6]|section|blockquote)>",
        "\n",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\r", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def request_json(
    url: str,
    *,
    body: dict[str, Any] | None = None,
    label: str,
) -> dict[str, Any]:
    data = None
    headers = {
        "Accept": "application/json",
        "User-Agent": "SportsBJ/1.0",
    }

    if body is not None:
        data = json_text(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(
        url,
        data=data,
        headers=headers,
        method="POST" if data is not None else "GET",
    )

    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.load(response)
            break
        except (HTTPError, URLError, TimeoutError) as error:
            last_error = error
            if attempt < 2:
                time.sleep(1)
    else:
        if isinstance(last_error, HTTPError):
            raise RuntimeError(f"{label}失败：HTTP {last_error.code}") from last_error
        raise RuntimeError(f"{label}失败：{last_error}") from last_error

    if payload.get("code") != 200:
        message = payload.get("msg", payload.get("code"))
        raise RuntimeError(f"{label}失败：{message}")

    return payload


def fetch_list_page(page_no: int) -> dict[str, Any]:
    payload = request_json(
        f"{API_BASE}/getMatchBasicInfo",
        body={
            "pageNo": page_no,
            "pageSize": PAGE_SIZE,
            "matchYear": "",
            "matchMonth": "",
            "matchProperty": "",
            "matchLevel": "",
            "matchSport": "",
            "matchName": "",
            "matchSportCollection": "",
            "matchAddressDistrict": "",
        },
        label=f"请求列表第 {page_no} 页",
    )
    return payload["data"]["result"]


def fetch_event_detail(match_id: str) -> dict[str, Any] | None:
    payload = request_json(
        f"{API_BASE}/eventIntroduction?matchId={quote(str(match_id), safe='')}",
        label=f"请求赛事 {match_id} 详情",
    )
    return payload["data"].get("result")


def existing_event_ids(
    connection: sqlite3.Connection,
    match_ids: list[str],
) -> set[str]:
    if not match_ids:
        return set()

    placeholders = ",".join("?" for _ in match_ids)
    rows = connection.execute(
        f"SELECT id FROM events WHERE id IN ({placeholders})",
        match_ids,
    ).fetchall()
    return {row[0] for row in rows}


def save_list_records(
    connection: sqlite3.Connection,
    records: list[dict[str, Any]],
    page_no: int,
    seen_at: str,
    skip_ids: set[str] | None = None,
) -> int:
    rows = []
    skip_ids = skip_ids or set()

    for index, record in enumerate(records):
        if record.get("id") in skip_ids:
            continue

        match_id = record.get("id")
        match_date_start, match_date_end = DATE_OVERRIDES.get(
            str(match_id),
            (record.get("matchDateStart"), record.get("matchDateEnd")),
        )
        addresses = record.get("addresses")
        if not isinstance(addresses, list):
            addresses = []

        stadiums = [
            item.get("matchAddressStadium")
            for item in addresses
            if item.get("matchAddressStadium")
        ]

        rows.append(
            (
                match_id,
                page_no,
                (page_no - 1) * PAGE_SIZE + index + 1,
                record.get("matchName"),
                record.get("matchYear"),
                match_date_start,
                match_date_end,
                record.get("matchRunStatus"),
                record.get("matchSport"),
                record.get("matchSport_dictText"),
                record.get("matchCategory"),
                record.get("matchCategory_dictText"),
                record.get("matchLevel"),
                record.get("matchLevel_dictText"),
                record.get("matchScale"),
                record.get("matchOrganizer"),
                record.get("matchCoOrganizer"),
                record.get("hostUnit"),
                record.get("registerDateStart"),
                record.get("registerDateEnd"),
                "；".join(stadiums) or None,
                json_text(addresses),
                json_text(record),
                seen_at,
                seen_at,
            )
        )

    with connection:
        connection.executemany(UPSERT_EVENT_SQL, rows)

    return len(rows)


def save_detail(
    connection: sqlite3.Connection,
    match_id: str,
    detail: dict[str, Any] | None,
    fetched_at: str,
) -> None:
    intro_html = detail.get("matchBriefIntroduction") if detail else None
    rules_html = detail.get("matchRules") if detail else None

    parameters = (
        intro_html,
        html_to_text(intro_html),
        rules_html,
        html_to_text(rules_html),
        json_text(detail.get("matchImgs", []) if detail else []),
        detail.get("rulesFiles") if detail else None,
        detail.get("infoFiles") if detail else None,
        json_text(detail.get("matchFiles", []) if detail else []),
        json_text(detail),
        fetched_at,
        match_id,
    )
    normalized = normalized_detail_values(match_id, detail)

    with connection:
        connection.execute(UPDATE_DETAIL_SQL, parameters)
        connection.execute(UPDATE_NORMALIZED_FROM_DETAIL_SQL, normalized)


def nonempty_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalized_detail_values(
    match_id: str,
    detail: dict[str, Any] | None,
) -> tuple[Any, ...]:
    detail = detail or {}
    override = DATE_OVERRIDES.get(str(match_id))
    match_date_start = detail.get("matchDateStart")
    match_date_end = detail.get("matchDateEnd")

    if override:
        match_date_start, match_date_end = override

    addresses = detail.get("addresses")
    if not isinstance(addresses, list):
        addresses = []
    stadiums = [
        item.get("matchAddressStadium")
        for item in addresses
        if item.get("matchAddressStadium")
    ]

    return (
        nonempty_text(detail.get("matchName")),
        nonempty_text(match_date_start),
        nonempty_text(match_date_end),
        nonempty_text(detail.get("matchRunStatus")),
        nonempty_text(detail.get("matchSport")),
        nonempty_text(detail.get("matchSport_dictText")),
        nonempty_text(detail.get("matchCategory")),
        nonempty_text(detail.get("matchCategory_dictText")),
        nonempty_text(detail.get("matchLevel")),
        nonempty_text(detail.get("matchLevel_dictText")),
        nonempty_text(detail.get("matchScale")),
        nonempty_text(detail.get("matchOrganizer")),
        nonempty_text(detail.get("matchCoOrganizer")),
        nonempty_text(detail.get("hostUnit")),
        "；".join(stadiums) or None,
        json_text(addresses) if addresses else None,
        str(match_id),
    )


def main(*, incremental: bool = False) -> None:
    connection = sqlite3.connect(DB_PATH)
    connection.executescript(CREATE_TABLE_SQL)

    seen_at = utc_now()
    page_no = 1
    total_pages = 1
    event_count = 0
    detail_count = 0
    pages_scanned = 0

    try:
        while page_no <= total_pages:
            result = fetch_list_page(page_no)
            records = result.get("records") or []
            pages_scanned += 1

            if incremental:
                record_ids = [record["id"] for record in records if record.get("id")]
                known_ids = existing_event_ids(connection, record_ids)

                if record_ids and len(known_ids) == len(set(record_ids)):
                    print(
                        f"第 {page_no} 页的 {len(set(record_ids))} 条赛事均已存在，"
                        "已接上历史数据，停止翻页。"
                    )
                    break

                records_to_fetch = [
                    record
                    for record in records
                    if record.get("id") not in known_ids
                ]
            else:
                known_ids = set()
                records_to_fetch = records

            save_list_records(
                connection,
                records,
                page_no,
                seen_at,
                skip_ids=known_ids,
            )

            for record in records_to_fetch:
                detail = fetch_event_detail(record["id"])
                save_detail(connection, record["id"], detail, seen_at)
                event_count += 1
                if detail:
                    detail_count += 1
                time.sleep(DELAY_SECONDS)

            total_pages = int(result.get("pages") or 0)
            page_no += 1
    finally:
        connection.close()

    if incremental:
        print(
            f"完成：扫描 {pages_scanned} 页，新增 {event_count} 条，"
            f"成功获取详情 {detail_count} 条，数据库 {DB_PATH}"
        )
    else:
        print(
            f"完成：全部页面共 {event_count} 条，"
            f"成功获取详情 {detail_count} 条，数据库 {DB_PATH}"
        )


if __name__ == "__main__":
    main(incremental=True)
