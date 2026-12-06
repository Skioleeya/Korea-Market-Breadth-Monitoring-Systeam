from __future__ import annotations

import json
from typing import Any


def format_sse_event(
    *,
    event: str,
    data: dict[str, Any],
    event_id: int | None = None,
    retry_ms: int | None = None,
) -> str:
    lines: list[str] = []
    if retry_ms is not None:
        lines.append(f"retry: {retry_ms}")
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    lines.append(f"data: {serialized}")
    return "\n".join(lines) + "\n\n"


def format_sse_heartbeat(unix_ts: int) -> str:
    return f": ping {unix_ts}\n\n"
