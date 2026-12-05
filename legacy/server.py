"""
NSE Option Chain Proxy Server
==============================
Fetches live/delayed option chain data from NSE's public API and
serves it to the local dashboard. Run this locally on your machine.

Usage:
  python server.py

Then open: http://localhost:5000
"""

import requests
import json
import time
import logging
from flask import Flask, jsonify, send_from_directory
from flask_cors import CORS
from datetime import datetime

# ── CONFIG ──────────────────────────────────────────────────────────────────
SYMBOL          = "NIFTY"           # Change to "BANKNIFTY" if needed
CACHE_SECONDS   = 60                # Cache NSE response for 60 seconds
LTP_ZONE_LOW    = 170.0             # Your alert zone low
LTP_ZONE_HIGH   = 178.0             # Your alert zone high
PORT            = 5000

# NSE endpoints
NSE_OC_URL   = "https://www.nseindia.com/api/option-chain-indices?symbol=" + SYMBOL
NSE_SPOT_URL = "https://www.nseindia.com/api/quote-derivative?symbol=" + SYMBOL

# Headers that mimic a real browser (required by NSE)
HEADERS = {
    "User-Agent"      : "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept"          : "application/json, text/plain, */*",
    "Accept-Language" : "en-US,en;q=0.9",
    "Accept-Encoding" : "gzip, deflate, br",
    "Referer"         : "https://www.nseindia.com/option-chain",
    "Connection"      : "keep-alive",
    "sec-fetch-dest"  : "empty",
    "sec-fetch-mode"  : "cors",
    "sec-fetch-site"  : "same-origin",
}

# ── APP SETUP ────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder=".")
CORS(app)
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s")
log = logging.getLogger(__name__)

# ── SESSION + COOKIE MANAGEMENT ──────────────────────────────────────────────
session = requests.Session()
session.headers.update(HEADERS)
_last_cookie_refresh = 0

def refresh_nse_cookies():
    """NSE requires a valid session cookie. We get one by hitting the homepage first."""
    global _last_cookie_refresh
    try:
        log.info("Refreshing NSE session cookies...")
        session.get("https://www.nseindia.com", timeout=10)
        session.get("https://www.nseindia.com/option-chain", timeout=10)
        _last_cookie_refresh = time.time()
        log.info("Cookie refresh OK")
    except Exception as e:
        log.warning(f"Cookie refresh failed: {e}")

def ensure_cookies():
    """Refresh cookies if they're older than 10 minutes."""
    if time.time() - _last_cookie_refresh > 600:
        refresh_nse_cookies()

#CACHE 
_cache = {"data": None, "fetched_at": 0}

def get_cached_or_fetch():
    now = time.time()
    if _cache["data"] and (now - _cache["fetched_at"]) < CACHE_SECONDS:
        log.info("Serving from cache")
        return _cache["data"], None

    ensure_cookies()
    try:
        log.info(f"Fetching NSE option chain for {SYMBOL}...")
        resp = session.get(NSE_OC_URL, timeout=15)
        resp.raise_for_status()
        raw = resp.json()
        _cache["data"] = raw
        _cache["fetched_at"] = now
        log.info("NSE fetch OK")
        return raw, None
    except requests.exceptions.HTTPError as e:
        # Cookie might have expired — try once more
        if resp.status_code in (401, 403):
            refresh_nse_cookies()
            try:
                resp2 = session.get(NSE_OC_URL, timeout=15)
                resp2.raise_for_status()
                raw2 = resp2.json()
                _cache["data"] = raw2
                _cache["fetched_at"] = now
                return raw2, None
            except Exception as e2:
                return None, str(e2)
        return None, str(e)
    except Exception as e:
        log.error(f"NSE fetch error: {e}")
        return None, str(e)

# DATA PROCESSING
def find_atm(records, spot):
    """Find the ATM strike closest to spot price."""
    strikes = [r["strikePrice"] for r in records if "strikePrice" in r]
    if not strikes:
        return None
    return min(strikes, key=lambda x: abs(x - spot))

def process_chain(raw_data):
    """
    Extracts 13-strike band (ATM ±6) and computes:
    - Per-strike: bid/ask qty, OI, LTP for both CE and PE
    - Totals, PCR, pressure signals
    """
    try:
        records  = raw_data["records"]["data"]
        spot     = raw_data["records"]["underlyingValue"]
        exp_list = raw_data["records"]["expiryDates"]
        timestamp = raw_data["records"].get("timestamp", datetime.now().strftime("%d-%b-%Y %H:%M:%S"))
    except KeyError as e:
        return None, f"Unexpected NSE response structure: {e}"

    # Use nearest expiry by default
    nearest_expiry = exp_list[0] if exp_list else None

    # Filter to nearest expiry
    filtered = [r for r in records if r.get("expiryDate") == nearest_expiry]
    if not filtered:
        filtered = records  # fallback: use all

    atm = find_atm(filtered, spot)
    if atm is None:
        return None, "Could not determine ATM strike"

    # Build strike list: ATM ±6
    step = 50  # NIFTY step; BANKNIFTY would be 100
    target_strikes = set(atm + (i * step) for i in range(-6, 7))

    band = []
    for r in filtered:
        sp = r.get("strikePrice")
        if sp not in target_strikes:
            continue

        ce = r.get("CE", {}) or {}
        pe = r.get("PE", {}) or {}

        band.append({
            "strike"   : sp,
            "isATM"    : sp == atm,
            "CE": {
                "bidQty" : ce.get("bidQty",   0),
                "askQty" : ce.get("askQty",   0),
                "oi"     : ce.get("openInterest", 0),
                "ltp"    : ce.get("lastPrice", 0),
                "volume" : ce.get("totalTradedVolume", 0),
            },
            "PE": {
                "bidQty" : pe.get("bidQty",   0),
                "askQty" : pe.get("askQty",   0),
                "oi"     : pe.get("openInterest", 0),
                "ltp"    : pe.get("lastPrice", 0),
                "volume" : pe.get("totalTradedVolume", 0),
            },
        })

    # Sort by strike
    band.sort(key=lambda x: x["strike"])

    # AGGREGATE SIGNALS 
    total_call_bid = sum(r["CE"]["bidQty"] for r in band)
    total_put_bid  = sum(r["PE"]["bidQty"] for r in band)
    total_call_oi  = sum(r["CE"]["oi"]     for r in band)
    total_put_oi   = sum(r["PE"]["oi"]     for r in band)

    pcr = round(total_put_oi / total_call_oi, 4) if total_call_oi else 0
    total_bid = total_call_bid + total_put_bid
    call_pct  = round(total_call_bid / total_bid * 100, 1) if total_bid else 50
    put_pct   = round(100 - call_pct, 1)

    # Composite score
    score = 0
    if call_pct > 55: score -= 1
    if put_pct  > 55: score += 1
    if pcr > 1.2:     score += 1
    if pcr < 0.8:     score -= 1

    if score >= 1:   composite = "BULLISH"
    elif score <= -1: composite = "BEARISH"
    else:             composite = "NEUTRAL"

    # LTP zone check (ATM option LTP — CE side)
    atm_row   = next((r for r in band if r["isATM"]), None)
    atm_ltp   = atm_row["CE"]["ltp"] if atm_row else 0
    in_zone   = LTP_ZONE_LOW <= atm_ltp <= LTP_ZONE_HIGH

    return {
        "symbol"         : SYMBOL,
        "spot"           : spot,
        "atm"            : atm,
        "timestamp"      : timestamp,
        "nearestExpiry"  : nearest_expiry,
        "expiryDates"    : exp_list[:5],   # top 5 for dropdown
        "band"           : band,
        "summary": {
            "totalCallBid" : total_call_bid,
            "totalPutBid"  : total_put_bid,
            "totalCallOI"  : total_call_oi,
            "totalPutOI"   : total_put_oi,
            "pcr"          : pcr,
            "callPct"      : call_pct,
            "putPct"       : put_pct,
            "composite"    : composite,
            "compositeScore": score,
        },
        "ltpAlert": {
            "atmLTP"   : atm_ltp,
            "zoneLow"  : LTP_ZONE_LOW,
            "zoneHigh" : LTP_ZONE_HIGH,
            "inZone"   : in_zone,
        }
    }, None

# ROUTES 
@app.route("/api/optionchain")
def api_option_chain():
    raw, err = get_cached_or_fetch()
    if err:
        return jsonify({"error": err}), 500

    result, err2 = process_chain(raw)
    if err2:
        return jsonify({"error": err2}), 500

    return jsonify(result)

@app.route("/api/status")
def api_status():
    return jsonify({
        "server"     : "NSE Proxy",
        "symbol"     : SYMBOL,
        "cacheAge"   : round(time.time() - _cache["fetched_at"]),
        "cacheTTL"   : CACHE_SECONDS,
        "ltpZone"    : f"{LTP_ZONE_LOW}–{LTP_ZONE_HIGH}",
        "serverTime" : datetime.now().strftime("%H:%M:%S"),
    })

@app.route("/")
def index():
    return send_from_directory(".", "dashboard.html")

@app.route("/<path:filename>")
def static_files(filename):
    return send_from_directory(".", filename)

# STARTUP 
if __name__ == "__main__":
    log.info("=" * 55)
    log.info(f"  NSE Option Chain Proxy — {SYMBOL}")
    log.info(f"  LTP Alert Zone: ₹{LTP_ZONE_LOW} – ₹{LTP_ZONE_HIGH}")
    log.info(f"  Dashboard: http://localhost:{PORT}")
    log.info("=" * 55)
    refresh_nse_cookies()
    app.run(host="0.0.0.0", port=PORT, debug=False)
