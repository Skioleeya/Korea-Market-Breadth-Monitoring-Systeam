from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.L1_infra.config_loader import load_upstream_config
from app.L1_infra.naver_client import NaverClient


async def run_probe(rounds: int, interval_sec: float) -> int:
    cfg = load_upstream_config(PROJECT_ROOT / "config" / "upstream.yaml")
    client = NaverClient(cfg)
    try:
        for idx in range(1, rounds + 1):
            bundle = await client.fetch_poll_bundle()
            st = bundle.market_status
            print(
                f"[Probe {idx}/{rounds}] OK | latency={bundle.latency_ms}ms | "
                f"date={st.today_date} trading={st.is_trading_day} phase={st.phase} "
                f"(session={st.session_type}, detail={st.detail_type})"
            )
            for m_name in cfg.markets:
                c = bundle.counts_by_market[m_name]
                print(
                    f"  {m_name:<6}: rise={c.rise_count} (up={c.upper_count}), "
                    f"fall={c.fall_count} (lo={c.lower_count}), steady={c.steady_count}, total={c.total}"
                )
            if idx < rounds:
                await asyncio.sleep(interval_sec)
        return 0
    finally:
        await client.aclose()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Naver Finance 单接口连通性与 Schema 探针")
    parser.add_argument("--rounds", type=int, default=1, help="探测轮次")
    parser.add_argument("--interval", type=float, default=3.0, help="轮次间隔秒数")
    args = parser.parse_args()
    if args.rounds < 1:
        raise SystemExit("--rounds 必须 >= 1")
    rc = asyncio.run(run_probe(args.rounds, args.interval))
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
