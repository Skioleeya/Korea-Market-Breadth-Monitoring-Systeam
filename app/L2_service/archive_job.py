from __future__ import annotations

from pathlib import Path

from app.L1_infra.archive_reader import archive_exists
from app.L1_infra.archive_writer import write_day_archive_gz
from app.L1_infra.sqlite_repo import SqliteTickRepository


class ArchiveJob:
    """Exports completed trading days from SQLite (the ground-truth source) into .json.gz."""

    def __init__(self, repo: SqliteTickRepository, archive_dir: Path) -> None:
        self._repo = repo
        self._archive_dir = archive_dir

    def archive_trade_date(self, trade_date: str) -> Path | None:
        """Idempotently export `trade_date` ticks from SQLite to YYYY-MM-DD.json.gz."""
        ticks = self._repo.fetch_ticks_by_date(trade_date)
        if not ticks:
            return None
        return write_day_archive_gz(self._archive_dir, trade_date, ticks)

    def backfill_unarchived_past_days(self, *, current_kst_date: str) -> list[str]:
        """
        On startup, scan SQLite for any prior date (< current_kst_date) or any date that already
        captured `is_close_final` without a corresponding .json.gz, and archive it idempotently.
        """
        archived_now: list[str] = []
        for db_date in self._repo.list_distinct_dates():
            if archive_exists(self._archive_dir, db_date):
                continue
            ticks = self._repo.fetch_ticks_by_date(db_date)
            if not ticks:
                continue
            is_past_day = db_date < current_kst_date
            has_close_final = any(t.is_close_final for t in ticks)
            if is_past_day or has_close_final:
                write_day_archive_gz(self._archive_dir, db_date, ticks)
                archived_now.append(db_date)
        return archived_now
