from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

RegimeLabel = Literal["Bull", "Bear", "Neutral"]


@dataclass(frozen=True)
class RawTick:
    """Immutable 15s base-unit ground-truth tick persisted in SQLite."""

    slot_ts: int
    fetched_at_ms: int
    trade_date: str
    is_close_final: bool
    kp_adv: int
    kp_dec: int
    kp_steady: int
    kp_up: int
    kp_lo: int
    kq_adv: int
    kq_dec: int
    kq_steady: int
    kq_up: int
    kq_lo: int
    latency_ms: int

    @property
    def adv(self) -> int:
        return self.kp_adv + self.kq_adv

    @property
    def dec(self) -> int:
        return self.kp_dec + self.kq_dec

    @property
    def steady(self) -> int:
        return self.kp_steady + self.kq_steady

    @property
    def kp_total(self) -> int:
        return self.kp_adv + self.kp_dec + self.kp_steady

    @property
    def kq_total(self) -> int:
        return self.kq_adv + self.kq_dec + self.kq_steady

    @property
    def total(self) -> int:
        return self.kp_total + self.kq_total

    @property
    def net(self) -> int:
        return self.adv - self.dec


@dataclass(frozen=True)
class WindowTick:
    """Aggregated view tick for tier 15s (1 unit), 30s (2 units), or 60s (4 units)."""

    slot_ts: int
    kst_time: str
    tier: int
    units_captured: int
    is_close_final: bool
    kp_adv: int
    kp_dec: int
    kp_steady: int
    kp_up: int
    kp_lo: int
    kq_adv: int
    kq_dec: int
    kq_steady: int
    kq_up: int
    kq_lo: int
    adv: int
    dec: int
    steady: int
    total: int
    net: int
    net_high: int
    net_low: int
    ratio: float
    kp_ratio: float
    kq_ratio: float
    spread_kp_kq: float
    delta_5m: int | None
    ad_ratio: float | None
    regime: RegimeLabel
    latency_ms: int

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)
