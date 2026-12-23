"""Apify Actor entry point for Polymarket Crypto Binomial & Friction Edge Scanner."""

from __future__ import annotations

import asyncio
from typing import Any

from apify import Actor

from .polyedge_paper_bot import scan_once


async def main() -> None:
    async with Actor:
        inp: dict[str, Any] = await Actor.get_input() or {}
        max_markets = max(1, min(100, int(inp.get("maxMarkets", 25))))
        latency_ms = float(inp.get("latencyMs", 250.0))
        fee_bps = float(inp.get("feeBps", 150.0))
        slippage_bps = float(inp.get("slippageBps", 50.0))
        bankroll = float(inp.get("bankrollUsd", 1000.0))
        offline_demo = bool(inp.get("offlineDemo", False))

        Actor.log.info(
            f"Scanning Polymarket crypto markets (max={max_markets}, lat={latency_ms}ms, fee={fee_bps}bps, offline={offline_demo})"
        )
        snap = scan_once(
            latency_ms=latency_ms,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            bankroll=bankroll,
            offline_demo=offline_demo,
        )
        markets = snap["markets"][:max_markets]
        for row in markets:
            await Actor.push_data(row)
            try:
                await Actor.charge(event_name="market-analyzed", count=1)
            except Exception:
                # Charging may be disabled in local/non-PPE test runs
                pass
        await Actor.set_value("SUMMARY", snap["summary"])
        Actor.log.info(f"Completed: pushed {len(markets)} markets | summary={snap['summary']}")


if __name__ == "__main__":
    asyncio.run(main())
