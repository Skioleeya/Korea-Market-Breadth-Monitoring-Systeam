from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.L0_domain.tick import RawTick
from app.L1_infra.config_loader import ScheduleConfig
from app.L1_infra.naver_client import NaverClient, UpstreamPollBundle
from app.L1_infra.naver_parser import UpstreamContractError, UpstreamTransientError
from app.L1_infra.sqlite_repo import SqliteTickRepository
from app.L1_infra.trading_calendar import CalendarCoverageError, KrxTradingCalendar
from app.L2_service.archive_job import ArchiveJob
from app.L2_service.day_buffer import DayBuffer
from app.L2_service.session_clock import (
    SessionState,
    SessionStateMachine,
    next_aligned_slot_ts,
)

logger = logging.getLogger(__name__)

OnTickCallback = Callable[[RawTick], None]
OnStatusCallback = Callable[[SessionState, str | None, int | None, int | None], None]


@dataclass(frozen=True)
class CollectorHealthSnapshot:
    session_status: SessionState
    halt_reason: str | None
    trade_date: str | None
    tick_count_today: int
    last_slot_ts: int | None
    next_slot_ts: int | None
    consecutive_failures: int
    last_latency_ms: int | None
    calendar_version: str


class CollectOrchestrator:
    """
    Coordinates KRX calendar wake-up, Naver authoritative status alignment,
    5s grid-aligned collection, SQLite persistence, archiving, and callback emission.
    """

    def __init__(
        self,
        *,
        schedule_cfg: ScheduleConfig,
        calendar: KrxTradingCalendar,
        naver_client: NaverClient,
        repo: SqliteTickRepository,
        day_buffer: DayBuffer,
        clock: SessionStateMachine,
        archive_job: ArchiveJob,
        retain_hot_days: int,
        on_tick: OnTickCallback,
        on_status: OnStatusCallback,
        now_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], asyncio.Future[None]] = asyncio.sleep,
    ) -> None:
        self._cfg = schedule_cfg
        self._tz = ZoneInfo(schedule_cfg.timezone)
        self._calendar = calendar
        self._client = naver_client
        self._repo = repo
        self._buffer = day_buffer
        self._clock = clock
        self._archive_job = archive_job
        self._retain_hot_days = retain_hot_days
        self._on_tick = on_tick
        self._on_status = on_status
        self._now_fn = now_fn
        self._sleep_fn = sleep_fn
        self._last_latency_ms: int | None = None
        self._next_slot_ts: int | None = None

    def _now_kst_dt(self) -> datetime:
        return datetime.fromtimestamp(self._now_fn(), tz=self._tz)

    def bootstrap_from_storage(self) -> None:
        """Restore today's ticks from SQLite into DayBuffer, backfill archives, and prune old rows."""
        today_str = self._now_kst_dt().date().isoformat()
        self._archive_job.backfill_unarchived_past_days(current_kst_date=today_str)
        self._archive_job.prune_archived_hot_rows(
            retain_hot_days=self._retain_hot_days, current_kst_date=today_str
        )
        existing_ticks = self._repo.fetch_ticks_by_date(today_str)
        self._buffer.reset_for_date(today_str, existing_ticks)
        if existing_ticks:
            self._last_latency_ms = existing_ticks[-1].latency_ms
            if any(t.is_close_final for t in existing_ticks):
                self._clock.mark_date_completed(today_str)

    def get_health_snapshot(self) -> CollectorHealthSnapshot:
        return CollectorHealthSnapshot(
            session_status=self._clock.state,
            halt_reason=self._clock.halt_reason,
            trade_date=self._buffer.trade_date or self._clock.trade_date,
            tick_count_today=self._buffer.tick_count,
            last_slot_ts=self._buffer.last_slot_ts,
            next_slot_ts=self._next_slot_ts,
            consecutive_failures=self._clock.consecutive_failures,
            last_latency_ms=self._last_latency_ms,
            calendar_version=self._calendar.library_version,
        )

    def _emit_status_if_changed(self, prev: SessionState, reason: str | None = None) -> None:
        cur = self._clock.state
        if cur != prev or reason is not None:
            self._on_status(
                cur,
                reason or self._clock.halt_reason,
                self._buffer.last_slot_ts,
                self._next_slot_ts,
            )

    def _build_raw_tick(
        self, bundle: UpstreamPollBundle, *, slot_ts: int, trade_date: str, is_close_final: bool
    ) -> RawTick:
        kp = bundle.counts_by_market["KOSPI"]
        kq = bundle.counts_by_market["KOSDAQ"]
        return RawTick(
            slot_ts=slot_ts,
            fetched_at_ms=int(self._now_fn() * 1000),
            trade_date=trade_date,
            is_close_final=is_close_final,
            kp_adv=kp.rise_count,
            kp_dec=kp.fall_count,
            kp_steady=kp.steady_count,
            kp_up=kp.upper_count,
            kp_lo=kp.lower_count,
            kq_adv=kq.rise_count,
            kq_dec=kq.fall_count,
            kq_steady=kq.steady_count,
            kq_up=kq.upper_count,
            kq_lo=kq.lower_count,
            latency_ms=bundle.latency_ms,
        )

    async def step_once(self) -> float:
        """Execute one state-machine step and return seconds to sleep before the next step."""
        now_dt = self._now_kst_dt()
        now_ts = int(now_dt.timestamp())
        today_str = now_dt.date().isoformat()

        prev_state = self._clock.state
        if self._clock.on_new_kst_day_if_needed(today_str):
            if self._buffer.trade_date != today_str:
                self._buffer.reset_for_date(today_str)
            self._emit_status_if_changed(prev_state)

        try:
            day_sched = self._calendar.get_day_schedule(now_dt.date())
        except CalendarCoverageError as exc:
            prev = self._clock.state
            self._next_slot_ts = None
            self._clock.enter_halted(str(exc))
            self._emit_status_if_changed(prev, str(exc))
            return float(self._cfg.idle_check_sec)

        state = self._clock.state

        if state in ("HOLIDAY", "HALTED"):
            self._next_slot_ts = None
            return float(self._cfg.idle_check_sec)

        if state == "IDLE":
            self._next_slot_ts = None
            if self._clock.should_wake_from_idle(now_ts, day_sched):
                prev = self._clock.state
                self._clock.enter_waking(today_str, is_calendar_session=day_sched.is_session)
                if self._buffer.trade_date != today_str:
                    self._buffer.reset_for_date(
                        today_str, self._repo.fetch_ticks_by_date(today_str)
                    )
                self._emit_status_if_changed(prev)
                return 0.0
            return float(self._cfg.idle_check_sec)

        if state == "WAKING":
            return await self._step_waking(now_ts)

        if state in ("LIVE", "STALE", "CLOSING"):
            return await self._step_active_slot(day_sched.close_ts)

        if state == "CLOSED":
            self._next_slot_ts = None
            trade_date = self._buffer.trade_date or today_str
            self._archive_job.archive_trade_date(trade_date)
            self._archive_job.prune_archived_hot_rows(
                retain_hot_days=self._retain_hot_days, current_kst_date=today_str
            )
            prev = self._clock.state
            self._clock.mark_archived_to_idle()
            self._emit_status_if_changed(prev)
            return float(self._cfg.idle_check_sec)

        return float(self._cfg.idle_check_sec)

    async def _step_waking(self, now_ts: int) -> float:
        prev = self._clock.state
        try:
            self._repo.verify_writable()
            bundle = await self._client.fetch_poll_bundle()
            self._last_latency_ms = bundle.latency_ms
        except UpstreamTransientError as exc:
            logger.error("WAKING 自检瞬态失败: %s", exc)
            return float(self._cfg.waking_poll_sec)
        except (UpstreamContractError, sqlite3.Error, OSError) as exc:
            reason = f"WAKING 自检失败: {exc}"
            logger.error(reason)
            self._next_slot_ts = None
            self._clock.enter_halted(reason)
            self._emit_status_if_changed(prev, reason)
            return float(self._cfg.idle_check_sec)

        new_state = self._clock.apply_waking_probe(bundle.market_status.phase, now_ts=now_ts)
        if new_state in ("LIVE", "CLOSING"):
            self._next_slot_ts = next_aligned_slot_ts(
                self._now_fn(), base_interval_sec=self._cfg.base_interval_sec
            )
        else:
            self._next_slot_ts = None
        self._emit_status_if_changed(prev)
        if new_state in ("LIVE", "CLOSING"):
            return max(0.0, self._next_slot_ts - self._now_fn())
        return float(self._cfg.waking_poll_sec)

    async def _step_active_slot(self, calendar_close_ts: int | None) -> float:
        now_val = self._now_fn()
        target_slot = self._next_slot_ts or next_aligned_slot_ts(
            now_val, base_interval_sec=self._cfg.base_interval_sec
        )
        if now_val < target_slot:
            self._next_slot_ts = target_slot
            return target_slot - now_val

        slot_ts = (int(now_val) // self._cfg.base_interval_sec) * self._cfg.base_interval_sec
        self._next_slot_ts = slot_ts + self._cfg.base_interval_sec
        prev_state = self._clock.state

        try:
            bundle = await self._client.fetch_poll_bundle()
            self._last_latency_ms = bundle.latency_ms
        except UpstreamTransientError as exc:
            logger.error("时隙 %s 抓取瞬态失败: %s", slot_ts, exc)
            new_state = self._clock.apply_transient_failure(now_ts=slot_ts)
            if new_state == "CLOSED":
                self._next_slot_ts = None
                self._emit_status_if_changed(prev_state, str(exc))
                return 0.0
            if new_state != prev_state:
                self._emit_status_if_changed(prev_state, str(exc))
            return max(0.0, self._next_slot_ts - self._now_fn())
        except UpstreamContractError as exc:
            logger.error("时隙 %s 触发契约/封禁停采: %s", slot_ts, exc)
            self._next_slot_ts = None
            self._clock.enter_halted(str(exc))
            self._emit_status_if_changed(prev_state, str(exc))
            return float(self._cfg.idle_check_sec)

        trade_date = bundle.market_status.today_date
        new_state, is_close_final = self._clock.apply_active_poll_success(
            bundle.market_status.phase,
            slot_ts=slot_ts,
            calendar_close_ts=calendar_close_ts,
        )

        if new_state == "HALTED":
            self._next_slot_ts = None
            self._emit_status_if_changed(prev_state, self._clock.halt_reason)
            return float(self._cfg.idle_check_sec)

        tick = self._build_raw_tick(
            bundle,
            slot_ts=slot_ts,
            trade_date=trade_date,
            is_close_final=is_close_final,
        )
        self._repo.upsert_tick(tick)
        self._buffer.append_tick(tick)
        self._on_tick(tick)

        if new_state == "CLOSED":
            self._next_slot_ts = None
            self._emit_status_if_changed(prev_state)
            return 0.0

        if new_state != prev_state:
            self._emit_status_if_changed(prev_state)
        return max(0.0, self._next_slot_ts - self._now_fn())

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            delay = await self.step_once()
            if delay <= 0:
                await asyncio.sleep(0)
                continue
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
            except TimeoutError:
                continue
            else:
                break
