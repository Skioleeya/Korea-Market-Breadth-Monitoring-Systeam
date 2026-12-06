from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.L0_domain.tick import RawTick
from app.L1_infra.archive_reader import (
    ArchiveNotFoundError,
    list_archived_dates,
    read_day_archive_gz,
)
from app.L1_infra.archive_writer import write_day_archive_gz
from app.L1_infra.config_loader import UpstreamConfig
from app.L1_infra.naver_client import NaverClient
from app.L1_infra.naver_parser import (
    UpstreamContractError,
    UpstreamTransientError,
    parse_integration_breadth,
    parse_krx_market_status,
)
from app.L1_infra.sqlite_repo import SqliteTickRepository
from app.L1_infra.trading_calendar import CalendarCoverageError, KrxTradingCalendar

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _upstream_cfg() -> UpstreamConfig:
    return UpstreamConfig(
        markets=("KOSPI", "KOSDAQ"),
        breadth_url_template="https://m.stock.naver.com/api/index/{market}/integration",
        market_status_url="https://m.stock.naver.com/front-api/marketStatus?exchanges=krx",
        connect_timeout_sec=2.0,
        read_timeout_sec=3.0,
        headers={"User-Agent": "TestAgent/1.0"},
    )


def test_parse_integration_handles_thousand_commas_and_rejects_missing_key() -> None:
    kq_raw = json.loads((FIXTURES / "kosdaq_integration.json").read_text(encoding="utf-8"))
    counts = parse_integration_breadth(kq_raw, expected_market="KOSDAQ")
    assert counts.rise_count == 288
    assert counts.fall_count == 1404
    assert counts.steady_count == 58
    assert counts.upper_count == 8
    assert counts.lower_count == 0
    assert counts.total == 1750

    # Missing upperCount must fail fast instead of defaulting to 0
    del kq_raw["upDownStockInfo"]["upperCount"]
    with pytest.raises(UpstreamContractError, match="upperCount"):
        parse_integration_breadth(kq_raw, expected_market="KOSDAQ")


def test_parse_integration_rejects_zero_total_and_limit_exceeding_rise() -> None:
    zero_payload = {
        "itemCode": "KOSPI",
        "upDownStockInfo": {
            "riseCount": "0",
            "fallCount": "0",
            "steadyCount": "0",
            "upperCount": "0",
            "lowerCount": "0",
        },
    }
    with pytest.raises(UpstreamContractError, match="样本总数为 0"):
        parse_integration_breadth(zero_payload, expected_market="KOSPI")

    bad_limit = {
        "itemCode": "KOSPI",
        "upDownStockInfo": {
            "riseCount": "5",
            "fallCount": "10",
            "steadyCount": "2",
            "upperCount": "6",
            "lowerCount": "0",
        },
    }
    with pytest.raises(UpstreamContractError, match="upperCount"):
        parse_integration_breadth(bad_limit, expected_market="KOSPI")


def test_parse_krx_market_status_phases() -> None:
    open_payload = json.loads((FIXTURES / "market_status_open.json").read_text(encoding="utf-8"))
    st_open = parse_krx_market_status(open_payload, required_markets=("KOSPI", "KOSDAQ"))
    assert st_open.today_date == "2026-12-07"
    assert st_open.is_trading_day is True
    assert st_open.phase == "REGULAR_OPEN"

    # Transition to afterMarket on same tradeBaseAt => REGULAR_CLOSED
    after_payload = json.loads((FIXTURES / "market_status_open.json").read_text(encoding="utf-8"))
    for entry in after_payload["result"]["exchanges"][0]["statuses"]:
        entry["latest"]["session"]["marketSessionType"] = "afterMarket"
        entry["latest"]["session"]["marketStatusDetailType"] = "open"
    st_closed = parse_krx_market_status(after_payload, required_markets=("KOSPI", "KOSDAQ"))
    assert st_closed.phase == "REGULAR_CLOSED"

    # Non-trading weekend/holiday => HOLIDAY
    hol_payload = json.loads((FIXTURES / "market_status_open.json").read_text(encoding="utf-8"))
    for entry in hol_payload["result"]["exchanges"][0]["statuses"]:
        entry["today"]["isTradingDay"] = False
    st_hol = parse_krx_market_status(hol_payload, required_markets=("KOSPI", "KOSDAQ"))
    assert st_hol.phase == "HOLIDAY"


def test_naver_client_classifies_429_as_contract_and_timeout_as_transient() -> None:
    kp_json = (FIXTURES / "kospi_integration.json").read_text(encoding="utf-8")
    kq_json = (FIXTURES / "kosdaq_integration.json").read_text(encoding="utf-8")
    st_json = (FIXTURES / "market_status_open.json").read_text(encoding="utf-8")

    def ok_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "marketStatus" in url:
            return httpx.Response(200, text=st_json)
        if "KOSPI" in url:
            return httpx.Response(200, text=kp_json)
        return httpx.Response(200, text=kq_json)

    async def _run_cases() -> None:
        client_ok = NaverClient(_upstream_cfg(), transport=httpx.MockTransport(ok_handler))
        bundle = await client_ok.fetch_poll_bundle()
        assert bundle.market_status.phase == "REGULAR_OPEN"
        assert bundle.counts_by_market["KOSPI"].rise_count == 127
        assert bundle.counts_by_market["KOSDAQ"].fall_count == 1404
        await client_ok.aclose()

        # Single-market 429 must raise UpstreamContractError
        def rate_limit_handler(request: httpx.Request) -> httpx.Response:
            if "KOSDAQ" in str(request.url):
                return httpx.Response(429, text="Too Many Requests")
            return ok_handler(request)

        client_429 = NaverClient(_upstream_cfg(), transport=httpx.MockTransport(rate_limit_handler))
        with pytest.raises(UpstreamContractError, match="HTTP 429"):
            await client_429.fetch_poll_bundle()
        await client_429.aclose()

        # Single-market timeout must raise UpstreamTransientError
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            if "KOSDAQ" in str(request.url):
                raise httpx.ReadTimeout("timed out", request=request)
            return ok_handler(request)

        client_to = NaverClient(_upstream_cfg(), transport=httpx.MockTransport(timeout_handler))
        with pytest.raises(UpstreamTransientError, match="请求超时"):
            await client_to.fetch_poll_bundle()
        await client_to.aclose()

    asyncio.run(_run_cases())


def test_sqlite_repo_and_gzip_archive_roundtrip_and_path_traversal_guard(tmp_path: Path) -> None:
    repo = SqliteTickRepository(tmp_path / "breadth.db", busy_timeout_ms=3000)
    repo.verify_writable()

    t1 = RawTick(
        slot_ts=1796601600,
        fetched_at_ms=1796601600400,
        trade_date="2026-12-07",
        is_close_final=False,
        kp_adv=127,
        kp_dec=759,
        kp_steady=24,
        kp_up=1,
        kp_lo=0,
        kq_adv=288,
        kq_dec=1404,
        kq_steady=58,
        kq_up=8,
        kq_lo=0,
        latency_ms=400,
    )
    t2 = RawTick(**{**t1.__dict__, "slot_ts": 1796601615, "is_close_final": True})
    repo.upsert_tick(t1)
    repo.upsert_tick(t2)

    loaded = repo.fetch_ticks_by_date("2026-12-07")
    assert loaded == [t1, t2]
    assert repo.list_distinct_dates() == ["2026-12-07"]
    repo.close()

    arch_dir = tmp_path / "archive"
    gz_path = write_day_archive_gz(arch_dir, "2026-12-07", loaded)
    assert gz_path.is_file()
    assert list_archived_dates(arch_dir) == ["2026-12-07"]
    assert read_day_archive_gz(arch_dir, "2026-12-07") == [t1, t2]

    with pytest.raises(ValueError, match="非法日期格式"):
        read_day_archive_gz(arch_dir, "../2026-12-07")
    with pytest.raises(ArchiveNotFoundError):
        read_day_archive_gz(arch_dir, "2026-12-01")


def test_trading_calendar_schedule_and_out_of_bounds_rejection() -> None:
    cal = KrxTradingCalendar(calendar_name="XKRX", timezone_name="Asia/Seoul")
    sun = cal.get_day_schedule(date(2026, 12, 6))
    assert sun.is_session is False
    mon = cal.get_day_schedule(date(2026, 12, 7))
    assert mon.is_session is True
    assert mon.open_ts == 1796601600  # 09:00 KST
    assert mon.close_ts == 1796625000  # 15:30 KST

    # First business day of 2026 (2026-01-02) opens 1 hour late at 10:00 KST
    jan2 = cal.get_day_schedule(date(2026, 1, 2))
    assert jan2.is_session is True
    assert (jan2.close_ts - jan2.open_ts) == int(5.5 * 3600)

    with pytest.raises(CalendarCoverageError):
        cal.get_day_schedule(date(2099, 1, 5))
