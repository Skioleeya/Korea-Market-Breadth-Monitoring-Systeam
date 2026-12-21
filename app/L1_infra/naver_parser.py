from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

REQUIRED_BREADTH_KEYS = (
    "riseCount",
    "fallCount",
    "steadyCount",
    "upperCount",
    "lowerCount",
)

NaverPhase = Literal["HOLIDAY", "PREOPEN", "REGULAR_OPEN", "REGULAR_CLOSED"]


class UpstreamTransientError(RuntimeError):
    """Raised on timeouts, connection resets, HTTP 429/5xx, or PREOPEN/OPEN reset; triggers retry."""


class UpstreamContractError(RuntimeError):
    """Raised on HTTP 403/non-200 or JSON schema/field violation; halts collection immediately."""


@dataclass(frozen=True)
class RawMarketCounts:
    market: str
    rise_count: int
    fall_count: int
    steady_count: int
    upper_count: int
    lower_count: int

    @property
    def total(self) -> int:
        return self.rise_count + self.fall_count + self.steady_count


@dataclass(frozen=True)
class MarketStatusSnapshot:
    today_date: str
    is_trading_day: bool
    phase: NaverPhase
    session_type: str | None
    detail_type: str | None


def _parse_strict_non_negative_int(
    raw_val: Any,
    *,
    field_name: str,
    market: str,
    treat_dash_as_transient: bool = False,
) -> int:
    if isinstance(raw_val, bool):
        raise UpstreamContractError(f"{market} 字段 {field_name} 类型非法 (bool)")
    if isinstance(raw_val, int):
        parsed = raw_val
    elif isinstance(raw_val, str):
        cleaned = raw_val.replace(",", "").strip()
        if cleaned == "-" and treat_dash_as_transient:
            raise UpstreamTransientError(
                f"{market} 字段 {field_name} 开市时段瞬态占位符 '-'"
            )
        if not cleaned or not cleaned.isdigit():
            raise UpstreamContractError(
                f"{market} 字段 {field_name} 非合法非负整数字符串: {raw_val!r}"
            )
        parsed = int(cleaned)
    else:
        raise UpstreamContractError(
            f"{market} 字段 {field_name} 类型非法 ({type(raw_val).__name__}): {raw_val!r}"
        )
    if parsed < 0:
        raise UpstreamContractError(f"{market} 字段 {field_name} 不得为负数: {parsed}")
    return parsed


def parse_integration_breadth(
    payload: Any,
    *,
    expected_market: str,
    treat_dash_as_transient: bool = False,
    treat_zero_as_transient: bool = False,
) -> RawMarketCounts:
    """Strictly validate /api/index/{market}/integration payload without fallback or default 0."""
    if not isinstance(payload, dict):
        raise UpstreamContractError(f"{expected_market} integration 响应根节点非 JSON 对象")

    item_code = payload.get("itemCode")
    if item_code != expected_market:
        raise UpstreamContractError(
            f"{expected_market} integration itemCode 不匹配: 实际为 {item_code!r}"
        )

    info = payload.get("upDownStockInfo")
    if not isinstance(info, dict):
        raise UpstreamContractError(f"{expected_market} integration 缺失字典字段 upDownStockInfo")

    missing = [k for k in REQUIRED_BREADTH_KEYS if k not in info or info[k] is None]
    if missing:
        raise UpstreamContractError(
            f"{expected_market} upDownStockInfo 缺失必填字段: {missing}"
        )

    parsed = {
        key: _parse_strict_non_negative_int(
            info[key],
            field_name=key,
            market=expected_market,
            treat_dash_as_transient=treat_dash_as_transient,
        )
        for key in REQUIRED_BREADTH_KEYS
    }
    counts = RawMarketCounts(
        market=expected_market,
        rise_count=parsed["riseCount"],
        fall_count=parsed["fallCount"],
        steady_count=parsed["steadyCount"],
        upper_count=parsed["upperCount"],
        lower_count=parsed["lowerCount"],
    )
    if counts.total <= 0:
        if treat_zero_as_transient:
            raise UpstreamTransientError(
                f"{expected_market} 盘前/开市重置瞬态样本总数为 0 (total={counts.total})"
            )
        raise UpstreamContractError(f"{expected_market} 样本总数为 0 (total={counts.total})")
    if counts.upper_count > counts.rise_count:
        raise UpstreamContractError(
            f"{expected_market} upperCount({counts.upper_count}) > riseCount({counts.rise_count})"
        )
    if counts.lower_count > counts.fall_count:
        raise UpstreamContractError(
            f"{expected_market} lowerCount({counts.lower_count}) > fallCount({counts.fall_count})"
        )
    return counts


def _classify_single_market_phase(entry: dict[str, Any], market: str) -> tuple[str, bool, NaverPhase, str | None, str | None]:
    today = entry.get("today")
    latest = entry.get("latest")
    if not isinstance(today, dict) or not isinstance(latest, dict):
        raise UpstreamContractError(f"marketStatus {market} 缺少 today 或 latest 对象")

    today_date = today.get("date")
    is_trading = today.get("isTradingDay")
    if not isinstance(today_date, str) or not today_date or not isinstance(is_trading, bool):
        raise UpstreamContractError(f"marketStatus {market} today.date/isTradingDay 非法")

    session = latest.get("session")
    trade_base = latest.get("tradeBaseAt")
    if not isinstance(session, dict) or not isinstance(trade_base, str):
        raise UpstreamContractError(f"marketStatus {market} latest.session/tradeBaseAt 非法")

    session_type = session.get("marketSessionType")
    detail_type = session.get("marketStatusDetailType")
    if detail_type is not None and not isinstance(detail_type, str):
        raise UpstreamContractError(f"marketStatus {market} marketStatusDetailType 类型非法")
    if session_type is not None and not isinstance(session_type, str):
        raise UpstreamContractError(f"marketStatus {market} marketSessionType 类型非法")

    norm_session = session_type.lower() if isinstance(session_type, str) else None
    norm_detail = detail_type.lower() if isinstance(detail_type, str) else None

    if not is_trading:
        return today_date, False, "HOLIDAY", session_type, detail_type

    if trade_base != today_date:
        # Before today's session updates tradeBaseAt, KRX is not yet open for today
        return today_date, True, "PREOPEN", session_type, detail_type

    if norm_session == "regularmarket":
        if norm_detail == "open":
            return today_date, True, "REGULAR_OPEN", session_type, detail_type
        if norm_detail == "preopen":
            return today_date, True, "PREOPEN", session_type, detail_type
        if norm_detail in ("close", "break"):
            return today_date, True, "REGULAR_CLOSED", session_type, detail_type

    if norm_session == "aftermarket":
        # Once KRX/NXT transitions to afterMarket on today's tradeBaseAt, regular KRX is closed
        return today_date, True, "REGULAR_CLOSED", session_type, detail_type

    if norm_session in ("premarket", None) and norm_detail in ("preopen", "open", "close"):
        return today_date, True, "PREOPEN", session_type, detail_type

    raise UpstreamContractError(
        f"marketStatus {market} 未识别的会话组合: session={session_type!r}, detail={detail_type!r}"
    )


def parse_krx_market_status(
    payload: Any, *, required_markets: tuple[str, ...]
) -> MarketStatusSnapshot:
    """Parse /front-api/marketStatus?exchanges=krx and resolve unified KRX regular-session phase."""
    if not isinstance(payload, dict) or payload.get("isSuccess") is not True:
        raise UpstreamContractError("marketStatus 响应非成功状态或非 JSON 对象")

    result = payload.get("result")
    exchanges = result.get("exchanges") if isinstance(result, dict) else None
    if not isinstance(exchanges, list):
        raise UpstreamContractError("marketStatus 缺少 result.exchanges 列表")

    krx_obj = next(
        (ex for ex in exchanges if isinstance(ex, dict) and ex.get("exchange") == "krx"),
        None,
    )
    if krx_obj is None or not isinstance(krx_obj.get("statuses"), list):
        raise UpstreamContractError("marketStatus 缺少 exchange=='krx' 状态列表")

    by_market: dict[str, dict[str, Any]] = {}
    for item in krx_obj["statuses"]:
        if isinstance(item, dict) and item.get("stockType") == "stock":
            m_type = item.get("marketType")
            if isinstance(m_type, str):
                by_market[m_type] = item

    parsed_list = []
    for market in required_markets:
        if market not in by_market:
            raise UpstreamContractError(f"marketStatus 缺少市场 {market} (stockType=='stock') 条目")
        parsed_list.append(_classify_single_market_phase(by_market[market], market))

    dates = {p[0] for p in parsed_list}
    trading_flags = {p[1] for p in parsed_list}
    if len(dates) != 1 or len(trading_flags) != 1:
        raise UpstreamContractError(f"KOSPI/KOSDAQ 日期或交易日标志不一致: {parsed_list}")

    today_date = parsed_list[0][0]
    is_trading = parsed_list[0][1]
    phases = {p[2] for p in parsed_list}

    if not is_trading:
        phase: NaverPhase = "HOLIDAY"
    elif "REGULAR_OPEN" in phases:
        # Keep sampling as long as either KOSPI or KOSDAQ regular session is still open
        phase = "REGULAR_OPEN"
    elif phases == {"REGULAR_CLOSED"}:
        # Regular session settles only when BOTH markets report regular session closed
        phase = "REGULAR_CLOSED"
    else:
        phase = "PREOPEN"

    return MarketStatusSnapshot(
        today_date=today_date,
        is_trading_day=is_trading,
        phase=phase,
        session_type=parsed_list[0][3],
        detail_type=parsed_list[0][4],
    )
