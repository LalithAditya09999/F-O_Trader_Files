"""
Paper broker: simulated fills against the live (or simulated) order book top.

  MARKET  BUY fills at best ask, SELL at best bid, plus configured slippage.
  LIMIT   fills at once if marketable (at the better book price), else rests
          and fills when the book crosses the limit.
  SL      stop-limit: waits for LTP to cross the trigger, then works as LIMIT.
  SL-M    stop-market: waits for the trigger, then fills as MARKET.
"""

from .base import Broker, BrokerAck, Fill


def _paise(x):
    return int(round(float(x) * 100))


class PaperBroker(Broker):
    name = "paper"
    is_live = False

    def __init__(self, tick_paise=5, slippage_ticks=1):
        self.tick = tick_paise
        self.slip = slippage_ticks

    def configure(self, tick_paise, slippage_ticks):
        self.tick, self.slip = tick_paise, slippage_ticks

    def _book(self, quote):
        ltp = _paise(quote.get("ltp") or 0)
        bid = _paise(quote.get("bid") or 0) or ltp
        ask = _paise(quote.get("ask") or 0) or ltp
        return ltp, bid, ask

    def _market_fill(self, order, quote):
        ltp, bid, ask = self._book(quote)
        if order["side"] == "BUY":
            px = (ask or ltp) + self.slip * self.tick
        else:
            px = max(self.tick, (bid or ltp) - self.slip * self.tick)
        if px <= 0:
            return BrokerAck("REJECTED", [], "No price available for this contract")
        return BrokerAck("FILLED", [Fill(order["qty"] - order["filled_qty"], px)])

    def _limit_check(self, order, quote):
        ltp, bid, ask = self._book(quote)
        lim = order["limit_paise"]
        remaining = order["qty"] - order["filled_qty"]
        if order["side"] == "BUY" and ask and ask <= lim:
            return BrokerAck("FILLED", [Fill(remaining, ask)])
        if order["side"] == "SELL" and bid and bid >= lim:
            return BrokerAck("FILLED", [Fill(remaining, bid)])
        return None

    def _triggered(self, order, quote):
        ltp = _paise(quote.get("ltp") or 0)
        trg = order["trigger_paise"]
        # BUY stop triggers when price rises to the trigger; SELL stop when it falls to it.
        return (order["side"] == "BUY" and ltp >= trg) or (order["side"] == "SELL" and ltp <= trg)

    def place(self, order, quote):
        if not quote:
            return BrokerAck("REJECTED", [], "No market data for this contract")
        ot = order["order_type"]
        if ot == "MARKET":
            return self._market_fill(order, quote)
        if ot == "LIMIT":
            return self._limit_check(order, quote) or BrokerAck("OPEN", [])
        if ot in ("SL", "SL-M"):
            ltp = _paise(quote.get("ltp") or 0)
            trg = order["trigger_paise"]
            # Exchange rule: a stop must not already be triggered when placed.
            if (order["side"] == "SELL" and ltp <= trg) or (order["side"] == "BUY" and ltp >= trg):
                return BrokerAck("REJECTED", [], "Trigger price already crossed by LTP")
            return BrokerAck("TRIGGER_PENDING", [])
        return BrokerAck("REJECTED", [], f"Unknown order type {ot}")

    def modify(self, order, quote):
        return self.on_market(order, quote) or BrokerAck(order["status"], [])

    def cancel(self, order):
        return True

    def on_market(self, order, quote):
        if not quote:
            return None
        st = order["status"]
        if st == "OPEN":
            return self._limit_check(order, quote)
        if st == "TRIGGER_PENDING" and self._triggered(order, quote):
            if order["order_type"] == "SL-M":
                return self._market_fill(order, quote)
            return self._limit_check(order, quote) or BrokerAck("OPEN", [])
        return None
