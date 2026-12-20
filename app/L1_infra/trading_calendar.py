from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import holidays

KRX_REGULAR_OPEN = time(9, 0, 0)
KRX_FIRST_SESSION_OPEN = time(10, 0, 0)
KRX_REGULAR_CLOSE = time(15, 30, 0)


class CalendarCoverageError(RuntimeError):
    """Raised when the requested calendar configuration is unsupported."""


@dataclass(frozen=True)
class CalendarDaySchedule:
    trade_date: str
    is_session: bool
    open_ts: int | None
    close_ts: int | None


class KrxTradingCalendar:
    """
    Lightweight KRX equity trading calendar backed by `holidays.financial_holidays("XKRX")`
    (zero pandas/numpy dependency for 1GB e2-micro stability and no expiry cliff).
    Naver Finance `marketStatus` remains authoritative for unannounced holidays or Suneung delay.
    """

    def __init__(self, *, calendar_name: str, timezone_name: str) -> None:
        supported = set(holidays.list_supported_financial())
        if calendar_name not in supported:
            raise CalendarCoverageError(
                f"不支持的交易所日历: {calendar_name!r}，可选包含 XKRX"
            )
        self._calendar_name = calendar_name
        self._tz = ZoneInfo(timezone_name)
        self._holidays = holidays.financial_holidays(calendar_name, years=range(2020, 2035))

    @property
    def library_version(self) -> str:
        return f"holidays-{holidays.__version__}"

    def _ensure_year_loaded(self, year: int) -> None:
        if year not in self._holidays.years:
            self._holidays.years.add(year)

    def _is_trading_day(self, target_date: date) -> bool:
        self._ensure_year_loaded(target_date.year)
        return target_date.weekday() < 5 and target_date not in self._holidays

    def _is_first_session_of_year(self, target_date: date) -> bool:
        probe = date(target_date.year, 1, 1)
        while probe < target_date:
            if self._is_trading_day(probe):
                return False
            probe += timedelta(days=1)
        return True

    def get_day_schedule(self, target_date: date) -> CalendarDaySchedule:
        date_str = target_date.isoformat()
        if not self._is_trading_day(target_date):
            return CalendarDaySchedule(
                trade_date=date_str,
                is_session=False,
                open_ts=None,
                close_ts=None,
            )

        open_clock = (
            KRX_FIRST_SESSION_OPEN
            if target_date.month == 1 and self._is_first_session_of_year(target_date)
            else KRX_REGULAR_OPEN
        )
        open_dt = datetime.combine(target_date, open_clock, tzinfo=self._tz)
        close_dt = datetime.combine(target_date, KRX_REGULAR_CLOSE, tzinfo=self._tz)
        return CalendarDaySchedule(
            trade_date=date_str,
            is_session=True,
            open_ts=int(open_dt.timestamp()),
            close_ts=int(close_dt.timestamp()),
        )
