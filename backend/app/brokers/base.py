"""
Broker interface. The order manager (oms.py) talks only to this interface,
so swapping the paper broker for Dhan or Angel One changes no other code.
"""

from dataclasses import dataclass


@dataclass
class Fill:
    qty: int
    price_paise: int


@dataclass
class BrokerAck:
    status: str                 # OPEN | TRIGGER_PENDING | FILLED | REJECTED
    fills: list                 # list[Fill]
    reason: str | None = None
    broker_order_id: str | None = None


class Broker:
    name = "base"
    is_live = False

    def place(self, order: dict, quote: dict | None) -> BrokerAck:
        raise NotImplementedError

    def modify(self, order: dict, quote: dict | None) -> BrokerAck:
        raise NotImplementedError

    def cancel(self, order: dict) -> bool:
        raise NotImplementedError

    def on_market(self, order: dict, quote: dict) -> BrokerAck | None:
        """Called on every market update for working orders (paper only)."""
        return None
