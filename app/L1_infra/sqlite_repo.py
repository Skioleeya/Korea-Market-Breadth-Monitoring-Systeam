from __future__ import annotations

import sqlite3
from pathlib import Path

from app.L0_domain.tick import RawTick

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS breadth_ticks (
    slot_ts        INTEGER PRIMARY KEY,
    fetched_at_ms  INTEGER NOT NULL,
    trade_date     TEXT NOT NULL,
    is_close_final INTEGER NOT NULL,
    kp_adv         INTEGER NOT NULL,
    kp_dec         INTEGER NOT NULL,
    kp_steady      INTEGER NOT NULL,
    kp_up          INTEGER NOT NULL,
    kp_lo          INTEGER NOT NULL,
    kq_adv         INTEGER NOT NULL,
    kq_dec         INTEGER NOT NULL,
    kq_steady      INTEGER NOT NULL,
    kq_up          INTEGER NOT NULL,
    kq_lo          INTEGER NOT NULL,
    latency_ms     INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_breadth_trade_date ON breadth_ticks(trade_date);
"""


def _row_to_raw_tick(row: sqlite3.Row) -> RawTick:
    return RawTick(
        slot_ts=int(row["slot_ts"]),
        fetched_at_ms=int(row["fetched_at_ms"]),
        trade_date=str(row["trade_date"]),
        is_close_final=bool(row["is_close_final"]),
        kp_adv=int(row["kp_adv"]),
        kp_dec=int(row["kp_dec"]),
        kp_steady=int(row["kp_steady"]),
        kp_up=int(row["kp_up"]),
        kp_lo=int(row["kp_lo"]),
        kq_adv=int(row["kq_adv"]),
        kq_dec=int(row["kq_dec"]),
        kq_steady=int(row["kq_steady"]),
        kq_up=int(row["kq_up"]),
        kq_lo=int(row["kq_lo"]),
        latency_ms=int(row["latency_ms"]),
    )


class SqliteTickRepository:
    """Synchronous SQLite WAL repository storing 5s ground-truth breadth ticks."""

    def __init__(self, db_path: Path, *, busy_timeout_ms: int) -> None:
        if busy_timeout_ms <= 0:
            raise ValueError(f"busy_timeout_ms must be > 0, got {busy_timeout_ms}")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode = WAL;")
        self._conn.execute("PRAGMA synchronous = NORMAL;")
        self._conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def verify_writable(self) -> None:
        """Execute an immediate transaction check during WAKING pre-flight."""
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE;")

    def upsert_tick(self, tick: RawTick) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO breadth_ticks (
                    slot_ts, fetched_at_ms, trade_date, is_close_final,
                    kp_adv, kp_dec, kp_steady, kp_up, kp_lo,
                    kq_adv, kq_dec, kq_steady, kq_up, kq_lo, latency_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slot_ts) DO UPDATE SET
                    fetched_at_ms = excluded.fetched_at_ms,
                    trade_date = excluded.trade_date,
                    is_close_final = excluded.is_close_final,
                    kp_adv = excluded.kp_adv,
                    kp_dec = excluded.kp_dec,
                    kp_steady = excluded.kp_steady,
                    kp_up = excluded.kp_up,
                    kp_lo = excluded.kp_lo,
                    kq_adv = excluded.kq_adv,
                    kq_dec = excluded.kq_dec,
                    kq_steady = excluded.kq_steady,
                    kq_up = excluded.kq_up,
                    kq_lo = excluded.kq_lo,
                    latency_ms = excluded.latency_ms
                """,
                (
                    tick.slot_ts,
                    tick.fetched_at_ms,
                    tick.trade_date,
                    1 if tick.is_close_final else 0,
                    tick.kp_adv,
                    tick.kp_dec,
                    tick.kp_steady,
                    tick.kp_up,
                    tick.kp_lo,
                    tick.kq_adv,
                    tick.kq_dec,
                    tick.kq_steady,
                    tick.kq_up,
                    tick.kq_lo,
                    tick.latency_ms,
                ),
            )

    def fetch_ticks_by_date(self, trade_date: str) -> list[RawTick]:
        cursor = self._conn.execute(
            "SELECT * FROM breadth_ticks WHERE trade_date = ? ORDER BY slot_ts ASC",
            (trade_date,),
        )
        return [_row_to_raw_tick(r) for r in cursor.fetchall()]

    def list_distinct_dates(self) -> list[str]:
        cursor = self._conn.execute(
            "SELECT DISTINCT trade_date FROM breadth_ticks ORDER BY trade_date ASC"
        )
        return [str(r["trade_date"]) for r in cursor.fetchall()]

    def delete_ticks_for_date(self, trade_date: str) -> int:
        """Delete hot rows for a single archived trade_date."""
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM breadth_ticks WHERE trade_date = ?",
                (trade_date,),
            )
        return int(cursor.rowcount)
