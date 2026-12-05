"""
Placeholders for live brokers (Dhan, Angel One SmartAPI).

They are deliberately NOT wired to real APIs yet. Going live needs:
  1. The trader's own API credentials (client id + access token / TOTP),
     kept in environment variables, never in the code or the database.
  2. SEBI retail-algo compliance (circular of Feb 2025): orders sent from a
     registered static IP, tagged with the broker-issued algo id, and kept
     under the orders-per-second threshold, or the strategy registered.
  3. A dry run in paper mode with the same strategy first.

To implement one, fill in place / modify / cancel with the broker's REST
calls and map its order status values onto OPEN / TRIGGER_PENDING / FILLED /
CANCELLED / REJECTED. Fills then arrive from the broker's order-update feed
instead of on_market().
"""

from .base import Broker, BrokerAck


class _LiveNotEnabled(Broker):
    is_live = True

    def place(self, order, quote):
        return BrokerAck("REJECTED", [], f"{self.name} live trading is not enabled in this build")

    def modify(self, order, quote):
        return BrokerAck("REJECTED", [], f"{self.name} live trading is not enabled in this build")

    def cancel(self, order):
        return False


class DhanBroker(_LiveNotEnabled):
    name = "dhan"


class AngelOneBroker(_LiveNotEnabled):
    name = "angelone"
