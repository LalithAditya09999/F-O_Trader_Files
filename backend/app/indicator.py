"""
The trader's TradingView indicators, ported to Python and run on real intraday data.

Source scripts (kept in docs/trader-scripts/ for reference):
  A. "Smart Nifty Option Indicator DRB - V2 2290"   (selected strike details)
  B. "LIVE ATM Average Time Value Dashboard with ITM Lines"
  C. "Premium Wala (Compressed Visual V4)"
  M. "Merged Nifty Option Visual Compression"         (the trader's merge of A + B + C)

The trader's instruction was to keep the logic unchanged, so the defaults reproduce
the scripts exactly, including IV = |spot − strike| for the selected option.
Every input of the scripts is a parameter here, so it can be toggled from the UI.

Instead of the "compression / offset" trick used to fit everything on the candle
chart, the UI draws each line group in its own panel on a shared time axis, which
gives the non-overlapping layout the trader asked for without altering any values.

"IV" in this module means INTRINSIC value, as in the trader's scripts.
"""

import time
from datetime import datetime

from .db import IST

NSE_OPT_HIST = "https://www.nseindia.com/api/chart-databyindex?index={ident}"
NSE_SPOT_HIST = "https://www.nseindia.com/api/chart-databyindex-dynamic?index={name}&type=index"
INDEX_NAME = {"NIFTY": "NIFTY%2050", "BANKNIFTY": "NIFTY%20BANK", "FINNIFTY": "NIFTY%20FIN%20SERVICE",
              "MIDCPNIFTY": "NIFTY%20MID%20SELECT"}

DEFAULTS = {
    "tf": 5,
    # C / M: premium & entry
    "mode": "Normalized", "length": 20, "scale": 10.0,
    "t1Mult": 1.2, "t2Mult": 1.5,
    # M2 ("+ Signals" version, the trader's latest): filtered BUY / SELL + T1 marker.
    # "original" = the earlier plain crossover BUY / EXIT.
    "signalVersion": "filtered",
    # Stop-loss marker: after a BUY, "SL" when the option trades this many points under the BUY price (0 = off)
    "slPoints": 10.0,
    # Strategy / algo: book profit this many points over the entry (0 = off) and the clock hours
    # to take BUYs in, e.g. "10,11,14" (empty = all hours)
    "targetPoints": 0.0,
    "algoHours": "",
    # Strategy / algo exits: trail the stop once up trailStartPoints (0 = off), trailGapPoints under the best
    # price; partialBooking = book half at the target and run the rest (needs 2+ lots); exitTime "HH:MM" closes
    # the trade and stops new ones; maxTradesPerDay caps the buys (0 = no cap); algoLots = size of each buy
    "trailStartPoints": 0.0,
    "trailGapPoints": 10.0,
    "partialBooking": False,
    "exitTime": "",
    "maxTradesPerDay": 0,
    "algoLots": 1,
    # A: IV formula. "trader" = |spot − strike| (as in the scripts); "perSide" = textbook intrinsic
    "ivFormula": "trader",
    "ivAngle": 0.5,                 # A: IV slope threshold (~45°)
    "probRsiLen": 7, "volMult": 2.0,  # A: probability model
    "adxLen": 14,
    "pivotLen": 14,                 # A: swing high / low lookback
    "rsi2Len": 9,                   # A: RSI EMA3 / WMA21 candle colours
    "midZonePct": 0.1,              # A: day mid-line zone width %
    "preOpen": None,                # A: pre-open level (spot); default = first spot of the session
    "advanced": True, "advRsiLen": 7,  # M: advanced crossover filters
}

_cache: dict[str, tuple[float, list]] = {}


# ── data ─────────────────────────────────────────────────────────────────────

def _nse_ticks(md, url, ttl=30):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    data = md.nse._get_json(url)
    pts = data.get("grapthData") or []
    # NSE encodes IST wall-clock time as if it were UTC
    ticks = [(p[0] / 1000 - 19800, float(p[1])) for p in pts if p and p[1] is not None and (len(p) < 3 or p[2] != "PO")]
    _cache[url] = (time.time(), ticks)
    return ticks


def _session_only(ticks):
    """Keep the latest trading session, 09:15–15:30 IST."""
    if not ticks:
        return ticks
    last_day = datetime.fromtimestamp(ticks[-1][0], IST).date()
    out = []
    for t, v in ticks:
        d = datetime.fromtimestamp(t, IST)
        hm = d.hour * 60 + d.minute
        if d.date() == last_day and 555 <= hm < 930:
            out.append((t, v))
    return out


def _use_nse(md, settings):
    return settings.get("data_source", "auto") != "sim" and md.active_source == "NSE"


def _use_replay(md, settings):
    return settings.get("data_source") == "replay" and md.replay.active


def _use_angel(md, settings):
    return settings.get("data_source") == "angelone" and md.active_source == "ANGEL"


_candle_cache: dict[tuple, tuple[float, list]] = {}


def angel_candles(md, exchange, token, tf, ttl=20):
    key = (exchange, token, tf)
    hit = _candle_cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    rows = md.angel.candles(exchange, token, tf)
    _candle_cache[key] = (time.time(), rows)
    return rows


def angel_bars(md, symbol, expiry, strike, opt, tf):
    """Broker candles (with real volume) for the option, spot aligned by bar time."""
    from .angelone import INDEX_TOKEN
    tok = md.angel.token_for(symbol, expiry, strike, opt)
    if not tok:
        raise RuntimeError(f"Angel One has no {symbol} {expiry} {strike} {opt}")
    oc = angel_candles(md, "NFO", tok, tf)
    sc = {c[0]: c[4] for c in angel_candles(md, "NSE", INDEX_TOKEN[symbol], tf)}
    bars, last_spot = [], None
    for t, o, h, l, c, v in oc:
        last_spot = sc.get(t, last_spot)
        bars.append({"t": int(t), "o": o, "h": h, "l": l, "c": c, "v": v, "spot": last_spot})
    return [b for b in bars if b["spot"] is not None]


def option_ticks(md, settings, symbol, expiry, strike, opt):
    """[(epoch, price)], [(epoch, qty)] or None"""
    if _use_replay(md, settings):
        return md.replay.ticks(f"{int(strike)}{opt}"), None
    if _use_nse(md, settings):
        d = datetime.strptime(expiry, "%d-%b-%Y").strftime("%d-%m-%Y")
        ident = f"OPTIDX{symbol}{d}{opt}{strike:.2f}"
        return _session_only(_nse_ticks(md, NSE_OPT_HIST.format(ident=ident))), None
    sim = md._sim(symbol)
    return sim.option_history(expiry, strike, opt), sim.volume_history(expiry, strike, opt)


def spot_ticks(md, settings, symbol):
    if _use_replay(md, settings):
        return md.replay.ticks("spot")
    if _use_nse(md, settings):
        return _session_only(_nse_ticks(md, NSE_SPOT_HIST.format(name=INDEX_NAME.get(symbol, symbol))))
    return list(md._sim(symbol).hist)


def resample(opt_ticks, spot_t, vols, tf_min):
    """OHLC bars of the option + spot close per bar (forward-filled)."""
    step = tf_min * 60
    bars = {}
    for t, p in opt_ticks:
        b = int(t // step) * step
        x = bars.get(b)
        if x is None:
            bars[b] = {"t": b, "o": p, "h": p, "l": p, "c": p, "v": 0}
        else:
            x["h"] = max(x["h"], p); x["l"] = min(x["l"], p); x["c"] = p
    if vols is not None:
        for t, q in vols:
            b = int(t // step) * step
            if b in bars:
                bars[b]["v"] += q
    spot_by = {}
    for t, s in spot_t:
        spot_by[int(t // step) * step] = s
    out = []
    last_spot = spot_t[0][1] if spot_t else None
    for b in sorted(bars):
        last_spot = spot_by.get(b, last_spot)
        bars[b]["spot"] = last_spot
        if vols is None:
            bars[b]["v"] = None
        out.append(bars[b])
    return out


def closes_on(bars_t, ticks, tf_min):
    """Close of another series aligned to the given bar times (forward-filled)."""
    step = tf_min * 60
    by = {}
    for t, p in ticks:
        by[int(t // step) * step] = p
    out, last = [], None
    for t in bars_t:
        last = by.get(t, last)
        out.append(last)
    return out


# ── Pine-style series helpers (None = na) ────────────────────────────────────

def sma(xs, n):
    out = [None] * len(xs)
    for i in range(n - 1, len(xs)):
        w = xs[i - n + 1: i + 1]
        if None not in w:
            out[i] = sum(w) / n
    return out


def ema(xs, n):
    out, prev, a = [None] * len(xs), None, 2 / (n + 1)
    seed = []
    for i, x in enumerate(xs):
        if x is None:
            continue
        if prev is None:
            seed.append(x)
            if len(seed) == n:
                prev = sum(seed) / n
                out[i] = prev
        else:
            prev = a * x + (1 - a) * prev
            out[i] = prev
    return out


def wma(xs, n):
    out = [None] * len(xs)
    den = n * (n + 1) / 2
    for i in range(n - 1, len(xs)):
        w = xs[i - n + 1: i + 1]
        if None not in w:
            out[i] = sum(v * (k + 1) for k, v in enumerate(w)) / den
    return out


def rma(xs, n):
    out, prev, seed = [None] * len(xs), None, []
    for i, x in enumerate(xs):
        if x is None:
            continue
        if prev is None:
            seed.append(x)
            if len(seed) == n:
                prev = sum(seed) / n
                out[i] = prev
        else:
            prev = (prev * (n - 1) + x) / n
            out[i] = prev
    return out


def rsi(closes, n):
    ups = [None] + [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    dns = [None] + [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    au, ad = rma(ups, n), rma(dns, n)
    out = []
    for u, d in zip(au, ad):
        if u is None or d is None:
            out.append(None)
        elif d == 0:
            out.append(100.0 if u > 0 else 50.0)
        else:
            out.append(100 - 100 / (1 + u / d))
    return out


def adx(bars, n):
    plus, minus, trs = [None], [None], [None]
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        up, dn = h - bars[i - 1]["h"], bars[i - 1]["l"] - l
        plus.append(up if up > dn and up > 0 else 0)
        minus.append(dn if dn > up and dn > 0 else 0)
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    sp, sm, st = rma(plus, n), rma(minus, n), rma(trs, n)
    dx = []
    for p, m, t in zip(sp, sm, st):
        if p is None or m is None or not t:
            dx.append(None)
            continue
        pdi, mdi = 100 * p / t, 100 * m / t
        dx.append(100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0)
    return rma(dx, n)


def xover(a, b, i):
    """ta.crossover(a, b) at bar i (b may be a constant)."""
    bi = b[i] if isinstance(b, list) else b
    bp = b[i - 1] if isinstance(b, list) else b
    return i > 0 and None not in (a[i], bi, a[i - 1], bp) and a[i] > bi and a[i - 1] <= bp


def xunder(a, b, i):
    bi = b[i] if isinstance(b, list) else b
    bp = b[i - 1] if isinstance(b, list) else b
    return i > 0 and None not in (a[i], bi, a[i - 1], bp) and a[i] < bi and a[i - 1] >= bp


def rising(a, i):
    return i > 0 and a[i] is not None and a[i - 1] is not None and a[i] > a[i - 1]


def hhmm(epoch):
    return datetime.fromtimestamp(epoch, IST).strftime("%H:%M")


def r2(xs):
    return [None if x is None else round(x, 2) for x in xs]


# ── the indicator, bar by bar ────────────────────────────────────────────────

def compute(bars, strike, opt, p, step, itm=None):
    """
    bars: option OHLC + spot. itm: {"callPrem": [...], "putPrem": [...], "callITM": k, "putITM": k}
    for script B's safe middle line (fixed ITM contracts, like the script's symbol inputs).
    """
    n = len(bars)
    o = [b["o"] for b in bars]; h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]; c = [b["c"] for b in bars]
    v = [b["v"] for b in bars]; spot = [b["spot"] for b in bars]
    has_vol = any(v)
    green = [c[i] > o[i] for i in range(n)]
    red = [c[i] < o[i] for i in range(n)]

    # ── A / M: IV & TV of the selected option ──
    def iv_of(s):
        if s is None:
            return None
        if p["ivFormula"] == "perSide":
            return max(s - strike, 0) if opt == "CE" else max(strike - s, 0)
        return abs(s - strike)

    intrinsic = [iv_of(s) for s in spot]
    tv = [c[i] - intrinsic[i] if intrinsic[i] is not None else None for i in range(n)]

    # ── M: Call IV / Put IV at the selected strike ──
    call_i = [max(s - strike, 0) if s is not None else None for s in spot]
    put_i = [max(strike - s, 0) if s is not None else None for s in spot]

    # ── C: premium / entry / targets ──
    if p["mode"] == "Raw":
        prem = c[:]
    elif p["mode"] == "Scaled":
        prem = [x * p["scale"] for x in c]
    else:
        prem = []
        L = p["length"]
        for i in range(n):
            w = c[max(0, i - L + 1): i + 1]
            prem.append((c[i] - min(w)) / max(max(w) - min(w), 1e-6) * 100)
    entry = sma(prem, p["length"])
    t1 = [e * p["t1Mult"] if e is not None else None for e in entry]
    t2 = [e * p["t2Mult"] if e is not None else None for e in entry]

    # ── B: ATM / ITM lines ──
    atm = [round(s / step) * step if s is not None else None for s in spot]
    itm_call_i = [max(spot[i] - (atm[i] - step), 0) if spot[i] is not None else None for i in range(n)]
    itm_put_i = [max((atm[i] + step) - spot[i], 0) if spot[i] is not None else None for i in range(n)]
    safe_mid = [None] * n
    if itm:
        for i in range(n):
            cp, pp = itm["callPrem"][i], itm["putPrem"][i]
            if None not in (cp, pp, spot[i]):
                ctv = cp - max(spot[i] - itm["callITM"], 0)
                ptv = pp - max(itm["putITM"] - spot[i], 0)
                safe_mid[i] = (ctv + ptv) / 2
    spot_ema20 = ema(spot, 20)

    # ── A: VWAP, RSI, ADX, volume ──
    vwap, pv, vv, cnt, acc = [], 0.0, 0.0, 0, 0.0
    for i in range(n):
        tp = (h[i] + l[i] + c[i]) / 3
        if v[i]:
            pv += tp * v[i]; vv += v[i]
            vwap.append(pv / vv)
        else:
            cnt += 1; acc += tp
            vwap.append(pv / vv if vv else acc / cnt)
    adx_v = adx(bars, p["adxLen"])
    rsi_prob = rsi(c, p["probRsiLen"])
    rsi_adv = rsi(c, p["advRsiLen"])
    rsi2 = rsi(c, p["rsi2Len"])
    rsi_ema3, rsi_wma21 = ema(rsi2, 3), wma(rsi2, 21)
    avg_vol = sma([x or 0 for x in v], 20) if has_vol else [None] * n

    # day mid line (option's own session high/low)
    mid, dh, dl = [], None, None
    for i in range(n):
        dh = h[i] if dh is None else max(dh, h[i])
        dl = l[i] if dl is None else min(dl, l[i])
        mid.append((dh + dl) / 2)
    zw = p["midZonePct"] / 100
    upper = [m * (1 + zw) for m in mid]
    lower = [m * (1 - zw) for m in mid]

    pre_open = p["preOpen"] if p["preOpen"] else (spot[0] if n else None)

    markers = []      # {t, type, group}
    colors = [None] * n
    bg_prob = [None] * n
    cum_delta, cd = [], 0.0
    states = [None] * n
    wait_green = paint_wait = False
    last = {"bullCross": None, "bearCross": None, "buy": None, "exit": None}
    sl_ref = None          # option price at the last BUY, until SELL / EXIT / SL
    scores = {"call": 0, "put": 0}
    conds = {}
    vol_now = {"buy": None, "sell": None, "delta": None}

    for i in range(n):
        t = bars[i]["t"]
        # C / M2: premium vs entry signals
        up_x, dn_x = xover(prem, entry, i), xunder(prem, entry, i)
        if p["signalVersion"] == "original":
            if up_x:
                markers.append({"t": t, "type": "BUY", "group": "premium"}); last["buy"] = t
            if dn_x:
                markers.append({"t": t, "type": "EXIT", "group": "premium"}); last["exit"] = t
        else:
            ci, pi_ = call_i[i], put_i[i]
            # BUY: premium crosses above entry AND premium > 80% of T1 AND CallIV > PutIV
            if up_x and t1[i] is not None and prem[i] > t1[i] * 0.80 and None not in (ci, pi_) and ci > pi_:
                markers.append({"t": t, "type": "BUY", "group": "premium"}); last["buy"] = t
            # SELL: premium crosses below entry AND PutIV > CallIV
            if dn_x and None not in (ci, pi_) and pi_ > ci:
                markers.append({"t": t, "type": "SELL", "group": "premium"}); last["exit"] = t
            # (T1 below)
        # Stop-loss: after a BUY, the option trading slPoints under the BUY bar's close
        if markers and markers[-1]["t"] == t and markers[-1]["type"] == "BUY":
            sl_ref = c[i]
        elif markers and markers[-1]["t"] == t and markers[-1]["type"] in ("SELL", "EXIT"):
            sl_ref = None
        elif sl_ref is not None and p.get("slPoints") and l[i] <= sl_ref - float(p["slPoints"]):
            markers.append({"t": t, "type": "SL", "group": "premium", "price": round(sl_ref - float(p["slPoints"]), 2)})
            last["sl"] = t
            sl_ref = None
        if p["signalVersion"] != "original":
            # T1: premium at or above Target 1 (marks every bar while true, as in the script)
            if t1[i] is not None and prem[i] >= t1[i]:
                markers.append({"t": t, "type": "T1", "group": "target",
                                "first": not (i > 0 and t1[i - 1] is not None and prem[i - 1] >= t1[i - 1])})

        # A: original buy  (TV crosses over IV, TV rising, green candle)
        if xover(tv, intrinsic, i) and rising(tv, i) and green[i]:
            markers.append({"t": t, "type": "Buy TV×IV", "group": "drb"})
        # A: IV angle buy
        slope = [None] + [intrinsic[k] - intrinsic[k - 1] if None not in (intrinsic[k], intrinsic[k - 1]) else None for k in range(1, n)]
        if xover(slope, p["ivAngle"], i) and green[i]:
            markers.append({"t": t, "type": "Buy IV angle", "group": "drb"})
        # A: IV > TV buy (waits for the first green candle after the cross)
        iv_cross_tv = xover(intrinsic, tv, i)
        if iv_cross_tv:
            wait_green = True
            paint_wait = True
        buy_iv_cross = (iv_cross_tv and green[i]) or (wait_green and green[i])
        if buy_iv_cross:
            wait_green = False
            markers.append({"t": t, "type": "Buy IV>TV", "group": "drb"})
        paint = (iv_cross_tv and green[i]) or (paint_wait and green[i])
        if paint:
            paint_wait = False

        # M: Call IV / Put IV crossover times
        bull = xover(call_i, put_i, i)
        bear = xunder(call_i, put_i, i)
        if bull:
            markers.append({"t": t, "type": "CALL>PUT", "group": "cross"}); last["bullCross"] = t
        if bear:
            markers.append({"t": t, "type": "PUT>CALL", "group": "cross"}); last["bearCross"] = t

        # A: VWAP follow-through
        cross_up = lambda k: k > 0 and xover(c, vwap, k) and green[k]
        cross_dn = lambda k: k > 0 and xunder(c, vwap, k) and red[k]
        if i > 0 and green[i] and green[i - 1] and cross_up(i - 1):
            markers.append({"t": t, "type": "VWAP BUY", "group": "vwap"})
        if i > 0 and red[i] and red[i - 1] and cross_dn(i - 1):
            markers.append({"t": t, "type": "VWAP SELL", "group": "vwap"})

        # A: day mid-line zone
        if xover(c, upper, i):
            markers.append({"t": t, "type": "MID ▲", "group": "mid"})
        if xunder(c, lower, i):
            markers.append({"t": t, "type": "MID ▼", "group": "mid"})

        # candle colours, one map per source script
        yellow = xover(rsi_ema3, rsi_wma21, i) and rising(rsi_ema3, i)
        fgreen = (None not in (rsi_ema3[i], rsi_wma21[i]) and rsi_ema3[i] > rsi_wma21[i] and rising(rsi_ema3, i)
                  and rising(rsi_wma21, i) and rsi_ema3[i] > 50 and rsi_wma21[i] > 50)
        put_rise, call_rise = rising(itm_put_i, i), rising(itm_call_i, i)
        div = "#9c27b0" if put_rise and green[i] else "#ff9800" if put_rise and red[i] else \
              "#00e676" if call_rise and green[i] else "#ffeb3b" if call_rise and red[i] else None
        states[i] = "BUYERS INFLOW" if put_rise and green[i] else "BUYERS WEAKENING" if put_rise and red[i] else \
            "STRONG BUYERS INFLOW" if call_rise and green[i] else "BUYERS WEAKENING" if call_rise and red[i] else "NEUTRAL"
        colors[i] = {
            "ivtv": "#00e676" if paint else None,
            "rsi": "#ffeb3b" if yellow else "#39ff14" if fgreen else None,
            "atm": div,
        }

        # A: volume delta (candle-direction proxy, as in the script)
        if has_vol:
            bvol = v[i] if green[i] else 0
            svol = v[i] if red[i] else 0
            cd += bvol - svol
            vol_now = {"buy": bvol, "sell": svol, "delta": bvol - svol}
        cum_delta.append(cd if has_vol else None)

        # A: bull / bear probability
        pivot_p = 0.75 if green[i] else 0.25
        rsi_p = 0.7 if rsi_prob[i] is not None and rsi_prob[i] > 52 else 0.3
        spike = has_vol and avg_vol[i] is not None and v[i] is not None and v[i] > avg_vol[i] * p["volMult"]
        vol_p = 0.8 if spike and green[i] else 0.5
        bg_prob[i] = round(min(max(pivot_p * 0.5 + rsi_p * 0.3 + vol_p * 0.2, 0), 1), 3)

        # M: advanced crossover filters + strength
        if None not in (call_i[i], put_i[i], tv[i]):
            cnd = {
                "callIVaboveTV": call_i[i] > tv[i], "putIVaboveTV": put_i[i] > tv[i],
                "premiumBull": entry[i] is not None and prem[i] > entry[i],
                "premiumBear": entry[i] is not None and prem[i] < entry[i],
                "aboveVWAP": c[i] > vwap[i], "belowVWAP": c[i] < vwap[i],
                "rsiBull": rsi_adv[i] is not None and rsi_adv[i] > 55,
                "rsiBear": rsi_adv[i] is not None and rsi_adv[i] < 45,
                "strongTrend": adx_v[i] is not None and adx_v[i] > 24,
                "buyersDominant": bool(has_vol and green[i] and v[i]),
                "sellersDominant": bool(has_vol and red[i] and v[i]),
            }
            cs = sum(cnd[k] for k in ("callIVaboveTV", "premiumBull", "aboveVWAP", "rsiBull", "strongTrend", "buyersDominant"))
            ps = sum(cnd[k] for k in ("putIVaboveTV", "premiumBear", "belowVWAP", "rsiBear", "strongTrend", "sellersDominant"))
            if p["advanced"] and bull and cs == 6:
                markers.append({"t": t, "type": "STRONG CALL", "group": "cross"})
            if p["advanced"] and bear and ps == 6:
                markers.append({"t": t, "type": "STRONG PUT", "group": "cross"})
            scores = {"call": cs, "put": ps}
            conds = cnd

    # A: swing high / low levels (pivot lookback), last unbroken ones
    L = p["pivotLen"]
    swings = []
    for i in range(L, n - L):
        win_h = h[i - L: i + L + 1]
        win_l = l[i - L: i + L + 1]
        if h[i] == max(win_h) and win_h.count(h[i]) == 1:
            top = h[i]
            broken = next((bars[k]["t"] for k in range(i + L, n) if c[k] > top), None)
            swings.append({"t": bars[i]["t"], "type": "high", "price": top, "zoneLow": max(c[i], o[i]), "brokenAt": broken})
        if l[i] == min(win_l) and win_l.count(l[i]) == 1:
            btm = l[i]
            broken = next((bars[k]["t"] for k in range(i + L, n) if c[k] < btm), None)
            swings.append({"t": bars[i]["t"], "type": "low", "price": btm, "zoneHigh": min(c[i], o[i]), "brokenAt": broken})

    def strength(s):
        return "VERY STRONG" if s >= 5 else "MODERATE" if s >= 3 else "WEAK"

    last_i = n - 1
    dash = {}
    if n:
        dash = {
            # A dashboard
            "spot": spot[last_i], "spotUp": n > 1 and spot[last_i] is not None and spot[last_i - 1] is not None and spot[last_i] > spot[last_i - 1],
            "strike": strike,
            "ivAboveTv": intrinsic[last_i] is not None and tv[last_i] is not None and intrinsic[last_i] > tv[last_i],
            "buyVol": vol_now["buy"], "sellVol": vol_now["sell"], "delta": vol_now["delta"],
            "cumDelta": cum_delta[last_i],
            "dominant": None if vol_now["buy"] is None else "Buyers" if vol_now["buy"] > vol_now["sell"] else "Sellers" if vol_now["sell"] > vol_now["buy"] else "Neutral",
            "adx": None if adx_v[last_i] is None else round(adx_v[last_i], 2),
            "bullProb": bg_prob[last_i], "preOpen": pre_open,
            # M dashboards
            "lastBullCross": hhmm(last["bullCross"]) if last["bullCross"] else "NA",
            "lastBearCross": hhmm(last["bearCross"]) if last["bearCross"] else "NA",
            "lastBuy": hhmm(last["buy"]) if last["buy"] else "NA",
            "lastExit": hhmm(last["exit"]) if last["exit"] else "NA",
            "callScore": scores["call"], "putScore": scores["put"],
            "callStrength": strength(scores["call"]), "putStrength": strength(scores["put"]),
            "rsi": None if rsi_adv[last_i] is None else round(rsi_adv[last_i], 2),
            "conditions": conds,
            "trend": "BULLISH" if entry[last_i] is not None and prem[last_i] > entry[last_i] else "BEARISH" if entry[last_i] is not None else "—",
            # B dashboard
            "atmState": states[last_i],
            "spotTrend": None if spot_ema20[last_i] is None else ("BULLISH" if spot[last_i] > spot_ema20[last_i] else "BEARISH" if spot[last_i] < spot_ema20[last_i] else "SIDEWAYS"),
            "volumeAvailable": has_vol,
        }

    return {
        "bars": [{k: (round(x, 2) if isinstance(x, float) else x) for k, x in b.items()} for b in bars],
        "intrinsic": r2(intrinsic), "timeValue": r2(tv),
        "callIntrinsic": r2(call_i), "putIntrinsic": r2(put_i),
        "premium": r2(prem), "entry": r2(entry), "t1": r2(t1), "t2": r2(t2),
        "itmCallIntrinsic": r2(itm_call_i), "itmPutIntrinsic": r2(itm_put_i), "safeMiddle": r2(safe_mid),
        "vwap": r2(vwap), "dayMid": r2(mid), "rsi": r2(rsi_adv), "adx": r2(adx_v), "bullProb": bg_prob,
        "candleColors": colors, "markers": markers, "swings": swings[-12:],
        "dashboard": dash,
    }


def run(md, settings, symbol, expiry, strike, opt, params=None, step=50):
    p = {**DEFAULTS, **{k: x for k, x in (params or {}).items() if x is not None}}
    tf = int(p["tf"])
    if _use_angel(md, settings):
        return _run_angel(md, symbol, expiry, strike, opt, p, step, tf)
    sp = spot_ticks(md, settings, symbol)
    src = "REPLAY" if _use_replay(md, settings) else "NSE" if _use_nse(md, settings) else "SIM"
    out = {"symbol": symbol, "expiry": expiry, "strike": strike, "params": p, "source": src}

    # script B: fixed ITM contracts at the current ATM (the script takes them as symbol inputs)
    cur_spot = sp[-1][1] if sp else None
    itm_info = None
    if cur_spot:
        atm_now = round(cur_spot / step) * step
        itm_info = {"callITM": atm_now - step, "putITM": atm_now + step}
        try:
            itm_info["callTicks"], _ = option_ticks(md, settings, symbol, expiry, atm_now - step, "CE")
            itm_info["putTicks"], _ = option_ticks(md, settings, symbol, expiry, atm_now + step, "PE")
        except Exception:
            itm_info = None

    for key, o in (("selected", opt), ("opposite", "PE" if opt == "CE" else "CE")):
        ot, vols = option_ticks(md, settings, symbol, expiry, strike, o)
        bars = resample(ot, sp, vols, tf)
        itm = None
        if itm_info and bars:
            ts = [b["t"] for b in bars]
            itm = {"callITM": itm_info["callITM"], "putITM": itm_info["putITM"],
                   "callPrem": closes_on(ts, itm_info["callTicks"], tf), "putPrem": closes_on(ts, itm_info["putTicks"], tf)}
        res = compute(bars, strike, o, p, step, itm) if bars else {"bars": []}
        out[key] = {"optType": o, **res}

    if itm_info:
        cq = md.quote(symbol, expiry, itm_info["callITM"], "CE") or {}
        pq = md.quote(symbol, expiry, itm_info["putITM"], "PE") or {}
        cp, pp = cq.get("ltp"), pq.get("ltp")
        civ = max(cur_spot - itm_info["callITM"], 0)
        piv = max(itm_info["putITM"] - cur_spot, 0)
        out["atmDashboard"] = {
            "atm": itm_info["callITM"] + step, "spot": cur_spot,
            "callITM": itm_info["callITM"], "putITM": itm_info["putITM"],
            "callPremium": cp, "putPremium": pp,
            "callTimeValue": None if cp is None else round(cp - civ, 2),
            "putTimeValue": None if pp is None else round(pp - piv, 2),
            "avgTimeValue": None if cp is None or pp is None else round(((cp - civ) + (pp - piv)) / 2, 2),
        }
    return out


def _run_angel(md, symbol, expiry, strike, opt, p, step, tf):
    out = {"symbol": symbol, "expiry": expiry, "strike": strike, "params": p, "source": "ANGEL"}
    sel = angel_bars(md, symbol, expiry, strike, opt, tf)
    cur_spot = sel[-1]["spot"] if sel else md.angel.spot(symbol)
    atm_now = round(cur_spot / step) * step
    itm = None
    try:
        ct = md.angel.token_for(symbol, expiry, atm_now - step, "CE")
        pt = md.angel.token_for(symbol, expiry, atm_now + step, "PE")
        cmap = {c[0]: c[4] for c in angel_candles(md, "NFO", ct, tf)} if ct else {}
        pmap = {c[0]: c[4] for c in angel_candles(md, "NFO", pt, tf)} if pt else {}
        itm = {"callITM": atm_now - step, "putITM": atm_now + step, "cmap": cmap, "pmap": pmap}
    except Exception:
        itm = None

    def with_itm(bars):
        if not itm or not bars:
            return None
        ts = [b["t"] for b in bars]
        ff = lambda m: [m.get(t) for t in ts]
        cp, pp = ff(itm["cmap"]), ff(itm["pmap"])
        for arr in (cp, pp):                       # forward-fill missing bars
            for i in range(1, len(arr)):
                if arr[i] is None:
                    arr[i] = arr[i - 1]
        return {"callITM": itm["callITM"], "putITM": itm["putITM"], "callPrem": cp, "putPrem": pp}

    for key, o in (("selected", opt), ("opposite", "PE" if opt == "CE" else "CE")):
        bars = sel if o == opt else angel_bars(md, symbol, expiry, strike, o, tf)
        out[key] = {"optType": o, **(compute(bars, strike, o, p, step, with_itm(bars)) if bars else {"bars": []})}

    if itm:
        cq = md.quote(symbol, expiry, itm["callITM"], "CE") or {}
        pq = md.quote(symbol, expiry, itm["putITM"], "PE") or {}
        cp, pp = cq.get("ltp"), pq.get("ltp")
        civ, piv = max(cur_spot - itm["callITM"], 0), max(itm["putITM"] - cur_spot, 0)
        out["atmDashboard"] = {
            "atm": atm_now, "spot": cur_spot, "callITM": itm["callITM"], "putITM": itm["putITM"],
            "callPremium": cp, "putPremium": pp,
            "callTimeValue": None if cp is None else round(cp - civ, 2),
            "putTimeValue": None if pp is None else round(pp - piv, 2),
            "avgTimeValue": None if cp is None or pp is None else round(((cp - civ) + (pp - piv)) / 2, 2),
        }
    return out
