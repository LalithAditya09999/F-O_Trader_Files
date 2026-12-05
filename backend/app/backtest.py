"""
The trader's strategy, replayed over the chart's bars:

  ENTRY  a BUY signal on a closed bar      -> buy 1 lot at that bar's close
  HOURS  only BUYs inside the chosen clock hours are taken (empty = every hour)
  EXIT   price falls slPoints under entry  -> out at the stop (or the open, if it gaps below)
         price rises targetPoints over entry -> profit booked at the target (or the open, if it gaps above)
           (if one bar touches both, the stop is assumed first: the cautious reading)
         a SELL / EXIT signal              -> out at that bar's close
         end of the data                   -> out at the last close (still open, marked)

One position at a time: BUYs while already in a trade are ignored.
Charges use the same broker model as the paper account, so results are net.
"""

from datetime import datetime

from .db import IST
from .portfolio import charges_for


def _iso(epoch):
    return datetime.fromtimestamp(epoch, IST).isoformat(timespec="seconds")


def parse_hours(text):
    """'10,11,14' -> {10, 11, 14}; empty -> None (all hours)."""
    hs = {int(x) for x in str(text or "").replace(" ", "").split(",") if x.isdigit()}
    return hs or None


def trades(side_res, lot, sl_points, charges_cfg, label, target_points=0, hours=None):
    bars = side_res.get("bars") or []
    if not bars:
        return [], {}
    by_t = {}
    for m in side_res.get("markers", []):
        by_t.setdefault(m["t"], set()).add(m["type"])
    out, charges_by_day = [], {}
    pos = None

    def close(bar, price, why):
        nonlocal pos
        e_p, x_p = int(round(pos["price"] * 100)), int(round(price * 100))
        ch = charges_for("BUY", lot, e_p, True, charges_cfg) + charges_for("SELL", lot, x_p, True, charges_cfg)
        day = _iso(bar["t"])[:10]
        charges_by_day[day] = charges_by_day.get(day, 0) + ch
        out.append({"instrument": label, "qty": lot, "direction": "LONG",
                    "entryPaise": e_p, "exitPaise": x_p, "pnlPaise": (x_p - e_p) * lot,
                    "ts": _iso(bar["t"]), "entryTs": pos["ts"], "exitReason": why, "chargesPaise": int(ch)})
        pos = None

    for i, b in enumerate(bars):
        sig = by_t.get(b["t"], set())
        if pos is None:
            if "BUY" in sig and i < len(bars) - 1:          # the last bar is still forming
                if hours is None or int(_iso(b["t"])[11:13]) in hours:
                    pos = {"price": b["c"], "ts": _iso(b["t"])}
            continue
        stop = pos["price"] - sl_points if sl_points else None
        target = pos["price"] + target_points if target_points else None
        if stop is not None and b["l"] <= stop:
            close(b, min(stop, b["o"]), "Stop-loss")
        elif target is not None and b["h"] >= target:
            close(b, max(target, b["o"]), "Profit booked")
        elif sig & {"SELL", "EXIT"}:
            close(b, b["c"], "SELL signal")
    if pos is not None:
        close(bars[-1], bars[-1]["c"], "Still open (last price)")
    return out, charges_by_day
