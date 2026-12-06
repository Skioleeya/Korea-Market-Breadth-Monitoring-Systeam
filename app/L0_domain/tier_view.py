from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.L0_domain.indicators import evaluate_tick_metrics
from app.L0_domain.tick import RawTick, WindowTick


@dataclass(frozen=True)
class TierAggregationRule:
    base_interval_sec: int
    bull_threshold: float
    bear_threshold: float
    delta_window_sec: int
    ratio_precision: int
    ad_ratio_precision: int
    timezone_name: str


def validate_tier_multiple(tier: int, *, base_interval_sec: int) -> int:
    """Validate tier is a positive integer multiple of base_interval_sec and return unit count K."""
    if base_interval_sec <= 0:
        raise ValueError(f"base_interval_sec must be > 0, got {base_interval_sec}")
    if tier <= 0 or tier % base_interval_sec != 0:
        raise ValueError(
            f"tier={tier}s must be a positive integer multiple of base_interval_sec={base_interval_sec}s"
        )
    return tier // base_interval_sec


def window_start_for_slot(slot_ts: int, *, tier: int, base_interval_sec: int) -> int:
    """Return aligned window start B (where B % tier == 0) for a base-grid slot_ts."""
    validate_tier_multiple(tier, base_interval_sec=base_interval_sec)
    if slot_ts % base_interval_sec != 0:
        raise ValueError(
            f"slot_ts={slot_ts} is not aligned to base_interval_sec={base_interval_sec}s"
        )
    return (slot_ts // tier) * tier


def is_window_closing_slot(slot_ts: int, *, tier: int, base_interval_sec: int) -> bool:
    """True when slot_ts is the final base unit (B + tier - base_interval_sec) of its tier window."""
    validate_tier_multiple(tier, base_interval_sec=base_interval_sec)
    if slot_ts % base_interval_sec != 0:
        raise ValueError(
            f"slot_ts={slot_ts} is not aligned to base_interval_sec={base_interval_sec}s"
        )
    return (slot_ts % tier) == (tier - base_interval_sec)


def format_slot_time(slot_ts: int, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(slot_ts, tz=tz).strftime("%H:%M:%S")


def build_window_tick_from_units(
    units: Sequence[RawTick],
    base_ticks_by_slot: Mapping[int, RawTick],
    *,
    tier: int,
    rule: TierAggregationRule,
    tz: ZoneInfo,
) -> WindowTick:
    """Aggregate 1..K ordered base-unit ticks inside a single [B, B+tier) window into a WindowTick."""
    max_units = validate_tier_multiple(tier, base_interval_sec=rule.base_interval_sec)
    if not units:
        raise ValueError("Cannot build WindowTick from an empty unit sequence")
    if len(units) > max_units:
        raise ValueError(
            f"Window received {len(units)} units, exceeding max {max_units} for tier={tier}s"
        )

    ordered = sorted(units, key=lambda t: t.slot_ts)
    expected_bucket = window_start_for_slot(
        ordered[0].slot_ts, tier=tier, base_interval_sec=rule.base_interval_sec
    )
    for item in ordered:
        bucket = window_start_for_slot(
            item.slot_ts, tier=tier, base_interval_sec=rule.base_interval_sec
        )
        if bucket != expected_bucket:
            raise ValueError(
                f"Tick slot_ts={item.slot_ts} belongs to bucket {bucket}, expected {expected_bucket}"
            )

    representative = ordered[-1]
    metrics = evaluate_tick_metrics(
        representative,
        base_ticks_by_slot,
        bull_threshold=rule.bull_threshold,
        bear_threshold=rule.bear_threshold,
        delta_window_sec=rule.delta_window_sec,
        ratio_precision=rule.ratio_precision,
        ad_ratio_precision=rule.ad_ratio_precision,
    )
    nets = [u.net for u in ordered]

    return WindowTick(
        slot_ts=representative.slot_ts,
        kst_time=format_slot_time(representative.slot_ts, tz),
        tier=tier,
        units_captured=len(ordered),
        is_close_final=any(u.is_close_final for u in ordered),
        kp_adv=representative.kp_adv,
        kp_dec=representative.kp_dec,
        kp_steady=representative.kp_steady,
        kp_up=representative.kp_up,
        kp_lo=representative.kp_lo,
        kq_adv=representative.kq_adv,
        kq_dec=representative.kq_dec,
        kq_steady=representative.kq_steady,
        kq_up=representative.kq_up,
        kq_lo=representative.kq_lo,
        adv=representative.adv,
        dec=representative.dec,
        steady=representative.steady,
        total=representative.total,
        net=representative.net,
        net_high=max(nets),
        net_low=min(nets),
        ratio=metrics.ratio,
        kp_ratio=metrics.kp_ratio,
        kq_ratio=metrics.kq_ratio,
        spread_kp_kq=metrics.spread_kp_kq,
        delta_5m=metrics.delta_5m,
        ad_ratio=metrics.ad_ratio,
        regime=metrics.regime,
        latency_ms=max(u.latency_ms for u in ordered),
    )


def aggregate_day_ticks(
    base_ticks: Sequence[RawTick],
    *,
    tier: int,
    rule: TierAggregationRule,
    include_unclosed_last_window: bool = True,
) -> list[WindowTick]:
    """
    Aggregate a chronological 15s ground-truth sequence into 15s (1u), 30s (2u), or 60s (4u) windows.
    Empty windows (all K base units missing) are omitted without forward-filling.
    """
    validate_tier_multiple(tier, base_interval_sec=rule.base_interval_sec)
    if not base_ticks:
        return []

    tz = ZoneInfo(rule.timezone_name)
    sorted_ticks = sorted(base_ticks, key=lambda t: t.slot_ts)
    base_map: dict[int, RawTick] = {}
    buckets: dict[int, list[RawTick]] = {}

    for tick in sorted_ticks:
        start = window_start_for_slot(
            tick.slot_ts, tier=tier, base_interval_sec=rule.base_interval_sec
        )
        base_map[tick.slot_ts] = tick
        buckets.setdefault(start, []).append(tick)

    bucket_keys = sorted(buckets.keys())
    result: list[WindowTick] = []

    for idx, b_start in enumerate(bucket_keys):
        units = buckets[b_start]
        is_last_bucket = idx == len(bucket_keys) - 1
        last_unit = units[-1]
        window_closed = (
            is_window_closing_slot(
                last_unit.slot_ts, tier=tier, base_interval_sec=rule.base_interval_sec
            )
            or last_unit.is_close_final
            or not is_last_bucket
        )
        if not window_closed and not include_unclosed_last_window:
            continue

        result.append(
            build_window_tick_from_units(
                units,
                base_map,
                tier=tier,
                rule=rule,
                tz=tz,
            )
        )

    return result
