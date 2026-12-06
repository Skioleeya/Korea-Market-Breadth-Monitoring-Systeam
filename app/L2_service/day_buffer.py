from __future__ import annotations

from collections.abc import Mapping, Sequence
from zoneinfo import ZoneInfo

from app.L0_domain.tick import RawTick, WindowTick
from app.L0_domain.tier_view import (
    TierAggregationRule,
    aggregate_day_ticks,
    build_window_tick_from_units,
    is_window_closing_slot,
    window_start_for_slot,
)


class DayBuffer:
    """In-memory ordered store for a single trading day's 15s ground-truth RawTicks."""

    def __init__(self, rule: TierAggregationRule) -> None:
        self._rule = rule
        self._tz = ZoneInfo(rule.timezone_name)
        self._trade_date: str | None = None
        self._ticks_by_slot: dict[int, RawTick] = {}

    @property
    def trade_date(self) -> str | None:
        return self._trade_date

    @property
    def tick_count(self) -> int:
        return len(self._ticks_by_slot)

    @property
    def last_slot_ts(self) -> int | None:
        if not self._ticks_by_slot:
            return None
        return max(self._ticks_by_slot.keys())

    @property
    def base_map(self) -> Mapping[int, RawTick]:
        return self._ticks_by_slot

    def reset_for_date(self, trade_date: str, initial_ticks: Sequence[RawTick] = ()) -> None:
        self._trade_date = trade_date
        self._ticks_by_slot = {}
        for item in sorted(initial_ticks, key=lambda t: t.slot_ts):
            if item.trade_date != trade_date:
                raise ValueError(
                    f"初始化点位日期不匹配: 期望 {trade_date}, 实际 {item.trade_date}"
                )
            self._ticks_by_slot[item.slot_ts] = item

    def append_tick(self, tick: RawTick) -> None:
        if self._trade_date != tick.trade_date:
            self.reset_for_date(tick.trade_date)
        self._ticks_by_slot[tick.slot_ts] = tick

    def all_raw_ticks(self) -> list[RawTick]:
        return [self._ticks_by_slot[k] for k in sorted(self._ticks_by_slot.keys())]

    def snapshot_for_tier(
        self, tier: int, *, include_unclosed_last_window: bool = True
    ) -> list[WindowTick]:
        return aggregate_day_ticks(
            self.all_raw_ticks(),
            tier=tier,
            rule=self._rule,
            include_unclosed_last_window=include_unclosed_last_window,
        )

    def slice_after_slot(
        self, tier: int, *, after_slot_ts: int, include_unclosed_last_window: bool = False
    ) -> list[WindowTick]:
        full = self.snapshot_for_tier(
            tier, include_unclosed_last_window=include_unclosed_last_window
        )
        return [wt for wt in full if wt.slot_ts > after_slot_ts]

    def maybe_build_closed_window_on_tick(self, tick: RawTick, *, tier: int) -> WindowTick | None:
        """
        Return the aggregated WindowTick if `tick` closes its `tier` window
        (either slot_ts hits the window's final 15s unit or tick.is_close_final is True).
        """
        should_emit = tick.is_close_final or is_window_closing_slot(
            tick.slot_ts, tier=tier, base_interval_sec=self._rule.base_interval_sec
        )
        if not should_emit:
            return None

        b_start = window_start_for_slot(
            tick.slot_ts, tier=tier, base_interval_sec=self._rule.base_interval_sec
        )
        b_end = b_start + tier
        units = [
            t
            for slot, t in sorted(self._ticks_by_slot.items())
            if b_start <= slot < b_end and t.trade_date == tick.trade_date
        ]
        if not units:
            return None
        return build_window_tick_from_units(
            units,
            self._ticks_by_slot,
            tier=tier,
            rule=self._rule,
            tz=self._tz,
        )
