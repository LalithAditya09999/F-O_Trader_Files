"""
Default settings for the trading system.

Every value here can be changed at runtime from the Settings / Risk screens;
the live values are stored in the SQLite `settings` table. These are only
the first-run defaults.

Money is stored as integer PAISE everywhere (₹1 = 100 paise) so that P&L
never drifts from float rounding.
"""

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("NSE_TS_DATA_DIR", ROOT_DIR / "data"))
DB_PATH = DATA_DIR / "trading.db"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"

HOST = os.environ.get("NSE_TS_HOST", "127.0.0.1")   # local only: there is no login
PORT = int(os.environ.get("NSE_TS_PORT", "8000"))

SYMBOLS = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"]

# Starting spot for the simulated market when NSE has never been reached.
SIM_START_SPOT = {"NIFTY": 25700.0, "BANKNIFTY": 58000.0, "FINNIFTY": 27000.0, "MIDCPNIFTY": 13500.0}

DEFAULT_SETTINGS = {
    "symbol": "NIFTY",
    # auto = NSE when reachable, simulated market otherwise
    # nse  = NSE only (delayed, read-only outside market hours)
    # sim  = simulated live market (practice any time)
    "data_source": "auto",
    "nse_refresh_seconds": 20,
    "band_strikes": 10,                    # strikes each side of ATM shown in the chain
    "starting_capital_paise": 5_00_000_00,  # ₹5,00,000 paper capital
    "broker": "paper",
    "algo_tag": "NSETS-PAPER-01",          # SEBI: every API order carries an algo / strategy tag

    # Exchange contract specs. VERIFY against the latest NSE circulars; NSE
    # revises these. Lot sizes below are those in force from Jan 2026.
    "lot_sizes": {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "MIDCPNIFTY": 120},
    "freeze_qty": {"NIFTY": 1800, "BANKNIFTY": 600, "FINNIFTY": 1200, "MIDCPNIFTY": 2800},
    "tick_size_paise": 5,

    "risk": {
        "max_daily_loss_paise": 10_000_00,     # ₹10,000: new exposure blocked past this
        "auto_kill_on_max_loss": True,         # also square off and lock the day
        "max_lots_per_order": 10,
        "max_open_lots_per_symbol": 30,
        "max_orders_per_second": 5,            # SEBI retail-algo threshold is 10 OPS
        "max_orders_per_minute": 60,
        "max_orders_per_day": 200,
        "price_band_pct": 25,                  # limit / trigger must be within ±25% of LTP
        "allow_naked_short": False,            # short options need an equal long hedge
        "short_margin_pct": 12,                # rough SPAN+exposure estimate on notional
        "require_journal_note": True,          # a reason is required for every new trade
        "require_stop_loss": False,            # entry orders must carry a stop-loss
        "auto_stop_loss_points": 10,           # every BUY gets a stop this many points under its fill (0 = off)
        "algo_target_points": 0,               # algo buys book profit this many points over the fill (0 = off)
        "algo_trail_start_points": 0,          # once the algo trade is up this many points, its stop trails (0 = off)
        "algo_trail_gap_points": 10,           # ...staying this many points under the best price since the buy
        "algo_partial_booking": False,         # at the target, book half and move the stop to the buy price for the rest
        "algo_exit_time": "",                  # HH:MM IST: the algo closes its trade and takes no new one after this
        "algo_max_trades_per_day": 0,          # algo buys per day (0 = no cap)
        "loss_streak_cooloff": 3,              # consecutive losing trades before cool-off
        "cooloff_minutes": 30,
        "enforce_market_hours": True,          # only when the data source is NSE
        "auto_square_off_time": "15:15",       # MIS positions squared off at this IST time
        "min_premium_warn_paise": 500,         # warn on "lottery" options under ₹5
        "cancel_ratio_warn": 5.0,              # cancels per fill before a spoofing warning
        "duplicate_window_seconds": 5,
    },

    "charges": {                               # estimates for net P&L, edit to match your broker
        "brokerage_per_order_paise": 2000,      # ₹20 flat per executed order
        "stt_sell_pct": 0.1,                    # on option premium, sell side
        "exchange_txn_pct": 0.03503,            # NSE options, on premium
        "sebi_per_crore_paise": 1000,           # ₹10 per crore
        "stamp_buy_pct": 0.003,
        "gst_pct": 18.0,                        # on brokerage + exchange + SEBI fees
    },

    # Paper fill model
    "paper": {
        "slippage_ticks": 1,                    # market orders fill this many ticks worse
    },
}
