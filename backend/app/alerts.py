"""
Alert rules. Alerts only notify; they never place orders on their own.
Each rule fires once when its condition becomes true, then re-arms after
the condition clears.
"""

import json
import time
import uuid

from . import db

KINDS = {
    "SPOT_ABOVE": "Spot crosses above",
    "SPOT_BELOW": "Spot crosses below",
    "PREMIUM_ZONE": "Option premium enters a zone",
    "PCR_ABOVE": "PCR rises above",
    "PCR_BELOW": "PCR falls below",
    "PNL_BELOW": "Day P&L falls below (₹)",
    "PNL_ABOVE": "Day P&L rises above (₹)",
    "INDICATOR_SIGNAL": "Indicator signal (BUY / EXIT / Call-Put crossover)",
}


def event(level, message, alert_id=None):
    db.execute("INSERT INTO alert_events(alert_id,level,message,ts) VALUES(?,?,?,?)",
               (alert_id, level, message, db.ts()))
    if level in ("warn", "crit"):
        from . import notifier
        notifier.push(level, message)


# Signal names the trader can subscribe to on an INDICATOR_SIGNAL alert
INDICATOR_SIGNALS = ["BUY", "SELL", "T1", "SL", "EXIT", "Buy TV×IV", "Buy IV angle", "Buy IV>TV", "CALL>PUT", "PUT>CALL",
                     "STRONG CALL", "STRONG PUT", "VWAP BUY", "VWAP SELL", "MID ▲", "MID ▼"]
DEFAULT_INDICATOR_SIGNALS = ["BUY", "SELL", "T1", "SL", "EXIT", "CALL>PUT", "PUT>CALL", "STRONG CALL", "STRONG PUT"]


def seed_defaults():
    if db.query_one("SELECT id FROM alerts LIMIT 1"):
        return
    # Carried over from the original dashboard: ATM call premium ₹170–178.
    create("PREMIUM_ZONE", {"symbol": "NIFTY", "strike": "ATM", "optType": "CE", "low": 170, "high": 178},
           "ATM call in ₹170–178 zone")


def create(kind, params, label=None):
    if kind not in KINDS:
        raise ValueError(f"Unknown alert kind {kind}")
    if kind == "PREMIUM_ZONE":
        if float(params["low"]) > float(params["high"]):
            raise ValueError("Zone low must be below zone high")
    elif kind == "INDICATOR_SIGNAL":
        sig = params.get("signals") or DEFAULT_INDICATOR_SIGNALS
        bad = [x for x in sig if x not in INDICATOR_SIGNALS]
        if bad:
            raise ValueError(f"Unknown signals: {bad}")
        params["signals"] = sig
        params.setdefault("watch", "selected")
        if params["watch"] not in ("selected", "opposite", "both"):
            raise ValueError("watch must be selected, opposite or both")
    elif "value" not in params:
        raise ValueError("value is required")
    aid = db.execute("INSERT INTO alerts(kind,params,label,active,armed,created_at) VALUES(?,?,?,1,1,?)",
                     (kind, json.dumps(params), label, db.ts()))
    return aid


def list_all():
    rows = db.query("SELECT * FROM alerts ORDER BY id DESC")
    for r in rows:
        r["params"] = json.loads(r["params"])
        r["kindLabel"] = KINDS.get(r["kind"], r["kind"])
    return rows


def recent_events(limit=50, since_id=0):
    return db.query("SELECT * FROM alert_events WHERE id>? ORDER BY id DESC LIMIT ?", (since_id, limit))


def _chain_for(md, symbol):
    for (sym, exp), ch in list(md.cache.items()):
        if sym == symbol and exp is None:
            return ch
    for (sym, exp), ch in list(md.cache.items()):
        if sym == symbol:
            return ch
    return None


def _condition(a, md, pf):
    p = a["params"]
    k = a["kind"]
    if k.startswith("PNL_"):
        pnl = pf["account"]["dayPnlPaise"] / 100
        v = float(p["value"])
        return (pnl < v if k == "PNL_BELOW" else pnl > v), f"Day P&L ₹{pnl:,.0f}"
    ch = _chain_for(md, p.get("symbol", "NIFTY"))
    if not ch:
        return None, ""
    if k in ("SPOT_ABOVE", "SPOT_BELOW"):
        v = float(p["value"])
        return (ch["spot"] > v if k == "SPOT_ABOVE" else ch["spot"] < v), f"{ch['symbol']} spot {ch['spot']:,.2f}"
    if k in ("PCR_ABOVE", "PCR_BELOW"):
        c = sum(r["CE"]["oi"] for r in ch["rows"])
        pu = sum(r["PE"]["oi"] for r in ch["rows"])
        pcr = pu / c if c else 0
        v = float(p["value"])
        return (pcr > v if k == "PCR_ABOVE" else pcr < v), f"{ch['symbol']} PCR {pcr:.2f}"
    if k == "PREMIUM_ZONE":
        strike = ch["atm"] if str(p.get("strike", "ATM")).upper() == "ATM" else int(p["strike"])
        row = next((r for r in ch["rows"] if r["strike"] == strike), None)
        if not row:
            return None, ""
        ltp = row[p.get("optType", "CE")]["ltp"]
        ok = float(p["low"]) <= ltp <= float(p["high"])
        return ok, f"{ch['symbol']} {strike} {p.get('optType','CE')} premium ₹{ltp:.2f} (zone ₹{p['low']}–{p['high']})"
    return None, ""


def _indicator_alert(a, md, settings, engine=None):
    """Fire once for each new signal on the last CLOSED bar of the watched contract."""
    from . import indicator
    p = a["params"]
    ch = _chain_for(md, p.get("symbol", "NIFTY"))
    if not ch:
        return
    strike = ch["atm"] if str(p.get("strike", "ATM")).upper() == "ATM" else int(p["strike"])
    try:
        # the trader's own script inputs saved with the alert (IV formula, lengths, thresholds…)
        inputs = {k: v for k, v in (p.get("inputs") or {}).items() if k in indicator.DEFAULTS}
        expiry = p.get("expiry") if p.get("expiry") in ch.get("expiries", []) else ch["expiry"]
        res = indicator.run(md, settings, ch["symbol"], expiry, strike, p.get("optType", "CE"),
                            {**inputs, "tf": int(p.get("tf", 5)), "length": int(p.get("length", 20))}, step=ch["step"])
    except Exception:
        return
    wanted = set(p.get("signals") or DEFAULT_INDICATOR_SIGNALS)
    sides = ["selected", "opposite"] if p.get("watch") == "both" else [p.get("watch", "selected")]
    for side in sides:
        sel = res[side]
        bars = sel.get("bars") or []
        if len(bars) < 2:
            continue
        closed_t = bars[-2]["t"]      # only fully closed bars, like "once per bar close" in TradingView
        key = f"indalert:{a['id']}:{side}"
        prev = db.get_state(key)
        if prev == closed_t:
            continue
        db.set_state(key, closed_t)
        # A fast replay can close several bars between two checks: act on each of them.
        # Live, only the latest closed bar counts (a stale signal must never trade).
        since = prev if settings.get("data_source") == "replay" and prev is not None and prev < closed_t else closed_t - 1
        # T1 stays true bar after bar; alert only on the bar it is first reached
        hits = [m["type"] for m in sel.get("markers", []) if since < m["t"] <= closed_t and m["type"] in wanted
                and (m["type"] != "T1" or m.get("first"))]
        if hits:
            name = f"{ch['symbol']} {strike} {sel['optType']} ({p.get('tf', 5)}m)"
            last = bars[-2]
            algo = bool(p.get("autoTrade")) and engine is not None
            event("warn", f"{name}: {', '.join(hits)} · premium ₹{last['c']} · spot {last['spot']}. "
                          + ("Algo (paper) is acting on it." if algo else "Signal only: check the setup before trading."), a["id"])
            if algo:
                _algo_act(engine, settings, a, ch, expiry, strike, sel["optType"], hits, name)


def _algo_act(engine, settings, a, ch, expiry, strike, opt, hits, name):
    """
    Paper algo for testing the trader's strategy: BUY signal -> buy (the automatic stop-loss
    attaches on the fill); SELL / EXIT signal -> close that contract. One position per contract.
    Never runs on a live broker.
    """
    if settings.get("broker") != "paper":
        event("crit", f"Algo skipped for {name}: it only runs in paper trading.", a["id"])
        return
    p = a["params"]
    pos = next((x for x in engine.portfolio(settings)["positions"]
                if x["netQty"] and x["symbol"] == ch["symbol"] and x["expiry"] == expiry
                and int(x["strike"]) == int(strike) and x["optType"] == opt), None)
    from .backtest import parse_hours
    hours = parse_hours((p.get("inputs") or {}).get("algoHours"))
    r = settings["risk"]
    exit_t = (r.get("algo_exit_time") or "").strip()
    cap = int(r.get("algo_max_trades_per_day") or 0)
    done_today = db.query_one(
        "SELECT COUNT(*) n FROM orders WHERE role='ENTRY' AND side='BUY' AND status='FILLED' AND strategy='DRB algo' "
        "AND substr(created_at,1,10)=?", (db.today_ist(),))["n"] if cap else 0
    try:
        if "BUY" in hits and pos is None and exit_t and db.now_ist().strftime("%H:%M") >= exit_t:
            event("info", f"Algo skipped the BUY on {name}: it takes no new trades after {exit_t}.", a["id"])
        elif "BUY" in hits and pos is None and cap and done_today >= cap:
            event("info", f"Algo skipped the BUY on {name}: {done_today} of {cap} trade(s) for today already taken.", a["id"])
        elif "BUY" in hits and pos is None and hours and db.now_ist().hour not in hours:
            event("info", f"Algo skipped the BUY on {name}: {db.now_ist():%H:%M} is outside its trading hours "
                          f"({', '.join(f'{h}:00' for h in sorted(hours))}).", a["id"])
        elif "BUY" in hits and pos is None and p.get("confirm"):
            lots = max(1, int(p.get("algoLots", 1)))
            _offer(engine, a, ch["symbol"], expiry, strike, opt, lots * settings["lot_sizes"].get(ch["symbol"], 1), name)
        elif "BUY" in hits and pos is None:
            lots = max(1, int(p.get("algoLots", 1)))
            qty = lots * settings["lot_sizes"].get(ch["symbol"], 1)
            res = engine.place({"symbol": ch["symbol"], "expiry": expiry, "strike": strike, "optType": opt,
                                "side": "BUY", "qty": qty, "orderType": "MARKET", "product": "MIS",
                                "strategy": "DRB algo", "note": f"Algo: BUY signal on {name}"})
            o = res["order"]
            if o["status"] == "REJECTED" or res.get("blocks"):
                event("crit", f"Algo BUY on {name} was blocked: {'; '.join(res.get('blocks') or [o.get('reject_reason') or ''])}", a["id"])
            else:
                event("info", f"Algo bought {qty} × {name} ({o['status'].lower()}).", a["id"])
        elif ({"SELL", "EXIT"} & set(hits)) and pos is not None and pos["netQty"] > 0 and engine.taken_over(pos):
            event("warn", f"SELL signal on {name}. You took over this trade, so the algo leaves the exit to you.", a["id"])
        elif ({"SELL", "EXIT"} & set(hits)) and pos is not None and pos["netQty"] > 0:
            engine.square_off(pos["key"], why=f"Algo: SELL signal on {name}", actor="algo")
            event("info", f"Algo sold {pos['netQty']} × {name} on the SELL signal.", a["id"])
    except Exception as e:   # never let the algo break the alert loop
        event("crit", f"Algo error on {name}: {e}", a["id"])


# ── "ask me first": the algo offers each BUY and the trader taps Buy or Skip ──
OFFER_SECONDS = 90


def offers():
    return db.get_state("algo:offers") or []


def _offer(engine, a, symbol, expiry, strike, opt, qty, name):
    q = engine.md.quote(symbol, expiry, strike, opt) or {}
    rp = engine.md.replay
    paused = bool(rp.active and not rp.paused and not rp.finished())
    if paused:                      # in a demo replay, hold the market still while the trader decides
        rp.control(paused=True)
    lst = [o for o in offers() if o["ruleId"] != a["id"]]   # a newer signal replaces an unanswered one
    o = {"id": uuid.uuid4().hex[:8], "ruleId": a["id"], "symbol": symbol, "expiry": expiry, "strike": int(strike),
         "optType": opt, "qty": qty, "name": name, "pricePaise": int(round((q.get("ltp") or 0) * 100)),
         "signalAt": db.now_ist().strftime("%H:%M"), "expiresAt": time.time() + OFFER_SECONDS, "pausedReplay": paused}
    db.set_state("algo:offers", lst + [o])
    event("crit", f"BUY signal on {name} at ₹{o['pricePaise'] / 100:.2f}. The algo is waiting for you: "
                  f"Buy now or Skip ({OFFER_SECONDS} s)." + (" Replay paused." if paused else ""), a["id"])


def _resume(engine, o):
    rp = engine.md.replay
    if o.get("pausedReplay") and rp.active and rp.paused and not any(x.get("pausedReplay") for x in offers()):
        rp.control(paused=False)


def resolve_offer(engine, oid, accept):
    lst = offers()
    o = next((x for x in lst if x["id"] == oid), None)
    if not o:
        raise ValueError("This signal was already answered or has expired.")
    db.set_state("algo:offers", [x for x in lst if x["id"] != oid])
    try:
        if not accept:
            event("info", f"You skipped the BUY on {o['name']}.", o["ruleId"])
            return None
        settings = db.get_settings()
        held = any(p["netQty"] and p["symbol"] == o["symbol"] and p["expiry"] == o["expiry"]
                   and int(p["strike"]) == o["strike"] and p["optType"] == o["optType"]
                   for p in engine.portfolio(settings)["positions"])
        if held:
            raise ValueError(f"You already hold {o['name']}.")
        res = engine.place({"symbol": o["symbol"], "expiry": o["expiry"], "strike": o["strike"], "optType": o["optType"],
                            "side": "BUY", "qty": o["qty"], "orderType": "MARKET", "product": "MIS",
                            "strategy": "DRB algo", "note": f"Algo: BUY signal on {o['name']}, bought by the trader"})
        od = res["order"]
        if od["status"] == "REJECTED" or res.get("blocks"):
            event("crit", f"BUY on {o['name']} was blocked: {'; '.join(res.get('blocks') or [od.get('reject_reason') or ''])}", o["ruleId"])
        else:
            event("info", f"You bought {o['qty']} × {o['name']} at ₹{(od.get('avg_paise') or 0) / 100:.2f}. "
                          f"The algo manages its exits unless you take over.", o["ruleId"])
        return res
    finally:
        _resume(engine, o)


def expire_offers(engine):
    lst = offers()
    now = time.time()
    gone = [o for o in lst if o["expiresAt"] < now]
    if not gone:
        return
    db.set_state("algo:offers", [o for o in lst if o["expiresAt"] >= now])
    for o in gone:
        event("info", f"No answer in {OFFER_SECONDS} s, so the algo skipped the BUY on {o['name']}.", o["ruleId"])
        if engine:
            _resume(engine, o)


_last_ind_eval = [0.0]


def evaluate(md, settings, pf, engine=None):
    import time as _t
    expire_offers(engine)
    # a replay runs many minutes a second, so check signals on every pass
    run_ind = _t.time() - _last_ind_eval[0] > (0 if settings.get("data_source") == "replay" else 15)
    if run_ind:
        _last_ind_eval[0] = _t.time()
    for a in list_all():
        if not a["active"]:
            continue
        if a["kind"] == "INDICATOR_SIGNAL":
            if run_ind:
                _indicator_alert(a, md, settings, engine)
            continue
        hit, desc = _condition(a, md, pf)
        if hit is None:
            continue
        if hit and a["armed"]:
            event("warn", f"{a['label'] or a['kindLabel']}: {desc}", a["id"])
            db.execute("UPDATE alerts SET armed=0 WHERE id=?", (a["id"],))
        elif not hit and not a["armed"]:
            db.execute("UPDATE alerts SET armed=1 WHERE id=?", (a["id"],))
