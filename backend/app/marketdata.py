"""
Market data: NSE option chain (delayed, public website API) or a simulated
live market for practice. Both produce the same normalised chain shape:

{
  symbol, expiry, expiries[], spot, timestamp, source ('NSE'|'SIM'),
  step, atm, rows: [{strike, CE:{...}, PE:{...}}]
}
with each side = {ltp, bid, ask, bidQty, askQty, totBuyQty, totSellQty,
                  oi, chgOi, volume, iv, change}
"""

import logging
import math
import random
import threading
import time
from datetime import date, datetime, timedelta

import requests

from . import analytics
from .angelone import AngelOne
from .config import DATA_DIR, SIM_START_SPOT
from .db import now_ist
from .replay import Replay

log = logging.getLogger("marketdata")

NSE_HOME = "https://www.nseindia.com"
NSE_OC_PAGE = "https://www.nseindia.com/option-chain"
NSE_CONTRACT_INFO = "https://www.nseindia.com/api/option-chain-contract-info?symbol={symbol}"
NSE_CHAIN_V3 = "https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol={symbol}&expiry={expiry}"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_OC_PAGE,
}

STRIKE_STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25}
BASE_IV = {"NIFTY": 12.5, "BANKNIFTY": 14.0, "FINNIFTY": 13.5, "MIDCPNIFTY": 16.0}
WEEKLY = {"NIFTY"}   # only NIFTY keeps weekly index options on NSE


def market_is_open(at: datetime | None = None) -> bool:
    """NSE equity derivatives: Mon–Fri 09:15–15:30 IST (exchange holidays not included)."""
    at = at or now_ist()
    if at.weekday() >= 5:
        return False
    hm = at.hour * 60 + at.minute
    return 9 * 60 + 15 <= hm < 15 * 60 + 30


def _side_empty():
    return {"ltp": 0.0, "bid": 0.0, "ask": 0.0, "bidQty": 0, "askQty": 0, "totBuyQty": 0,
            "totSellQty": 0, "oi": 0, "chgOi": 0, "volume": 0, "iv": 0.0, "change": 0.0}


def _atm(rows, spot):
    return min((r["strike"] for r in rows), key=lambda k: abs(k - spot)) if rows else None


# ── NSE ──────────────────────────────────────────────────────────────────────

class NseClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self._cookies_at = 0.0
        self._expiries: dict[str, tuple[float, list]] = {}

    def _cookies(self, force=False):
        if force or time.time() - self._cookies_at > 600:
            self.session.get(NSE_HOME, timeout=10)
            self.session.get(NSE_OC_PAGE, timeout=10)
            self._cookies_at = time.time()

    def _get_json(self, url):
        self._cookies()
        r = self.session.get(url, timeout=15)
        if r.status_code in (401, 403):
            self._cookies(force=True)
            r = self.session.get(url, timeout=15)
        r.raise_for_status()
        if "json" not in r.headers.get("content-type", ""):
            raise RuntimeError(f"NSE returned non-JSON ({r.status_code})")
        return r.json()

    def expiries(self, symbol):
        cached = self._expiries.get(symbol)
        if cached and time.time() - cached[0] < 1800:
            return cached[1]
        data = self._get_json(NSE_CONTRACT_INFO.format(symbol=symbol))
        exps = data.get("expiryDates") or []
        if not exps:
            raise RuntimeError("NSE returned no expiry dates")
        self._expiries[symbol] = (time.time(), exps)
        return exps

    def chain(self, symbol, expiry=None):
        exps = self.expiries(symbol)
        expiry = expiry if expiry in exps else exps[0]
        raw = self._get_json(NSE_CHAIN_V3.format(symbol=symbol, expiry=expiry))
        rec = raw.get("records") or {}
        data = rec.get("data") or (raw.get("filtered") or {}).get("data") or []
        spot = rec.get("underlyingValue")
        if not data or not spot:
            raise RuntimeError("NSE option chain came back empty")

        def side(d):
            if not d:
                return _side_empty()
            return {
                "ltp": float(d.get("lastPrice") or 0),
                "bid": float(d.get("buyPrice1") or 0),
                "ask": float(d.get("sellPrice1") or 0),
                "bidQty": int(d.get("buyQuantity1") or 0),
                "askQty": int(d.get("sellQuantity1") or 0),
                "totBuyQty": int(d.get("totalBuyQuantity") or 0),
                "totSellQty": int(d.get("totalSellQuantity") or 0),
                "oi": int(d.get("openInterest") or 0),
                "chgOi": int(d.get("changeinOpenInterest") or 0),
                "volume": int(d.get("totalTradedVolume") or 0),
                "iv": float(d.get("impliedVolatility") or 0),
                "change": float(d.get("change") or 0),
            }

        rows = sorted(
            ({"strike": int(r["strikePrice"]), "CE": side(r.get("CE")), "PE": side(r.get("PE"))} for r in data),
            key=lambda r: r["strike"],
        )
        strikes = [r["strike"] for r in rows]
        diffs = [b - a for a, b in zip(strikes, strikes[1:]) if b - a > 0]
        return {
            "symbol": symbol,
            "expiry": expiry,
            "expiries": exps[:8],
            "spot": float(spot),
            "timestamp": rec.get("timestamp"),
            "source": "NSE",
            "step": min(diffs) if diffs else STRIKE_STEP.get(symbol, 50),
            "rows": rows,
            "atm": _atm(rows, float(spot)),
        }


# ── simulated market ─────────────────────────────────────────────────────────

def _sim_expiries(symbol, today: date):
    """Weekly Tuesdays (NIFTY) + last Tuesday of the next three months."""
    out = set()
    d = today
    while d.weekday() != 1:
        d += timedelta(days=1)
    if symbol in WEEKLY:
        for i in range(4):
            out.add(d + timedelta(weeks=i))
    for m in range(3):
        y, mo = today.year + (today.month - 1 + m) // 12, (today.month - 1 + m) % 12 + 1
        nxt = date(y + (mo // 12), mo % 12 + 1, 1)
        last = nxt - timedelta(days=1)
        while last.weekday() != 1:
            last -= timedelta(days=1)
        if last >= today:
            out.add(last)
    return [x.strftime("%d-%b-%Y") for x in sorted(out)]


class SimMarket:
    """Geometric-Brownian-motion spot with a Black-Scholes chain and an IV smile."""

    ANNUAL_VOL = 0.14

    def __init__(self, symbol, start_spot):
        self.symbol = symbol
        self.spot = float(start_spot)
        self.open_spot = self.spot
        self.step = STRIKE_STEP.get(symbol, 50)
        self.base_iv = BASE_IV.get(symbol, 13.0)
        self.rng = random.Random(hash(symbol) & 0xFFFF)
        self.last = time.time()
        self.oi: dict[tuple, dict] = {}
        self.vol: dict[tuple, int] = {}
        # spot history for the indicator: back-filled 6¼ hours of 1-minute points, then every tick
        self.hist: list[tuple[float, float]] = []
        per_min = self.ANNUAL_VOL / math.sqrt(252 * 375)
        s, t, back = self.spot, time.time(), []
        for i in range(375):
            back.append((t - i * 60, s))
            s /= math.exp(per_min * self.rng.gauss(0, 1))
        self.hist = back[::-1]

    def advance(self):
        now = time.time()
        dt = min(now - self.last, 10)
        self.last = now
        # Speed the simulated clock up 30x so practice sessions feel like a live market.
        years = dt * 30 / (252 * 6.25 * 3600)
        z = self.rng.gauss(0, 1)
        self.spot *= math.exp(-0.5 * self.ANNUAL_VOL ** 2 * years + self.ANNUAL_VOL * math.sqrt(years) * z)
        self.base_iv = min(30, max(8, self.base_iv + self.rng.gauss(0, 0.03)))
        self.hist.append((now, self.spot))
        if len(self.hist) > 30000:
            del self.hist[:5000]

    def _iv(self, S, K, opt):
        m = math.log(K / S)
        skew = (-m * 1.8 if m < 0 else m * 0.6)  # put-side skew
        return self.base_iv * (1 + skew + 3 * m * m) / 100

    def option_history(self, expiry, strike, opt, tick=0.05):
        """Option price path implied by the spot history (Black-Scholes with the smile)."""
        out = []
        for t, S in self.hist:
            at = datetime.fromtimestamp(t, now_ist().tzinfo)
            T = analytics.years_to_expiry(expiry, at)
            px = analytics.bs_price(S, strike, T, self._iv(S, strike, opt), opt)
            out.append((t, max(tick, round(px / tick) * tick)))
        return out

    def volume_history(self, expiry, strike, opt):
        r = random.Random(hash((expiry, strike, opt)) & 0xFFFFFF)
        return [(t, r.randint(5, 400) * 65) for t, _ in self.hist]

    def chain(self, expiry=None, lot=65, tick=0.05):
        exps = _sim_expiries(self.symbol, now_ist().date())
        expiry = expiry if expiry in exps else exps[0]
        T = analytics.years_to_expiry(expiry)
        S = self.spot
        atm = round(S / self.step) * self.step
        rows = []
        for i in range(-40, 41):
            K = atm + i * self.step
            m = math.log(K / S)
            sides = {}
            for opt in ("CE", "PE"):
                iv = self._iv(S, K, opt)
                px = analytics.bs_price(S, K, T, iv, opt)
                px = max(tick, round(px / tick) * tick)
                half = max(tick, round(px * 0.004 / tick) * tick)
                key = (expiry, K, opt)
                money = (K - S) / S if opt == "CE" else (S - K) / S
                base_oi = int(90000 * math.exp(-((money - 0.01) ** 2) / 0.0006)) + 500
                o = self.oi.setdefault(key, {"open": base_oi, "now": base_oi})
                o["now"] = max(0, int(o["now"] + self.rng.gauss(0, base_oi * 0.002)))
                v = self.vol.get(key, 0) + int(abs(self.rng.gauss(0, 40)) * lot)
                self.vol[key] = v
                sides[opt] = {
                    "ltp": round(px, 2),
                    "bid": round(max(tick, px - half), 2),
                    "ask": round(px + half, 2),
                    "bidQty": lot * self.rng.randint(1, 30),
                    "askQty": lot * self.rng.randint(1, 30),
                    "totBuyQty": lot * self.rng.randint(500, 4000),
                    "totSellQty": lot * self.rng.randint(500, 4000),
                    "oi": o["now"],
                    "chgOi": o["now"] - o["open"],
                    "volume": v,
                    "iv": round(iv * 100, 2),
                    "change": 0.0,
                }
            rows.append({"strike": int(K), "CE": sides["CE"], "PE": sides["PE"]})
        return {
            "symbol": self.symbol,
            "expiry": expiry,
            "expiries": exps,
            "spot": round(S, 2),
            "timestamp": now_ist().strftime("%d-%b-%Y %H:%M:%S"),
            "source": "SIM",
            "step": self.step,
            "rows": rows,
            "atm": int(atm),
        }


# ── service ──────────────────────────────────────────────────────────────────

class MarketData:
    def __init__(self):
        self.nse = NseClient()
        self.angel = AngelOne(DATA_DIR)
        self.sims: dict[str, SimMarket] = {}
        self.cache: dict[tuple, dict] = {}       # (symbol, expiry|None) -> chain
        self.fetched_at: dict[tuple, float] = {}
        self.last_nse_spot: dict[str, float] = {}
        self.last_error: str | None = None
        self.active_source = "SIM"
        self.lock = threading.Lock()
        self.generation = 0   # bumped by clear(); fetches started before a clear are not cached
        self.replay = Replay()   # demo mode: a recorded real day played back

    def _sim(self, symbol):
        if symbol not in self.sims:
            start = self.last_nse_spot.get(symbol) or SIM_START_SPOT.get(symbol, 20000)
            self.sims[symbol] = SimMarket(symbol, start)
        return self.sims[symbol]

    def get_chain(self, symbol, expiry=None, settings=None, max_age=None):
        """Return a chain, from cache if fresh enough."""
        mode = (settings or {}).get("data_source", "auto")
        refresh = (settings or {}).get("nse_refresh_seconds", 20)
        lot = (settings or {}).get("lot_sizes", {}).get(symbol, 65)
        key = (symbol, expiry)
        now = time.time()
        gen = self.generation
        age_limit = refresh if max_age is None else max_age

        with self.lock:
            cached = self.cache.get(key)
            if cached and cached["source"] == "NSE" and mode != "sim" and now - self.fetched_at.get(key, 0) < age_limit:
                return cached
            # Angel One: chain is rebuilt from streamed ticks, so a 1 s cache is enough
            if cached and cached["source"] == "ANGEL" and mode == "angelone" and now - self.fetched_at.get(key, 0) < 1.0:
                return cached
            if cached and cached["source"] == "SIM" and mode == "sim" and now - self.fetched_at.get(key, 0) < 1.5:
                return cached
            if cached and cached["source"] == "REPLAY" and mode == "replay" and now - self.fetched_at.get(key, 0) < 1.0:
                return cached

        chain = None
        if mode == "replay":
            chain = self.replay.chain(symbol, lot)   # never falls back: a demo must not mix in other prices
        if mode == "angelone":
            try:
                chain = self.angel.chain(symbol, expiry)
                self.last_error = None
            except Exception as e:   # not configured, login failure, rate limit… fall back to NSE
                self.last_error = f"Angel One: {e}"
                log.warning("Angel One chain failed for %s %s: %s", symbol, expiry, e)
        angel_failed = mode == "angelone" and chain is None
        if chain is None and mode in ("auto", "nse", "angelone"):
            try:
                chain = self.nse.chain(symbol, expiry)
                self.last_nse_spot[symbol] = chain["spot"]
                if angel_failed:
                    chain["fallback"] = "Angel One unavailable, showing delayed NSE data"
                else:
                    self.last_error = None
            except Exception as e:  # network / NSE blocking
                self.last_error = (self.last_error + " | " if angel_failed and self.last_error else "") + f"NSE: {e}"
                log.warning("NSE fetch failed for %s %s: %s", symbol, expiry, e)
                # real-data modes never fall back to simulated prices
                if mode in ("nse", "angelone"):
                    with self.lock:
                        if cached and cached["source"] in ("NSE", "ANGEL"):
                            stale = dict(cached, stale=True)
                            return stale
                    raise
        if chain is None:
            sim = self._sim(symbol)
            sim.advance()
            chain = sim.chain(expiry, lot=lot)

        chain["fetchedAt"] = now
        chain["marketOpen"] = market_is_open()
        with self.lock:
            if gen != self.generation:
                return chain
            self.cache[key] = chain
            self.cache[(symbol, chain["expiry"])] = chain
            self.fetched_at[key] = now
            self.fetched_at[(symbol, chain["expiry"])] = now
            self.active_source = chain["source"]
        return chain

    def cached(self, symbol, expiry):
        with self.lock:
            return self.cache.get((symbol, expiry))

    def quote(self, symbol, expiry, strike, opt):
        """Latest known quote for one contract (from the cached chain)."""
        ch = self.cached(symbol, expiry)
        if not ch:
            return None
        for r in ch["rows"]:
            if r["strike"] == strike:
                q = dict(r[opt])
                q["spot"] = ch["spot"]
                q["source"] = ch["source"]
                return q
        return None

    def clear(self):
        """Drop cached chains (on data-source change, so prices never mix sources)."""
        with self.lock:
            self.cache.clear()
            self.fetched_at.clear()
            self.generation += 1

    def status(self, settings):
        return {
            "mode": settings.get("data_source", "auto"),
            "source": self.active_source,
            "marketOpen": market_is_open(),
            "lastError": self.last_error,
            "angel": self.angel.status() if settings.get("data_source") == "angelone" else None,
        }
