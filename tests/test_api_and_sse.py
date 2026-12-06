from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import httpx

from app.L0_domain.tick import RawTick
from app.L1_infra.archive_writer import write_day_archive_gz
from app.L3_api.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OPEN_TS = 1796601600  # 2026-12-07 09:00:00 KST


def _prepare_isolated_workspace(tmp_path: Path, *, auth_enabled: bool = False) -> Path:
    cfg_dst = tmp_path / "config"
    shutil.copytree(PROJECT_ROOT / "config", cfg_dst)
    # Point storage into tmp_path and shorten heartbeat so SSE tests complete in milliseconds
    (cfg_dst / "storage.yaml").write_text(
        f"sqlite_path: {(tmp_path / 'data' / 'breadth.db').as_posix()!r}\n"
        f"archive_dir: {(tmp_path / 'data' / 'archive').as_posix()!r}\n"
        "busy_timeout_ms: 3000\n",
        encoding="utf-8",
    )
    (cfg_dst / "server.yaml").write_text(
        "host: '127.0.0.1'\n"
        "port: 8000\n"
        "max_sse_clients: 4\n"
        "subscriber_queue_size: 16\n"
        f"auth_enabled: {'true' if auth_enabled else 'false'}\n",
        encoding="utf-8",
    )
    shutil.copytree(PROJECT_ROOT / "static", tmp_path / "static")
    return cfg_dst


def _seed_tick(slot_ts: int, *, kp_adv: int = 127, kp_dec: int = 759, trade_date: str = "2026-12-07") -> RawTick:
    return RawTick(
        slot_ts=slot_ts,
        fetched_at_ms=slot_ts * 1000 + 350,
        trade_date=trade_date,
        is_close_final=False,
        kp_adv=kp_adv,
        kp_dec=kp_dec,
        kp_steady=24,
        kp_up=1,
        kp_lo=0,
        kq_adv=288,
        kq_dec=1404,
        kq_steady=58,
        kq_up=8,
        kq_lo=0,
        latency_ms=350,
    )


def _parse_sse_frames(raw_chunk: str) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for block in raw_chunk.strip().split("\n\n"):
        if not block.strip() or block.startswith(":"):
            continue
        ev_id: str | None = None
        ev_type = "message"
        data_str = ""
        for line in block.splitlines():
            if line.startswith("id:"):
                ev_id = line[3:].strip()
            elif line.startswith("event:"):
                ev_type = line[6:].strip()
            elif line.startswith("data:"):
                data_str = line[5:].strip()
        events.append({"id": ev_id, "event": ev_type, "data": json.loads(data_str)})
    return events


def test_rest_health_archives_tier_aggregation_and_static_index(tmp_path: Path) -> None:
    cfg_dir = _prepare_isolated_workspace(tmp_path)
    arch_dir = tmp_path / "data" / "archive"
    ticks = [_seed_tick(OPEN_TS + i * 15, kp_adv=120 + i) for i in range(4)]
    write_day_archive_gz(arch_dir, "2026-12-04", [
        RawTick(**{**t.__dict__, "trade_date": "2026-12-04"}) for t in ticks
    ])

    app_instance = create_app(
        project_root=tmp_path,
        config_dir=cfg_dir,
        start_background_loop=False,
        now_fn=lambda: float(OPEN_TS + 60),
    )

    async def _run() -> None:
        async with app_instance.router.lifespan_context(app_instance):
            transport = httpx.ASGITransport(app=app_instance)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r_index = await client.get("/")
                assert r_index.status_code == 200
                assert "韩股广度监控系统 (Pro)" in r_index.text

                r_health = await client.get("/api/health")
                assert r_health.status_code == 200
                h = r_health.json()
                assert h["allowed_tiers"] == [15, 30, 60]

                r_list = await client.get("/api/archives")
                assert r_list.status_code == 200
                assert r_list.json()["dates"] == ["2026-12-04"]

                # Tier 15 -> 4 ticks; Tier 30 -> 2 ticks; Tier 60 -> 1 tick (4 base units)
                r15 = await client.get("/api/archive/2026-12-04?tier=15")
                r30 = await client.get("/api/archive/2026-12-04?tier=30")
                r60 = await client.get("/api/archive/2026-12-04?tier=60")
                assert r15.json()["tick_count"] == 4
                assert r30.json()["tick_count"] == 2
                assert r60.json()["tick_count"] == 1
                assert r60.json()["ticks"][0]["units_captured"] == 4

                # Invalid tier & path traversal attempt
                assert (await client.get("/api/archive/2026-12-04?tier=45")).status_code == 422
                assert (await client.get("/api/archive/2026_12_04")).status_code == 422
                assert (await client.get("/api/archive/2026-12-01")).status_code == 404

    asyncio.run(_run())


def test_sse_snapshot_same_day_resume_and_cross_day_fallback(tmp_path: Path) -> None:
    cfg_dir = _prepare_isolated_workspace(tmp_path)
    app_instance = create_app(
        project_root=tmp_path,
        config_dir=cfg_dir,
        start_background_loop=False,
        now_fn=lambda: float(OPEN_TS + 60),
    )

    async def _consume_initial_chunks(
        app_target: object,
        url: str,
        headers: dict[str, str] | None = None,
        min_events: int = 1,
    ) -> list[dict[str, object]]:
        # Direct ASGI receive queue inspect so StreamingResponse chunk delivery is tested
        # immediately without blocking on ASGI lifespan end-of-stream
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": url.split("?")[0],
            "query_string": (url.split("?", 1)[1] if "?" in url else "").encode("utf-8"),
            "headers": [
                (k.lower().encode("latin-1"), v.encode("latin-1"))
                for k, v in (headers or {}).items()
            ],
            "client": ("127.0.0.1", 50000),
            "server": ("test", 80),
        }
        disconnect_gate = asyncio.Event()
        sent_messages: list[dict[str, object]] = []
        collected = ""

        async def receive() -> dict[str, object]:
            await disconnect_gate.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, object]) -> None:
            nonlocal collected
            sent_messages.append(message)
            if message.get("type") == "http.response.body":
                body_bytes = message.get("body", b"")
                if isinstance(body_bytes, bytes):
                    collected += body_bytes.decode("utf-8")
                if len(_parse_sse_frames(collected)) >= min_events:
                    disconnect_gate.set()

        task = asyncio.create_task(app_target(scope, receive, send))  # type: ignore[operator]
        await asyncio.wait_for(disconnect_gate.wait(), timeout=3.0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        start_msg = sent_messages[0]
        assert start_msg["status"] == 200
        raw_headers = dict(start_msg["headers"])  # type: ignore[arg-type]
        assert raw_headers[b"x-accel-buffering"] == b"no"
        return _parse_sse_frames(collected)

    async def _run() -> None:
        async with app_instance.router.lifespan_context(app_instance):
            rt = app_instance.state.runtime
            for i in range(4):
                t = _seed_tick(OPEN_TS + i * 15, kp_adv=130 + i)
                rt.repo.upsert_tick(t)
                rt.day_buffer.append_tick(t)

            # 1) Initial connect without Last-Event-ID -> event: snapshot
            ev_snap = await _consume_initial_chunks(app_instance, "/api/stream?tier=30", min_events=1)
            assert ev_snap[0]["event"] == "snapshot"
            snap_data = ev_snap[0]["data"]
            assert isinstance(snap_data, dict)
            assert snap_data["tier"] == 30
            assert len(snap_data["ticks"]) == 2
            assert ev_snap[0]["id"] == str(OPEN_TS + 45)

            # 2) Same-day resume after first 30s window (OPEN_TS + 15) -> status + 1 missed 30s tick
            ev_resume = await _consume_initial_chunks(
                app_instance,
                "/api/stream?tier=30",
                headers={"Last-Event-ID": str(OPEN_TS + 15)},
                min_events=2,
            )
            assert ev_resume[0]["event"] == "status"
            assert ev_resume[1]["event"] == "tick"
            assert ev_resume[1]["id"] == str(OPEN_TS + 45)

            # 3) Cross-day stale Last-Event-ID -> full snapshot override
            ev_cross = await _consume_initial_chunks(
                app_instance,
                "/api/stream?tier=15",
                headers={"Last-Event-ID": "1700000015"},
                min_events=1,
            )
            assert ev_cross[0]["event"] == "snapshot"
            assert rt.broadcaster.active_client_count == 0

    asyncio.run(_run())


def test_auth_hook_blocks_when_auth_enabled_true(tmp_path: Path) -> None:
    cfg_dir = _prepare_isolated_workspace(tmp_path, auth_enabled=True)
    app_instance = create_app(
        project_root=tmp_path,
        config_dir=cfg_dir,
        start_background_loop=False,
    )

    async def _run() -> None:
        async with app_instance.router.lifespan_context(app_instance):
            transport = httpx.ASGITransport(app=app_instance)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                assert (await client.get("/api/health")).status_code == 401
                assert (await client.get("/")).status_code == 401

    asyncio.run(_run())
