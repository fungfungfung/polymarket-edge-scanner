"""Pure-stdlib quantitative pricing & friction stress-testing for binary crypto markets."""

from __future__ import annotations

import math
import re
from typing import Any


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_digital_prob(
    spot: float, strike: float, t_years: float, sigma: float, r: float = 0.0, direction: str = "above"
) -> float:
    """Exact Black-Scholes risk-neutral digital probability N(d2) (or N(-d2) for below)."""
    if spot <= 0 or strike <= 0 or sigma <= 0:
        return 0.5
    if t_years <= 1e-9:
        if direction == "below":
            return 1.0 if spot < strike else 0.0
        return 1.0 if spot >= strike else 0.0
    d2 = (math.log(spot / strike) + (r - 0.5 * sigma * sigma) * t_years) / (sigma * math.sqrt(t_years))
    p_above = _norm_cdf(d2)
    return (1.0 - p_above) if direction == "below" else p_above


def binomial_digital_prob(
    spot: float, strike: float, t_years: float, sigma: float, steps: int = 50, r: float = 0.0, direction: str = "above"
) -> float:
    """Cox-Ross-Rubinstein binomial tree probability of ending above (or below) strike."""
    if spot <= 0 or strike <= 0 or sigma <= 0 or steps < 2:
        return bs_digital_prob(spot, strike, t_years, sigma, r, direction)
    if t_years <= 1e-9:
        return bs_digital_prob(spot, strike, t_years, sigma, r, direction)
    dt = t_years / steps
    u = math.exp(sigma * math.sqrt(dt))
    d = 1.0 / u
    disc_q = (math.exp(r * dt) - d) / (u - d)
    q = max(0.0, min(1.0, disc_q))
    log_q = math.log(q) if q > 0 else -1e9
    log_1mq = math.log(1.0 - q) if q < 1.0 else -1e9
    log_fact_n = math.lgamma(steps + 1)
    prob = 0.0
    for k in range(steps + 1):
        term_price = spot * (u ** k) * (d ** (steps - k))
        if abs(term_price - strike) / strike < 1e-9:
            weight = 0.5
        elif (term_price < strike) if direction == "below" else (term_price > strike):
            weight = 1.0
        else:
            continue
        log_c = log_fact_n - math.lgamma(k + 1) - math.lgamma(steps - k + 1)
        log_p = log_c + k * log_q + (steps - k) * log_1mq
        prob += weight * math.exp(max(-700.0, log_p))
    return max(0.0, min(1.0, prob))


def compute_realized_vol(closes: list[float], interval_minutes: float = 1.0) -> float:
    """Annualized log-return realized volatility clamped to [0.15, 3.0]."""
    if len(closes) < 5:
        return 0.65
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]
    if len(rets) < 4:
        return 0.65
    mean = sum(rets) / len(rets)
    var = sum((x - mean) ** 2 for x in rets) / max(1, len(rets) - 1)
    periods_per_year = (365.0 * 24.0 * 60.0) / max(0.1, interval_minutes)
    vol = math.sqrt(var * periods_per_year)
    return max(0.15, min(3.0, round(vol, 4)))


def evaluate_market_edge(
    fair_prob: float, best_ask: float, best_bid: float, sigma: float,
    latency_ms: float = 250.0, taker_fee_bps: float = 150.0, slippage_bps: float = 50.0,
    bankroll: float = 1000.0, max_kelly_frac: float = 0.25, max_pos_pct: float = 0.05,
) -> dict[str, Any]:
    """Compute gross edge vs net edge after spread, fee, slippage, and adverse-selection latency penalty."""
    ask = max(0.01, min(0.99, float(best_ask)))
    bid = max(0.0, min(ask, float(best_bid))) if best_bid > 0 else max(0.01, ask - 0.02)
    spread = max(0.0, ask - bid)
    fee_cost = ask * (taker_fee_bps / 10000.0)
    slip_cost = slippage_bps / 10000.0
    # Adverse-selection penalty: ~sigma * sqrt(latency_ms / year) scaled for short-term toxic flow
    latency_pen = sigma * math.sqrt(max(0.0, latency_ms) / (365.0 * 86400.0 * 1000.0)) * 22.0
    total_friction = round(fee_cost + slip_cost + latency_pen + spread * 0.5, 4)

    gross_yes = fair_prob - ask
    net_yes = fair_prob - ask - total_friction
    no_ask = max(0.01, min(0.99, 1.0 - bid))
    gross_no = (1.0 - fair_prob) - no_ask
    net_no = (1.0 - fair_prob) - no_ask - total_friction

    best_side, best_net, entry = ("LONG_YES", net_yes, ask) if net_yes >= net_no else ("LONG_NO", net_no, no_ask)
    if best_net <= 0.005:
        signal, kelly_usd = "NO_EDGE_AFTER_FRICTION", 0.0
    else:
        signal = best_side
        full_kelly = best_net / max(0.05, 1.0 - entry)
        frac = min(max_pos_pct, max(0.0, full_kelly * max_kelly_frac))
        kelly_usd = round(bankroll * frac, 2)

    return {
        "fair_prob": round(fair_prob, 4), "best_ask": round(ask, 4), "best_bid": round(bid, 4),
        "spread": round(spread, 4), "fee_cost": round(fee_cost, 4), "slippage_cost": round(slip_cost, 4),
        "latency_penalty": round(latency_pen, 4), "total_friction": total_friction,
        "gross_edge_yes": round(gross_yes, 4), "net_edge_yes": round(net_yes, 4),
        "gross_edge_no": round(gross_no, 4), "net_edge_no": round(net_no, 4),
        "quarter_kelly_usd": kelly_usd, "signal": signal,
    }


_ASSET_PATTERNS = [
    ("BTC", re.compile(r"\b(btc|bitcoin)\b", re.I)),
    ("ETH", re.compile(r"\b(eth|ethereum)\b", re.I)),
    ("SOL", re.compile(r"\b(sol|solana)\b", re.I)),
    ("XRP", re.compile(r"\bxrp\b", re.I)),
]
_STRIKE_RE = re.compile(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kKmM])?")
_BELOW_RE = re.compile(r"\b(below|under|less than|lower than|dip to|drop to|fall below)\b", re.I)
_TOUCH_RE = re.compile(r"\b(reach|hit|touch|dip to|drop to|fall below|rise to|climb to)\b", re.I)
_UPDOWN_RE = re.compile(r"\b(up or down|higher or lower|rise or fall)\b", re.I)


def bs_one_touch_prob(spot: float, barrier: float, t_years: float, sigma: float, r: float = 0.0) -> float:
    """Closed-form GBM one-touch barrier probability (assumes barrier not already touched historically)."""
    if spot <= 0 or barrier <= 0 or sigma <= 0 or t_years <= 1e-9:
        return 1.0 if abs(spot - barrier) < 1e-9 else 0.0
    if abs(spot - barrier) / spot < 1e-4:
        return 1.0
    is_up = barrier > spot
    log_bs = math.log(barrier / spot)
    mu = r - 0.5 * sigma * sigma
    vol_rt = sigma * math.sqrt(t_years)
    if is_up:
        p1 = _norm_cdf((-log_bs + mu * t_years) / vol_rt)
        expo = max(-60.0, min(60.0, (2.0 * mu * log_bs) / (sigma * sigma)))
        p2 = math.exp(expo) * _norm_cdf((-log_bs - mu * t_years) / vol_rt)
    else:
        p1 = _norm_cdf((log_bs - mu * t_years) / vol_rt)
        expo = max(-60.0, min(60.0, (2.0 * mu * log_bs) / (sigma * sigma)))
        p2 = math.exp(expo) * _norm_cdf((log_bs + mu * t_years) / vol_rt)
    return max(0.0, min(1.0, p1 + p2))


def parse_crypto_question(question: str, spot_map: dict[str, float]) -> dict[str, Any] | None:
    """Detect crypto asset, strike price, direction, and expiry vs one-touch payoff type."""
    if not question:
        return None
    asset = None
    for code, pat in _ASSET_PATTERNS:
        if pat.search(question):
            asset = code
            break
    if not asset:
        return None
    spot = float(spot_map.get(asset, 0.0))
    if spot <= 0:
        return None
    m_strike = _STRIKE_RE.search(question)
    is_updown = bool(_UPDOWN_RE.search(question))
    if m_strike:
        raw_num = float(m_strike.group(1).replace(",", ""))
        suffix = (m_strike.group(2) or "").lower()
        strike = raw_num * 1000.0 if suffix == "k" else raw_num * 1_000_000.0 if suffix == "m" else raw_num
    elif is_updown:
        strike = spot
    else:
        return None
    if strike <= 0 or strike > spot * 25.0 or strike < spot * 0.05:
        return None
    direction = "below" if _BELOW_RE.search(question) else "above"
    is_touch = bool(_TOUCH_RE.search(question)) and not is_updown
    return {
        "asset": asset,
        "spot": spot,
        "strike": strike,
        "direction": direction,
        "is_touch_barrier": is_touch,
        "market_type": (
            "one_touch_barrier" if is_touch
            else "up_or_down_atm" if (is_updown and not m_strike)
            else "european_digital"
        ),
    }
