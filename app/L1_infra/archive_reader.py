from __future__ import annotations

import gzip
import json
import re
from pathlib import Path
from typing import Any

from app.L0_domain.tick import RawTick

TRADE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ARCHIVE_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json\.gz$")


class ArchiveNotFoundError(FileNotFoundError):
    """Raised when the requested YYYY-MM-DD.json.gz archive does not exist."""


class ArchiveCorruptError(RuntimeError):
    """Raised when an archive file cannot be decompressed or fails schema validation."""


def list_archived_dates(archive_dir: Path) -> list[str]:
    """Return available YYYY-MM-DD dates in descending order."""
    if not archive_dir.is_dir():
        return []
    dates: list[str] = []
    for entry in archive_dir.iterdir():
        if not entry.is_file():
            continue
        match = ARCHIVE_FILENAME_RE.match(entry.name)
        if match:
            dates.append(match.group(1))
    return sorted(dates, reverse=True)


def archive_exists(archive_dir: Path, trade_date: str) -> bool:
    if not TRADE_DATE_RE.match(trade_date):
        raise ValueError(f"非法日期参数: {trade_date!r}")
    return (archive_dir / f"{trade_date}.json.gz").is_file()


def _parse_archived_tick(item: Any, expected_date: str) -> RawTick:
    if not isinstance(item, dict):
        raise ArchiveCorruptError("归档 tick 条目非 dict")
    try:
        tick = RawTick(
            slot_ts=int(item["slot_ts"]),
            fetched_at_ms=int(item["fetched_at_ms"]),
            trade_date=str(item["trade_date"]),
            is_close_final=bool(item["is_close_final"]),
            kp_adv=int(item["kp_adv"]),
            kp_dec=int(item["kp_dec"]),
            kp_steady=int(item["kp_steady"]),
            kp_up=int(item["kp_up"]),
            kp_lo=int(item["kp_lo"]),
            kq_adv=int(item["kq_adv"]),
            kq_dec=int(item["kq_dec"]),
            kq_steady=int(item["kq_steady"]),
            kq_up=int(item["kq_up"]),
            kq_lo=int(item["kq_lo"]),
            latency_ms=int(item["latency_ms"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ArchiveCorruptError(f"归档 tick 字段损坏: {exc}") from exc

    if tick.trade_date != expected_date:
        raise ArchiveCorruptError(
            f"归档 tick trade_date={tick.trade_date!r} 与文件名 {expected_date!r} 不一致"
        )
    return tick


def read_day_archive_gz(archive_dir: Path, trade_date: str) -> list[RawTick]:
    """Safely validate YYYY-MM-DD (preventing path traversal) and load 15s RawTick list."""
    if not TRADE_DATE_RE.match(trade_date):
        raise ValueError(f"非法日期格式 (期望 YYYY-MM-DD): {trade_date!r}")

    target_path = (archive_dir / f"{trade_date}.json.gz").resolve()
    resolved_dir = archive_dir.resolve()
    if target_path.parent != resolved_dir:
        raise ValueError(f"拒绝越界路径访问: {trade_date!r}")
    if not target_path.is_file():
        raise ArchiveNotFoundError(f"未找到历史归档: {trade_date}")

    try:
        with gzip.open(target_path, mode="rb") as gz_file:
            payload = json.loads(gz_file.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArchiveCorruptError(f"归档文件解压或解析失败 ({trade_date}): {exc}") from exc

    if not isinstance(payload, dict) or payload.get("trade_date") != trade_date:
        raise ArchiveCorruptError(f"归档元数据损坏: trade_date={trade_date}")

    raw_ticks = payload.get("ticks")
    if not isinstance(raw_ticks, list) or not raw_ticks:
        raise ArchiveCorruptError(f"归档点位列表为空或非法: {trade_date}")

    return [_parse_archived_tick(item, trade_date) for item in raw_ticks]
