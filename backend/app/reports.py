"""Performance statistics and exports."""

import csv
import io


GOOD_WIN_RATE = 35.0   # the trader's bar: winning more than 35% of trades = a good strategy


def performance(pf, capital_paise=None, charges_by_day=None, start=None, end=None):
    """
    Stats over closed round-trips between start and end (YYYY-MM-DD, inclusive).
    Per trade: invested = entry price x qty, points = exit - entry (in the trade's
    direction), return % = P&L / invested. Percentages for the account are of the
    capital (Rs 5,00,000 by default). "Net" subtracts the charges paid in the period.
    """
    charges_by_day = charges_by_day or {}
    capital = capital_paise or 0
    closed = [c for c in pf["closed"]
              if (not start or c["ts"][:10] >= start) and (not end or c["ts"][:10] <= end)]

    trades = []
    for c in closed:
        sign = 1 if c["direction"] == "LONG" else -1
        invested = c["entryPaise"] * c["qty"]
        trades.append({**c,
                       "investedPaise": invested,
                       "points": round(sign * (c["exitPaise"] - c["entryPaise"]) / 100, 2),
                       "returnPct": round(c["pnlPaise"] / invested * 100, 2) if invested else None})

    pnls = [t["pnlPaise"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    n = len(pnls)
    win_rate = len(wins) / n * 100 if n else 0

    days = sorted({t["ts"][:10] for t in trades})
    period_from = start or (days[0] if days else None)
    period_to = end or (days[-1] if days else None)
    charges = sum(v for d, v in charges_by_day.items()
                  if (not period_from or d >= period_from) and (not period_to or d <= period_to))
    gross = sum(pnls)
    net = gross - charges

    # P&L by day, net of that day's charges; % of the account value at the start of the day
    by_day, running = [], capital
    for d in days:
        g = sum(t["pnlPaise"] for t in trades if t["ts"][:10] == d)
        ch = charges_by_day.get(d, 0)
        nd = g - ch
        by_day.append({"day": d, "pnlPaise": nd, "grossPaise": g, "chargesPaise": ch,
                       "trades": sum(1 for t in trades if t["ts"][:10] == d),
                       "pct": round(nd / running * 100, 2) if running else None})
        running += nd
    worst = min(by_day, key=lambda r: r["pnlPaise"]) if by_day else None
    best = max(by_day, key=lambda r: r["pnlPaise"]) if by_day else None

    # Maximum drawdown: biggest fall from a peak in account value, trade by trade
    equity, peak, max_dd, max_dd_pct = capital, capital, 0, 0.0
    dd_from = dd_to = peak_ts = None
    curve = []
    for t in trades:
        equity += t["pnlPaise"]
        if equity > peak:
            peak, peak_ts = equity, t["ts"]
        dd = equity - peak
        if dd < max_dd:
            max_dd, dd_from, dd_to = dd, peak_ts, t["ts"]
            max_dd_pct = round(dd / peak * 100, 2) if peak else 0.0
        curve.append({"ts": t["ts"], "equityPaise": equity - capital})

    by_hour = _by_hour(trades, capital)

    return {
        "byHour": by_hour,
        "periodFrom": period_from,
        "periodTo": period_to,
        "tradingDays": len(days),
        "capitalPaise": capital,
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": n - len(wins) - len(losses),
        "winRate": round(win_rate, 1),
        "goodWinRate": GOOD_WIN_RATE,
        "isGood": n > 0 and win_rate > GOOD_WIN_RATE,
        "grossPnlPaise": gross,
        "chargesPaise": charges,
        "netPnlPaise": net,
        "netPct": round(net / capital * 100, 2) if capital else None,
        "endingCapitalPaise": capital + net,
        "avgWinPaise": int(sum(wins) / len(wins)) if wins else 0,
        "avgLossPaise": int(sum(losses) / len(losses)) if losses else 0,
        "profitFactor": round(sum(wins) / -sum(losses), 2) if losses else None,
        "expectancyPaise": int(gross / n) if n else 0,
        "avgInvestedPaise": int(sum(t["investedPaise"] for t in trades) / n) if n else 0,
        "maxDrawdownPaise": max_dd,
        "maxDrawdownPct": max_dd_pct,
        "maxDrawdownFrom": dd_from,
        "maxDrawdownTo": dd_to,
        "largestWinPaise": max(wins) if wins else 0,
        "largestLossPaise": min(losses) if losses else 0,
        "worstDay": worst,
        "bestDay": best,
        "equityCurve": curve,
        "byDay": by_day,
        "tradeList": trades,
    }


SESSION_HOURS = [9, 10, 11, 12, 13, 14, 15]   # NSE 09:15-15:30, bucketed by the clock hour


def _hour_label(h):
    return {9: "09:15–10:00", 15: "15:00–15:30"}.get(h, f"{h:02d}:00–{h + 1:02d}:00")


def _by_hour(trades, capital):
    """
    Per clock hour of the ENTRY (or of the close, when the entry time is unknown):
    trades, wins, losses, winning %, net P&L (after the trade's own charges when known)
    and the maximum drawdown of that hour's trades taken on their own.
    """
    hour_of = lambda t: int((t.get("entryTs") or t["ts"])[11:13])
    rows = []
    # the session hours, plus any other hour with trades (the simulated market runs round the clock)
    for h in sorted(set(SESSION_HOURS) | {hour_of(t) for t in trades}):
        ts = [t for t in trades if hour_of(t) == h]
        n = len(ts)
        pnl = [t["pnlPaise"] - int(t.get("chargesPaise") or 0) for t in ts]
        wins = sum(1 for t in ts if t["pnlPaise"] > 0)
        eq = peak = dd = 0
        for v in pnl:
            eq += v
            peak = max(peak, eq)
            dd = min(dd, eq - peak)
        wr = round(wins / n * 100, 1) if n else None
        net = sum(pnl)
        rows.append({"hour": h, "label": _hour_label(h), "trades": n, "wins": wins, "losses": sum(1 for t in ts if t["pnlPaise"] < 0),
                     "winRate": wr, "netPaise": net, "maxDrawdownPaise": dd,
                     "maxDrawdownPct": round(dd / capital * 100, 2) if capital else None,
                     "profitable": n > 0 and net > 0 and wr > GOOD_WIN_RATE})
    return rows


def to_csv(rows, columns):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(columns)
    for r in rows:
        w.writerow([r.get(c) for c in columns])
    return buf.getvalue()
