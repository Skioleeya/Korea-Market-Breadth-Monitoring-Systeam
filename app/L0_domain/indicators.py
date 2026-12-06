from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.L0_domain.regime import classify_regime
from app.L0_domain.tick import RawTick, RegimeLabel


@dataclass(frozen=True)
class DerivedMetrics:
    ratio: float
    kp_ratio: float
    kq_ratio: float
    spread_kp_kq: float
    ad_ratio: float | None
    delta_5m: int | None
    regime: RegimeLabel


def compute_breadth_ratio(adv: int, dec: int, steady: int, *, precision: int) -> float:
    """Compute (adv - dec) / (adv + dec + steady) with dynamic denominator; fail fast if total <= 0."""
    total = adv + dec + steady
    if total <= 0:
        raise ValueError(f"Invalid market breadth denominator: total={total} must be > 0")
    return round((adv - dec) / total, precision)


def compute_ad_ratio(adv: int, dec: int, *, precision: int) -> float | None:
    """Compute adv / dec; return None when dec == 0 instead of silently returning 0."""
    if adv < 0 or dec < 0:
        raise ValueError(f"Negative stock counts not allowed: adv={adv}, dec={dec}")
    if dec == 0:
        return None
    return round(adv / dec, precision)


def compute_delta_from_base_series(
    current: RawTick,
    base_ticks_by_slot: Mapping[int, RawTick],
    *,
    delta_window_sec: int,
) -> int | None:
    """Lookup exact slot_ts - delta_window_sec on the 15s ground-truth table within the same trade_date."""
    if delta_window_sec <= 0:
        raise ValueError(f"delta_window_sec must be > 0, got {delta_window_sec}")
    target_slot = current.slot_ts - delta_window_sec
    prior = base_ticks_by_slot.get(target_slot)
    if prior is None or prior.trade_date != current.trade_date:
        return None
    return current.net - prior.net


def evaluate_tick_metrics(
    tick: RawTick,
    base_ticks_by_slot: Mapping[int, RawTick],
    *,
    bull_threshold: float,
    bear_threshold: float,
    delta_window_sec: int,
    ratio_precision: int,
    ad_ratio_precision: int,
) -> DerivedMetrics:
    """Compute all derived breadth metrics for a single RawTick against the 15s ground-truth map."""
    ratio = compute_breadth_ratio(tick.adv, tick.dec, tick.steady, precision=ratio_precision)
    kp_ratio = compute_breadth_ratio(
        tick.kp_adv, tick.kp_dec, tick.kp_steady, precision=ratio_precision
    )
    kq_ratio = compute_breadth_ratio(
        tick.kq_adv, tick.kq_dec, tick.kq_steady, precision=ratio_precision
    )
    # Derive spread from unrounded market ratios before rounding to avoid double-rounding drift
    raw_kp_ratio = (tick.kp_adv - tick.kp_dec) / tick.kp_total
    raw_kq_ratio = (tick.kq_adv - tick.kq_dec) / tick.kq_total
    spread_kp_kq = round(raw_kp_ratio - raw_kq_ratio, ratio_precision)

    ad_ratio = compute_ad_ratio(tick.adv, tick.dec, precision=ad_ratio_precision)
    delta_5m = compute_delta_from_base_series(
        tick, base_ticks_by_slot, delta_window_sec=delta_window_sec
    )
    regime = classify_regime(
        ratio,
        bull_threshold=bull_threshold,
        bear_threshold=bear_threshold,
    )
    return DerivedMetrics(
        ratio=ratio,
        kp_ratio=kp_ratio,
        kq_ratio=kq_ratio,
        spread_kp_kq=spread_kp_kq,
        ad_ratio=ad_ratio,
        delta_5m=delta_5m,
        regime=regime,
    )
