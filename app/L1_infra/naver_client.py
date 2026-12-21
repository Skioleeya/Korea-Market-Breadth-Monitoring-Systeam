from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.L1_infra.config_loader import UpstreamConfig
from app.L1_infra.naver_parser import (
    MarketStatusSnapshot,
    RawMarketCounts,
    UpstreamContractError,
    UpstreamTransientError,
    parse_integration_breadth,
    parse_krx_market_status,
)

HTTP_OK = 200
HTTP_SERVER_ERROR_MIN = 500
HTTP_FORBIDDEN = 403
HTTP_TOO_MANY_REQUESTS = 429


@dataclass(frozen=True)
class UpstreamPollBundle:
    market_status: MarketStatusSnapshot
    counts_by_market: dict[str, RawMarketCounts]
    latency_ms: int


class NaverClient:
    """Single-endpoint async HTTP client for Naver Finance without fallback or silent retries."""

    def __init__(
        self,
        config: UpstreamConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._cfg = config
        timeout = httpx.Timeout(
            timeout=config.read_timeout_sec,
            connect=config.connect_timeout_sec,
        )
        self._client = httpx.AsyncClient(
            headers=config.headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return max(1, round((time.perf_counter() - started) * 1000))

    @staticmethod
    def _format_request_error(exc: Exception, elapsed_ms: int) -> str:
        exc_type = type(exc).__name__
        detail = str(exc).strip()
        summary = f"{exc_type}: {detail}" if detail else exc_type
        return f"({elapsed_ms}ms) {summary}"

    async def _get_json(self, url: str, *, label: str) -> tuple[Any, int]:
        started = time.perf_counter()
        try:
            response = await self._client.get(url)
        except httpx.TimeoutException as exc:
            elapsed_ms = self._elapsed_ms(started)
            raise UpstreamTransientError(
                f"{label} 请求超时 {self._format_request_error(exc, elapsed_ms)}"
            ) from exc
        except httpx.TransportError as exc:
            elapsed_ms = self._elapsed_ms(started)
            raise UpstreamTransientError(
                f"{label} 网络连接异常 {self._format_request_error(exc, elapsed_ms)}"
            ) from exc

        elapsed_ms = self._elapsed_ms(started)
        code = response.status_code

        if code == HTTP_FORBIDDEN:
            raise UpstreamContractError(f"{label} 触发上游风控封禁 HTTP {code}")
        if code == HTTP_TOO_MANY_REQUESTS:
            raise UpstreamTransientError(f"{label} 触发上游限流重试 HTTP {code}")
        if code >= HTTP_SERVER_ERROR_MIN:
            raise UpstreamTransientError(f"{label} 上游服务端临时错误 HTTP {code}")
        if code != HTTP_OK:
            raise UpstreamContractError(f"{label} 非预期状态码 HTTP {code}")

        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise UpstreamContractError(f"{label} JSON 解析失败: {exc}") from exc
        return data, elapsed_ms

    async def fetch_market_status(self) -> tuple[MarketStatusSnapshot, int]:
        payload, latency_ms = await self._get_json(
            self._cfg.market_status_url, label="marketStatus"
        )
        snapshot = parse_krx_market_status(payload, required_markets=self._cfg.markets)
        return snapshot, latency_ms

    async def _fetch_single_market_raw(self, market: str) -> tuple[str, Any, int]:
        url = self._cfg.breadth_url_template.format(market=market)
        payload, latency_ms = await self._get_json(url, label=f"{market}.integration")
        return market, payload, latency_ms

    async def fetch_single_market_breadth(
        self, market: str, *, treat_dash_as_transient: bool = False
    ) -> tuple[RawMarketCounts, int]:
        _, payload, latency_ms = await self._fetch_single_market_raw(market)
        counts = parse_integration_breadth(
            payload,
            expected_market=market,
            treat_dash_as_transient=treat_dash_as_transient,
        )
        return counts, latency_ms

    async def fetch_poll_bundle(self) -> UpstreamPollBundle:
        """Concurrently fetch marketStatus + all configured markets; any single failure aborts the slot."""
        status_coro = self.fetch_market_status()
        market_coros = [self._fetch_single_market_raw(m) for m in self._cfg.markets]
        results = await asyncio.gather(status_coro, *market_coros)

        status_snapshot, status_ms = results[0]
        allow_reset_transient = status_snapshot.phase in ("PREOPEN", "REGULAR_OPEN")
        counts_by_market: dict[str, RawMarketCounts] = {}
        latencies = [status_ms]

        for market, payload, ms in results[1:]:
            counts_by_market[market] = parse_integration_breadth(
                payload,
                expected_market=market,
                treat_dash_as_transient=allow_reset_transient,
                treat_zero_as_transient=allow_reset_transient,
            )
            latencies.append(ms)

        return UpstreamPollBundle(
            market_status=status_snapshot,
            counts_by_market=counts_by_market,
            latency_ms=max(latencies),
        )
