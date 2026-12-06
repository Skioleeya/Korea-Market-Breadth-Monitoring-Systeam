from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Literal

from app.L0_domain.tick import RawTick
from app.L2_service.day_buffer import DayBuffer

OutboundEventType = Literal["tick", "status"]


class SseCapacityError(RuntimeError):
    """Raised when active SSE clients reach configured max_sse_clients."""


@dataclass(frozen=True)
class OutboundSseMessage:
    event: OutboundEventType
    event_id: int | None
    payload: dict[str, Any]


@dataclass
class SseSubscription:
    sub_id: int
    tier: int
    queue: asyncio.Queue[OutboundSseMessage | None]


class Broadcaster:
    """Manages per-tier SSE client queues, window-boundary fan-out, and slow-consumer eviction."""

    def __init__(
        self,
        *,
        allowed_tiers: tuple[int, ...],
        max_clients: int,
        queue_size: int,
    ) -> None:
        self._allowed_tiers = set(allowed_tiers)
        self._max_clients = max_clients
        self._queue_size = queue_size
        self._next_id = 1
        self._subs: dict[int, SseSubscription] = {}

    @property
    def active_client_count(self) -> int:
        return len(self._subs)

    def subscribe(self, tier: int) -> SseSubscription:
        if tier not in self._allowed_tiers:
            raise ValueError(f"不支持的采样档位 tier={tier}")
        if len(self._subs) >= self._max_clients:
            raise SseCapacityError(f"SSE 并发连接已达上限 ({self._max_clients})")

        sub_id = self._next_id
        self._next_id += 1
        sub = SseSubscription(
            sub_id=sub_id,
            tier=tier,
            queue=asyncio.Queue(maxsize=self._queue_size),
        )
        self._subs[sub_id] = sub
        return sub

    def unsubscribe(self, sub_id: int) -> None:
        self._subs.pop(sub_id, None)

    def _enqueue_or_evict(self, sub: SseSubscription, msg: OutboundSseMessage) -> None:
        try:
            sub.queue.put_nowait(msg)
        except asyncio.QueueFull:
            # Evict stalled slow consumer by clearing and pushing None sentinel so stream closes cleanly
            self._subs.pop(sub.sub_id, None)
            while not sub.queue.empty():
                try:
                    sub.queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            sub.queue.put_nowait(None)

    def publish_tick_from_buffer(self, raw_tick: RawTick, buffer: DayBuffer) -> None:
        """For each allowed tier that closes on `raw_tick`, build once and fan out to subscribers."""
        if not self._subs:
            return

        active_tiers = {s.tier for s in self._subs.values()}
        built_by_tier: dict[int, OutboundSseMessage] = {}
        for tier in active_tiers:
            window_tick = buffer.maybe_build_closed_window_on_tick(raw_tick, tier=tier)
            if window_tick is not None:
                built_by_tier[tier] = OutboundSseMessage(
                    event="tick",
                    event_id=window_tick.slot_ts,
                    payload=window_tick.to_payload(),
                )

        for sub in list(self._subs.values()):
            msg = built_by_tier.get(sub.tier)
            if msg is not None:
                self._enqueue_or_evict(sub, msg)

    def publish_status(
        self,
        *,
        session_status: str,
        reason: str | None,
        last_ok_slot_ts: int | None,
        next_slot_ts: int | None,
    ) -> None:
        if not self._subs:
            return
        msg = OutboundSseMessage(
            event="status",
            event_id=None,
            payload={
                "session_status": session_status,
                "reason": reason,
                "last_ok_slot_ts": last_ok_slot_ts,
                "next_slot_ts": next_slot_ts,
            },
        )
        for sub in list(self._subs.values()):
            self._enqueue_or_evict(sub, msg)
