"""SQLite persistence for normalized bids plus their change history.

One row per (portal, bid_id). Every run upserts and reports what changed:
NEW for a bid seen for the first time, CLOSING_CHANGED when the closing
timestamp moves, STATUS_CHANGED when the portal status flips.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters import Bid

SCHEMA = """
CREATE TABLE IF NOT EXISTS bids (
    portal         TEXT NOT NULL,
    bid_id         TEXT NOT NULL,
    bid_number     TEXT NOT NULL DEFAULT '',
    title          TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT '',
    closing_at     TEXT,
    closing_text   TEXT NOT NULL DEFAULT '',
    region         TEXT NOT NULL DEFAULT '',
    url            TEXT NOT NULL DEFAULT '',
    trade_bucket   TEXT NOT NULL DEFAULT '',
    classification TEXT NOT NULL DEFAULT '',
    bid_type       TEXT NOT NULL DEFAULT '',
    description    TEXT NOT NULL DEFAULT '',
    categories     TEXT NOT NULL DEFAULT '',
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    PRIMARY KEY (portal, bid_id)
);

CREATE TABLE IF NOT EXISTS changes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    portal      TEXT NOT NULL,
    bid_id      TEXT NOT NULL,
    change_type TEXT NOT NULL,
    field       TEXT NOT NULL DEFAULT '',
    old_value   TEXT,
    new_value   TEXT,
    detected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    portals        INTEGER NOT NULL DEFAULT 0,
    fetched        INTEGER NOT NULL DEFAULT 0,
    new_bids       INTEGER NOT NULL DEFAULT 0,
    changed        INTEGER NOT NULL DEFAULT 0,
    trade          INTEGER NOT NULL DEFAULT 0,
    filtered_trade INTEGER NOT NULL DEFAULT 0,
    errors         INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_bids_closing ON bids (closing_at);
CREATE INDEX IF NOT EXISTS idx_bids_region_closing ON bids (region, closing_at);
CREATE INDEX IF NOT EXISTS idx_bids_bucket ON bids (trade_bucket);
CREATE INDEX IF NOT EXISTS idx_changes_bid ON changes (portal, bid_id);
"""

CHANGE_TYPES = ("NEW", "CLOSING_CHANGED", "STATUS_CHANGED")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class UpsertResult:
    created: bool = False
    closing_changed: bool = False
    status_changed: bool = False

    @property
    def changed(self) -> bool:
        return self.closing_changed or self.status_changed


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _log_change(
        self,
        bid: Bid,
        change_type: str,
        field: str,
        old: str | None,
        new: str | None,
        now: str,
    ) -> None:
        self.conn.execute(
            "INSERT INTO changes (portal, bid_id, change_type, field, old_value,"
            " new_value, detected_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bid.portal, bid.bid_id, change_type, field, old, new, now),
        )

    def upsert(self, bid: Bid, now: str | None = None) -> UpsertResult:
        now = now or utc_now()
        row = self.conn.execute(
            "SELECT closing_at, status FROM bids WHERE portal = ? AND bid_id = ?",
            (bid.portal, bid.bid_id),
        ).fetchone()

        result = UpsertResult()
        if row is None:
            result.created = True
            self.conn.execute(
                """
                INSERT INTO bids (portal, bid_id, bid_number, title, status,
                    closing_at, closing_text, region, url, trade_bucket,
                    classification, bid_type, description, categories,
                    first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid.portal, bid.bid_id, bid.bid_number, bid.title, bid.status,
                    bid.closing_at, bid.closing_text, bid.region, bid.url,
                    bid.trade_bucket, bid.classification, bid.bid_type,
                    bid.description, bid.categories, now, now,
                ),
            )
            self._log_change(bid, "NEW", "title", None, bid.title, now)
        else:
            if row["closing_at"] != bid.closing_at:
                result.closing_changed = True
                self._log_change(
                    bid, "CLOSING_CHANGED", "closing_at",
                    row["closing_at"], bid.closing_at, now,
                )
            if (row["status"] or "") != (bid.status or ""):
                result.status_changed = True
                self._log_change(
                    bid, "STATUS_CHANGED", "status", row["status"], bid.status, now,
                )
            self.conn.execute(
                """
                UPDATE bids SET bid_number = ?, title = ?, status = ?,
                    closing_at = ?, closing_text = ?, region = ?, url = ?,
                    trade_bucket = ?, classification = ?, bid_type = ?,
                    description = ?, categories = ?, last_seen = ?
                WHERE portal = ? AND bid_id = ?
                """,
                (
                    bid.bid_number, bid.title, bid.status, bid.closing_at,
                    bid.closing_text, bid.region, bid.url, bid.trade_bucket,
                    bid.classification, bid.bid_type, bid.description,
                    bid.categories, now, bid.portal, bid.bid_id,
                ),
            )
        return result

    def start_run(self, now: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs (started_at) VALUES (?)", (now or utc_now(),)
        )
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, counts: dict, now: str | None = None) -> None:
        self.conn.execute(
            """
            UPDATE runs SET finished_at = ?, portals = ?, fetched = ?,
                new_bids = ?, changed = ?, trade = ?, filtered_trade = ?,
                errors = ? WHERE id = ?
            """,
            (
                now or utc_now(), counts.get("portals", 0), counts.get("fetched", 0),
                counts.get("new", 0), counts.get("changed", 0), counts.get("trade", 0),
                counts.get("filtered_trade", 0), counts.get("errors", 0), run_id,
            ),
        )
        self.conn.commit()

    def commit(self) -> None:
        self.conn.commit()

    def bids_in_window(
        self,
        days: int = 14,
        region: str = "all",
        bucket: str = "all",
        now: datetime | None = None,
    ) -> list[sqlite3.Row]:
        now = now or datetime.now(timezone.utc)
        start = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        end = (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sql = (
            "SELECT * FROM bids WHERE lower(status) LIKE 'open%' "
            "AND closing_at IS NOT NULL AND closing_at >= ? AND closing_at <= ? "
        )
        params: list[str] = [start, end]
        if region and region != "all":
            sql += "AND region = ? "
            params.append(region)
        if bucket and bucket != "all":
            sql += "AND trade_bucket = ? "
            params.append(bucket)
        else:
            sql += "AND trade_bucket != 'other_non_trade' "
        sql += "ORDER BY closing_at ASC, portal ASC, title ASC"
        return list(self.conn.execute(sql, params))

    def open_bids_baseline(
        self,
        min_days: int = 3,
        max_days: int = 60,
        region: str = "all",
        bucket: str = "all",
        now: datetime | None = None,
    ) -> list[sqlite3.Row]:
        now = now or datetime.now(timezone.utc)
        start = (now + timedelta(days=min_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = (now + timedelta(days=max_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sql = (
            "SELECT * FROM bids WHERE lower(status) LIKE 'open%' "
            "AND closing_at IS NOT NULL AND closing_at >= ? AND closing_at <= ? "
        )
        params: list[str] = [start, end]
        if region and region != "all":
            sql += "AND region = ? "
            params.append(region)
        if bucket and bucket != "all":
            sql += "AND trade_bucket = ? "
            params.append(bucket)
        else:
            sql += "AND trade_bucket != 'other_non_trade' "
        sql += "ORDER BY closing_at ASC, portal ASC, title ASC"
        return list(self.conn.execute(sql, params))

    def counts(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT trade_bucket, COUNT(*) AS n FROM bids GROUP BY trade_bucket"
        ).fetchall()
        return {row["trade_bucket"]: row["n"] for row in rows}

    def changes_since(self, since: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM changes WHERE detected_at >= ? ORDER BY id DESC",
                (since,),
            )
        )

    def alertable_changes(
        self, since: str, now: str | None = None
    ) -> list[sqlite3.Row]:
        """Trade bids with a NEW or CLOSING_CHANGED event after ``since``.

        Rows are joined to the current bid state so a bid that is no longer a
        trade, or that is closed and in the past, never reaches the notifier.
        """
        now = now or utc_now()
        return list(
            self.conn.execute(
                """
                SELECT c.change_type, c.old_value, c.new_value, c.detected_at,
                       b.portal, b.bid_id, b.bid_number, b.title, b.status,
                       b.closing_at, b.url, b.trade_bucket
                FROM changes c
                JOIN bids b ON b.portal = c.portal AND b.bid_id = c.bid_id
                WHERE c.detected_at > ?
                  AND c.change_type IN ('NEW', 'CLOSING_CHANGED')
                  AND b.trade_bucket != 'other_non_trade'
                  AND (lower(b.status) LIKE 'open%' OR b.closing_at >= ?)
                ORDER BY b.closing_at ASC, c.id DESC
                """,
                (since, now),
            )
        )
