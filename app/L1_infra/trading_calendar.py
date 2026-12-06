from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd


class CalendarCoverageError(RuntimeError):
    """Raised when the requested date exceeds exchange_calendars precomputed bounds."""


@dataclass(frozen=True)
class CalendarDaySchedule:
    trade_date: str
    is_session: bool
    open_ts: int | None
    close_ts: int | None


class KrxTradingCalendar:
    """Thin wrapper around exchange_calendars XKRX used solely for wake-up pre-scheduling."""

    def __init__(self, *, calendar_name: str, timezone_name: str) -> None:
        self._tz = ZoneInfo(timezone_name)
        self._cal = xcals.get_calendar(calendar_name)
        self._first_date: date = self._cal.first_session.date()
        self._last_date: date = self._cal.last_session.date()

    @property
    def library_version(self) -> str:
        return str(xcals.__version__)

    def assert_date_covered(self, target_date: date) -> None:
        if target_date < self._first_date or target_date > self._last_date:
            raise CalendarCoverageError(
                f"日期 {target_date.isoformat()} 超出日历预计算覆盖范围 "
                f"[{self._first_date.isoformat()}, {self._last_date.isoformat()}]"
            )

    def get_day_schedule(self, target_date: date) -> CalendarDaySchedule:
        self.assert_date_covered(target_date)
        date_str = target_date.isoformat()
        ts_label = pd.Timestamp(date_str)
        if not bool(self._cal.is_session(ts_label)):
            return CalendarDaySchedule(
                trade_date=date_str,
                is_session=False,
                open_ts=None,
                close_ts=None,
            )

        open_dt: datetime = self._cal.session_open(ts_label).to_pydatetime().astimezone(self._tz)
        close_dt: datetime = self._cal.session_close(ts_label).to_pydatetime().astimezone(self._tz)
        return CalendarDaySchedule(
            trade_date=date_str,
            is_session=True,
            open_ts=int(open_dt.timestamp()),
            close_ts=int(close_dt.timestamp()),
        )
