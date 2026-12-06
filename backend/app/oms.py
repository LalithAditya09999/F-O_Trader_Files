"""
Order Management System: validation → risk → broker → fills → follow-ups
(bracket stop-loss / target, OCO cancels, cool-off, kill switch, auto square-off).
"""

import logging
import uuid
from datetime import timedelta

from . import audit, db, portfolio, risk, alerts
from .brokers.base import BrokerAck
from .brokers.live_stub import AngelOneBroker, DhanBroker
from .brokers.paper import PaperBroker

log = logging.getLogger("oms")

ORDER_TYPES = ("MARKET", "LIMIT", "SL", "SL-M")
PRODUCTS = ("NRML", "MIS")
WORKING = ("OPEN", "TRIGGER_PENDING")


class OrderError(ValueError):
    pass


def _paise(v):
    if v is None or v == "":
        return None
    return int(round(float(v) * 100))


def normalise(p: dict, role="ENTRY") -> dict:
    """Turn an API payload (prices in ₹) into an internal request (prices in paise)."""
    try:
        req = {
            "symbol": str(p["symbol"]).upper(),
            "expiry": str(p["expiry"]),
            "strike": int(float(p["strike"])),
            "opt_type": str(p["optType"]).upper(),
            "side": str(p["side"]).upper(),
            "qty": int(p["qty"]),
            "order_type": str(p.get("orderType", "MARKET")).upper(),
            "product": str(p.get("product", "NRML")).upper(),
            "limit_paise": _paise(p.get("limitPrice")),
            "trigger_paise": _paise(p.get("triggerPrice")),
            "stop_loss_paise": _paise(p.get("stopLoss")),
            "target_paise": _paise(p.get("target")),
            "note": (p.get("note") or "").strip()[:500],
            "strategy": (p.get("strategy") or "").strip()[:80] or None,
            "client_order_id": (p.get("clientOrderId") or "").strip()[:64] or None,
            "confirm_duplicate": bool(p.get("confirmDuplicate")),
            "basket_hedged": False,
            "role": role,
        }
    except (KeyError, TypeError, ValueError) as e:
        raise OrderError(f"Invalid order: {e}")
    if req["opt_type"] not in ("CE", "PE"):
        raise OrderError("optType must be CE or PE")
    if req["side"] not in ("BUY", "SELL"):
        raise OrderError("side must be BUY or SELL")
    if req["order_type"] not in ORDER_TYPES:
        raise OrderError(f"orderType must be one of {ORDER_TYPES}")
    if req["product"] not in PRODUCTS:
        raise OrderError(f"product must be one of {PRODUCTS}")
    ot = req["order_type"]
    if ot in ("LIMIT", "SL") and not req["limit_paise"]:
        raise OrderError(f"{ot} order needs a limit price")
    if ot in ("SL", "SL-M") and not req["trigger_paise"]:
        raise OrderError(f"{ot} order needs a trigger price")
    if ot == "SL":
        if req["side"] == "SELL" and req["limit_paise"] > req["trigger_paise"]:
            raise OrderError("SELL stop-limit: limit price must be at or below the trigger")
        if req["side"] == "BUY" and req["limit_paise"] < req["trigger_paise"]:
            raise OrderError("BUY stop-limit: limit price must be at or above the trigger")
    if ot == "MARKET":
        req["limit_paise"] = None
    if ot in ("MARKET", "LIMIT"):
        req["trigger_paise"] = None
    for k in ("limit_paise", "trigger_paise", "stop_loss_paise", "target_paise"):
        if req[k] is not None and req[k] <= 0:
            raise OrderError("Prices must be positive")
    return req


class Engine:
    def __init__(self, md):
        self.md = md
        self.paper = PaperBroker()
        self.brokers = {"paper": self.paper, "dhan": DhanBroker(), "angelone": AngelOneBroker()}

    # ── helpers ──────────────────────────────────────────────────────────────
    def settings(self):
        return db.get_settings()

    def broker(self, settings=None):
        s = settings or self.settings()
        b = self.brokers.get(s.get("broker", "paper"), self.paper)
        if b is self.paper:
            self.paper.configure(s["tick_size_paise"], s["paper"]["slippage_ticks"])
        return b

    def _chain_and_quote(self, req, settings):
        chain = self.md.cached(req["symbol"], req["expiry"])
        if not chain:
            chain = self.md.get_chain(req["symbol"], req["expiry"], settings)
        q = self.md.quote(req["symbol"], req["expiry"], req["strike"], req["opt_type"])
        return chain, q

    def portfolio(self, settings=None):
        return portfolio.build(self.md, settings or self.settings())

    @staticmethod
    def get_order(oid):
        return db.query_one("SELECT * FROM orders WHERE id=?", (oid,))

    # ── place ────────────────────────────────────────────────────────────────
    def place(self, payload: dict, role="ENTRY", system=False, oco_group=None, parent_id=None, req=None):
        req = req or normalise(payload, role)
        settings = self.settings()
        with db.ENGINE_LOCK:
            if req["client_order_id"]:
                existing = db.query_one("SELECT * FROM orders WHERE client_order_id=?", (req["client_order_id"],))
                if existing:
                    return {"order": existing, "blocks": [], "warnings": ["Duplicate request ignored (same clientOrderId)."],
                            "idempotent": True}

            chain, quote = self._chain_and_quote(req, settings)
            pf = self.portfolio(settings)

            # bracket sanity: stop-loss and target on the right sides of the price
            ref = req["limit_paise"] or int(round(((quote or {}).get("ltp") or 0) * 100))
            if req["stop_loss_paise"] and ref:
                bad = req["stop_loss_paise"] >= ref if req["side"] == "BUY" else req["stop_loss_paise"] <= ref
                if bad:
                    raise OrderError("Stop-loss must be below the entry price for a BUY (above for a SELL).")
            if req["target_paise"] and ref:
                bad = req["target_paise"] <= ref if req["side"] == "BUY" else req["target_paise"] >= ref
                if bad:
                    raise OrderError("Target must be above the entry price for a BUY (below for a SELL).")

            result = risk.check(req, quote, pf, settings, chain, system=system)
            broker = self.broker(settings)
            if broker.is_live and not system:
                result["warnings"].append(f"LIVE order via {broker.name}.")

            if result["blocks"]:
                order = self._insert(req, "REJECTED", settings, broker, role, oco_group, parent_id,
                                     reason=" | ".join(result["blocks"]))
                audit.log("ORDER_REJECTED_RISK", {"order": order["id"], "blocks": result["blocks"], "req": _public(req)},
                          actor="system" if system else "user")
                if role in ("SL", "TARGET", "SQUAREOFF"):
                    alerts.event("crit", f"{role} order for {_label(order)} was rejected: "
                                         f"{order['reject_reason']}. Check this position now.")
                return {"order": order, **result}

            # freeze-quantity slicing: exchange caps one order's size
            freeze = settings["freeze_qty"].get(req["symbol"])
            lot = settings["lot_sizes"].get(req["symbol"], 1)
            sizes = [req["qty"]]
            if freeze and req["qty"] > freeze:
                per = (freeze // lot) * lot
                sizes = [per] * (req["qty"] // per) + ([req["qty"] % per] if req["qty"] % per else [])

            main = None
            for i, size in enumerate(sizes):
                part = dict(req, qty=size, client_order_id=req["client_order_id"] if i == 0 else None)
                o = self._insert(part, "PENDING", settings, broker, role, oco_group,
                                 parent_id if i == 0 else (parent_id or main["id"]))
                if i == 0:
                    main = o
                audit.log("ORDER_PLACED", {"order": o["id"], "req": _public(part), "slice": f"{i+1}/{len(sizes)}",
                                           "warnings": result["warnings"]}, actor="system" if system else "user")
                ack = broker.place(o, quote)
                self._apply(o, ack, settings)
            if len(sizes) > 1:
                result["warnings"].append(f"Order sliced into {len(sizes)} parts (freeze limit {freeze}).")
            return {"order": self.get_order(main["id"]), **result}

    def _insert(self, req, status, settings, broker, role, oco_group, parent_id, reason=None):
        oid = "O" + uuid.uuid4().hex[:11].upper()
        t = db.ts()
        db.execute(
            """INSERT INTO orders(id,client_order_id,parent_id,oco_group,role,symbol,expiry,strike,opt_type,side,qty,
               filled_qty,order_type,product,limit_paise,trigger_paise,status,reject_reason,stop_loss_paise,target_paise,
               strategy,tag,note,broker,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (oid, req.get("client_order_id"), parent_id, oco_group, role, req["symbol"], req["expiry"], req["strike"],
             req["opt_type"], req["side"], req["qty"], req["order_type"], req["product"], req.get("limit_paise"),
             req.get("trigger_paise"), status, reason, req.get("stop_loss_paise"), req.get("target_paise"),
             req.get("strategy"), settings.get("algo_tag"), req.get("note"), broker.name, t, t),
        )
        return self.get_order(oid)

    # ── fills & follow-ups ───────────────────────────────────────────────────
    def _apply(self, order, ack: BrokerAck, settings):
        if ack is None:
            return
        oid = order["id"]
        if ack.status == "REJECTED":
            db.execute("UPDATE orders SET status='REJECTED', reject_reason=?, updated_at=? WHERE id=?",
                       (ack.reason, db.ts(), oid))
            audit.log("ORDER_REJECTED_BROKER", {"order": oid, "reason": ack.reason}, actor="broker")
            if order["role"] == "SL":
                alerts.event("crit", f"Stop-loss for {_label(order)} was rejected: {ack.reason}. Position is unprotected.")
            return

        filled = order["filled_qty"]
        avg = order["avg_paise"] or 0
        with db.transaction():
            for f in ack.fills:
                if f.qty <= 0:
                    continue
                ch = portfolio.charges_for(order["side"], f.qty, f.price_paise, filled == 0, settings["charges"])
                db.execute(
                    "INSERT INTO trades(order_id,symbol,expiry,strike,opt_type,side,qty,price_paise,charges_paise,product,ts) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (oid, order["symbol"], order["expiry"], order["strike"], order["opt_type"], order["side"],
                     f.qty, f.price_paise, ch, order["product"], db.ts()),
                )
                avg = (avg * filled + f.price_paise * f.qty) // (filled + f.qty)
                filled += f.qty
            status = "FILLED" if filled >= order["qty"] else ack.status
            db.execute("UPDATE orders SET status=?, filled_qty=?, avg_paise=?, updated_at=? WHERE id=?",
                       (status, filled, avg or None, db.ts(), oid))

        if ack.fills:
            audit.log("ORDER_FILLED" if status == "FILLED" else "ORDER_PARTIAL",
                      {"order": oid, "filledQty": filled, "avgPaise": avg}, actor="broker")
        if status == "FILLED":
            self._after_fill(self.get_order(oid), settings)

    def _after_fill(self, order, settings):
        # OCO: one bracket leg filled → cancel its sibling
        if order["oco_group"] and order["role"] in ("SL", "TARGET"):
            for sib in db.query("SELECT * FROM orders WHERE oco_group=? AND id!=? AND status IN ('OPEN','TRIGGER_PENDING')",
                                (order["oco_group"], order["id"])):
                self._cancel_row(sib, "OCO: sibling leg filled", actor="system")

        if order["role"] == "TARGET":
            alerts.event("warn", f"PROFIT BOOKED: sold {_label(order)} at ₹{order['avg_paise'] / 100:.2f} (target hit).")

        # A stop-loss leg filled: tell the trader straight away
        if order["role"] == "SL":
            parent = self.get_order(order["oco_group"]) if order["oco_group"] else None
            pts = ""
            if parent and parent["avg_paise"]:
                d = (order["avg_paise"] - parent["avg_paise"]) / 100 * (1 if parent["side"] == "BUY" else -1)
                loss = d * order["filled_qty"]
                pts = f" ({d:+.2f} points, {'-' if loss < 0 else '+'}₹{abs(loss):,.0f})"
            alerts.event("crit", f"STOP-LOSS HIT: exited {_label(order)} at ₹{order['avg_paise'] / 100:.2f}{pts}.")

        # Automatic stop-loss: a BUY entry with no stop of its own gets one N points under its fill
        sl_pts = float(settings["risk"].get("auto_stop_loss_points") or 0)
        if (order["role"] == "ENTRY" and order["side"] == "BUY" and not order["stop_loss_paise"]
                and sl_pts > 0 and order["avg_paise"]):
            stop = int(round((order["avg_paise"] - sl_pts * 100) / 5) * 5)     # 0.05 tick
            if stop > 0:
                db.execute("UPDATE orders SET stop_loss_paise=? WHERE id=?", (stop, order["id"]))
                order = {**order, "stop_loss_paise": stop}
                alerts.event("info", f"Stop-loss set for {_label(order)}: exit if it falls to ₹{stop / 100:.2f} "
                                     f"({sl_pts:g} points under the ₹{order['avg_paise'] / 100:.2f} buy).")

        # Algo buys: book profit N points over the fill
        # (with partial booking on 2+ lots, manage_algo books half instead of a full-size target order)
        tgt_pts = float(settings["risk"].get("algo_target_points") or 0)
        lot = settings["lot_sizes"].get(order["symbol"], 1)
        partial = settings["risk"].get("algo_partial_booking") and order["filled_qty"] >= 2 * lot
        if (order["role"] == "ENTRY" and order["side"] == "BUY" and order.get("strategy") == "DRB algo"
                and not order["target_paise"] and tgt_pts > 0 and order["avg_paise"] and not partial):
            tgt = int(round((order["avg_paise"] + tgt_pts * 100) / 5) * 5)
            db.execute("UPDATE orders SET target_paise=? WHERE id=?", (tgt, order["id"]))
            order = {**order, "target_paise": tgt}
            alerts.event("info", f"Profit target set for {_label(order)}: book at ₹{tgt / 100:.2f} ({tgt_pts:g} points over the buy).")

        # Bracket: an entry carrying stop-loss / target spawns the protective legs
        if order["role"] == "ENTRY" and (order["stop_loss_paise"] or order["target_paise"]):
            exit_side = "SELL" if order["side"] == "BUY" else "BUY"
            base = {"symbol": order["symbol"], "expiry": order["expiry"], "strike": order["strike"],
                    "optType": order["opt_type"], "side": exit_side, "qty": order["filled_qty"],
                    "product": order["product"], "strategy": order["strategy"], "note": f"Bracket of {order['id']}"}
            if order["stop_loss_paise"]:
                self.place({**base, "orderType": "SL-M", "triggerPrice": order["stop_loss_paise"] / 100},
                           role="SL", system=True, oco_group=order["id"])
            if order["target_paise"]:
                self.place({**base, "orderType": "LIMIT", "limitPrice": order["target_paise"] / 100},
                           role="TARGET", system=True, oco_group=order["id"])

    # ── modify / cancel ──────────────────────────────────────────────────────
    def modify(self, oid, payload):
        settings = self.settings()
        with db.ENGINE_LOCK:
            o = self.get_order(oid)
            if not o:
                raise OrderError("Order not found")
            if o["status"] not in WORKING:
                raise OrderError(f"Only working orders can be modified (this one is {o['status']})")
            lim = _paise(payload.get("limitPrice")) if "limitPrice" in payload else o["limit_paise"]
            trg = _paise(payload.get("triggerPrice")) if "triggerPrice" in payload else o["trigger_paise"]
            qty = int(payload.get("qty", o["qty"]))
            lot = settings["lot_sizes"].get(o["symbol"], 1)
            if qty < o["filled_qty"] or qty % lot or qty <= 0:
                raise OrderError(f"Quantity must be a multiple of {lot} and not below the filled quantity")
            if qty > o["qty"] and o["role"] == "ENTRY":
                raise OrderError("Increase size by placing a new order so risk checks run on the extra quantity")
            q = self.md.quote(o["symbol"], o["expiry"], o["strike"], o["opt_type"])
            ltp = int(round((q or {}).get("ltp", 0) * 100))
            band = settings["risk"]["price_band_pct"] / 100
            for v in (lim, trg):
                if v is not None and ltp and not (min(ltp * (1 - band), ltp - 500) <= v <= max(ltp * (1 + band), ltp + 500)):
                    raise OrderError("New price is outside the fat-finger band around LTP")
                if v is not None and v % settings["tick_size_paise"]:
                    raise OrderError("Price must be a multiple of the tick size")
            db.execute("UPDATE orders SET limit_paise=?, trigger_paise=?, qty=?, updated_at=? WHERE id=?",
                       (lim, trg, qty, db.ts(), oid))
            audit.log("ORDER_MODIFIED", {"order": oid, "from": {"limit": o["limit_paise"], "trigger": o["trigger_paise"], "qty": o["qty"]},
                                         "to": {"limit": lim, "trigger": trg, "qty": qty}})
            o = self.get_order(oid)
            self._apply(o, self.broker(settings).modify(o, q), settings)
            return self.get_order(oid)

    def _cancel_row(self, o, why, actor="user"):
        if o["status"] not in WORKING and o["status"] != "PENDING":
            return False
        self.broker().cancel(o)
        db.execute("UPDATE orders SET status='CANCELLED', reject_reason=?, updated_at=? WHERE id=?", (why, db.ts(), o["id"]))
        audit.log("ORDER_CANCELLED", {"order": o["id"], "why": why}, actor=actor)
        return True

    def cancel(self, oid, why="Cancelled by user"):
        with db.ENGINE_LOCK:
            o = self.get_order(oid)
            if not o:
                raise OrderError("Order not found")
            if not self._cancel_row(o, why):
                raise OrderError(f"Order is already {o['status']}")
            return self.get_order(oid)

    def cancel_all(self, why="Cancel all", actor="user", symbol=None):
        with db.ENGINE_LOCK:
            n = 0
            for o in db.query("SELECT * FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING')"):
                if symbol and o["symbol"] != symbol:
                    continue
                n += self._cancel_row(o, why, actor)
            return n

    def square_off(self, key=None, why="Square-off by user", actor="user", product=None):
        """Close all positions (or one, by position key) at market."""
        settings = self.settings()
        results = []
        with db.ENGINE_LOCK:
            pf = self.portfolio(settings)
            targets = [p for p in pf["positions"] if p["netQty"] != 0 and (key is None or p["key"] == key)
                       and (product is None or p["product"] == product)]
            # close shorts first, so no short is left naked after its hedge is sold
            targets.sort(key=lambda p: 0 if p["netQty"] < 0 else 1)
            for p in targets:
                for o in db.query("SELECT * FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING') AND symbol=? AND expiry=? "
                                  "AND strike=? AND opt_type=? AND product=?",
                                  (p["symbol"], p["expiry"], p["strike"], p["optType"], p["product"])):
                    self._cancel_row(o, why + " (pre-square-off)", actor)
                res = self.place({"symbol": p["symbol"], "expiry": p["expiry"], "strike": p["strike"],
                                  "optType": p["optType"], "side": "SELL" if p["netQty"] > 0 else "BUY",
                                  "qty": abs(p["netQty"]), "orderType": "MARKET", "product": p["product"],
                                  "note": why}, role="SQUAREOFF", system=True)
                results.append({"instrument": p["instrument"], "status": res["order"]["status"],
                                "reason": res["order"].get("reject_reason")})
            audit.log("SQUARE_OFF", {"why": why, "results": results}, actor=actor)
        return results

    # ── baskets (multi-leg strategies) ──────────────────────────────────────
    def place_basket(self, legs: list, strategy: str, note: str):
        if not legs:
            raise OrderError("Basket is empty")
        if len(legs) > 8:
            raise OrderError("A basket can have at most 8 legs")
        settings = self.settings()
        reqs = [normalise({**l, "strategy": strategy, "note": note, "confirmDuplicate": True}) for l in legs]
        # hedges first: buys before sells, so shorts are covered when they hit the market
        reqs.sort(key=lambda r: 0 if r["side"] == "BUY" else 1)
        buys = {}
        for r in reqs:
            if r["side"] == "BUY":
                k = (r["symbol"], r["expiry"], r["opt_type"])
                buys[k] = buys.get(k, 0) + r["qty"]
        for r in reqs:
            if r["side"] == "SELL":
                k = (r["symbol"], r["expiry"], r["opt_type"])
                if buys.get(k, 0) >= r["qty"]:
                    r["basket_hedged"] = True
                    buys[k] -= r["qty"]

        with db.ENGINE_LOCK:
            pf = self.portfolio(settings)
            # all-or-nothing pre-check
            problems = []
            total_lots = {}
            for r in reqs:
                chain, q = self._chain_and_quote(r, settings)
                res = risk.check(r, q, pf, settings, chain)
                for b in res["blocks"]:
                    problems.append(f"{_label_req(r)}: {b}")
                lot = settings["lot_sizes"].get(r["symbol"], 1)
                if not res["reducing"]:
                    total_lots[r["symbol"]] = total_lots.get(r["symbol"], 0) + r["qty"] // lot
            for sym, lots in total_lots.items():
                open_lots = portfolio.net_open_lots(pf, sym, settings["lot_sizes"].get(sym, 1))
                if open_lots + lots > settings["risk"]["max_open_lots_per_symbol"]:
                    problems.append(f"Basket would take {sym} to {open_lots + lots} open lots "
                                    f"(max {settings['risk']['max_open_lots_per_symbol']}).")
            if problems:
                audit.log("BASKET_REJECTED", {"strategy": strategy, "problems": problems})
                return {"placed": [], "blocks": problems, "warnings": []}

            placed, warns = [], []
            for r in reqs:
                res = self.place({}, req=r)
                placed.append(res["order"])
                warns += res["warnings"]
                if res["order"]["status"] == "REJECTED":
                    warns.append(f"Leg {_label_req(r)} rejected after earlier legs were sent: "
                                 f"{res['order']['reject_reason']}. Review open positions.")
                    break
            audit.log("BASKET_PLACED", {"strategy": strategy, "orders": [o["id"] for o in placed]})
            return {"placed": placed, "blocks": [], "warnings": sorted(set(warns))}

    # ── kill switch ──────────────────────────────────────────────────────────
    def kill_switch(self, on: bool, reason="Manual", actor="user"):
        with db.ENGINE_LOCK:
            st = risk.day_state()
            if on:
                risk.set_day_state(kill=True, killReason=reason)
                audit.log("KILL_SWITCH_ON", {"reason": reason}, actor=actor)
                cancelled = self.cancel_all("Kill switch", actor)
                results = self.square_off(why="Kill switch: " + reason, actor=actor)
                alerts.event("crit", f"KILL SWITCH ON: {reason}. {cancelled} orders cancelled, {len(results)} positions squared off.")
                return {"kill": True, "cancelled": cancelled, "squaredOff": results}
            if (st.get("killReason") or "").startswith("Max daily loss"):
                raise OrderError("The kill switch was tripped by the daily loss limit and stays on until tomorrow.")
            risk.set_day_state(kill=False, killReason=None)
            audit.log("KILL_SWITCH_OFF", {}, actor=actor)
            return {"kill": False}

    # ── background loop (called every ~2 s) ─────────────────────────────────
    def on_tick(self):
        settings = self.settings()
        with db.ENGINE_LOCK:
            broker = self.broker(settings)
            for o in db.query("SELECT * FROM orders WHERE status IN ('OPEN','TRIGGER_PENDING') ORDER BY created_at"):
                o = self.get_order(o["id"])   # may have been cancelled by an OCO sibling this pass
                if o["status"] not in WORKING:
                    continue
                q = self.md.quote(o["symbol"], o["expiry"], o["strike"], o["opt_type"])
                ack = broker.on_market(o, q)
                if ack is None:
                    continue
                if ack.status == "OPEN" and o["status"] == "TRIGGER_PENDING" and not ack.fills:
                    db.execute("UPDATE orders SET status='OPEN', updated_at=? WHERE id=?", (db.ts(), o["id"]))
                    audit.log("ORDER_TRIGGERED", {"order": o["id"]}, actor="broker")
                    continue
                self._apply(o, ack, settings)

            pf = self.portfolio(settings)
            acct = pf["account"]
            r = settings["risk"]
            st = risk.day_state()

            # daily loss limit → kill switch
            if r["auto_kill_on_max_loss"] and not st.get("kill") and acct["dayPnlPaise"] <= -r["max_daily_loss_paise"]:
                self.kill_switch(True, f"Max daily loss ₹{r['max_daily_loss_paise']/100:,.0f} hit "
                                       f"(day P&L ₹{acct['dayPnlPaise']/100:,.0f})", actor="system")

            # losing streak → cool-off
            closed_today = len([c for c in pf["closed"] if c["ts"][:10] == db.today_ist()])
            if r["loss_streak_cooloff"] and acct["lossStreak"] >= r["loss_streak_cooloff"] \
                    and st.get("cooloffAtClosed") != closed_today:
                until = db.now_ist() + timedelta(minutes=r["cooloff_minutes"])
                risk.set_day_state(cooloffUntil=until.isoformat(), cooloffAtClosed=closed_today)
                audit.log("COOLOFF_STARTED", {"streak": acct["lossStreak"], "until": until.isoformat()}, actor="system")
                alerts.event("warn", f"{acct['lossStreak']} losses in a row: new trades paused for "
                                     f"{r['cooloff_minutes']} minutes. Step away, review the journal.")

            # intraday (MIS) auto square-off
            sq = r.get("auto_square_off_time")
            if sq and self.md.active_source in ("NSE", "ANGEL"):
                now = db.now_ist()
                hh, mm = map(int, sq.split(":"))
                if (now.hour, now.minute) >= (hh, mm) and st.get("misSquaredOff") != db.today_ist():
                    if any(p["netQty"] and p["product"] == "MIS" for p in pf["positions"]):
                        self.square_off(why=f"Auto square-off of MIS at {sq}", actor="system", product="MIS")
                    risk.set_day_state(misSquaredOff=db.today_ist())

            # restart recovery (all long positions on the first pass) + algo exits (every pass)
            self.ensure_stops(settings, only_algo=self._recovered)
            self._recovered = True
            self.manage_algo(settings)

            alerts.evaluate(self.md, settings, pf, engine=self)

    # ── algo exits and recovery ──────────────────────────────────────────────
    _recovered = False

    @staticmethod
    def _algo_entry(p):
        """The algo's filled BUY behind an open position, or None when the latest buy was a manual one."""
        o = db.query_one(
            "SELECT * FROM orders WHERE role='ENTRY' AND side='BUY' AND status='FILLED' "
            "AND symbol=? AND expiry=? AND strike=? AND opt_type=? AND product=? ORDER BY created_at DESC LIMIT 1",
            (p["symbol"], p["expiry"], p["strike"], p["optType"], p["product"]))
        return o if o and o["strategy"] == "DRB algo" else None

    @staticmethod
    def taken_over(p):
        """True when the trader took control of this algo trade (the algo then leaves its exits alone)."""
        e = Engine._algo_entry(p)
        return bool(e and db.get_state(f"algo:manual:{e['id']}"))

    @staticmethod
    def _legs(p):
        return db.query(
            "SELECT * FROM orders WHERE role IN ('SL','TARGET') AND side='SELL' AND status IN ('OPEN','TRIGGER_PENDING') "
            "AND symbol=? AND expiry=? AND strike=? AND opt_type=? AND product=? ORDER BY created_at",
            (p["symbol"], p["expiry"], p["strike"], p["optType"], p["product"]))

    def algo_trades(self, settings):
        """The algo's open trades with their stop and target, for the trader's control panel."""
        out = []
        for p in self.portfolio(settings)["positions"]:
            if p["netQty"] <= 0:
                continue
            e = self._algo_entry(p)
            if not e:
                continue
            legs = self._legs(p)
            stops = [o["trigger_paise"] for o in legs if o["role"] == "SL"]
            tgts = [o["limit_paise"] for o in legs if o["role"] == "TARGET"]
            lot = settings["lot_sizes"].get(p["symbol"], 1)
            out.append({"key": p["key"], "instrument": p["instrument"], "qty": p["netQty"], "lots": p["netQty"] // lot,
                        "avgPaise": p["avgPaise"], "ltpPaise": p["ltpPaise"],
                        "points": round((p["ltpPaise"] - p["avgPaise"]) / 100, 2),
                        "pnlPaise": (p["ltpPaise"] - p["avgPaise"]) * p["netQty"],
                        "stopPaise": max(stops) if stops else None, "targetPaise": min(tgts) if tgts else None,
                        "manual": bool(db.get_state(f"algo:manual:{e['id']}")),
                        "halfDone": bool(db.get_state(f"algo:half:{e['id']}"))})
        return out

    def algo_action(self, key, action):
        """The trader steps in on an algo trade: book, book half, stop to the buy price, or take over."""
        settings = self.settings()
        p = next((x for x in self.portfolio(settings)["positions"] if x["key"] == key and x["netQty"] > 0), None)
        if not p:
            raise OrderError("That trade is no longer open.")
        e = self._algo_entry(p)
        if not e:
            raise OrderError("This is not an algo trade.")
        tick = settings["tick_size_paise"]
        lot = settings["lot_sizes"].get(p["symbol"], 1)
        name = p["instrument"]
        gain = lambda: f"{(p['ltpPaise'] - p['avgPaise']) / 100:+.2f} points"
        if action == "book":
            res = self.square_off(key, why="Trader booked the algo trade", actor="user")
            msg = f"You booked {name} at about ₹{p['ltpPaise'] / 100:.2f} ({gain()})."
        elif action == "half":
            if p["netQty"] < 2 * lot:
                raise OrderError("Book half needs 2 or more lots.")
            half = (p["netQty"] // lot // 2) * lot
            rest = p["netQty"] - half
            with db.ENGINE_LOCK:
                legs = self._legs(p)
                for o in legs:                 # resize the exits first, so nothing can sell more than is held
                    self._cancel_row(o, "Resized after the trader booked half", actor="user")
                res = self.place({"symbol": p["symbol"], "expiry": p["expiry"], "strike": p["strike"], "optType": p["optType"],
                                  "side": "SELL", "qty": half, "orderType": "MARKET", "product": p["product"],
                                  "strategy": "DRB algo", "note": "Trader booked half of the algo trade"},
                                 role="SQUAREOFF", system=True)
                stops = [o["trigger_paise"] for o in legs if o["role"] == "SL"]
                if stops:
                    self._place_stop(p, rest, max(stops), e["id"], "Stop for the rest after the trader booked half")
                tgts = [o["limit_paise"] for o in legs if o["role"] == "TARGET"]
                if tgts:
                    self.place({"symbol": p["symbol"], "expiry": p["expiry"], "strike": p["strike"], "optType": p["optType"],
                                "side": "SELL", "qty": rest, "orderType": "LIMIT", "limitPrice": min(tgts) / 100,
                                "product": p["product"], "strategy": "DRB algo", "note": "Target for the rest"},
                               role="TARGET", system=True, oco_group=e["id"])
                db.set_state(f"algo:half:{e['id']}", True)
            msg = f"You booked half of {name} ({half} qty, {gain()}); {rest} still open with its stop."
        elif action == "breakeven":
            be = -(-p["avgPaise"] // tick) * tick
            if p["ltpPaise"] <= be:
                raise OrderError("The price is not above your buy price yet, so the stop can't move there.")
            stops = [o for o in self._legs(p) if o["role"] == "SL"]
            if not stops:
                raise OrderError("This trade has no working stop-loss to move.")
            for s in stops:
                if s["trigger_paise"] < be:
                    self.modify(s["id"], {"triggerPrice": be / 100})
            res = None
            msg = f"Stop for {name} moved up to your buy price, ₹{be / 100:.2f}: this trade can no longer lose (except slippage)."
        elif action == "takeover":
            db.set_state(f"algo:manual:{e['id']}", True)
            res = None
            msg = (f"You control {name} now. The algo won't trail, book half, time-exit or sell it on a signal; "
                   f"its stop-loss and target orders stay until you change them.")
        else:
            raise OrderError("Unknown action")
        audit.log("ALGO_TRADER_ACTION", {"position": key, "action": action, "ltp": p["ltpPaise"]}, actor="user")
        alerts.event("info", msg)
        return {"message": msg, "result": res}

    @staticmethod
    def _working_stops(p):
        return db.query(
            "SELECT * FROM orders WHERE role='SL' AND side='SELL' AND status IN ('OPEN','TRIGGER_PENDING') "
            "AND symbol=? AND expiry=? AND strike=? AND opt_type=? AND product=? ORDER BY created_at",
            (p["symbol"], p["expiry"], p["strike"], p["optType"], p["product"]))

    def _place_stop(self, p, qty, trigger, oco_group, note):
        return self.place({"symbol": p["symbol"], "expiry": p["expiry"], "strike": p["strike"], "optType": p["optType"],
                           "side": "SELL", "qty": qty, "orderType": "SL-M", "triggerPrice": trigger / 100,
                           "product": p["product"], "strategy": "DRB algo" if oco_group else None, "note": note},
                          role="SL", system=True, oco_group=oco_group)

    def ensure_stops(self, settings, only_algo=False):
        """
        Every long position must be covered by working stop-loss orders for its full size.
        After a crash or restart (or a failed stop order) the missing part is put back:
        at the automatic stop under the average price, or closed at market if the price is
        already below that stop. Runs for every long position once after start-up, then
        for the algo's positions on every pass.
        """
        pts = float(settings["risk"].get("auto_stop_loss_points") or 0)
        if pts <= 0:
            return
        for p in self.portfolio(settings)["positions"]:
            if p["netQty"] <= 0:
                continue
            entry = self._algo_entry(p)
            if only_algo and not entry:
                continue
            missing = p["netQty"] - sum(o["qty"] - o["filled_qty"] for o in self._working_stops(p))
            if missing <= 0:
                continue
            stop = int(round((p["avgPaise"] - pts * 100) / 5) * 5)
            if stop <= 0 or p["ltpPaise"] <= stop:
                self.square_off(p["key"], why=f"Recovery: {p['instrument']} had no stop-loss and is already "
                                              f"below ₹{stop / 100:.2f}", actor="system")
                alerts.event("crit", f"RECOVERY: {p['instrument']} had no stop-loss and the price is already under "
                                     f"₹{stop / 100:.2f}, so it was closed at market.")
                continue
            res = self._place_stop(p, missing, stop, entry["id"] if entry else None,
                                   f"Recovery stop-loss for {p['instrument']}")
            audit.log("STOP_RECOVERED", {"position": p["key"], "qty": missing, "trigger": stop,
                                         "order": res["order"]["id"], "status": res["order"]["status"]}, actor="system")
            alerts.event("crit", f"RECOVERY: {p['instrument']} had {missing} unprotected; stop-loss put back at "
                                 f"₹{stop / 100:.2f} ({res['order']['status'].lower()}).")

    def manage_algo(self, settings):
        """
        Exits for the algo's open trades, checked on every pass (state lives in the orders
        table, so it carries on after a restart):
          time exit     past algo_exit_time            -> close at market
          half booking  price reaches the target        -> sell half, stop for the rest moved up to the buy price
          trailing stop up algo_trail_start_points      -> stop follows algo_trail_gap_points under the price
                                                           (moved in steps of at least 1 point, never down)
        """
        r = settings["risk"]
        tick = settings["tick_size_paise"]
        rnd = lambda v: int(v // tick * tick)
        now = db.now_ist()
        exit_t = (r.get("algo_exit_time") or "").strip()
        for p in self.portfolio(settings)["positions"]:
            if p["netQty"] <= 0:
                continue
            entry = self._algo_entry(p)
            if not entry or db.get_state(f"algo:manual:{entry['id']}"):    # the trader took this one over
                continue
            try:
                if exit_t and now.strftime("%H:%M") >= exit_t:
                    self.square_off(p["key"], why=f"Algo time exit at {exit_t}", actor="algo")
                    alerts.event("info", f"Algo closed {p['instrument']}: time exit at {exit_t}.")
                    continue
                ltp, avg = p["ltpPaise"], entry["avg_paise"]
                stops = self._working_stops(p)
                stop = stops[0] if stops else None
                lot = settings["lot_sizes"].get(p["symbol"], 1)

                tgt_pts = float(r.get("algo_target_points") or 0)
                done_key = f"algo:half:{entry['id']}"
                if (r.get("algo_partial_booking") and tgt_pts > 0 and ltp >= avg + tgt_pts * 100
                        and p["netQty"] >= 2 * lot and not db.get_state(done_key)):
                    db.set_state(done_key, True)
                    half = (p["netQty"] // lot // 2) * lot
                    self.place({"symbol": p["symbol"], "expiry": p["expiry"], "strike": p["strike"],
                                "optType": p["optType"], "side": "SELL", "qty": half, "orderType": "MARKET",
                                "product": p["product"], "strategy": "DRB algo",
                                "note": f"Algo: half booked at +{tgt_pts:g} points"}, role="TARGET", system=True)
                    # one stop for the rest, at the buy price or higher: never sells more than is held
                    trig = max(rnd(avg), *(s["trigger_paise"] for s in stops)) if stops else rnd(avg)
                    for s in stops:
                        self._cancel_row(s, "Replaced after half booking", actor="algo")
                    rest = p["netQty"] - half
                    self._place_stop(p, rest, trig, entry["id"], f"Algo: stop for the rest after half booking")
                    alerts.event("warn", f"Algo booked half of {p['instrument']} ({half} qty) at +{tgt_pts:g} points; "
                                         f"stop for the other {rest} moved to ₹{trig / 100:.2f}.")
                    continue

                start, gap = float(r.get("algo_trail_start_points") or 0), float(r.get("algo_trail_gap_points") or 0)
                if start > 0 and gap > 0 and stop and ltp >= avg + start * 100:
                    new = rnd(ltp - gap * 100)
                    if new >= stop["trigger_paise"] + 100:
                        self.modify(stop["id"], {"triggerPrice": new / 100})
                        audit.log("ALGO_TRAIL", {"order": stop["id"], "from": stop["trigger_paise"], "to": new}, actor="algo")
                        if not db.get_state(f"algo:trail:{entry['id']}"):
                            db.set_state(f"algo:trail:{entry['id']}", True)
                            alerts.event("info", f"Algo trailing stop on for {p['instrument']}: stop moved up to "
                                                 f"₹{new / 100:.2f}, and follows the price {gap:g} points behind.")
            except Exception as e:      # an exit problem must be loud, but must not stop the loop
                alerts.event("crit", f"Algo exit problem on {p['instrument']}: {e}. Check this position now.")

    def reset_paper(self):
        if self.broker().is_live:
            raise OrderError("Reset is only available in paper mode")
        with db.transaction():
            db.execute("DELETE FROM trades")
            db.execute("DELETE FROM orders")
            db.execute("DELETE FROM settings WHERE key LIKE 'state:day:%'")
        audit.log("PAPER_ACCOUNT_RESET", {})


def _public(req):
    return {k: v for k, v in req.items() if k not in ("confirm_duplicate", "basket_hedged")}


def _label(o):
    return portfolio.instrument_label(o["symbol"], o["expiry"], o["strike"], o["opt_type"])


def _label_req(r):
    return portfolio.instrument_label(r["symbol"], r["expiry"], r["strike"], r["opt_type"]) + f" {r['side']}"
