"""Positions, P&L, funds and margin, all derived from the trades table (paise)."""

from collections import defaultdict
from datetime import datetime

from . import analytics, db


def instrument_key(symbol, expiry, strike, opt):
    return f"{symbol}|{expiry}|{int(strike)}|{opt}"


def instrument_label(symbol, expiry, strike, opt):
    d = datetime.strptime(expiry, "%d-%b-%Y")
    return f"{symbol} {d.strftime('%d%b').upper()} {int(strike)} {opt}"


def charges_for(side, qty, price_paise, first_fill_of_order, cfg):
    """Estimated statutory + brokerage charges for one fill, in paise."""
    turnover = qty * price_paise
    brokerage = cfg["brokerage_per_order_paise"] if first_fill_of_order else 0
    stt = turnover * cfg["stt_sell_pct"] / 100 if side == "SELL" else 0
    exch = turnover * cfg["exchange_txn_pct"] / 100
    sebi = turnover * cfg["sebi_per_crore_paise"] / 1e9
    stamp = turnover * cfg["stamp_buy_pct"] / 100 if side == "BUY" else 0
    gst = (brokerage + exch + sebi) * cfg["gst_pct"] / 100
    return int(round(brokerage + stt + exch + sebi + stamp + gst))


def build(md, settings):
    """
    Walks every trade in order (average-cost method) and returns
    positions, closed round-trips, and account totals.
    """
    trades = db.query("SELECT * FROM trades ORDER BY id")
    today = db.today_ist()
    pos = {}
    closed = []
    realized_today = 0.0
    charges_today = 0
    charges_total = 0
    cash = settings["starting_capital_paise"]

    for t in trades:
        k = (t["symbol"], t["expiry"], t["strike"], t["opt_type"], t["product"])
        p = pos.setdefault(k, {"net": 0, "avg": 0.0, "realized": 0.0, "buyQty": 0, "sellQty": 0,
                               "buyValue": 0, "sellValue": 0})
        q, px = t["qty"], t["price_paise"]
        signed = q if t["side"] == "BUY" else -q
        cash += (-q * px) if t["side"] == "BUY" else (q * px)
        cash -= t["charges_paise"]
        charges_total += t["charges_paise"]
        is_today = t["ts"][:10] == today
        if is_today:
            charges_today += t["charges_paise"]
        if t["side"] == "BUY":
            p["buyQty"] += q; p["buyValue"] += q * px
        else:
            p["sellQty"] += q; p["sellValue"] += q * px

        net = p["net"]
        if net == 0 or (net > 0) == (signed > 0):
            p["avg"] = (p["avg"] * abs(net) + px * q) / (abs(net) + q)
            p["net"] = net + signed
        else:
            closing = min(q, abs(net))
            direction = 1 if net > 0 else -1
            pnl = closing * (px - p["avg"]) * direction
            p["realized"] += pnl
            if is_today:
                realized_today += pnl
            closed.append({
                "instrument": instrument_label(*k[:4]),
                "qty": closing, "direction": "LONG" if direction > 0 else "SHORT",
                "entryPaise": int(round(p["avg"])), "exitPaise": px,
                "pnlPaise": int(round(pnl)), "ts": t["ts"],
            })
            new_net = net + signed
            if new_net == 0:
                p["avg"] = 0.0
            elif (new_net > 0) != (net > 0):     # flipped through zero
                p["avg"] = float(px)
            p["net"] = new_net

    positions = []
    unrealized = 0.0
    holdings_value = 0
    margin = 0.0
    short_by_group = defaultdict(int)
    long_by_group = defaultdict(int)
    risk_pct = settings["risk"]["short_margin_pct"] / 100

    for k, p in pos.items():
        symbol, expiry, strike, opt, product = k
        q = md.quote(symbol, expiry, strike, opt)
        spot = q["spot"] if q else None
        expired = analytics.years_to_expiry(expiry) <= analytics.MIN_T
        if q:
            ltp = int(round(q["ltp"] * 100))
        elif expired and spot:
            ltp = int(round(max(0, (spot - strike) if opt == "CE" else (strike - spot)) * 100))
        else:
            ltp = int(round(p["avg"])) if p["net"] else 0
        upnl = p["net"] * (ltp - p["avg"]) if p["net"] else 0.0
        unrealized += upnl
        holdings_value += p["net"] * ltp
        g = None
        if p["net"] and q and spot:
            sigma = (q.get("iv") or 15) / 100
            gr = analytics.greeks(spot, strike, analytics.years_to_expiry(expiry), sigma, opt)
            g = {kk: round(v * p["net"], 3) for kk, v in gr.items()}
        if p["net"] < 0:
            short_by_group[(symbol, expiry, opt)] += -p["net"]
            margin += 0  # computed per group below
        elif p["net"] > 0:
            long_by_group[(symbol, expiry, opt)] += p["net"]
        positions.append({
            "key": instrument_key(symbol, expiry, strike, opt) + "|" + product,
            "instrument": instrument_label(symbol, expiry, strike, opt),
            "symbol": symbol, "expiry": expiry, "strike": strike, "optType": opt, "product": product,
            "netQty": p["net"], "avgPaise": int(round(p["avg"])), "ltpPaise": ltp,
            "unrealizedPaise": int(round(upnl)), "realizedPaise": int(round(p["realized"])),
            "buyQty": p["buyQty"], "sellQty": p["sellQty"],
            "greeks": g, "expired": expired, "hasQuote": bool(q),
        })

    # Margin estimate: unhedged shorts at short_margin_pct of notional; shorts
    # covered by longs of the same expiry and type get ~70% hedge benefit.
    for grp, sq in short_by_group.items():
        symbol = grp[0]
        chain = None
        for (sym, exp), ch in list(md.cache.items()):
            if sym == symbol and ch:
                chain = ch
                break
        spot = chain["spot"] if chain else 0
        hedged = min(sq, long_by_group.get(grp, 0))
        margin += (sq - hedged) * spot * 100 * risk_pct + hedged * spot * 100 * risk_pct * 0.3

    positions.sort(key=lambda r: (r["netQty"] == 0, r["instrument"]))
    equity = cash + holdings_value
    day_pnl = realized_today + unrealized - charges_today

    # consecutive losing round-trips today (for the cool-off rule)
    streak = 0
    for c in reversed([c for c in closed if c["ts"][:10] == today]):
        if c["pnlPaise"] < 0:
            streak += 1
        else:
            break

    return {
        "positions": positions,
        "closed": closed,
        "account": {
            "capitalPaise": settings["starting_capital_paise"],
            "cashPaise": int(round(cash)),
            "equityPaise": int(round(equity)),
            "marginUsedPaise": int(round(margin)),
            "availablePaise": int(round(min(cash, equity) - margin)),
            "realizedTodayPaise": int(round(realized_today)),
            "unrealizedPaise": int(round(unrealized)),
            "chargesTodayPaise": charges_today,
            "chargesTotalPaise": charges_total,
            "dayPnlPaise": int(round(day_pnl)),
            "totalPnlPaise": int(round(equity - settings["starting_capital_paise"])),
            "lossStreak": streak,
        },
    }


def net_open_lots(portfolio, symbol, lot):
    return sum(abs(p["netQty"]) for p in portfolio["positions"] if p["symbol"] == symbol) // max(lot, 1)
