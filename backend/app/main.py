"""
NSE Options Trading System: API server.

Run from the project folder:   python run.py
"""

import logging
import re
import threading
import time
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import alerts, analytics, audit, db, indicator, portfolio, reports, replay, risk
from .config import FRONTEND_DIST, SYMBOLS
from .marketdata import MarketData
from .oms import Engine, OrderError

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-7s %(name)s  %(message)s")
log = logging.getLogger("main")

md = MarketData()
engine = Engine(md)
_watch = {"symbol": None, "expiry": None}
_stop = threading.Event()


# ── background market loop ───────────────────────────────────────────────────

def _needed_chains(settings):
    need = {(settings["symbol"], None)}
    if _watch["symbol"]:
        need.add((_watch["symbol"], _watch["expiry"]))
    for r in db.query("SELECT DISTINCT symbol, expiry FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING')"):
        need.add((r["symbol"], r["expiry"]))
    for r in db.query("SELECT symbol, expiry, SUM(CASE WHEN side='BUY' THEN qty ELSE -qty END) n "
                      "FROM trades GROUP BY symbol, expiry, strike, opt_type HAVING n != 0"):
        need.add((r["symbol"], r["expiry"]))
    return need


def market_loop():
    while not _stop.is_set():
        try:
            settings = db.get_settings()
            for sym, exp in _needed_chains(settings):
                try:
                    md.get_chain(sym, exp, settings)
                except Exception as e:
                    log.warning("chain %s %s: %s", sym, exp, e)
            engine.on_tick()
        except Exception:
            log.exception("market loop error")
        # a replay runs many market minutes per second: check prices and stops more often
        _stop.wait(0.5 if md.replay.active else 2)


@asynccontextmanager
async def lifespan(app):
    db.conn()
    alerts.seed_defaults()
    if db.get_settings()["data_source"] == "replay":     # carry on with a demo replay after a restart
        try:
            if not md.replay.restore():
                raise ValueError("no replay state")
        except Exception as e:
            log.warning("replay could not resume (%s); back to the normal data source", e)
            db.save_settings({"data_source": db.get_state("replay:prev_source") or "auto"})
    audit.log("SYSTEM_START", {"broker": db.get_settings()["broker"]}, actor="system")
    t = threading.Thread(target=market_loop, name="market-loop", daemon=True)
    t.start()
    yield
    _stop.set()


app = FastAPI(title="NSE Options Trading System", lifespan=lifespan)


# ── access key (only when sharing a public link) ─────────────────────────────
# Set NSE_TS_ACCESS_KEY to require it. The shared link carries ?key=..., which is
# swapped for a cookie and stripped from the address bar. Unset = no gate (local use).

import hmac  # noqa: E402
import os  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

from fastapi.responses import HTMLResponse, RedirectResponse  # noqa: E402

ACCESS_KEY = os.environ.get("NSE_TS_ACCESS_KEY", "").strip()
_COOKIE = "drb_access"
_OPEN_PATHS = {"/manifest.webmanifest", "/icon.svg", "/icon-192.png", "/icon-512.png", "/apple-touch-icon.png"}

_LOGIN_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DRB Desk</title>
<style>body{font:16px system-ui,sans-serif;background:#f2f4f7;color:#14181f;display:grid;place-items:center;min-height:100vh;margin:0}
form{background:#fff;border:1px solid #dde2ea;border-radius:8px;padding:28px;width:min(340px,90vw)}
h1{font-size:20px;margin:0 0 6px}p{color:#5b6472;font-size:14px;margin:0 0 18px}
input,button{width:100%;box-sizing:border-box;font:inherit;padding:10px 12px;border-radius:6px}
input{border:1px solid #c9d0db;margin-bottom:12px}button{border:0;background:#1d5fbf;color:#fff;cursor:pointer}
.e{color:#c4242a;font-size:14px;margin-bottom:12px}</style></head><body>
<form method="get" action="/"><h1>DRB Desk</h1><p>Paper-trading preview. Enter the access key you were sent.</p>
__ERR__<input name="key" type="password" autocomplete="current-password" autofocus placeholder="Access key">
<button>Open</button></form></body></html>"""


def _key_ok(v: str | None) -> bool:
    return bool(v) and hmac.compare_digest(v.encode(), ACCESS_KEY.encode())


if ACCESS_KEY:
    @app.middleware("http")
    async def access_gate(request: Request, call_next):
        if request.url.path in _OPEN_PATHS:
            return await call_next(request)
        supplied = request.query_params.get("key")
        if supplied is not None:
            if _key_ok(supplied):
                # drop ?key= from the URL so it isn't left in history or screenshots
                rest = [(k, v) for k, v in request.query_params.multi_items() if k != "key"]
                qs = urlencode(rest)
                resp = RedirectResponse(request.url.path + ("?" + qs if qs else ""), status_code=303)
                resp.set_cookie(_COOKIE, ACCESS_KEY, max_age=60 * 60 * 24 * 60, httponly=True,
                                samesite="lax", secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
                return resp
            return HTMLResponse(_LOGIN_PAGE.replace("__ERR__", '<div class="e">That key is not right.</div>'), status_code=401)
        if _key_ok(request.cookies.get(_COOKIE)):
            return await call_next(request)
        if request.url.path.startswith("/api/"):
            return JSONResponse(status_code=401, content={"detail": "Access key required. Open the link you were sent."})
        return HTMLResponse(_LOGIN_PAGE.replace("__ERR__", ""), status_code=401)


@app.exception_handler(OrderError)
async def order_error(_req: Request, exc: OrderError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def value_error(_req: Request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ── market ───────────────────────────────────────────────────────────────────

def _enrich_band(chain, n):
    rows = chain["rows"]
    if not rows:
        return []
    idx = next((i for i, r in enumerate(rows) if r["strike"] == chain["atm"]), len(rows) // 2)
    band = rows[max(0, idx - n): idx + n + 1]
    T = analytics.years_to_expiry(chain["expiry"])
    out = []
    for r in band:
        row = {"strike": r["strike"], "isATM": r["strike"] == chain["atm"], "CE": dict(r["CE"]), "PE": dict(r["PE"])}
        for opt in ("CE", "PE"):
            iv = (r[opt]["iv"] or 0) / 100
            if not iv and r[opt]["ltp"]:
                iv = analytics.implied_vol(r[opt]["ltp"], chain["spot"], r["strike"], T, opt) or 0
                row[opt]["iv"] = round(iv * 100, 2)
            g = analytics.greeks(chain["spot"], r["strike"], T, iv or 0.15, opt)
            row[opt]["delta"] = round(g["delta"], 3)
            row[opt]["theta"] = round(g["theta"], 2)
        out.append(row)
    return out


@app.get("/api/market/chain")
def get_chain(symbol: str | None = None, expiry: str | None = None, band: int | None = None):
    settings = db.get_settings()
    symbol = (symbol or settings["symbol"]).upper()
    if symbol not in SYMBOLS:
        raise HTTPException(400, f"Unknown symbol {symbol}")
    _watch.update(symbol=symbol, expiry=expiry)
    try:
        chain = md.get_chain(symbol, expiry, settings)
    except Exception as e:
        raise HTTPException(502, f"Could not load the option chain: {e}")
    n = band or settings["band_strikes"]
    rows = _enrich_band(chain, n)
    return {
        "symbol": chain["symbol"], "expiry": chain["expiry"], "expiries": chain["expiries"],
        "spot": chain["spot"], "atm": chain["atm"], "step": chain["step"], "timestamp": chain["timestamp"],
        "source": chain["source"], "marketOpen": chain.get("marketOpen"), "stale": chain.get("stale", False),
        "fallback": chain.get("fallback"),
        "replay": md.replay.status() if chain["source"] == "REPLAY" else None,
        "lotSize": settings["lot_sizes"].get(symbol, 1),
        "rows": rows,
        "summary": analytics.chain_summary(chain, rows),
        "oiProfile": [{"strike": r["strike"], "ce": r["CE"]["oi"], "pe": r["PE"]["oi"],
                       "ceChg": r["CE"]["chgOi"], "peChg": r["PE"]["chgOi"]} for r in rows],
    }


# ── account state (polled by the UI) ────────────────────────────────────────

@app.get("/api/state")
def get_state(since_event: int = 0):
    settings = db.get_settings()
    pf = engine.portfolio(settings)
    today = db.today_ist()
    orders = db.query(
        "SELECT * FROM orders WHERE substr(created_at,1,10)=? OR status IN ('OPEN','TRIGGER_PENDING') "
        "ORDER BY created_at DESC LIMIT 300", (today,))
    for o in orders:
        o["instrument"] = portfolio.instrument_label(o["symbol"], o["expiry"], o["strike"], o["opt_type"])
    trades = db.query("SELECT * FROM trades WHERE substr(ts,1,10)=? ORDER BY id DESC", (today,))
    for t in trades:
        t["instrument"] = portfolio.instrument_label(t["symbol"], t["expiry"], t["strike"], t["opt_type"])
    st = risk.day_state()
    return {
        "account": pf["account"],
        "positions": pf["positions"],
        "orders": orders,
        "trades": trades,
        "risk": {
            "killSwitch": st.get("kill", False),
            "killReason": st.get("killReason"),
            "cooloffActive": risk.cooloff_active(st),
            "cooloffUntil": st.get("cooloffUntil"),
            "orderStats": risk.order_stats_today(),
            "limits": settings["risk"],
            "lossUsedPct": round(max(0, -pf["account"]["dayPnlPaise"]) / settings["risk"]["max_daily_loss_paise"] * 100, 1)
            if settings["risk"]["max_daily_loss_paise"] else 0,
        },
        "events": alerts.recent_events(50, since_event),
        "algoOffers": [{**o, "secondsLeft": max(0, int(o["expiresAt"] - time.time())),
                        "ltpPaise": int(round(((md.quote(o["symbol"], o["expiry"], o["strike"], o["optType"]) or {}).get("ltp") or 0) * 100))}
                       for o in alerts.offers()],
        "algoTrades": engine.algo_trades(settings),
        "market": md.status(settings),
        "broker": {"name": settings["broker"], "live": engine.broker(settings).is_live, "algoTag": settings["algo_tag"]},
        "serverTime": db.ts(),
    }


# ── orders ───────────────────────────────────────────────────────────────────

def _journal_from_order(res, payload):
    o = res.get("order")
    if o and o["status"] != "REJECTED" and o["role"] == "ENTRY" and (payload.get("note") or "").strip():
        db.execute("INSERT INTO journal(ts,order_id,instrument,setup,reason,emotion,rating,lessons,tags) VALUES(?,?,?,?,?,?,?,?,?)",
                   (db.ts(), o["id"], portfolio.instrument_label(o["symbol"], o["expiry"], o["strike"], o["opt_type"]),
                    payload.get("setup") or o.get("strategy"), payload["note"].strip(), payload.get("emotion"),
                    None, None, payload.get("tags")))


@app.post("/api/orders")
def place_order(payload: dict = Body(...)):
    res = engine.place(payload)
    _journal_from_order(res, payload)
    return res


@app.post("/api/orders/preview")
def preview_order(payload: dict = Body(...)):
    """Run risk checks without placing anything (for the order ticket)."""
    from .oms import normalise
    req = normalise(payload)
    settings = db.get_settings()
    chain = md.cached(req["symbol"], req["expiry"]) or md.get_chain(req["symbol"], req["expiry"], settings)
    q = md.quote(req["symbol"], req["expiry"], req["strike"], req["opt_type"])
    pf = engine.portfolio(settings)
    res = risk.check(req, q, pf, settings, chain)
    px = (req["limit_paise"] or int(round(((q or {}).get("ask" if req["side"] == "BUY" else "bid") or (q or {}).get("ltp") or 0) * 100)))
    res["estValuePaise"] = px * req["qty"]
    res["estChargesPaise"] = portfolio.charges_for(req["side"], req["qty"], px, True, settings["charges"])
    res["quote"] = q
    return res


@app.post("/api/orders/basket")
def place_basket(payload: dict = Body(...)):
    settings = db.get_settings()
    note = (payload.get("note") or "").strip()
    if settings["risk"]["require_journal_note"] and not note:
        raise OrderError("Write the reason for this strategy (journal note).")
    lot = settings["lot_sizes"]
    legs = []
    for l in payload.get("legs", []):
        legs.append({**l, "qty": int(l["lots"]) * lot.get(l["symbol"].upper(), 1)})
    res = engine.place_basket(legs, payload.get("strategy") or "Custom", note)
    if res["placed"]:
        db.execute("INSERT INTO journal(ts,order_id,instrument,setup,reason,emotion,rating,lessons,tags) VALUES(?,?,?,?,?,?,?,?,?)",
                   (db.ts(), res["placed"][0]["id"], f"{len(res['placed'])}-leg {payload.get('strategy') or 'basket'}",
                    payload.get("strategy"), note, payload.get("emotion"), None, None, "basket"))
    return res


@app.put("/api/orders/{oid}")
def modify_order(oid: str, payload: dict = Body(...)):
    return engine.modify(oid, payload)


@app.post("/api/orders/{oid}/cancel")
def cancel_order(oid: str):
    return engine.cancel(oid)


@app.post("/api/orders/cancel-all")
def cancel_all():
    return {"cancelled": engine.cancel_all()}


@app.post("/api/positions/square-off")
def square_off(payload: dict = Body(default={})):
    return {"results": engine.square_off(payload.get("key"))}


@app.get("/api/positions/payoff")
def positions_payoff(symbol: str):
    settings = db.get_settings()
    pf = engine.portfolio(settings)
    legs = []
    for p in pf["positions"]:
        if p["symbol"] != symbol.upper() or not p["netQty"] or p["expired"]:
            continue
        q = md.quote(p["symbol"], p["expiry"], p["strike"], p["optType"]) or {}
        legs.append({"strike": p["strike"], "optType": p["optType"], "side": "BUY" if p["netQty"] > 0 else "SELL",
                     "qty": abs(p["netQty"]), "price": p["avgPaise"] / 100, "expiry": p["expiry"], "iv": q.get("iv")})
    ch = md.cached(symbol.upper(), None)
    if not legs or not ch:
        return {"legs": [], "payoff": None}
    return {"legs": legs, "payoff": analytics.payoff(legs, ch["spot"])}


# ── trader's indicator ───────────────────────────────────────────────────────

@app.get("/api/indicator")
def get_indicator(request: Request, symbol: str | None = None, expiry: str | None = None,
                  strike: int | None = None, optType: str = "CE"):
    """All of the trader's script inputs are accepted as query parameters (see indicator.DEFAULTS)."""
    settings = db.get_settings()
    symbol = (symbol or settings["symbol"]).upper()
    if optType not in ("CE", "PE"):
        raise HTTPException(400, "optType must be CE or PE")
    params = {}
    for k, default in indicator.DEFAULTS.items():
        raw = request.query_params.get(k)
        if raw is None or raw == "":
            continue
        try:
            if isinstance(default, bool):
                params[k] = raw.lower() in ("1", "true", "yes", "on")
            elif isinstance(default, int):
                params[k] = int(float(raw))
            elif isinstance(default, float) or default is None:
                params[k] = float(raw)
            else:
                params[k] = raw
        except ValueError:
            raise HTTPException(400, f"Invalid value for {k}")
    if params.get("tf", 5) not in (1, 3, 5, 15, 30) or params.get("mode", "Normalized") not in ("Raw", "Normalized", "Scaled")             or params.get("ivFormula", "trader") not in ("trader", "perSide")             or params.get("signalVersion", "filtered") not in ("filtered", "original"):
        raise HTTPException(400, "Invalid indicator parameters")
    for k in ("length", "adxLen", "pivotLen", "rsi2Len", "probRsiLen", "advRsiLen"):
        if k in params and not 2 <= params[k] <= 200:
            raise HTTPException(400, f"{k} must be between 2 and 200")
    chain = md.get_chain(symbol, expiry, settings)
    strike = strike or chain["atm"]
    try:
        res = indicator.run(md, settings, symbol, chain["expiry"], strike, optType, params, step=chain["step"])
    except Exception as e:
        raise HTTPException(502, f"Could not load intraday history: {e}")
    # The trader's strategy (BUY in, stop-loss / SELL out) replayed over these same bars
    from . import backtest
    lot = settings["lot_sizes"].get(symbol, 1)
    sl = float(params.get("slPoints", indicator.DEFAULTS["slPoints"]))
    tgt = float(params.get("targetPoints") or 0)
    hours = backtest.parse_hours(params.get("algoHours"))
    exit_time = str(params.get("exitTime") or "").strip()
    if exit_time and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", exit_time):
        raise HTTPException(400, "exitTime must be a time like 10:45")
    lots = int(params.get("algoLots") or 1)
    if not 1 <= lots <= 50:
        raise HTTPException(400, "algoLots must be between 1 and 50")
    exits = {"trail_start": float(params.get("trailStartPoints") or 0), "trail_gap": float(params.get("trailGapPoints") or 0),
             "partial": bool(params.get("partialBooking")), "exit_time": exit_time,
             "max_per_day": int(params.get("maxTradesPerDay") or 0), "lots": lots}
    for side in ("selected", "opposite"):
        r = res.get(side)
        if not r or not r.get("bars"):
            continue
        label = f"{symbol} {strike} {r.get('optType', '')}".strip()
        tr, ch = backtest.trades(r, lot, sl, settings["charges"], label, tgt, hours, **exits)
        # every hour, unfiltered, so the hourly table shows the hours you left out too
        tr_all, _ = backtest.trades(r, lot, sl, settings["charges"], label, tgt, None, **exits) if hours else (tr, ch)
        perf = reports.performance({"closed": tr}, settings["starting_capital_paise"], ch)
        perf["closed"] = perf.pop("tradeList")[::-1]
        perf["byHour"] = reports._by_hour(tr_all, settings["starting_capital_paise"])
        perf.update({"lot": lot, "lots": lots, "slPoints": sl, "targetPoints": tgt,
                     "hours": sorted(hours) if hours else None, "bars": len(r["bars"])})
        r["strategy"] = perf
    return res


# ── strategy builder ─────────────────────────────────────────────────────────

@app.post("/api/strategy/payoff")
def strategy_payoff(payload: dict = Body(...)):
    settings = db.get_settings()
    symbol = payload["symbol"].upper()
    lot = settings["lot_sizes"].get(symbol, 1)
    legs = []
    spot = None
    for l in payload.get("legs", []):
        chain = md.cached(symbol, l["expiry"]) or md.get_chain(symbol, l["expiry"], settings)
        spot = chain["spot"]
        q = md.quote(symbol, l["expiry"], int(l["strike"]), l["optType"]) or {}
        mid = ((q.get("bid") or 0) + (q.get("ask") or 0)) / 2 or q.get("ltp") or 0
        price = float(l["price"]) if l.get("price") not in (None, "") else (q.get("ask") if l["side"] == "BUY" else q.get("bid")) or mid
        legs.append({"strike": int(l["strike"]), "optType": l["optType"], "side": l["side"], "qty": int(l["lots"]) * lot,
                     "lots": int(l["lots"]), "price": round(price, 2), "expiry": l["expiry"], "iv": q.get("iv") or None,
                     "ltp": q.get("ltp")})
    if not legs:
        return {"legs": [], "payoff": None}
    return {"legs": legs, "payoff": analytics.payoff(legs, spot), "spot": spot, "lotSize": lot}


# ── risk & settings ──────────────────────────────────────────────────────────

@app.post("/api/risk/kill-switch")
def kill_switch(payload: dict = Body(...)):
    return engine.kill_switch(bool(payload.get("on")), payload.get("reason") or "Manual")


@app.get("/api/settings")
def get_settings():
    return {"settings": db.get_settings(), "symbols": SYMBOLS, "alertKinds": alerts.KINDS,
            "brokers": [{"id": "paper", "label": "Paper (simulated fills)", "enabled": True},
                        {"id": "dhan", "label": "Dhan (live, not enabled)", "enabled": False},
                        {"id": "angelone", "label": "Angel One (live, not enabled)", "enabled": False}]}


@app.put("/api/settings")
def put_settings(payload: dict = Body(...)):
    current = db.get_settings()
    if "data_source" in payload and payload["data_source"] == "replay" and current["data_source"] != "replay":
        raise OrderError("Start a demo replay from the Replay panel (it needs a recorded day).")
    if "data_source" in payload and payload["data_source"] not in ("auto", "nse", "sim", "angelone", "replay"):
        raise OrderError("data_source must be auto, nse, sim or angelone")
    if current["data_source"] == "replay" and payload.get("data_source", "replay") != "replay":
        _end_replay("Demo replay ended (data source changed)")
        current = db.get_settings()
    if "symbol" in payload and payload["symbol"] not in SYMBOLS:
        raise OrderError("Unknown symbol")
    if "broker" in payload and payload["broker"] != "paper":
        raise OrderError("Live brokers are not enabled in this build. Paper trading only.")
    if "risk" in payload:
        st = risk.day_state()
        changed = {k: v for k, v in payload["risk"].items() if current["risk"].get(k) != v}
        if changed and (st.get("kill") or risk.cooloff_active(st)):
            raise OrderError("Risk limits are locked while the kill switch or a cool-off is active. "
                             "Changing rules mid-tilt defeats their purpose.")
        for k in ("auto_square_off_time", "algo_exit_time"):
            v = changed.get(k)
            if v and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
                raise OrderError(f"risk.{k} must be a time like 09:45 or 15:15")
        for k, v in changed.items():
            if isinstance(current["risk"].get(k), (int, float)) and not isinstance(current["risk"].get(k), bool):
                if not isinstance(v, (int, float)) or v < 0:
                    raise OrderError(f"risk.{k} must be a non-negative number")
    if "starting_capital_paise" in payload and db.query_one("SELECT id FROM trades LIMIT 1"):
        raise OrderError("Starting capital can only be changed on a fresh paper account (reset it first).")
    before = current
    if "data_source" in payload and payload["data_source"] != current["data_source"]:
        working = db.query_one("SELECT COUNT(*) n FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING')")["n"]
        if working:
            raise OrderError(f"Cancel your {working} working order(s) before switching the data source; "
                             "they would otherwise fill against a different market.")
    after = db.save_settings(payload)
    if after["data_source"] != current["data_source"]:
        md.clear()
    diff = {k: {"from": before.get(k), "to": after.get(k)} for k in payload if before.get(k) != after.get(k)}
    audit.log("SETTINGS_CHANGED", diff)
    return {"settings": after}


# ── the trader steps in on the algo ─────────────────────────────────────────

@app.post("/api/algo/offers/{oid}")
def answer_offer(oid: str, payload: dict = Body(...)):
    try:
        res = alerts.resolve_offer(engine, oid, bool(payload.get("buy")))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"order": res and res["order"]}


@app.post("/api/algo/trade")
def algo_trade_action(payload: dict = Body(...)):
    return engine.algo_action(str(payload.get("key") or ""), str(payload.get("action") or ""))


# ── demo mode: replay a real recorded day ───────────────────────────────────

def _end_replay(why):
    """Close the replay's paper trades at the replayed prices, then go back to the real clock and data."""
    if md.replay.active:
        engine.cancel_all(why=why, actor="system")
        engine.square_off(why=why, actor="system")
        audit.log("REPLAY_STOP", {"day": md.replay.day_id, "at": md.replay.status().get("time")}, actor="user")
        md.replay.unload()
    if db.get_settings()["data_source"] == "replay":
        db.save_settings({"data_source": db.get_state("replay:prev_source") or "auto"})
    md.clear()


@app.get("/api/replay")
def replay_status():
    return {"days": replay.list_days(), "speeds": list(replay.SPEEDS), "status": md.replay.status()}


@app.post("/api/replay/record")
def replay_record(payload: dict = Body(default={})):
    symbol = (payload.get("symbol") or db.get_settings()["symbol"]).upper()
    if symbol not in SYMBOLS:
        raise HTTPException(400, "Unknown symbol")
    try:
        day = replay.record(md, symbol)
    except Exception as e:
        raise HTTPException(502, f"Could not record from NSE: {e}")
    audit.log("REPLAY_RECORDED", day, actor="user")
    return {"day": day, "days": replay.list_days()}


@app.post("/api/replay/start")
def replay_start(payload: dict = Body(...)):
    settings = db.get_settings()
    at = str(payload.get("at") or "09:15")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
        raise HTTPException(400, "Start time must look like 09:15")
    if settings["data_source"] != "replay":
        working = db.query_one("SELECT COUNT(*) n FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING')")["n"]
        open_pos = [p for p in engine.portfolio(settings)["positions"] if p["netQty"]]
        if working or open_pos:
            raise OrderError("Close your open positions and working orders first: they belong to the real market, "
                             "not to the replayed day.")
        db.set_state("replay:prev_source", settings["data_source"])
    else:
        _end_replay("Demo replay restarted")
        db.set_state("replay:prev_source", db.get_state("replay:prev_source") or "auto")
    try:
        md.replay.load(str(payload.get("day") or ""), int(payload.get("speed") or 30), at)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.save_settings({"data_source": "replay", "symbol": md.replay.data["symbol"]})
    md.clear()
    audit.log("REPLAY_START", {"day": md.replay.day_id, "speed": md.replay.speed, "at": at}, actor="user")
    return {"status": md.replay.status()}


@app.post("/api/replay/control")
def replay_control(payload: dict = Body(...)):
    at = payload.get("at")
    if at and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(at)):
        raise HTTPException(400, "Time must look like 10:30")
    if at and md.replay.active and str(at) < md.replay.status()["time"][:5]:
        raise HTTPException(400, "A replay only moves forward; use Restart to go back.")
    try:
        md.replay.control(speed=int(payload["speed"]) if payload.get("speed") else None,
                          paused=payload.get("paused"), at=at)
    except ValueError as e:
        raise HTTPException(400, str(e))
    md.clear()
    return {"status": md.replay.status()}


@app.post("/api/replay/stop")
def replay_stop():
    _end_replay("Demo replay ended")
    return {"status": md.replay.status()}


@app.post("/api/paper/reset")
def paper_reset(payload: dict = Body(...)):
    if payload.get("confirm") != "RESET":
        raise OrderError("Type RESET to confirm")
    engine.reset_paper()
    return {"ok": True}


# ── alerts ───────────────────────────────────────────────────────────────────

@app.get("/api/alerts")
def list_alerts():
    from . import notifier
    return {"alerts": alerts.list_all(), "events": alerts.recent_events(100), "kinds": alerts.KINDS,
            "indicatorSignals": alerts.INDICATOR_SIGNALS, "defaultIndicatorSignals": alerts.DEFAULT_INDICATOR_SIGNALS,
            "telegram": notifier.configured()}


@app.post("/api/alerts")
def create_alert(payload: dict = Body(...)):
    aid = alerts.create(payload["kind"], payload.get("params") or {}, payload.get("label"))
    audit.log("ALERT_CREATED", {"id": aid, **payload})
    return {"id": aid}


@app.put("/api/alerts/{aid}")
def toggle_alert(aid: int, payload: dict = Body(...)):
    db.execute("UPDATE alerts SET active=?, armed=1 WHERE id=?", (1 if payload.get("active") else 0, aid))
    return {"ok": True}


@app.delete("/api/alerts/{aid}")
def delete_alert(aid: int):
    db.execute("DELETE FROM alerts WHERE id=?", (aid,))
    audit.log("ALERT_DELETED", {"id": aid})
    return {"ok": True}


# ── journal ──────────────────────────────────────────────────────────────────

@app.get("/api/journal")
def list_journal():
    return {"entries": db.query("SELECT * FROM journal ORDER BY id DESC LIMIT 500")}


@app.post("/api/journal")
def add_journal(payload: dict = Body(...)):
    if not (payload.get("reason") or payload.get("lessons")):
        raise OrderError("Write at least a reason or a lesson")
    jid = db.execute("INSERT INTO journal(ts,order_id,instrument,setup,reason,emotion,rating,lessons,tags) VALUES(?,?,?,?,?,?,?,?,?)",
                     (db.ts(), payload.get("orderId"), payload.get("instrument"), payload.get("setup"),
                      payload.get("reason"), payload.get("emotion"), payload.get("rating"), payload.get("lessons"),
                      payload.get("tags")))
    return {"id": jid}


@app.put("/api/journal/{jid}")
def update_journal(jid: int, payload: dict = Body(...)):
    allowed = ("setup", "reason", "emotion", "rating", "lessons", "tags")
    sets = {k: payload[k] for k in allowed if k in payload}
    if sets:
        db.execute(f"UPDATE journal SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), jid))
    return {"ok": True}


# ── reports & audit ──────────────────────────────────────────────────────────

@app.get("/api/reports/performance")
def performance(start: str | None = None, end: str | None = None):
    for v in (start, end):
        if v and not (len(v) == 10 and v[4] == "-" and v[7] == "-"):
            raise HTTPException(400, "Dates must be YYYY-MM-DD")
    pf = engine.portfolio()
    charges = {r["d"]: r["c"] for r in db.query(
        "SELECT substr(ts,1,10) AS d, SUM(charges_paise) AS c FROM trades GROUP BY d")}
    out = reports.performance(pf, db.get_settings()["starting_capital_paise"], charges, start, end)
    out["closed"] = out.pop("tradeList")[-300:][::-1]
    return {**out, "account": pf["account"]}


@app.get("/api/reports/trades.csv", response_class=PlainTextResponse)
def trades_csv():
    rows = db.query("SELECT t.*, o.strategy, o.note, o.role FROM trades t JOIN orders o ON o.id=t.order_id ORDER BY t.id")
    for r in rows:
        r["price"] = r["price_paise"] / 100
        r["charges"] = r["charges_paise"] / 100
    cols = ["id", "ts", "order_id", "symbol", "expiry", "strike", "opt_type", "side", "qty", "price", "charges",
            "product", "role", "strategy", "note"]
    return PlainTextResponse(reports.to_csv(rows, cols), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=trades.csv"})


@app.get("/api/audit")
def get_audit(limit: int = 300, action: str | None = None):
    return {"entries": audit.recent(min(limit, 2000), action)}


@app.get("/api/audit/verify")
def verify_audit():
    return audit.verify()


@app.get("/api/angelone/status")
def angel_status():
    return md.angel.status()


@app.post("/api/angelone/test")
def angel_test():
    """Log in and read NIFTY spot + one option quote: proves the credentials and data access."""
    a = md.angel
    if not a.configured():
        raise HTTPException(400, "Missing environment variables: " + ", ".join(a.missing()))
    t0 = time.time()
    try:
        a.login()
        a.load_instruments()
        spot = a.spot("NIFTY")
        exp = a.expiries["NIFTY"][0]
        atm = min(a.strikes("NIFTY", exp), key=lambda k: abs(k - spot))
        tok = a.token_for("NIFTY", exp, atm, "CE")
        q = a.quotes("NFO", [tok]).get(tok) or {}
        bars = a.candles("NFO", tok, 5)
    except Exception as e:
        raise HTTPException(502, f"Angel One test failed: {e}")
    audit.log("ANGEL_TEST_OK", {"spot": spot})
    return {"ok": True, "spot": spot, "expiry": exp, "atm": atm, "atmCallLtp": q.get("ltp"),
            "atmCallVolume": q.get("tradeVolume"), "candlesToday": len(bars), "seconds": round(time.time() - t0, 2)}


@app.get("/api/health")
def health():
    return {"ok": True, "time": db.ts()}


# ── frontend (built React app) ───────────────────────────────────────────────

# Windows registries often map .js to text/plain, which browsers refuse for modules.
import mimetypes  # noqa: E402
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")

if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="ui")
else:
    @app.get("/")
    def no_ui():
        return PlainTextResponse("Frontend not built. Run:  cd frontend && npm install && npm run build")
