from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.L0_domain.tier_view import TierAggregationRule, validate_tier_multiple
from app.L1_infra.config_loader import (
    ConfigError,
    HealthConfig,
    IndicatorsConfig,
    ScheduleConfig,
    ServerConfig,
    StorageConfig,
    TiersConfig,
    UpstreamConfig,
    load_health_config,
    load_indicators_config,
    load_schedule_config,
    load_server_config,
    load_storage_config,
    load_tiers_config,
    load_upstream_config,
)
from app.L1_infra.naver_client import NaverClient
from app.L1_infra.secrets_store import AuthSecrets, load_auth_secrets
from app.L1_infra.sqlite_repo import SqliteTickRepository
from app.L1_infra.trading_calendar import KrxTradingCalendar
from app.L2_service.archive_job import ArchiveJob
from app.L2_service.broadcaster import Broadcaster
from app.L2_service.collect_loop import CollectOrchestrator
from app.L2_service.day_buffer import DayBuffer
from app.L2_service.session_clock import ClockTimingPolicy, SessionStateMachine
from app.L3_api.auth_hook import verify_request_access
from app.L3_api.routes_auth import router as auth_router
from app.L3_api.routes_rest import router as rest_router
from app.L3_api.routes_stream import router as stream_router

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class AppRuntime:
    upstream_cfg: UpstreamConfig
    schedule_cfg: ScheduleConfig
    tiers_cfg: TiersConfig
    indicators_cfg: IndicatorsConfig
    health_cfg: HealthConfig
    storage_cfg: StorageConfig
    server_cfg: ServerConfig
    auth_secrets: AuthSecrets | None
    tier_rule: TierAggregationRule
    archive_dir: Path
    repo: SqliteTickRepository
    naver_client: NaverClient
    day_buffer: DayBuffer
    broadcaster: Broadcaster
    orchestrator: CollectOrchestrator
    stop_event: asyncio.Event
    loop_task: asyncio.Task[None] | None


def _resolve_storage_path(base_root: Path, configured_path: str) -> Path:
    candidate = Path(configured_path)
    return candidate if candidate.is_absolute() else (base_root / candidate)


def build_runtime(
    project_root: Path,
    *,
    config_dir: Path | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    now_fn: Callable[[], float] = time.time,
) -> AppRuntime:
    cfg_dir = config_dir or (project_root / "config")
    upstream_cfg = load_upstream_config(cfg_dir / "upstream.yaml")
    schedule_cfg = load_schedule_config(cfg_dir / "schedule.yaml")
    tiers_cfg = load_tiers_config(cfg_dir / "tiers.yaml")
    indicators_cfg = load_indicators_config(cfg_dir / "indicators.yaml")
    health_cfg = load_health_config(cfg_dir / "health.yaml")
    storage_cfg = load_storage_config(cfg_dir / "storage.yaml")
    server_cfg = load_server_config(cfg_dir / "server.yaml")

    # Cross-config consistency checks at composition root (keeping YAML files independent per R5)
    for tier in tiers_cfg.allowed_tiers:
        try:
            validate_tier_multiple(tier, base_interval_sec=schedule_cfg.base_interval_sec)
        except ValueError as exc:
            raise ConfigError(f"跨配置约束冲突 (tiers vs schedule): {exc}") from exc

    if indicators_cfg.delta_window_sec % schedule_cfg.base_interval_sec != 0:
        raise ConfigError(
            f"跨配置约束冲突: delta_window_sec ({indicators_cfg.delta_window_sec}) "
            f"必须为 base_interval_sec ({schedule_cfg.base_interval_sec}) 的整数倍"
        )

    if set(upstream_cfg.markets) != {"KOSPI", "KOSDAQ"}:
        raise ConfigError(
            f"配置非法: upstream.yaml markets 必须精确包含 KOSPI 与 KOSDAQ，当前 {upstream_cfg.markets}"
        )

    tier_rule = TierAggregationRule(
        base_interval_sec=schedule_cfg.base_interval_sec,
        bull_threshold=indicators_cfg.bull_threshold,
        bear_threshold=indicators_cfg.bear_threshold,
        delta_window_sec=indicators_cfg.delta_window_sec,
        ratio_precision=indicators_cfg.ratio_precision,
        ad_ratio_precision=indicators_cfg.ad_ratio_precision,
        timezone_name=schedule_cfg.timezone,
    )

    sqlite_path = _resolve_storage_path(project_root, storage_cfg.sqlite_path)
    archive_dir = _resolve_storage_path(project_root, storage_cfg.archive_dir)
    auth_secrets_path = _resolve_storage_path(project_root, server_cfg.auth_secrets_path)
    auth_secrets = (
        load_auth_secrets(auth_secrets_path)
        if server_cfg.auth_enabled and auth_secrets_path.is_file()
        else None
    )

    repo = SqliteTickRepository(sqlite_path, busy_timeout_ms=storage_cfg.busy_timeout_ms)
    calendar = KrxTradingCalendar(
        calendar_name=schedule_cfg.calendar_name,
        timezone_name=schedule_cfg.timezone,
    )
    naver_client = NaverClient(upstream_cfg, transport=http_transport)
    day_buffer = DayBuffer(tier_rule)
    broadcaster = Broadcaster(
        allowed_tiers=tiers_cfg.allowed_tiers,
        max_clients=server_cfg.max_sse_clients,
        queue_size=server_cfg.subscriber_queue_size,
    )
    clock_policy = ClockTimingPolicy(
        timezone_name=schedule_cfg.timezone,
        base_interval_sec=schedule_cfg.base_interval_sec,
        wake_lead_sec=schedule_cfg.wake_lead_sec,
        daily_probe_kst=schedule_cfg.daily_probe_kst,
        close_settle_delay_sec=schedule_cfg.close_settle_delay_sec,
        close_final_deadline_sec=schedule_cfg.close_final_deadline_sec,
        stale_after_failures=health_cfg.stale_after_failures,
    )
    clock = SessionStateMachine(clock_policy)
    archive_job = ArchiveJob(repo, archive_dir)

    orchestrator = CollectOrchestrator(
        schedule_cfg=schedule_cfg,
        calendar=calendar,
        naver_client=naver_client,
        repo=repo,
        day_buffer=day_buffer,
        clock=clock,
        archive_job=archive_job,
        retain_hot_days=storage_cfg.retain_hot_days,
        on_tick=lambda t: broadcaster.publish_tick_from_buffer(t, day_buffer),
        on_status=lambda st, rsn, last_ts, next_ts: broadcaster.publish_status(
            session_status=st,
            reason=rsn,
            last_ok_slot_ts=last_ts,
            next_slot_ts=next_ts,
        ),
        now_fn=now_fn,
    )

    return AppRuntime(
        upstream_cfg=upstream_cfg,
        schedule_cfg=schedule_cfg,
        tiers_cfg=tiers_cfg,
        indicators_cfg=indicators_cfg,
        health_cfg=health_cfg,
        storage_cfg=storage_cfg,
        server_cfg=server_cfg,
        auth_secrets=auth_secrets,
        tier_rule=tier_rule,
        archive_dir=archive_dir,
        repo=repo,
        naver_client=naver_client,
        day_buffer=day_buffer,
        broadcaster=broadcaster,
        orchestrator=orchestrator,
        stop_event=asyncio.Event(),
        loop_task=None,
    )


def create_app(
    *,
    project_root: Path = DEFAULT_PROJECT_ROOT,
    config_dir: Path | None = None,
    start_background_loop: bool = True,
    http_transport: httpx.AsyncBaseTransport | None = None,
    now_fn: Callable[[], float] = time.time,
) -> FastAPI:
    static_dir = project_root / "static"

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        runtime = build_runtime(
            project_root,
            config_dir=config_dir,
            http_transport=http_transport,
            now_fn=now_fn,
        )
        runtime.orchestrator.bootstrap_from_storage()
        app_instance.state.runtime = runtime
        if start_background_loop:
            runtime.loop_task = asyncio.create_task(
                runtime.orchestrator.run_forever(runtime.stop_event)
            )
        try:
            yield
        finally:
            runtime.stop_event.set()
            if runtime.loop_task is not None:
                runtime.loop_task.cancel()
                await asyncio.gather(runtime.loop_task, return_exceptions=True)
            await runtime.naver_client.aclose()
            runtime.repo.close()

    fastapi_app = FastAPI(title="KRX Breadth Monitor Pro", lifespan=lifespan)
    fastapi_app.include_router(auth_router)
    fastapi_app.include_router(rest_router)
    fastapi_app.include_router(stream_router)

    if static_dir.is_dir():
        fastapi_app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @fastapi_app.get("/", dependencies=[Depends(verify_request_access)])
        def serve_index() -> FileResponse:
            return FileResponse(static_dir / "index.html")

    return fastapi_app


app = create_app()
