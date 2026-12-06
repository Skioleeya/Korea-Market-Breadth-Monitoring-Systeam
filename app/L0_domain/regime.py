from __future__ import annotations

from app.L0_domain.tick import RegimeLabel


def classify_regime(
    ratio: float,
    *,
    bull_threshold: float,
    bear_threshold: float,
) -> RegimeLabel:
    """Classify market breadth regime strictly from configured thresholds."""
    if bear_threshold >= bull_threshold:
        raise ValueError(
            f"bear_threshold ({bear_threshold}) must be strictly less than bull_threshold ({bull_threshold})"
        )
    if ratio >= bull_threshold:
        return "Bull"
    if ratio <= bear_threshold:
        return "Bear"
    return "Neutral"
