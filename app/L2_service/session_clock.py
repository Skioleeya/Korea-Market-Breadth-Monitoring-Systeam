from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from app.L1_infra.naver_parser import NaverPhase
from app.L1_infra.trading_calendar import CalendarDaySchedule

SessionState = Literal[
    "IDLE",
    "WAKING",
    "LIVE",
    "STALE",
    "CLOSING",
    "CLOSED",
    "HOLIDAY",
    "HALTED",
]


@dataclass(frozen=True)
class ClockTimingPolicy:
    timezone_name: str
    base_interval_sec: int
    wake_lead_sec: int
    daily_probe_kst: str
    close_settle_delay_sec: int
    close_final_deadline_sec: int
    stale_after_failures: int


def parse_daily_probe_ts(trade_date: str, daily_probe_kst: str, tz: ZoneInfo) -> int:
    dt = datetime.strptime(f"{trade_date} {daily_probe_kst}", "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=tz
    )
    return int(dt.timestamp())


def compute_wake_timestamp(
    day_schedule: CalendarDaySchedule,
    policy: ClockTimingPolicy,
) -> int:
    """
    Determine earliest wake-up timestamp for `day_schedule.trade_date`.
    Always includes `daily_probe_kst` so even a calendar false-holiday still probes Naver once.
    """
    tz = ZoneInfo(policy.timezone_name)
    probe_ts = parse_daily_probe_ts(day_schedule.trade_date, policy.daily_probe_kst, tz)
    if day_schedule.is_session and day_schedule.open_ts is not None:
        return min(probe_ts, day_schedule.open_ts - policy.wake_lead_sec)
    return probe_ts


def next_aligned_slot_ts(now_ts: float, *, base_interval_sec: int) -> int:
    """Return the smallest grid slot strictly >= ceil(now_ts) aligned to base_interval_sec."""
    if base_interval_sec <= 0:
        raise ValueError(f"base_interval_sec must be > 0, got {base_interval_sec}")
    floor_slot = (int(now_ts) // base_interval_sec) * base_interval_sec
    if floor_slot < now_ts:
        return floor_slot + base_interval_sec
    return floor_slot


class SessionStateMachine:
    """
    Deterministic session state machine where Naver Finance `marketStatus` is authoritative
    over local calendar discrepancies.
    """

    def __init__(self, policy: ClockTimingPolicy) -> None:
        self._policy = policy
        self._state: SessionState = "IDLE"
        self._trade_date: str | None = None
        self._halt_reason: str | None = None
        self._consecutive_failures: int = 0
        self._closing_entered_ts: int | None = None
        self._probed_non_session_dates: set[str] = set()
        self._completed_dates: set[str] = set()

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def trade_date(self) -> str | None:
        return self._trade_date

    @property
    def halt_reason(self) -> str | None:
        return self._halt_reason

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def mark_date_completed(self, trade_date: str) -> None:
        self._completed_dates.add(trade_date)

    def on_new_kst_day_if_needed(self, current_kst_date: str) -> bool:
        """Reset terminal daily states (CLOSED / HOLIDAY / HALTED) when KST crosses midnight."""
        if self._trade_date is None or self._trade_date == current_kst_date:
            return False
        if self._state in ("CLOSED", "HOLIDAY", "HALTED", "IDLE"):
            self._state = "IDLE"
            self._trade_date = current_kst_date
            self._halt_reason = None
            self._consecutive_failures = 0
            self._closing_entered_ts = None
            self._completed_dates = {d for d in self._completed_dates if d >= current_kst_date}
            return True
        return False

    def should_wake_from_idle(
        self, now_ts: int, day_schedule: CalendarDaySchedule
    ) -> bool:
        if self._state != "IDLE":
            return False
        if day_schedule.trade_date in self._completed_dates:
            return False
        wake_ts = compute_wake_timestamp(day_schedule, self._policy)
        if now_ts < wake_ts:
            return False
        if not day_schedule.is_session and day_schedule.trade_date in self._probed_non_session_dates:
            return False
        # Do not wake after calendar close + deadline if service started late at night
        return not (
            day_schedule.is_session
            and day_schedule.close_ts is not None
            and now_ts > day_schedule.close_ts + self._policy.close_final_deadline_sec
        )

    def enter_waking(self, trade_date: str, *, is_calendar_session: bool) -> SessionState:
        self._trade_date = trade_date
        self._halt_reason = None
        self._consecutive_failures = 0
        self._closing_entered_ts = None
        if not is_calendar_session:
            self._probed_non_session_dates.add(trade_date)
        self._state = "WAKING"
        return self._state

    def apply_waking_probe(self, naver_phase: NaverPhase, *, now_ts: int) -> SessionState:
        """Transition from WAKING strictly according to Naver Finance's authoritative phase."""
        if self._state != "WAKING":
            raise RuntimeError(f"apply_waking_probe invalid in state {self._state}")
        self._consecutive_failures = 0
        if naver_phase == "HOLIDAY":
            self._state = "HOLIDAY"
        elif naver_phase == "REGULAR_OPEN":
            self._state = "LIVE"
        elif naver_phase == "REGULAR_CLOSED":
            # Service started after regular market closed: capture 1 closing settlement tick
            self._state = "CLOSING"
            self._closing_entered_ts = now_ts
        else:
            # PREOPEN (e.g. 08:55 normal day or 09:00..09:59 on Suneung delayed open): stay WAKING
            self._state = "WAKING"
        return self._state

    def apply_active_poll_success(
        self,
        naver_phase: NaverPhase,
        *,
        slot_ts: int,
        calendar_close_ts: int | None,
    ) -> tuple[SessionState, bool]:
        """
        Process a successful 5s poll during LIVE / STALE / CLOSING.
        Returns `(new_state, is_close_final_tick)`.
        """
        if self._state not in ("LIVE", "STALE", "CLOSING"):
            raise RuntimeError(f"apply_active_poll_success invalid in state {self._state}")

        self._consecutive_failures = 0

        if naver_phase == "REGULAR_CLOSED":
            settle_target = (
                calendar_close_ts + self._policy.close_settle_delay_sec
                if calendar_close_ts is not None
                else slot_ts
            )
            if slot_ts < settle_target:
                # Stay CLOSING during post-close auction settlement so final counts settle cleanly
                if self._closing_entered_ts is None:
                    self._closing_entered_ts = slot_ts
                self._state = "CLOSING"
                return self._state, False
            # Settlement window elapsed and Naver confirms closed -> final value and archive once
            self._state = "CLOSED"
            self._closing_entered_ts = None
            return self._state, True

        if naver_phase == "HOLIDAY":
            self.enter_halted("Naver marketStatus 盘中突变为非交易日 (isTradingDay=false)")
            return self._state, False

        reached_cal_close = calendar_close_ts is not None and slot_ts >= calendar_close_ts
        if self._state == "CLOSING" or reached_cal_close:
            if self._closing_entered_ts is None:
                self._closing_entered_ts = slot_ts
            if slot_ts - self._closing_entered_ts > self._policy.close_final_deadline_sec:
                # Force CLOSED so collected intraday ticks still archive instead of stalling in HALTED
                self._state = "CLOSED"
                self._closing_entered_ts = None
                return self._state, False
            self._state = "CLOSING"
            return self._state, False

        self._state = "LIVE"
        return self._state, False

    def apply_transient_failure(self, *, now_ts: int) -> SessionState:
        """Record timeout / 429 / 5xx failure; mark STALE after threshold and close past deadline."""
        self._consecutive_failures += 1
        if (
            self._state == "CLOSING"
            and self._closing_entered_ts is not None
            and (now_ts - self._closing_entered_ts) > self._policy.close_final_deadline_sec
        ):
            self._state = "CLOSED"
            self._closing_entered_ts = None
            return self._state

        if (
            self._state == "LIVE"
            and self._consecutive_failures >= self._policy.stale_after_failures
        ):
            self._state = "STALE"
        return self._state

    def enter_halted(self, reason: str) -> SessionState:
        self._state = "HALTED"
        self._halt_reason = reason
        return self._state

    def mark_archived_to_idle(self) -> SessionState:
        if self._state != "CLOSED":
            raise RuntimeError(f"mark_archived_to_idle requires CLOSED, got {self._state}")
        if self._trade_date is not None:
            self._completed_dates.add(self._trade_date)
        self._state = "IDLE"
        return self._state
