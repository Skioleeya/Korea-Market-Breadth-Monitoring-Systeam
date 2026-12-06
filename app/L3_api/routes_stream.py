from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.L2_service.broadcaster import SseCapacityError
from app.L3_api.auth_hook import verify_request_access
from app.L3_api.sse_format import format_sse_event, format_sse_heartbeat

router = APIRouter(prefix="/api", dependencies=[Depends(verify_request_access)])


def _parse_last_event_id(raw_header: str | None) -> int | None:
    if raw_header is None or not raw_header.strip():
        return None
    cleaned = raw_header.strip()
    if not cleaned.isdigit():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"非法 Last-Event-ID 请求头: {raw_header!r}",
        )
    return int(cleaned)


@router.get("/stream")
async def stream_breadth(
    request: Request,
    tier: int | None = Query(default=None),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    runtime = request.app.state.runtime
    tiers_cfg = runtime.tiers_cfg
    resolved_tier = tiers_cfg.default_tier if tier is None else tier
    if resolved_tier not in tiers_cfg.allowed_tiers:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"不支持的档位 tier={resolved_tier}，允许值: {list(tiers_cfg.allowed_tiers)}",
        )

    resume_after_slot = _parse_last_event_id(last_event_id)

    try:
        subscription = runtime.broadcaster.subscribe(resolved_tier)
    except SseCapacityError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    async def event_generator() -> AsyncIterator[str]:
        try:
            health = runtime.orchestrator.get_health_snapshot()
            buf = runtime.day_buffer
            base_map = buf.base_map
            same_day_resume = (
                resume_after_slot is not None
                and resume_after_slot > 0
                and resume_after_slot in base_map
                and base_map[resume_after_slot].trade_date == buf.trade_date
            )

            if same_day_resume and resume_after_slot is not None:
                missed = buf.slice_after_slot(
                    resolved_tier,
                    after_slot_ts=resume_after_slot,
                    include_unclosed_last_window=False,
                )
                yield format_sse_event(
                    event="status",
                    data={
                        "session_status": health.session_status,
                        "reason": health.halt_reason,
                        "last_ok_slot_ts": health.last_slot_ts,
                        "next_slot_ts": health.next_slot_ts,
                    },
                    retry_ms=runtime.schedule_cfg.sse_retry_ms,
                )
                for wt in missed:
                    yield format_sse_event(
                        event="tick",
                        event_id=wt.slot_ts,
                        data=wt.to_payload(),
                    )
            else:
                snap_ticks = buf.snapshot_for_tier(
                    resolved_tier,
                    include_unclosed_last_window=health.session_status not in ("LIVE", "STALE", "CLOSING"),
                )
                snap_id = snap_ticks[-1].slot_ts if snap_ticks else (buf.last_slot_ts or 0)
                yield format_sse_event(
                    event="snapshot",
                    event_id=snap_id,
                    retry_ms=runtime.schedule_cfg.sse_retry_ms,
                    data={
                        "trade_date": health.trade_date,
                        "tier": resolved_tier,
                        "session_status": health.session_status,
                        "reason": health.halt_reason,
                        "next_slot_ts": health.next_slot_ts,
                        "last_latency_ms": health.last_latency_ms,
                        "ticks": [wt.to_payload() for wt in snap_ticks],
                    },
                )

            heartbeat_sec = float(runtime.schedule_cfg.heartbeat_sec)
            while True:
                if await request.is_disconnected():
                    break
                try:
                    outbound = await asyncio.wait_for(
                        subscription.queue.get(), timeout=heartbeat_sec
                    )
                except TimeoutError:
                    yield format_sse_heartbeat(int(time.time()))
                    continue

                if outbound is None:
                    # Slow-consumer eviction sentinel
                    break
                yield format_sse_event(
                    event=outbound.event,
                    event_id=outbound.event_id,
                    data=outbound.payload,
                )
        finally:
            runtime.broadcaster.unsubscribe(subscription.sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
