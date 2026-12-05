"""Option maths (Black-Scholes, Greeks, IV) and option-chain analytics."""

import math
from datetime import datetime

from .db import IST, now_ist

RISK_FREE = 0.065          # approx. Indian T-bill yield
MIN_T = 1 / (365 * 24 * 60)  # one minute, to keep the maths finite at expiry


# ── Black-Scholes ────────────────────────────────────────────────────────────

def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def expiry_datetime(expiry: str) -> datetime:
    """'08-Dec-2026' → 08 Dec 2026 15:30 IST."""
    d = datetime.strptime(expiry, "%d-%b-%Y")
    return d.replace(hour=15, minute=30, tzinfo=IST)


def years_to_expiry(expiry: str, at: datetime | None = None) -> float:
    at = at or now_ist()
    secs = (expiry_datetime(expiry) - at).total_seconds()
    return max(secs / (365 * 24 * 3600), MIN_T)


def bs_price(S, K, T, sigma, opt, r=RISK_FREE):
    if sigma <= 0 or T <= MIN_T:
        return max(0.0, S - K) if opt == "CE" else max(0.0, K - S)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if opt == "CE":
        return S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def greeks(S, K, T, sigma, opt, r=RISK_FREE):
    """delta, gamma, theta (₹ per day), vega (₹ per 1 IV point) — per 1 unit."""
    if sigma <= 0 or T <= MIN_T:
        itm = (S > K) if opt == "CE" else (S < K)
        return {"delta": (1.0 if itm else 0.0) * (1 if opt == "CE" else -1), "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    sq = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sq)
    d2 = d1 - sigma * sq
    gamma = _npdf(d1) / (S * sigma * sq)
    vega = S * _npdf(d1) * sq / 100
    if opt == "CE":
        delta = _ncdf(d1)
        theta = (-S * _npdf(d1) * sigma / (2 * sq) - r * K * math.exp(-r * T) * _ncdf(d2)) / 365
    else:
        delta = _ncdf(d1) - 1
        theta = (-S * _npdf(d1) * sigma / (2 * sq) + r * K * math.exp(-r * T) * _ncdf(-d2)) / 365
    return {"delta": delta, "gamma": gamma, "theta": theta, "vega": vega}


def implied_vol(price, S, K, T, opt, r=RISK_FREE):
    """Bisection; returns None when the price is below intrinsic or unsolvable."""
    if price is None or price <= 0 or T <= MIN_T:
        return None
    intrinsic = max(0.0, S - K) if opt == "CE" else max(0.0, K - S)
    if price < intrinsic * 0.999:
        return None
    lo, hi = 0.005, 3.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, mid, opt, r) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


# ── chain analytics ──────────────────────────────────────────────────────────

def max_pain(rows):
    """Strike at which option buyers' total intrinsic payout is smallest."""
    best, best_val = None, None
    for cand in rows:
        k0 = cand["strike"]
        pay = 0
        for r in rows:
            k = r["strike"]
            pay += max(0, k0 - k) * r["CE"]["oi"] + max(0, k - k0) * r["PE"]["oi"]
        if best_val is None or pay < best_val:
            best, best_val = k0, pay
    return best


def chain_summary(chain: dict, band: list) -> dict:
    """Signals over the visible band (ATM ± N) plus full-chain OI levels."""
    rows = chain["rows"]
    spot = chain["spot"]
    atm = chain["atm"]

    def tot(rs, side, f):
        return sum(r[side][f] for r in rs)

    call_oi, put_oi = tot(rows, "CE", "oi"), tot(rows, "PE", "oi")
    call_vol, put_vol = tot(rows, "CE", "volume"), tot(rows, "PE", "volume")
    call_chg, put_chg = tot(rows, "CE", "chgOi"), tot(rows, "PE", "chgOi")
    b_call_buy, b_put_buy = tot(band, "CE", "totBuyQty"), tot(band, "PE", "totBuyQty")
    b_call_sell, b_put_sell = tot(band, "CE", "totSellQty"), tot(band, "PE", "totSellQty")

    pcr = round(put_oi / call_oi, 3) if call_oi else 0
    pcr_vol = round(put_vol / call_vol, 3) if call_vol else 0

    # Buy-side pressure in the band: share of resting buy quantity that sits on calls.
    bid_total = b_call_buy + b_put_buy
    call_pct = round(b_call_buy / bid_total * 100, 1) if bid_total else 50.0

    resistance = max(rows, key=lambda r: r["CE"]["oi"])["strike"] if rows else None
    support = max(rows, key=lambda r: r["PE"]["oi"])["strike"] if rows else None
    atm_row = next((r for r in rows if r["strike"] == atm), None)
    straddle = (atm_row["CE"]["ltp"] + atm_row["PE"]["ltp"]) if atm_row else 0
    atm_iv = None
    if atm_row:
        ivs = [v for v in (atm_row["CE"]["iv"], atm_row["PE"]["iv"]) if v]
        atm_iv = round(sum(ivs) / len(ivs), 2) if ivs else None

    # Bias score: OI positioning + fresh OI build-up + spot vs max pain. A bias,
    # not a buy/sell instruction.
    score = 0
    reasons = []
    if pcr > 1.2:
        score += 1; reasons.append(f"PCR {pcr} > 1.2: heavy put writing")
    elif pcr < 0.8:
        score -= 1; reasons.append(f"PCR {pcr} < 0.8: heavy call writing")
    if put_chg > call_chg * 1.3 and put_chg > 0:
        score += 1; reasons.append("Fresh put OI building faster than calls")
    elif call_chg > put_chg * 1.3 and call_chg > 0:
        score -= 1; reasons.append("Fresh call OI building faster than puts")
    mp = max_pain(rows) if rows else None
    if mp and spot:
        if spot < mp * 0.995:
            score += 1; reasons.append(f"Spot below max pain {mp}: pull upward")
        elif spot > mp * 1.005:
            score -= 1; reasons.append(f"Spot above max pain {mp}: pull downward")
    bias = "BULLISH" if score >= 2 else "MILDLY BULLISH" if score == 1 else \
           "BEARISH" if score <= -2 else "MILDLY BEARISH" if score == -1 else "NEUTRAL"

    dte = years_to_expiry(chain["expiry"]) * 365
    return {
        "pcr": pcr,
        "pcrVolume": pcr_vol,
        "totalCallOI": call_oi,
        "totalPutOI": put_oi,
        "callOIChange": call_chg,
        "putOIChange": put_chg,
        "bandCallBuyQty": b_call_buy,
        "bandPutBuyQty": b_put_buy,
        "bandCallSellQty": b_call_sell,
        "bandPutSellQty": b_put_sell,
        "callBidPct": call_pct,
        "putBidPct": round(100 - call_pct, 1),
        "maxPain": mp,
        "support": support,
        "resistance": resistance,
        "atmIV": atm_iv,
        "straddle": round(straddle, 2),
        "expectedMovePct": round(straddle / spot * 100, 2) if spot else None,
        "daysToExpiry": round(dte, 2),
        "biasScore": score,
        "bias": bias,
        "biasReasons": reasons,
    }


# ── strategy payoff ──────────────────────────────────────────────────────────

def payoff(legs: list, spot: float, expiry_iv: dict | None = None, points: int = 121):
    """
    legs: [{strike, optType, side, qty, price, expiry, iv}] (price in ₹, iv in %)
    Returns payoff at expiry and today (T+0), breakevens, max P/L, net Greeks.
    """
    if not legs:
        return None
    strikes = [l["strike"] for l in legs]
    span = max(max(strikes), spot) - min(min(strikes), spot)
    pad = max(spot * 0.02, span * 0.6)
    lo = min(min(strikes), spot) - pad
    hi = max(max(strikes), spot) + pad
    step = (hi - lo) / (points - 1)
    xs = [lo + i * step for i in range(points)]

    def leg_sign(l):
        return 1 if l["side"] == "BUY" else -1

    expiry_curve, today_curve = [], []
    net_premium = 0.0
    for l in legs:
        net_premium += -leg_sign(l) * l["price"] * l["qty"]

    for x in xs:
        pe = pt = 0.0
        for l in legs:
            s = leg_sign(l)
            intrinsic = max(0.0, x - l["strike"]) if l["optType"] == "CE" else max(0.0, l["strike"] - x)
            pe += s * (intrinsic - l["price"]) * l["qty"]
            T = years_to_expiry(l["expiry"])
            sigma = (l.get("iv") or 15) / 100
            pt += s * (bs_price(x, l["strike"], T, sigma, l["optType"]) - l["price"]) * l["qty"]
        expiry_curve.append(round(pe, 2))
        today_curve.append(round(pt, 2))

    breakevens = []
    for i in range(1, len(xs)):
        a, b = expiry_curve[i - 1], expiry_curve[i]
        if (a < 0 <= b) or (a > 0 >= b) or (a <= 0 < b):
            if a != b:
                breakevens.append(round(xs[i - 1] + (0 - a) * (xs[i] - xs[i - 1]) / (b - a), 1))

    # unlimited if the curve still slopes away at either edge
    left_slope = expiry_curve[1] - expiry_curve[0]
    right_slope = expiry_curve[-1] - expiry_curve[-2]
    max_profit = None if (right_slope > 1e-6 or left_slope < -1e-6) else max(expiry_curve)
    max_loss = None if (right_slope < -1e-6 or left_slope > 1e-6) else min(expiry_curve)

    net = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    for l in legs:
        g = greeks(spot, l["strike"], years_to_expiry(l["expiry"]), (l.get("iv") or 15) / 100, l["optType"])
        for k in net:
            net[k] += leg_sign(l) * g[k] * l["qty"]

    # Probability of profit: lognormal at the first expiry with the average leg IV.
    ivs = [l.get("iv") or 15 for l in legs]
    sigma = sum(ivs) / len(ivs) / 100
    T = min(years_to_expiry(l["expiry"]) for l in legs)
    pop = 0.0
    for i, x in enumerate(xs):
        if expiry_curve[i] > 0:
            a = x - step / 2
            b = x + step / 2
            pop += _lognorm_cdf(b, spot, sigma, T) - _lognorm_cdf(max(a, 1e-6), spot, sigma, T)
    # tails beyond the plotted range
    if expiry_curve[-1] > 0:
        pop += 1 - _lognorm_cdf(xs[-1] + step / 2, spot, sigma, T)
    if expiry_curve[0] > 0:
        pop += _lognorm_cdf(xs[0] - step / 2, spot, sigma, T)

    return {
        "x": [round(v, 1) for v in xs],
        "expiry": expiry_curve,
        "today": today_curve,
        "breakevens": breakevens,
        "maxProfit": max_profit,
        "maxLoss": max_loss,
        "netPremium": round(net_premium, 2),
        "greeks": {k: round(v, 4) for k, v in net.items()},
        "pop": round(min(max(pop, 0), 1) * 100, 1),
    }


def _lognorm_cdf(x, S, sigma, T):
    if x <= 0:
        return 0.0
    return _ncdf((math.log(x / S) - (RISK_FREE - 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T)))
