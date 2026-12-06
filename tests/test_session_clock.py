from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from app.L0_domain.tier_view import TierAggregationRule
from app.L1_infra.archive_reader import read_day_archive_gz
from app.L1_infra.config_loader import ScheduleConfig, UpstreamConfig
from app.L1_infra.naver_client import NaverClient
from app.L1_infra.sqlite_repo import SqliteTickRepository
from app.L1_infra.trading_calendar import CalendarDaySchedule, KrxTradingCalendar
from app.L2_service.archive_job import ArchiveJob
from app.L2_service.broadcaster import Broadcaster
from app.L2_service.collect_loop import CollectOrchestrator
from app.L2_service.day_buffer import DayBuffer
from app.L2_service.session_clock import (
    ClockTimingPolicy,
    SessionStateMachine,
    compute_wake_timestamp,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
OPEN_TS = 1796601600  # 2026-12-07 09:00:00 KST
CLOSE_TS = 1796625000  # 2026-12-07 15:30:00 KST

POLICY = ClockTimingPolicy(
    timezone_name="Asia/Seoul",
    base_interval_sec=15,
    wake_lead_sec=300,
    daily_probe_kst="08:55:00",
    close_final_deadline_sec=900,
    stale_after_failures=2,
)

RULE = TierAggregationRule(
    base_interval_sec=15,
    bull_threshold=0.25,
    bear_threshold=-0.25,
    delta_window_sec=300,
    ratio_precision=4,
    ad_ratio_precision=2,
    timezone_name="Asia/Seoul",
)


def test_session_clock_naver_overrides_calendar_on_temp_holiday_and_suneung_delay() -> None:
    sm = SessionStateMachine(POLICY)
    mon_sched = CalendarDaySchedule(
        trade_date="2026-12-07", is_session=True, open_ts=OPEN_TS, close_ts=CLOSE_TS
    )
    wake_ts = compute_wake_timestamp(mon_sched, POLICY)
    assert wake_ts == OPEN_TS - 300  # 08:55:00 KST

    # 1) Temporary unannounced holiday: calendar says session, Naver says HOLIDAY -> HOLIDAY
    assert sm.should_wake_from_idle(wake_ts, mon_sched) is True
    sm.enter_waking("2026-12-07", is_calendar_session=True)
    assert sm.apply_waking_probe("HOLIDAY", now_ts=wake_ts) == "HOLIDAY"

    # 2) Suneung 1-hour delayed open (10:00): at 09:00 Naver is still PREOPEN -> stays WAKING until OPEN
    sm2 = SessionStateMachine(POLICY)
    sm2.enter_waking("2026-11-19", is_calendar_session=True)
    assert sm2.apply_waking_probe("PREOPEN", now_ts=OPEN_TS) == "WAKING"
    assert sm2.apply_waking_probe("PREOPEN", now_ts=OPEN_TS + 1800) == "WAKING"
    assert sm2.apply_waking_probe("REGULAR_OPEN", now_ts=OPEN_TS + 3600) == "LIVE"


def test_session_clock_daily_probe_catches_calendar_false_holiday_once() -> None:
    sm = SessionStateMachine(POLICY)
    non_sess = CalendarDaySchedule(
        trade_date="2026-12-06", is_session=False, open_ts=None, close_ts=None
    )
    probe_ts = compute_wake_timestamp(non_sess, POLICY)
    assert sm.should_wake_from_idle(probe_ts, non_sess) is True
    sm.enter_waking("2026-12-06", is_calendar_session=False)
    assert sm.apply_waking_probe("HOLIDAY", now_ts=probe_ts) == "HOLIDAY"


def test_session_clock_stale_recovery_and_closing_final_tick() -> None:
    sm = SessionStateMachine(POLICY)
    sm.enter_waking("2026-12-07", is_calendar_session=True)
    sm.apply_waking_probe("REGULAR_OPEN", now_ts=OPEN_TS)
    assert sm.state == "LIVE"

    # 1st timeout keeps LIVE; 2nd timeout enters STALE; next success recovers LIVE
    assert sm.apply_transient_failure(now_ts=OPEN_TS + 15) == "LIVE"
    assert sm.apply_transient_failure(now_ts=OPEN_TS + 30) == "STALE"
    state, is_final = sm.apply_active_poll_success(
        "REGULAR_OPEN", slot_ts=OPEN_TS + 45, calendar_close_ts=CLOSE_TS
    )
    assert (state, is_final) == ("LIVE", False)

    # At 15:30:00 Naver still finalizing closing auction (REGULAR_OPEN) -> enters CLOSING, not final yet
    state, is_final = sm.apply_active_poll_success(
        "REGULAR_OPEN", slot_ts=CLOSE_TS, calendar_close_ts=CLOSE_TS
    )
    assert (state, is_final) == ("CLOSING", False)

    # At 15:30:15 Naver flips to REGULAR_CLOSED -> captures final tick and enters CLOSED
    state, is_final = sm.apply_active_poll_success(
        "REGULAR_CLOSED", slot_ts=CLOSE_TS + 15, calendar_close_ts=CLOSE_TS
    )
    assert (state, is_final) == ("CLOSED", True)


def test_orchestrator_end_to_end_same_data_persists_closing_archives_and_broadcasts(
    tmp_path: Path,
) -> None:
    kp_json = (FIXTURES / "kospi_integration.json").read_text(encoding="utf-8")
    kq_json = (FIXTURES / "kosdaq_integration.json").read_text(encoding="utf-8")
    open_status = json.loads((FIXTURES / "market_status_open.json").read_text(encoding="utf-8"))

    current_phase = {"detail": "open", "session": "regularMarket"}
    fake_clock = {"now": float(OPEN_TS - 300)}  # Start at 08:55:00 KST

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "marketStatus" in url:
            body = json.loads(json.dumps(open_status))
            for st in body["result"]["exchanges"][0]["statuses"]:
                st["latest"]["session"]["marketStatusDetailType"] = current_phase["detail"]
                st["latest"]["session"]["marketSessionType"] = current_phase["session"]
            return httpx.Response(200, json=body)
        if "KOSPI" in url:
            return httpx.Response(200, text=kp_json)
        return httpx.Response(200, text=kq_json)

    sched_cfg = ScheduleConfig(
        timezone="Asia/Seoul",
        calendar_name="XKRX",
        base_interval_sec=15,
        wake_lead_sec=300,
        daily_probe_kst="08:55:00",
        waking_poll_sec=15,
        idle_check_sec=30,
        close_final_deadline_sec=900,
        heartbeat_sec=15,
        sse_retry_ms=3000,
    )
    up_cfg = UpstreamConfig(
        markets=("KOSPI", "KOSDAQ"),
        breadth_url_template="https://m.stock.naver.com/api/index/{market}/integration",
        market_status_url="https://m.stock.naver.com/front-api/marketStatus?exchanges=krx",
        connect_timeout_sec=2.0,
        read_timeout_sec=3.0,
        headers={"User-Agent": "Test/1.0"},
    )

    repo = SqliteTickRepository(tmp_path / "breadth.db", busy_timeout_ms=3000)
    arch_dir = tmp_path / "archive"
    arch_job = ArchiveJob(repo, arch_dir)
    buf = DayBuffer(RULE)
    hub = Broadcaster(allowed_tiers=(15, 30, 60), max_clients=8, queue_size=16)
    sub_15 = hub.subscribe(15)
    sub_30 = hub.subscribe(30)

    cal = KrxTradingCalendar(calendar_name="XKRX", timezone_name="Asia/Seoul")
    sm = SessionStateMachine(POLICY)

    async def _run() -> None:
        client = NaverClient(up_cfg, transport=httpx.MockTransport(handler))
        orch = CollectOrchestrator(
            schedule_cfg=sched_cfg,
            calendar=cal,
            naver_client=client,
            repo=repo,
            day_buffer=buf,
            clock=sm,
            archive_job=arch_job,
            on_tick=lambda t: hub.publish_tick_from_buffer(t, buf),
            on_status=lambda st, rsn, last_ts, next_ts: hub.publish_status(
                session_status=st,
                reason=rsn,
                last_ok_slot_ts=last_ts,
                next_slot_ts=next_ts,
            ),
            now_fn=lambda: fake_clock["now"],
        )
        orch.bootstrap_from_storage()

        # Step 1: IDLE -> WAKING at 08:55:00
        current_phase["detail"] = "preopen"
        await orch.step_once()
        assert sm.state == "WAKING"
        # WAKING preflight does NOT persist to SQLite
        await orch.step_once()
        assert repo.fetch_ticks_by_date("2026-12-07") == []

        # Step 2: 09:00:00 Naver opens -> LIVE
        fake_clock["now"] = float(OPEN_TS)
        current_phase["detail"] = "open"
        await orch.step_once()
        assert sm.state == "LIVE"

        # Step 3: Poll two consecutive identical 15s slots (09:00:15 and 09:00:30) -> both stored!
        fake_clock["now"] = float(OPEN_TS + 15)
        await orch.step_once()
        fake_clock["now"] = float(OPEN_TS + 30)
        await orch.step_once()
        assert buf.tick_count == 2

        # Step 4: Jump to 15:30:15 with Naver closed -> captures final tick, enters CLOSED, then archives
        fake_clock["now"] = float(CLOSE_TS + 15)
        current_phase["detail"] = "close"
        await orch.step_once()
        assert sm.state == "CLOSED"
        await orch.step_once()
        assert sm.state == "IDLE"

        archived = read_day_archive_gz(arch_dir, "2026-12-07")
        assert len(archived) == 3
        assert archived[-1].is_close_final is True

        # Verify tier=15 got 3 tick events while tier=30 got 2 (at :15 and final :15)
        events_15 = []
        while not sub_15.queue.empty():
            msg = sub_15.queue.get_nowait()
            if msg and msg.event == "tick":
                events_15.append(msg)
        events_30 = []
        while not sub_30.queue.empty():
            msg = sub_30.queue.get_nowait()
            if msg and msg.event == "tick":
                events_30.append(msg)
        assert len(events_15) == 3
        assert len(events_30) == 2

        await client.aclose()

    asyncio.run(_run())
    repo.close()
