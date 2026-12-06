from __future__ import annotations

import gzip
import json
import os
import re
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from app.L0_domain.tick import RawTick

TRADE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_trade_date_str(trade_date: str) -> str:
    if not TRADE_DATE_RE.match(trade_date):
        raise ValueError(f"非法交易日格式 (期望 YYYY-MM-DD): {trade_date!r}")
    return trade_date


def write_day_archive_gz(
    archive_dir: Path,
    trade_date: str,
    ticks: Sequence[RawTick],
) -> Path:
    """Atomically write chronological 15s RawTick list to YYYY-MM-DD.json.gz."""
    validate_trade_date_str(trade_date)
    if not ticks:
        raise ValueError(f"禁止归档空点位列表: trade_date={trade_date}")

    archive_dir.mkdir(parents=True, exist_ok=True)
    ordered = sorted(ticks, key=lambda t: t.slot_ts)
    for item in ordered:
        if item.trade_date != trade_date:
            raise ValueError(
                f"归档点位日期不匹配: 期望 {trade_date}, 实际 {item.trade_date} (slot={item.slot_ts})"
            )

    payload = {
        "trade_date": trade_date,
        "tick_count": len(ordered),
        "ticks": [asdict(t) for t in ordered],
    }

    final_path = archive_dir / f"{trade_date}.json.gz"
    temp_path = archive_dir / f".{trade_date}.json.gz.tmp.{os.getpid()}"

    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        with gzip.open(temp_path, mode="wb") as gz_file:
            gz_file.write(raw_bytes)
        os.replace(temp_path, final_path)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise

    return final_path
