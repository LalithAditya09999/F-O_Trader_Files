"""
Pre-trade risk and conduct checks.

Principle: risk controls stop NEW exposure. An order that only reduces an
existing position (an exit) is never blocked by loss limits, cool-off or the
kill switch, so the trader can always get flat. Exits are still checked for
fat-finger prices, lot size and self-trades.
"""

from datetime import datetime, timedelta

from . import db

WORKING = ("OPEN", "TRIGGER_PENDING")


def day_state():
    return db.get_state("day:" + db.today_ist(), {"kill": False, "killReason": None, "cooloffUntil": None})


def set_day_state(**kw):
    s = day_state()
    s.update(kw)
    db.set_state("day:" + db.today_ist(), s)
    return s


def cooloff_active(state=None):
    s = state or day_state()
    until = s.get("cooloffUntil")
    return bool(until) and datetime.fromisoformat(until) > db.now_ist()


def _since(seconds):
    return (db.now_ist() - timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def order_stats_today():
    today = db.today_ist()
    rows = db.query(
        "SELECT status, COUNT(*) n FROM orders WHERE substr(created_at,1,10)=? AND parent_id IS NULL GROUP BY status",
        (today,),
    )
    by = {r["status"]: r["n"] for r in rows}
    fills = by.get("FILLED", 0)
    cancels = by.get("CANCELLED", 0)
    return {
        "total": sum(by.values()),
        "filled": fills,
        "cancelled": cancels,
        "rejected": by.get("REJECTED", 0),
        "cancelRatio": round(cancels / fills, 2) if fills else float(cancels),
    }


def position_net(portfolio, req):
    for p in portfolio["positions"]:
        if (p["symbol"], p["expiry"], p["strike"], p["optType"], p["product"]) == \
                (req["symbol"], req["expiry"], req["strike"], req["opt_type"], req["product"]):
            return p["netQty"]
    return 0


def is_reducing(portfolio, req):
    """True if the order only shrinks an existing position (counting other working exits)."""
    net = position_net(portfolio, req)
    if net == 0:
        return False
    if (net > 0 and req["side"] != "SELL") or (net < 0 and req["side"] != "BUY"):
        return False
    working = db.query(
        "SELECT COALESCE(SUM(qty-filled_qty),0) q FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING') "
        "AND symbol=? AND expiry=? AND strike=? AND opt_type=? AND product=? AND side=? AND role NOT IN ('SL','TARGET')",
        (req["symbol"], req["expiry"], req["strike"], req["opt_type"], req["product"], req["side"]),
    )[0]["q"]
    return req["qty"] + working <= abs(net)


def check(req, quote, portfolio, settings, chain, system=False):
    """
    req: normalised order request (see oms.normalise).
    Returns {"blocks": [...], "warnings": [...], "reducing": bool}.
    system=True for engine-generated orders (bracket legs, square-off).
    """
    r = settings["risk"]
    lot = settings["lot_sizes"].get(req["symbol"], 1)
    blocks, warns = [], []
    reducing = is_reducing(portfolio, req)
    state = day_state()

    # ── always-on checks (exits included) ────────────────────────────────────
    if req["qty"] <= 0 or req["qty"] % lot:
        blocks.append(f"Quantity must be a positive multiple of the lot size ({lot}).")
    if not quote or not (quote.get("ltp") or quote.get("bid") or quote.get("ask")):
        blocks.append("No live quote for this contract; it may not trade at this strike.")

    if chain and chain.get("source") in ("NSE", "ANGEL") and r["enforce_market_hours"] and not chain.get("marketOpen"):
        blocks.append("Market is closed (NSE trades Mon–Fri 09:15–15:30 IST). "
                      "Switch the data source to Simulated to practise now.")

    ltp_paise = int(round((quote or {}).get("ltp", 0) * 100))
    band = r["price_band_pct"] / 100
    # Stop triggers sit far from LTP by design, so they get a wider band (at least ±60%).
    # Bracket legs (system) were already validated against the entry price.
    checks = [] if system else [("Limit", req.get("limit_paise"), band),
                                ("Trigger", req.get("trigger_paise"), max(band * 2, 0.6))]
    for label, val, b in checks:
        if val is not None and ltp_paise:
            lo, hi = ltp_paise * (1 - b), ltp_paise * (1 + b)
            # cheap options move in big % steps; allow at least ±₹5 around LTP
            lo, hi = min(lo, ltp_paise - 500), max(hi, ltp_paise + 500)
            if not lo <= val <= hi:
                blocks.append(f"{label} price ₹{val/100:.2f} is outside ±{round(b*100)}% of LTP "
                              f"₹{ltp_paise/100:.2f} (fat-finger guard).")
    for label, val in (("Limit", req.get("limit_paise")), ("Trigger", req.get("trigger_paise"))):
        if val is not None and val % settings["tick_size_paise"]:
            blocks.append(f"{label} price must be a multiple of the ₹{settings['tick_size_paise']/100:.2f} tick.")

    # Self-trade prevention: never let our own buy cross our own resting sell (wash trade).
    opp = "SELL" if req["side"] == "BUY" else "BUY"
    for o in db.query(
        "SELECT limit_paise FROM orders WHERE status='OPEN' AND symbol=? AND expiry=? AND strike=? AND opt_type=? AND side=?",
        (req["symbol"], req["expiry"], req["strike"], req["opt_type"], opp),
    ):
        # a market order executes at the touch, so compare using the opposite best price
        mine = req.get("limit_paise")
        if mine is None:
            touch = (quote or {}).get("ask" if req["side"] == "BUY" else "bid") or (quote or {}).get("ltp") or 0
            mine = int(round(touch * 100))
        crosses = (req["side"] == "BUY" and mine >= o["limit_paise"]) or \
            (req["side"] == "SELL" and mine <= o["limit_paise"])
        if crosses:
            blocks.append("Self-trade prevented: this would match your own resting "
                          f"{opp} order at ₹{o['limit_paise']/100:.2f}. Cancel or modify that order first.")
            break

    if not system:
        if len(db.query("SELECT id FROM orders WHERE created_at>=? AND parent_id IS NULL AND status!='REJECTED'", (_since(1),))) >= r["max_orders_per_second"]:
            blocks.append(f"Order rate limit: max {r['max_orders_per_second']} orders/second.")
        if len(db.query("SELECT id FROM orders WHERE created_at>=? AND parent_id IS NULL AND status!='REJECTED'", (_since(60),))) >= r["max_orders_per_minute"]:
            blocks.append(f"Order rate limit: max {r['max_orders_per_minute']} orders/minute.")

        if not req.get("confirm_duplicate"):
            dup = db.query_one(
                "SELECT id FROM orders WHERE created_at>=? AND symbol=? AND expiry=? AND strike=? AND opt_type=? "
                "AND side=? AND qty=? AND status!='REJECTED' AND parent_id IS NULL",
                (_since(r["duplicate_window_seconds"]), req["symbol"], req["expiry"], req["strike"],
                 req["opt_type"], req["side"], req["qty"]),
            )
            if dup:
                blocks.append(f"Possible duplicate of order {dup['id']} placed seconds ago. "
                              "Tick 'confirm duplicate' to send it anyway.")

    # ── new-exposure checks ─────────────────────────────────────────────────
    if not reducing and not system:
        if state.get("kill"):
            blocks.append(f"Kill switch is ON for today ({state.get('killReason') or 'manual'}). Only exits are allowed.")
        if cooloff_active(state):
            until = datetime.fromisoformat(state["cooloffUntil"]).strftime("%H:%M")
            blocks.append(f"Cool-off after a losing streak until {until} IST. Only exits are allowed.")

        acct = portfolio["account"]
        if acct["dayPnlPaise"] <= -r["max_daily_loss_paise"]:
            blocks.append(f"Daily loss limit ₹{r['max_daily_loss_paise']/100:,.0f} reached. Only exits are allowed.")

        lots = req["qty"] // max(lot, 1)
        if lots > r["max_lots_per_order"]:
            blocks.append(f"Max {r['max_lots_per_order']} lots per order (you asked {lots}).")
        open_lots = sum(abs(p["netQty"]) for p in portfolio["positions"] if p["symbol"] == req["symbol"]) // max(lot, 1)
        if open_lots + lots > r["max_open_lots_per_symbol"]:
            blocks.append(f"Would exceed max {r['max_open_lots_per_symbol']} open lots in {req['symbol']} "
                          f"(currently {open_lots}).")

        stats = order_stats_today()
        if stats["total"] >= r["max_orders_per_day"]:
            blocks.append(f"Daily order count limit ({r['max_orders_per_day']}) reached: overtrading guard.")

        if r["require_journal_note"] and not (req.get("note") or "").strip():
            blocks.append("Write the reason for this trade (journal note). Trading without a plan is blocked.")
        if r["require_stop_loss"] and req.get("stop_loss_paise") is None and req["role"] == "ENTRY":
            blocks.append("A stop-loss is required on every new position.")

        est_px = req.get("limit_paise") or int(round(((quote or {}).get("ask" if req["side"] == "BUY" else "bid") or (quote or {}).get("ltp") or 0) * 100))
        spot = (quote or {}).get("spot") or 0
        if req["side"] == "BUY":
            need = req["qty"] * est_px
            if need > acct["availablePaise"]:
                blocks.append(f"Insufficient funds: needs ₹{need/100:,.0f}, available ₹{acct['availablePaise']/100:,.0f}.")
        else:
            group_short = sum(-p["netQty"] for p in portfolio["positions"]
                              if p["netQty"] < 0 and (p["symbol"], p["expiry"], p["optType"]) == (req["symbol"], req["expiry"], req["opt_type"]))
            group_long = sum(p["netQty"] for p in portfolio["positions"]
                             if p["netQty"] > 0 and (p["symbol"], p["expiry"], p["optType"]) == (req["symbol"], req["expiry"], req["opt_type"]))
            unhedged = max(0, group_short + req["qty"] - group_long)
            if unhedged and not r["allow_naked_short"] and not req.get("basket_hedged"):
                blocks.append("Naked option selling is disabled: buy a hedge leg of the same expiry and type first "
                              "(strategy baskets place hedges before shorts).")
            need = unhedged * spot * 100 * r["short_margin_pct"] / 100 + (req["qty"] - unhedged) * spot * 100 * r["short_margin_pct"] / 100 * 0.3
            if need > acct["availablePaise"]:
                blocks.append(f"Insufficient margin (est.): needs ₹{need/100:,.0f}, available ₹{acct['availablePaise']/100:,.0f}.")

        # conduct warnings (do not block)
        ltp = (quote or {}).get("ltp") or 0
        if req["side"] == "BUY" and 0 < ltp * 100 < r["min_premium_warn_paise"]:
            warns.append(f"Premium ₹{ltp:.2f} is very low: far OTM 'lottery' options usually expire worthless.")
        if chain and chain.get("expiry") == req["expiry"]:
            from . import analytics
            dte = analytics.years_to_expiry(req["expiry"]) * 365
            if dte < 1 and req["side"] == "BUY":
                warns.append("Expiry day: option buyers lose time value very fast (theta decay).")
        if stats["cancelRatio"] >= r["cancel_ratio_warn"] and stats["cancelled"] >= 10:
            warns.append(f"High cancel-to-fill ratio today ({stats['cancelRatio']}). Placing orders you do not "
                         "intend to fill can look like spoofing to the exchange.")
        if stats["total"] >= r["max_orders_per_day"] * 0.8:
            warns.append("You are close to today's order limit. Consider pausing.")
        if acct["lossStreak"] >= max(1, r["loss_streak_cooloff"] - 1):
            warns.append(f"{acct['lossStreak']} losing trades in a row. Check you are not revenge trading.")

    return {"blocks": blocks, "warnings": warns, "reducing": reducing}
