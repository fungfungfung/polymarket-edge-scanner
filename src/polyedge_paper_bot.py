#!/usr/bin/env python3
"""Zero-risk Polymarket Quant Paper Trading Bot CLI (100% read-only public APIs, zero keys/wallets)."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from quant_math import (
        binomial_digital_prob,
        bs_digital_prob,
        bs_one_touch_prob,
        compute_realized_vol,
        evaluate_market_edge,
        parse_crypto_question,
    )
except ImportError:
    from .quant_math import (
        binomial_digital_prob,
        bs_digital_prob,
        bs_one_touch_prob,
        compute_realized_vol,
        evaluate_market_edge,
        parse_crypto_question,
    )

UA = {"User-Agent": "PolyEdgeLab/1.0 (Research-ReadOnly)"}
ASSETS = {
    "BTC": ("BTCUSDT", "XXBTZUSD", "BTC"),
    "ETH": ("ETHUSDT", "XETHZUSD", "ETH"),
    "SOL": ("SOLUSDT", "SOLUSD", "SOL"),
    "XRP": ("XRPUSDT", "XXRPZUSD", "XRP"),
}


def _get_json(url: str, timeout: float = 8.0) -> Any:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_asset_spot_vol(asset: str) -> tuple[float, float, str]:
    """Fetch spot & annualized 1m realized vol with Binance -> Kraken -> Coinbase failover."""
    bn_sym, kr_pair, cb_sym = ASSETS[asset]
    try:
        rows = _get_json(f"https://api.binance.com/api/v3/klines?symbol={bn_sym}&interval=1m&limit=60")
        closes = [float(r[4]) for r in rows]
        if closes:
            return closes[-1], compute_realized_vol(closes, 1.0), "binance"
    except Exception:
        pass
    try:
        data = _get_json(f"https://api.kraken.com/0/public/OHLC?pair={kr_pair}&interval=1")
        result = data.get("result", {})
        key = next((k for k in result if k != "last"), None)
        if key:
            closes = [float(r[4]) for r in result[key][-60:]]
            if closes:
                return closes[-1], compute_realized_vol(closes, 1.0), "kraken"
    except Exception:
        pass
    try:
        cb = _get_json(f"https://api.coinbase.com/v2/prices/{cb_sym}-USD/spot")
        return float(cb["data"]["amount"]), 0.65, "coinbase_spot_fallback"
    except Exception:
        return 0.0, 0.65, "unavailable"


def fetch_polymarket_crypto_markets(limit: int = 100) -> list[dict[str, Any]]:
    """Fetch active Polymarket markets from public Gamma API across volume & crypto searches."""
    seen: dict[str, dict[str, Any]] = {}
    urls = [
        f"https://gamma-api.polymarket.com/markets?active=true&closed=false&limit={limit}&order=volume24hr&ascending=false",
        f"https://gamma-api.polymarket.com/markets?active=true&closed=false&limit={limit}&tag_slug=crypto",
        "https://gamma-api.polymarket.com/events?active=true&closed=false&limit=40&order=volume24hr&ascending=false",
    ]
    for url in urls:
        try:
            payload = _get_json(url, timeout=10.0)
            if not isinstance(payload, list):
                continue
            for item in payload:
                if "markets" in item and isinstance(item["markets"], list):
                    for m in item["markets"]:
                        mid = str(m.get("id") or m.get("conditionId") or "")
                        if mid:
                            seen[mid] = m
                else:
                    mid = str(item.get("id") or item.get("conditionId") or "")
                    if mid:
                        seen[mid] = item
        except Exception:
            continue
    return list(seen.values())


def fetch_clob_top(token_id: str) -> tuple[float, float]:
    """Fetch best bid & best ask from public Polymarket CLOB /book (no auth)."""
    q = urllib.parse.urlencode({"token_id": token_id})
    book = _get_json(f"https://clob.polymarket.com/book?{q}", timeout=6.0)
    bids = book.get("bids") or []
    asks = book.get("asks") or []
    best_bid = max((float(x["price"]) for x in bids), default=0.0)
    best_ask = min((float(x["price"]) for x in asks), default=0.0)
    return best_bid, best_ask


def _hours_to_expiry(end_date_str: str | None) -> float:
    if not end_date_str:
        return 24.0
    try:
        dt = datetime.fromisoformat(str(end_date_str).replace("Z", "+00:00"))
        delta_s = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.05, min(24.0 * 365.0, delta_s / 3600.0))
    except Exception:
        return 24.0


def _offline_demo_inputs() -> tuple[dict[str, tuple[float, float, str]], list[dict[str, Any]]]:
    spots = {
        "BTC": (45200.0, 0.58, "offline_demo"),
        "ETH": (2410.0, 0.68, "offline_demo"),
        "SOL": (132.0, 0.85, "offline_demo"),
        "XRP": (0.82, 0.78, "offline_demo"),
    }
    now_iso = datetime.now(timezone.utc).isoformat()
    markets = [
        {"id": "demo-1", "question": "Bitcoin above $45,500 on Dec 22?", "outcomePrices": '["0.46","0.54"]', "bestBid": 0.45, "bestAsk": 0.47, "volume24hr": 182400, "endDate": now_iso, "slug": "demo-btc-45500"},
        {"id": "demo-2", "question": "Ethereum Up or Down - 5 Minute Demo", "outcomePrices": '["0.51","0.49"]', "bestBid": 0.49, "bestAsk": 0.52, "volume24hr": 94500, "endDate": now_iso, "slug": "demo-eth-5m"},
        {"id": "demo-3", "question": "Solana above $140 this week?", "outcomePrices": '["0.38","0.62"]', "bestBid": 0.36, "bestAsk": 0.40, "volume24hr": 61200, "endDate": now_iso, "slug": "demo-sol-140"},
    ]
    return spots, markets


def scan_once(
    latency_ms: float = 250.0, fee_bps: float = 150.0, slippage_bps: float = 50.0,
    bankroll: float = 1000.0, max_clob: int = 8, offline_demo: bool = False,
) -> dict[str, Any]:
    """Run one read-only scan across active crypto markets and compute friction-adjusted edge."""
    ts = datetime.now(timezone.utc).isoformat()
    if offline_demo:
        asset_data, raw_markets = _offline_demo_inputs()
    else:
        asset_data = {a: fetch_asset_spot_vol(a) for a in ASSETS}
        raw_markets = fetch_polymarket_crypto_markets(limit=100)
    spot_map = {a: v[0] for a, v in asset_data.items() if v[0] > 0}
    results: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, float]] = set()
    skipped_settled = 0
    clob_checked = 0
    for m in raw_markets:
        q_str = str(m.get("question", "")).strip()
        parsed = parse_crypto_question(q_str, spot_map)
        if not parsed:
            continue
        dedup_k = (parsed["asset"], q_str.lower(), round(parsed["strike"], 2))
        if dedup_k in seen_keys:
            continue
        seen_keys.add(dedup_k)
        vol_24h = float(m.get("volume24hr") or 0.0)
        hrs = _hours_to_expiry(m.get("endDate"))
        if not offline_demo and (hrs <= 0.12 or vol_24h < 50.0):
            skipped_settled += 1
            continue
        asset = parsed["asset"]
        spot, sigma, src = asset_data[asset]
        t_years = hrs / (365.0 * 24.0)
        p_bs_dig = bs_digital_prob(spot, parsed["strike"], t_years, sigma, direction=parsed["direction"])
        if parsed["is_touch_barrier"]:
            p_model = bs_one_touch_prob(spot, parsed["strike"], t_years, sigma)
            model_name = "one_touch_reflection"
        else:
            p_model = binomial_digital_prob(spot, parsed["strike"], t_years, sigma, steps=50, direction=parsed["direction"])
            model_name = "binomial_crr_50"
        prices_raw = m.get("outcomePrices")
        try:
            prices = json.loads(prices_raw) if isinstance(prices_raw, str) else (prices_raw or [])
            mid_yes = float(prices[0]) if prices else 0.5
        except Exception:
            mid_yes = 0.5
        best_bid = float(m.get("bestBid") or 0.0)
        best_ask = float(m.get("bestAsk") or 0.0)
        if (best_ask <= 0 or best_bid <= 0) and not offline_demo and clob_checked < max_clob:
            try:
                toks_raw = m.get("clobTokenIds")
                toks = json.loads(toks_raw) if isinstance(toks_raw, str) else (toks_raw or [])
                if toks:
                    cb_bid, cb_ask = fetch_clob_top(str(toks[0]))
                    if cb_ask > 0:
                        best_bid, best_ask = cb_bid, cb_ask
                    clob_checked += 1
            except Exception:
                pass
        if best_ask <= 0:
            best_ask = min(0.99, mid_yes + 0.015)
        if best_bid <= 0:
            best_bid = max(0.01, best_ask - 0.03)
        if not offline_demo and (best_ask >= 0.985 or best_ask <= 0.015):
            skipped_settled += 1
            continue
        ev = evaluate_market_edge(p_model, best_ask, best_bid, sigma, latency_ms, fee_bps, slippage_bps, bankroll)
        results.append({
            "timestamp": ts, "id": str(m.get("id", "")), "slug": str(m.get("slug", "")),
            "question": q_str, "asset": asset, "spot": round(spot, 4),
            "strike": round(parsed["strike"], 4), "direction": parsed["direction"],
            "market_type": parsed["market_type"], "pricing_model": model_name, "vol_source": src,
            "sigma_ann": sigma, "hours_to_expiry": round(hrs, 2),
            "volume_24h": round(vol_24h, 2),
            "p_binomial": round(p_model, 4), "p_black_scholes": round(p_bs_dig, 4),
            "best_bid": ev["best_bid"], "best_ask": ev["best_ask"], "spread": ev["spread"],
            "gross_edge_yes": ev["gross_edge_yes"], "total_friction": ev["total_friction"],
            "net_edge_yes": ev["net_edge_yes"], "net_edge_no": ev["net_edge_no"],
            "latency_penalty": ev["latency_penalty"], "fee_cost": ev["fee_cost"],
            "quarter_kelly_usd": ev["quarter_kelly_usd"], "signal": ev["signal"],
        })
    results.sort(key=lambda r: r["volume_24h"], reverse=True)
    naive_pos = sum(1 for r in results if max(r["gross_edge_yes"], (1 - r["p_binomial"]) - (1 - r["best_bid"])) > 0.005)
    net_pos = sum(1 for r in results if r["signal"] != "NO_EDGE_AFTER_FRICTION")
    return {
        "generated_at": ts, "mode": "offline_demo" if offline_demo else "live_readonly",
        "params": {"latency_ms": latency_ms, "fee_bps": fee_bps, "slippage_bps": slippage_bps, "bankroll": bankroll},
        "assets": {a: {"spot": v[0], "sigma_ann": v[1], "source": v[2]} for a, v in asset_data.items()},
        "summary": {
            "total_gamma_markets_fetched": len(raw_markets),
            "active_liquid_crypto_markets": len(results),
            "skipped_expired_or_settled": skipped_settled,
            "naive_gross_edge_gt_0_5pct": naive_pos,
            "net_edge_surviving_friction": net_pos,
            "avg_spread": round(sum(r["spread"] for r in results) / len(results), 4) if results else 0.0,
            "avg_friction": round(sum(r["total_friction"] for r in results) / len(results), 4) if results else 0.0,
        },
        "markets": results,
    }


def _append_csv(csv_path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["timestamp", "asset", "question", "spot", "strike", "hours_to_expiry", "p_binomial", "best_bid", "best_ask", "spread", "gross_edge_yes", "total_friction", "net_edge_yes", "net_edge_no", "quarter_kelly_usd", "signal"]
    write_hdr = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if write_hdr:
            w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def main() -> None:
    ap = argparse.ArgumentParser(description="PolyEdge Lab zero-risk Polymarket paper-trading scanner")
    ap.add_argument("--once", action="store_true", help="Run a single scan and exit")
    ap.add_argument("--minutes", type=float, default=0.0, help="Run continuously for N minutes")
    ap.add_argument("--interval-sec", type=float, default=30.0, help="Polling interval in seconds")
    ap.add_argument("--latency-ms", type=float, default=250.0)
    ap.add_argument("--fee-bps", type=float, default=150.0)
    ap.add_argument("--slippage-bps", type=float, default=50.0)
    ap.add_argument("--bankroll", type=float, default=1000.0)
    ap.add_argument("--csv", type=Path, default=None, help="Optional CSV log path for paper signals")
    ap.add_argument("--out", type=Path, default=None, help="Optional JSON snapshot output path")
    ap.add_argument("--offline-demo", action="store_true", help="Use deterministic demo data (no network)")
    args = ap.parse_args()

    deadline = time.time() + max(0.0, args.minutes * 60.0)
    while True:
        snap = scan_once(args.latency_ms, args.fee_bps, args.slippage_bps, args.bankroll, offline_demo=args.offline_demo)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
        if args.csv:
            _append_csv(args.csv, snap["markets"])
        s = snap["summary"]
        print(f"[{snap['generated_at']}] gamma={s['total_gamma_markets_fetched']} active={s['active_liquid_crypto_markets']} skipped={s['skipped_expired_or_settled']} naive_gross={s['naive_gross_edge_gt_0_5pct']} surviving_friction={s['net_edge_surviving_friction']} avg_spread={s['avg_spread']} avg_friction={s['avg_friction']}")
        if args.once or args.minutes <= 0 or time.time() >= deadline:
            break
        time.sleep(max(5.0, args.interval_sec))


if __name__ == "__main__":
    main()
