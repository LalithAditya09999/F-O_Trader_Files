"""
The trader's strategy, replayed over the chart's bars:

  ENTRY  a BUY signal on a closed bar      -> buy `lots` lots at that bar's close
  HOURS  only BUYs inside the chosen clock hours are taken (empty = every hour)
  LIMITS no new BUY at or after exit_time, and at most max_per_day BUYs a day (0 = no cap)
  EXIT   price falls to the stop            -> out at the stop (or the open, if it gaps below)
           the stop starts slPoints under entry; with trailing on, once the best price is
           trail_start points up, it follows trail_gap points under the best price (never down)
         price rises targetPoints over entry -> profit booked at the target (or the open, if it gaps above)
           with partial booking (2+ lots): half is booked there, the stop for the rest moves
           up to the entry price, and the rest rides on the stop / SELL / time exit
           (if one bar touches both stop and target, the stop is assumed first: the cautious reading)
         a SELL / EXIT signal              -> out at that bar's close
         exit_time reached                 -> out at that bar's close
         end of the data                   -> out at the last close (still open, marked)

One position at a time: BUYs while already in a trade are ignored. A half-booked trade
counts as ONE trade (its P&L is both parts together), so winning % stays per trade.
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


def trades(side_res, lot, sl_points, charges_cfg, label, target_points=0, hours=None,
           trail_start=0, trail_gap=0, partial=False, exit_time="", max_per_day=0, lots=1):
    bars = side_res.get("bars") or []
    if not bars:
        return [], {}
    by_t = {}
    for m in side_res.get("markers", []):
        by_t.setdefault(m["t"], set()).add(m["type"])
    out, charges_by_day, per_day = [], {}, {}
    qty_all = lot * max(1, int(lots))
    pos = None

    def close(bar, price, why):
        nonlocal pos
        e_p, x_p = int(round(pos["price"] * 100)), int(round(price * 100))
        rest = qty_all - pos["bookedQty"]
        ch = charges_for("BUY", qty_all, e_p, True, charges_cfg) + charges_for("SELL", rest, x_p, True, charges_cfg)
        pnl = (x_p - e_p) * rest
        exit_avg = x_p
        if pos["bookedQty"]:
            b_p = pos["bookedPaise"]
            ch += charges_for("SELL", pos["bookedQty"], b_p, True, charges_cfg)
            pnl += (b_p - e_p) * pos["bookedQty"]
            exit_avg = (x_p * rest + b_p * pos["bookedQty"]) // qty_all
            why = f"Half booked, rest: {why}"
        day = _iso(bar["t"])[:10]
        charges_by_day[day] = charges_by_day.get(day, 0) + ch
        out.append({"instrument": label, "qty": qty_all, "direction": "LONG",
                    "entryPaise": e_p, "exitPaise": exit_avg, "pnlPaise": pnl,
                    "ts": _iso(bar["t"]), "entryTs": pos["ts"], "exitReason": why, "chargesPaise": int(ch)})
        pos = None

    for i, b in enumerate(bars):
        sig = by_t.get(b["t"], set())
        t_iso = _iso(b["t"])
        late = bool(exit_time) and t_iso[11:16] >= exit_time
        if pos is None:
            if "BUY" in sig and i < len(bars) - 1 and not late:     # the last bar is still forming
                day = t_iso[:10]
                if (hours is None or int(t_iso[11:13]) in hours) and not (max_per_day and per_day.get(day, 0) >= max_per_day):
                    per_day[day] = per_day.get(day, 0) + 1
                    pos = {"price": b["c"], "ts": t_iso, "best": b["c"], "bookedQty": 0, "bookedPaise": 0,
                           "stop": b["c"] - sl_points if sl_points else None}
            continue
        # trailing: from the best price of the bars before this one (cautious: no look-inside-the-bar)
        if trail_start and trail_gap and pos["best"] - pos["price"] >= trail_start:
            trail = pos["best"] - trail_gap
            pos["stop"] = trail if pos["stop"] is None else max(pos["stop"], trail)
        stop = pos["stop"]
        target = pos["price"] + target_points if target_points and not pos["bookedQty"] else None
        if stop is not None and b["l"] <= stop:
            close(b, min(stop, b["o"]), "Trailing stop" if stop > pos["price"] - sl_points + 1e-9 and trail_start else "Stop-loss")
        elif target is not None and b["h"] >= target:
            px = max(target, b["o"])
            if partial and lots >= 2:
                pos["bookedQty"] = (int(lots) // 2) * lot
                pos["bookedPaise"] = int(round(px * 100))
                pos["stop"] = pos["price"] if pos["stop"] is None else max(pos["stop"], pos["price"])
                pos["best"] = max(pos["best"], b["h"])
            else:
                close(b, px, "Profit booked")
        elif sig & {"SELL", "EXIT"}:
            close(b, b["c"], "SELL signal")
        elif late:
            close(b, b["c"], f"Time exit {exit_time}")
        else:
            pos["best"] = max(pos["best"], b["h"])
    if pos is not None:
        close(bars[-1], bars[-1]["c"], "Still open (last price)")
    return out, charges_by_day
