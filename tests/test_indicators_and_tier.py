from __future__ import annotations

import pytest

from app.L0_domain.indicators import (
    compute_ad_ratio,
    compute_breadth_ratio,
    compute_delta_from_base_series,
    evaluate_tick_metrics,
)
from app.L0_domain.regime import classify_regime
from app.L0_domain.tick import RawTick
from app.L0_domain.tier_view import (
    TierAggregationRule,
    aggregate_day_ticks,
    is_window_closing_slot,
    validate_tier_multiple,
    window_start_for_slot,
)

# 2026-12-07 09:00:00 KST == 2026-12-07 00:00:00 UTC == 1796601600 (exact multiple of 60)
OPEN_SLOT_TS = 1796601600
RULE = TierAggregationRule(
    base_interval_sec=15,
    bull_threshold=0.25,
    bear_threshold=-0.25,
    delta_window_sec=300,
    ratio_precision=4,
    ad_ratio_precision=2,
    timezone_name="Asia/Seoul",
)


def _make_tick(
    slot_ts: int,
    *,
    kp_adv: int = 127,
    kp_dec: int = 759,
    kp_steady: int = 24,
    kp_up: int = 1,
    kp_lo: int = 0,
    kq_adv: int = 288,
    kq_dec: int = 1404,
    kq_steady: int = 58,
    kq_up: int = 8,
    kq_lo: int = 0,
    trade_date: str = "2026-12-07",
    is_close_final: bool = False,
    latency_ms: int = 485,
) -> RawTick:
    return RawTick(
        slot_ts=slot_ts,
        fetched_at_ms=slot_ts * 1000 + latency_ms,
        trade_date=trade_date,
        is_close_final=is_close_final,
        kp_adv=kp_adv,
        kp_dec=kp_dec,
        kp_steady=kp_steady,
        kp_up=kp_up,
        kp_lo=kp_lo,
        kq_adv=kq_adv,
        kq_dec=kq_dec,
        kq_steady=kq_steady,
        kq_up=kq_up,
        kq_lo=kq_lo,
        latency_ms=latency_ms,
    )


def test_dynamic_denominator_does_not_double_count_limits() -> None:
    t0 = _make_tick(OPEN_SLOT_TS)
    assert t0.kp_total == 910
    assert t0.kq_total == 1750
    assert t0.total == 2660
    assert t0.adv == 415
    assert t0.dec == 2163
    assert t0.steady == 82
    assert t0.net == -1748

    metrics = evaluate_tick_metrics(
        t0,
        {t0.slot_ts: t0},
        bull_threshold=0.25,
        bear_threshold=-0.25,
        delta_window_sec=300,
        ratio_precision=4,
        ad_ratio_precision=2,
    )
    assert metrics.ratio == -0.6571
    assert metrics.kp_ratio == -0.6945
    assert metrics.kq_ratio == -0.6377
    assert metrics.spread_kp_kq == -0.0568
    assert metrics.ad_ratio == 0.19
    assert metrics.delta_5m is None
    assert metrics.regime == "Bear"


def test_ad_ratio_zero_decliners_returns_none_not_zero() -> None:
    assert compute_ad_ratio(500, 0, precision=2) is None
    assert compute_ad_ratio(0, 500, precision=2) == 0.0


def test_zero_denominator_fails_fast() -> None:
    with pytest.raises(ValueError, match="denominator"):
        compute_breadth_ratio(0, 0, 0, precision=4)


def test_regime_boundaries() -> None:
    assert classify_regime(0.25, bull_threshold=0.25, bear_threshold=-0.25) == "Bull"
    assert classify_regime(-0.25, bull_threshold=0.25, bear_threshold=-0.25) == "Bear"
    assert classify_regime(0.2499, bull_threshold=0.25, bear_threshold=-0.25) == "Neutral"
    assert classify_regime(0.0, bull_threshold=0.25, bear_threshold=-0.25) == "Neutral"


def test_delta_5m_requires_exact_slot_within_same_trade_date() -> None:
    t_open = _make_tick(OPEN_SLOT_TS, kp_adv=200, kp_dec=700, kq_adv=400, kq_dec=1300)  # net=-1400
    t_5m = _make_tick(
        OPEN_SLOT_TS + 300, kp_adv=150, kp_dec=750, kq_adv=330, kq_dec=1370
    )  # net=-1640
    base_map = {t_open.slot_ts: t_open, t_5m.slot_ts: t_5m}

    assert compute_delta_from_base_series(t_5m, base_map, delta_window_sec=300) == -240
    # Missing exact T-300 slot returns None (never falls back to neighbor)
    assert compute_delta_from_base_series(t_5m, {t_5m.slot_ts: t_5m}, delta_window_sec=300) is None

    # Different trade_date is rejected
    prev_day = _make_tick(OPEN_SLOT_TS, trade_date="2026-12-04")
    assert (
        compute_delta_from_base_series(
            t_5m, {prev_day.slot_ts: prev_day, t_5m.slot_ts: t_5m}, delta_window_sec=300
        )
        is None
    )


def test_30s_and_60s_aggregation_uses_2_and_4_base_units_with_identical_delta_5m() -> None:
    # Build 24 base units (6 minutes: 09:00:00 .. 09:05:45)
    base_ticks: list[RawTick] = []
    for i in range(24):
        slot = OPEN_SLOT_TS + i * 15
        # Make net vary deterministically per 15s unit: kp_adv = 300 + i * 2, kp_dec = 600 - i * 2
        base_ticks.append(
            _make_tick(
                slot,
                kp_adv=300 + i * 2,
                kp_dec=600 - i * 2,
                kp_steady=10,
                kq_adv=500,
                kq_dec=1200,
                kq_steady=50,
                latency_ms=300 + i,
            )
        )

    v15 = aggregate_day_ticks(base_ticks, tier=15, rule=RULE)
    v30 = aggregate_day_ticks(base_ticks, tier=30, rule=RULE)
    v60 = aggregate_day_ticks(base_ticks, tier=60, rule=RULE)

    assert len(v15) == 24
    assert len(v30) == 12
    assert len(v60) == 6

    # First 60s window covers i=0,1,2,3 (09:00:00..09:00:45): net = -1000 + 4*i -> [-1000, -996, -992, -988]
    first_60 = v60[0]
    assert first_60.kst_time == "09:00:45"
    assert first_60.units_captured == 4
    assert first_60.net == -988
    assert first_60.net_low == -1000
    assert first_60.net_high == -988
    assert first_60.latency_ms == 303
    assert first_60.delta_5m is None

    # Last 60s window closes at i=23 (09:05:45), whose T-300s is i=3 (09:00:45): (-908) - (-988) = +80
    last_60 = v60[-1]
    last_30 = v30[-1]
    last_15 = v15[-1]
    assert last_60.slot_ts == last_30.slot_ts == last_15.slot_ts == OPEN_SLOT_TS + 23 * 15
    assert last_60.delta_5m == last_30.delta_5m == last_15.delta_5m == 80


def test_missing_window_leaves_gap_without_forward_fill_and_partial_window_tracks_units() -> None:
    # Minute 0 has 3/4 units (missing :30); Minute 1 has 0/4 units (all timed out); Minute 2 has 4/4 units
    ticks = [
        _make_tick(OPEN_SLOT_TS + 0),
        _make_tick(OPEN_SLOT_TS + 15),
        _make_tick(OPEN_SLOT_TS + 45),
        # 60, 75, 90, 105 all missing
        _make_tick(OPEN_SLOT_TS + 120),
        _make_tick(OPEN_SLOT_TS + 135),
        _make_tick(OPEN_SLOT_TS + 150),
        _make_tick(OPEN_SLOT_TS + 165),
    ]
    v60 = aggregate_day_ticks(ticks, tier=60, rule=RULE)
    assert len(v60) == 2
    assert v60[0].slot_ts == OPEN_SLOT_TS + 45
    assert v60[0].units_captured == 3
    assert v60[1].slot_ts == OPEN_SLOT_TS + 165
    assert v60[1].units_captured == 4


def test_unclosed_trailing_window_filter_and_close_final_override() -> None:
    # Only 2 units into a 60s window (09:00:00, 09:00:15) — not yet at :45
    partial = [_make_tick(OPEN_SLOT_TS), _make_tick(OPEN_SLOT_TS + 15)]
    assert (
        aggregate_day_ticks(partial, tier=60, rule=RULE, include_unclosed_last_window=False) == []
    )
    assert (
        len(aggregate_day_ticks(partial, tier=60, rule=RULE, include_unclosed_last_window=True))
        == 1
    )

    # If the trailing tick is marked is_close_final=True, window is immediately considered closed
    settled = [_make_tick(OPEN_SLOT_TS), _make_tick(OPEN_SLOT_TS + 15, is_close_final=True)]
    closed_view = aggregate_day_ticks(
        settled, tier=60, rule=RULE, include_unclosed_last_window=False
    )
    assert len(closed_view) == 1
    assert closed_view[0].is_close_final is True


def test_invalid_tier_or_unaligned_slot_rejected() -> None:
    with pytest.raises(ValueError, match="multiple"):
        validate_tier_multiple(25, base_interval_sec=15)
    with pytest.raises(ValueError, match="aligned"):
        window_start_for_slot(OPEN_SLOT_TS + 7, tier=30, base_interval_sec=15)
    assert is_window_closing_slot(OPEN_SLOT_TS + 45, tier=60, base_interval_sec=15) is True
    assert is_window_closing_slot(OPEN_SLOT_TS + 30, tier=60, base_interval_sec=15) is False
