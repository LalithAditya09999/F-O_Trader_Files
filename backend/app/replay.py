"""
Demo mode: replay a real, recorded NSE trading day at high speed.

A recording holds the day's real spot and option-premium ticks (from NSE's intraday
chart data) for a band of strikes around the ATM. While a replay runs, the app's
clock (db.now_ist) follows the replayed time, so the chart, the indicator, alerts,
the paper algo, stop-losses and time exits all behave as they did on that day,
only faster. Orders stay paper orders; nothing here can reach a broker.
"""

import bisect
import gzip
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from . import analytics, db
from .config import DATA_DIR

log = logging.getLogger("replay")

BUNDLED = Path(__file__).parent / "replays"      # shipped with the app (works where NSE is blocked)
SAVED = Path(DATA_DIR) / "replays"               # recorded on this machine
SPEEDS = (1, 5, 10, 30, 60, 120)
DAY_OPEN, DAY_CLOSE = 9 * 60 + 15, 15 * 60 + 30  # minutes after midnight, IST
TICK = 0.05


def _thin(ticks, every_s):
    """Keep at most one tick per `every_s` seconds (NSE's spot feed is one point a second)."""
    out, last = [], None
    for t, v in ticks:
        b = int(t // every_s)
        if b == last:
            out[-1] = (t, v)
        else:
            out.append((t, v))
            last = b
    return out


def _files():
    found = {}
    for folder in (BUNDLED, SAVED):          # a local recording replaces a bundled one of the same day
        if folder.is_dir():
            for f in folder.glob("*.json.gz"):
                found[f.name[:-8]] = f
    return found


_meta_cache: dict[str, tuple[float, dict]] = {}


def list_days():
    out = []
    for day_id, f in _files().items():
        m = f.stat().st_mtime
        hit = _meta_cache.get(day_id)
        if not hit or hit[0] != m:
            try:
                d = _read(f)
                hit = (m, {"id": day_id, "symbol": d["symbol"], "date": d["date"], "expiry": d["expiry"],
                           "strikes": len({k[:-2] for k in d["options"]}), "recordedAt": d.get("recordedAt")})
            except Exception as e:
                log.warning("bad replay file %s: %s", f, e)
                continue
            _meta_cache[day_id] = hit
        out.append(hit[1])
    return sorted(out, key=lambda x: (x["date"], x["symbol"]), reverse=True)


def _read(path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def record(md, symbol, strikes_each_side=10):
    """Save the latest NSE session (today, or the last trading day) for later replay."""
    from . import indicator as I
    ch = md.nse.chain(symbol)
    step, atm, expiry = ch["step"], ch["atm"], ch["expiry"]
    spot = I._session_only(I._nse_ticks(md, I.NSE_SPOT_HIST.format(name=I.INDEX_NAME[symbol]), ttl=0))
    if len(spot) < 100:
        raise RuntimeError("NSE returned no intraday data for the index")
    day = datetime.fromtimestamp(spot[-1][0], db.IST).date()
    d = datetime.strptime(expiry, "%d-%b-%Y").strftime("%d-%m-%Y")
    options = {}
    for i in range(-strikes_each_side, strikes_each_side + 1):
        k = atm + i * step
        for o in ("CE", "PE"):
            try:
                t = I._session_only(I._nse_ticks(md, I.NSE_OPT_HIST.format(ident=f"OPTIDX{symbol}{d}{o}{k:.2f}"), ttl=0))
            except Exception as e:
                log.warning("record %s %s %s: %s", symbol, k, o, e)
                continue
            if t and datetime.fromtimestamp(t[-1][0], db.IST).date() == day:
                options[f"{int(k)}{o}"] = [[int(a), round(b, 2)] for a, b in t]
            time.sleep(0.15)                   # be gentle with NSE
    if len(options) < 4:
        raise RuntimeError("NSE returned too few option contracts to replay")
    data = {"symbol": symbol, "date": day.isoformat(), "expiry": expiry, "step": step,
            "recordedAt": db.now_ist().isoformat(timespec="seconds"),
            "spot": [[int(a), round(b, 2)] for a, b in _thin(spot, 5)], "options": options}
    SAVED.mkdir(parents=True, exist_ok=True)
    day_id = f"{symbol}_{day.isoformat()}"
    with gzip.open(SAVED / f"{day_id}.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    return {"id": day_id, "symbol": symbol, "date": day.isoformat(), "expiry": expiry, "strikes": len({k[:-2] for k in options})}


class Replay:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = None
        self.day_id = None
        self.series: dict[str, tuple[list, list]] = {}   # key -> (times, prices)
        self.open_e = self.close_e = 0.0
        self.pos = 0.0          # replayed epoch at `anchor`
        self.anchor = 0.0       # wall-clock epoch when `pos` was set
        self.speed = 30
        self.paused = False

    # ── clock ────────────────────────────────────────────────────────────────
    @property
    def active(self):
        return self.data is not None

    def now_epoch(self):
        if self.paused:
            return self.pos
        return min(self.close_e, self.pos + (time.time() - self.anchor) * self.speed)

    def now(self):
        return datetime.fromtimestamp(self.now_epoch(), db.IST)

    def finished(self):
        return self.active and self.now_epoch() >= self.close_e

    def _at(self, hhmm):
        h, m = (int(x) for x in hhmm.split(":"))
        mins = min(max(h * 60 + m, DAY_OPEN), DAY_CLOSE)
        d = datetime.fromisoformat(self.data["date"])
        return datetime(d.year, d.month, d.day, mins // 60, mins % 60, tzinfo=db.IST).timestamp()

    def _save(self):
        db.set_state("replay", {"day": self.day_id, "pos": self.pos, "anchor": self.anchor,
                                "speed": self.speed, "paused": self.paused})

    # ── control ──────────────────────────────────────────────────────────────
    def load(self, day_id, speed=30, at="09:15"):
        f = _files().get(day_id)
        if not f:
            raise ValueError(f"No recorded day called {day_id}")
        if speed not in SPEEDS:
            raise ValueError(f"Speed must be one of {', '.join(map(str, SPEEDS))}")
        data = _read(f)
        series = {"spot": ([t for t, _ in data["spot"]], [p for _, p in data["spot"]])}
        for k, pts in data["options"].items():
            series[k] = ([t for t, _ in pts], [p for _, p in pts])
        with self.lock:
            self.data, self.day_id, self.series = data, day_id, series
            self.open_e, self.close_e = self._at("09:15"), self._at("15:30")
            self.speed, self.paused = speed, False
            self.pos, self.anchor = self._at(at), time.time()
            self._save()
        db.set_clock(self.now)

    def control(self, speed=None, paused=None, at=None):
        if not self.active:
            raise ValueError("No replay is running")
        if speed is not None and speed not in SPEEDS:
            raise ValueError(f"Speed must be one of {', '.join(map(str, SPEEDS))}")
        with self.lock:
            self.pos, self.anchor = self.now_epoch(), time.time()   # freeze the clock where it is, then change
            if at:
                self.pos = self._at(at)
            if speed is not None:
                self.speed = speed
            if paused is not None:
                self.paused = bool(paused)
            self._save()

    def restore(self):
        """After a restart, carry on with the replay that was running (its clock kept going)."""
        st = db.get_state("replay") or {}
        if not st.get("day"):
            return False
        self.load(st["day"], st.get("speed", 30))
        with self.lock:
            self.pos, self.anchor, self.paused = st["pos"], st["anchor"], st.get("paused", False)
        return True

    def unload(self):
        with self.lock:
            self.data, self.day_id, self.series = None, None, {}
        db.set_state("replay", {})
        db.set_clock(None)

    def status(self):
        if not self.active:
            return {"active": False}
        e = self.now_epoch()
        span = self.close_e - self.open_e
        return {"active": True, "day": self.day_id, "symbol": self.data["symbol"], "date": self.data["date"],
                "expiry": self.data["expiry"], "time": datetime.fromtimestamp(e, db.IST).strftime("%H:%M:%S"),
                "speed": self.speed, "paused": self.paused, "finished": e >= self.close_e,
                "progress": round(100 * (e - self.open_e) / span, 1) if span else 100}

    # ── data ─────────────────────────────────────────────────────────────────
    def ticks(self, key, upto=None):
        """[(epoch, price)] up to the replayed time."""
        s = self.series.get(key)
        if not s:
            return []
        n = bisect.bisect_right(s[0], self.now_epoch() if upto is None else upto)
        return list(zip(s[0][:n], s[1][:n]))

    def _last(self, key, e):
        s = self.series.get(key)
        if not s or not s[0]:
            return None
        i = bisect.bisect_right(s[0], e) - 1
        return s[1][max(i, 0)]          # before the first trade of the day: the opening price

    def chain(self, symbol, lot):
        if not self.active:
            raise RuntimeError("No replay day loaded")
        d = self.data
        if symbol != d["symbol"]:
            raise RuntimeError(f"The replay is a {d['symbol']} day; switch the index to {d['symbol']}")
        e = self.now_epoch()
        at = datetime.fromtimestamp(e, db.IST)
        S = self._last("spot", e)
        T = analytics.years_to_expiry(d["expiry"], at)
        step = d["step"]
        rows = []
        for k in sorted({int(x[:-2]) for x in d["options"]}):
            sides = {}
            for o in ("CE", "PE"):
                px = self._last(f"{k}{o}", e)
                if px is None:
                    sides[o] = {"ltp": None, "bid": None, "ask": None, "bidQty": 0, "askQty": 0, "totBuyQty": 0,
                                "totSellQty": 0, "oi": 0, "chgOi": 0, "volume": 0, "iv": None, "change": 0.0}
                    continue
                half = max(TICK, round(px * 0.002 / TICK) * TICK)
                iv = analytics.implied_vol(px, S, k, T, o)
                first = self.series[f"{k}{o}"][1][0]
                sides[o] = {"ltp": px, "bid": round(max(TICK, px - half), 2), "ask": round(px + half, 2),
                            "bidQty": lot * 10, "askQty": lot * 10, "totBuyQty": 0, "totSellQty": 0,
                            "oi": 0, "chgOi": 0, "volume": 0, "iv": round(iv * 100, 2) if iv else None,
                            "change": round(px - first, 2)}
            rows.append({"strike": k, "CE": sides["CE"], "PE": sides["PE"]})
        return {"symbol": symbol, "expiry": d["expiry"], "expiries": [d["expiry"]], "spot": S,
                "timestamp": at.strftime("%d-%b-%Y %H:%M:%S"), "source": "REPLAY", "step": step,
                "rows": rows, "atm": int(round(S / step) * step), "replay": self.status()}
