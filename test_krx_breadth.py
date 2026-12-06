from __future__ import annotations

import argparse
import json
import random
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests

MARKETS: tuple[str, ...] = ("KOSPI", "KOSDAQ")
SAMPLING_TIERS: tuple[int, ...] = (15, 30, 60)
DEFAULT_INTERVAL_SEC: int = 15
DEFAULT_POLL_COUNT: int = 3
JITTER_RANGE_SEC: tuple[float, float] = (0.2, 0.8)
REQUEST_TIMEOUT_SEC: float = 10.0

ENDPOINT_TEMPLATES: dict[str, str] = {
    "primary_realtime": "https://polling.finance.naver.com/api/realtime/domestic/index/{market}",
    "fallback_basic": "https://m.stock.naver.com/api/index/{market}/basic",
    "fallback_integration": "https://m.stock.naver.com/api/index/{market}/integration",
}
ENDPOINT_ORDER: tuple[str, ...] = (
    "primary_realtime",
    "fallback_basic",
    "fallback_integration",
)

HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

BREADTH_KEYS = ("riseCount", "fallCount", "steadyCount", "upperCount", "lowerCount")


@dataclass(frozen=True)
class MarketBreadth:
    market: str
    source: str
    status_code: int
    elapsed_ms: float
    rise_count: int
    fall_count: int
    steady_count: int
    upper_count: int
    lower_count: int
    raw_snippet: dict[str, Any]

    @property
    def breadth_ratio(self) -> float:
        total = self.rise_count + self.fall_count + self.steady_count
        return (self.rise_count - self.fall_count) / total if total > 0 else 0.0

    @property
    def snapshot_key(self) -> tuple[int, int, int, int, int]:
        return (
            self.rise_count,
            self.fall_count,
            self.steady_count,
            self.upper_count,
            self.lower_count,
        )


@dataclass(frozen=True)
class MarketSummary:
    total_rise: int
    total_fall: int
    total_steady: int
    net_breadth: int
    breadth_ratio: float
    extreme_spread: int
    kospi_kosdaq_spread: float


def _parse_int(value: Any) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value.replace(",", "").strip())
    raise ValueError(f"Cannot parse integer from {value!r}")


def _find_breadth_container(payload: Any) -> dict[str, Any]:
    """Locate the dict containing riseCount/fallCount/steadyCount in Naver JSON."""
    if not isinstance(payload, dict):
        raise KeyError("Expected JSON object at root")

    if all(k in payload for k in ("riseCount", "fallCount", "steadyCount")):
        return payload

    datas = payload.get("datas")
    if isinstance(datas, list) and datas and isinstance(datas[0], dict):
        first = datas[0]
        if all(k in first for k in ("riseCount", "fallCount", "steadyCount")):
            return first

    up_down = payload.get("upDownStockInfo")
    if isinstance(up_down, dict) and all(
        k in up_down for k in ("riseCount", "fallCount", "steadyCount")
    ):
        return up_down

    raise KeyError("Missing breadth fields (riseCount, fallCount, steadyCount)")


def _ordered_sources(preferred_source: str | None) -> list[str]:
    if preferred_source and preferred_source in ENDPOINT_TEMPLATES:
        return [preferred_source] + [s for s in ENDPOINT_ORDER if s != preferred_source]
    return list(ENDPOINT_ORDER)


def fetch_market_breadth(
    session: requests.Session,
    market: str,
    preferred_source: str | None = None,
) -> MarketBreadth:
    """Fetch breadth data for a market, falling back across configured endpoints."""
    last_error: Exception | None = None

    for source_name in _ordered_sources(preferred_source):
        url = ENDPOINT_TEMPLATES[source_name].format(market=market)
        start = time.perf_counter()
        try:
            resp = session.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT_SEC)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
        except requests.RequestException as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            print(f"[WARN] {market} ({source_name}) request failed in {elapsed_ms:.1f}ms: {exc}")
            last_error = exc
            continue

        if resp.status_code in (403, 429) or resp.status_code != 200:
            snippet = resp.text[:300].replace("\n", " ")
            print(
                f"[WARN] {market} ({source_name}) HTTP {resp.status_code} "
                f"({elapsed_ms:.1f}ms) | body[:300]: {snippet}"
            )
            last_error = RuntimeError(f"HTTP {resp.status_code} from {source_name}")
            continue

        try:
            payload = resp.json()
            container = _find_breadth_container(payload)
            rise_count = _parse_int(container["riseCount"])
            fall_count = _parse_int(container["fallCount"])
            steady_count = _parse_int(container["steadyCount"])
            upper_count = _parse_int(container.get("upperCount", 0))
            lower_count = _parse_int(container.get("lowerCount", 0))
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            snippet = resp.text[:300].replace("\n", " ")
            print(
                f"[WARN] {market} ({source_name}) HTTP {resp.status_code} "
                f"parse error ({type(exc).__name__}: {exc}) | body[:300]: {snippet}"
            )
            last_error = exc
            continue

        raw_snippet = {k: container[k] for k in BREADTH_KEYS if k in container}
        return MarketBreadth(
            market=market,
            source=source_name,
            status_code=resp.status_code,
            elapsed_ms=elapsed_ms,
            rise_count=rise_count,
            fall_count=fall_count,
            steady_count=steady_count,
            upper_count=upper_count,
            lower_count=lower_count,
            raw_snippet=raw_snippet,
        )

    raise RuntimeError(f"All endpoints failed for {market}: {last_error}")


def summarize_breadth(results: dict[str, MarketBreadth]) -> MarketSummary:
    """Aggregate KOSPI and KOSDAQ breadth without double-counting limit up/down."""
    values = list(results.values())
    total_rise = sum(r.rise_count for r in values)
    total_fall = sum(r.fall_count for r in values)
    total_steady = sum(r.steady_count for r in values)
    net_breadth = total_rise - total_fall
    total_all = total_rise + total_fall + total_steady
    breadth_ratio = net_breadth / total_all if total_all > 0 else 0.0
    extreme_spread = sum(r.upper_count - r.lower_count for r in values)
    kospi_kosdaq_spread = results["KOSPI"].breadth_ratio - results["KOSDAQ"].breadth_ratio
    return MarketSummary(
        total_rise=total_rise,
        total_fall=total_fall,
        total_steady=total_steady,
        net_breadth=net_breadth,
        breadth_ratio=breadth_ratio,
        extreme_spread=extreme_spread,
        kospi_kosdaq_spread=kospi_kosdaq_spread,
    )


def run_polling_test(interval_sec: int, poll_count: int) -> None:
    inspected_markets: set[str] = set()
    preferred_sources: dict[str, str] = {}
    prev_snapshots: dict[str, tuple[int, int, int, int, int]] = {}
    prev_net_breadth: int | None = None

    tier_label = "标准档" if interval_sec == DEFAULT_INTERVAL_SEC else "扩展档"
    poll_desc = f"{poll_count} 次" if poll_count > 0 else "持续运行 (Ctrl+C 停止)"
    print(f"启动 KRX 市场广度采集 | 采样档位={interval_sec}s ({tier_label}) | 轮次={poll_desc}")

    round_idx = 0
    with requests.Session() as session:
        try:
            while poll_count == 0 or round_idx < poll_count:
                round_idx += 1
                loop_start = time.perf_counter()
                now_str = datetime.now().strftime("%H:%M:%S")
                header_total = f"/{poll_count}" if poll_count > 0 else ""
                print(f"\n=== Poll #{round_idx}{header_total} @ {now_str} ===")

                round_results: dict[str, MarketBreadth] = {}
                changed_any = False

                for market in MARKETS:
                    result = fetch_market_breadth(
                        session,
                        market,
                        preferred_source=preferred_sources.get(market),
                    )
                    preferred_sources[market] = result.source
                    round_results[market] = result

                    if market not in inspected_markets:
                        print(
                            f"[SCHEMA CHECK] {market} ({result.source}) raw fields: "
                            f"{json.dumps(result.raw_snippet, ensure_ascii=False)}"
                        )
                        inspected_markets.add(market)

                    prev_snap = prev_snapshots.get(market)
                    if prev_snap is None:
                        freshness_tag = "INIT"
                    elif result.snapshot_key != prev_snap:
                        freshness_tag = "FRESH"
                        changed_any = True
                    else:
                        freshness_tag = "SAME"
                    prev_snapshots[market] = result.snapshot_key

                    print(
                        f"  {result.market:<6} | source={result.source:<20} | "
                        f"HTTP {result.status_code} | {result.elapsed_ms:6.1f} ms | "
                        f"涨={result.rise_count} (涨停={result.upper_count}), "
                        f"跌={result.fall_count} (跌停={result.lower_count}), "
                        f"平={result.steady_count} | 广度={result.breadth_ratio:+.4f} [{freshness_tag}]"
                    )

                summary = summarize_breadth(round_results)
                delta_str = (
                    f"{summary.net_breadth - prev_net_breadth:+d}"
                    if prev_net_breadth is not None
                    else "N/A"
                )
                prev_net_breadth = summary.net_breadth
                round_status = "数据已更新" if (round_idx == 1 or changed_any) else "与上次快照一致"

                print(
                    f"  [TOTAL] 总涨={summary.total_rise}, 总跌={summary.total_fall}, "
                    f"总平={summary.total_steady} | "
                    f"净广度={summary.net_breadth:+d} (Δ={delta_str}) | "
                    f"广度比率={summary.breadth_ratio:+.4f} | "
                    f"涨跌停净差={summary.extreme_spread:+d} | "
                    f"大盘-中小盘剪刀差={summary.kospi_kosdaq_spread:+.4f} | {round_status}"
                )

                if poll_count == 0 or round_idx < poll_count:
                    fetch_elapsed = time.perf_counter() - loop_start
                    jitter = random.uniform(*JITTER_RANGE_SEC)
                    sleep_sec = max(1.0, interval_sec - fetch_elapsed) + jitter
                    print(f"  Sleeping {sleep_sec:.2f}s (目标档位 {interval_sec}s + 抖动)...")
                    time.sleep(sleep_sec)
        except KeyboardInterrupt:
            print("\n收到中断信号，已停止采样。")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KRX (KOSPI & KOSDAQ) 实时市场广度采样脚本（支持 15s / 30s / 60s 三档）"
    )
    parser.add_argument(
        "--interval",
        type=int,
        choices=SAMPLING_TIERS,
        default=DEFAULT_INTERVAL_SEC,
        help="采样间隔档位（秒），可选 15（标准默认）、30、60",
    )
    parser.add_argument(
        "--polls",
        type=int,
        default=DEFAULT_POLL_COUNT,
        help="采样次数（默认 3 次；设为 0 表示持续轮询直到 Ctrl+C）",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.polls < 0:
        raise SystemExit("--polls 必须 >= 0")
    run_polling_test(interval_sec=args.interval, poll_count=args.polls)
