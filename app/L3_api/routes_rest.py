from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.L0_domain.tier_view import aggregate_day_ticks
from app.L1_infra.archive_reader import (
    ArchiveCorruptError,
    ArchiveNotFoundError,
    list_archived_dates,
    read_day_archive_gz,
)
from app.L3_api.auth_hook import verify_request_access

router = APIRouter(prefix="/api", dependencies=[Depends(verify_request_access)])


HTTP_422 = status.HTTP_422_UNPROCESSABLE_CONTENT


def _resolve_tier(request: Request, tier: int | None) -> int:
    tiers_cfg = request.app.state.runtime.tiers_cfg
    chosen = tiers_cfg.default_tier if tier is None else tier
    if chosen not in tiers_cfg.allowed_tiers:
        raise HTTPException(
            status_code=HTTP_422,
            detail=f"不支持的档位 tier={chosen}，允许值: {list(tiers_cfg.allowed_tiers)}",
        )
    return chosen


@router.get("/health")
def get_health(request: Request) -> dict[str, Any]:
    runtime = request.app.state.runtime
    snap = runtime.orchestrator.get_health_snapshot()
    payload = asdict(snap)
    payload["active_sse_clients"] = runtime.broadcaster.active_client_count
    payload["base_interval_sec"] = runtime.schedule_cfg.base_interval_sec
    payload["allowed_tiers"] = list(runtime.tiers_cfg.allowed_tiers)
    payload["default_tier"] = runtime.tiers_cfg.default_tier
    return payload


@router.get("/archives")
def get_archives(request: Request) -> dict[str, Any]:
    runtime = request.app.state.runtime
    dates = list_archived_dates(runtime.archive_dir)
    return {"dates": dates}


@router.get("/archive/{trade_date}")
def get_archive_by_date(
    trade_date: str,
    request: Request,
    tier: int | None = Query(default=None),
) -> dict[str, Any]:
    runtime = request.app.state.runtime
    resolved_tier = _resolve_tier(request, tier)

    try:
        raw_ticks = read_day_archive_gz(runtime.archive_dir, trade_date)
    except ValueError as exc:
        raise HTTPException(
            status_code=HTTP_422,
            detail=str(exc),
        ) from exc
    except ArchiveNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ArchiveCorruptError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    window_ticks = aggregate_day_ticks(
        raw_ticks,
        tier=resolved_tier,
        rule=runtime.tier_rule,
        include_unclosed_last_window=True,
    )
    return {
        "trade_date": trade_date,
        "tier": resolved_tier,
        "tick_count": len(window_ticks),
        "ticks": [wt.to_payload() for wt in window_ticks],
    }
