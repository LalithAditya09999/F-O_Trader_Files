"""
Angel One SmartAPI market data: login (with TOTP), instrument list, live quotes,
intraday candles with volume, and the streaming price feed (WebSocket 2.0).

Credentials come ONLY from environment variables. They are never stored in the
database or sent to the browser. SmartAPI has no read-only key: these credentials
can trade the account, so keep the server private.

  ANGEL_API_KEY       API key of a SmartAPI app (smartapi.angelone.in → My Apps)
  ANGEL_CLIENT_CODE   Angel One client ID
  ANGEL_MPIN          4-digit login MPIN
  ANGEL_TOTP_SECRET   secret shown when enabling TOTP (smartapi.angelone.in/enable-totp)

Endpoints and the binary feed layout follow Angel's official smartapi-python 1.5.5.
Differences on purpose: TLS certificates are verified (the SDK turns that off),
and requests are rate-limited below Angel's published limits.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
import threading
import time
from datetime import datetime, timedelta

import requests

from . import analytics
from .db import IST, now_ist

log = logging.getLogger("angelone")

ROOT = "https://apiconnect.angelone.in"
MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
WS_URL = "wss://smartapisocket.angelone.in/smart-stream"

LOGIN = "/rest/auth/angelbroking/user/v1/loginByPassword"
QUOTE = "/rest/secure/angelbroking/market/v1/quote"
CANDLES = "/rest/secure/angelbroking/historical/v1/getCandleData"

INDEX_TOKEN = {"NIFTY": "99926000", "BANKNIFTY": "99926009", "FINNIFTY": "99926037", "MIDCPNIFTY": "99926074"}
INTERVAL = {1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE", 15: "FIFTEEN_MINUTE", 30: "THIRTY_MINUTE"}
EXCH_TYPE = {"NSE": 1, "NFO": 2}           # WebSocket exchangeType
TOKEN_ERRORS = {"AG8001", "AG8002", "AG8003", "AB1010", "AB8050", "AB8051"}   # invalid / expired session

ENV = ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_MPIN", "ANGEL_TOTP_SECRET")


class AngelError(RuntimeError):
    pass


def totp(secret_b32: str, at: float | None = None, digits: int = 6, step: int = 30) -> str:
    """RFC 6238 TOTP (SHA-1), the code an authenticator app shows."""
    key = base64.b32decode(secret_b32.replace(" ", "").upper() + "=" * (-len(secret_b32.replace(" ", "")) % 8))
    counter = int((time.time() if at is None else at) // step)
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    code = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def parse_packet(b: bytes) -> dict | None:
    """Decode one binary tick (modes 1 LTP, 2 QUOTE, 3 SNAP_QUOTE). Prices in rupees."""
    if len(b) < 51:
        return None
    q = lambda s, e: struct.unpack("<q", b[s:e])[0]
    d = lambda s, e: struct.unpack("<d", b[s:e])[0]
    mode = b[0]
    t = {
        "mode": mode,
        "exchangeType": b[1],
        "token": b[2:27].split(b"\x00", 1)[0].decode("ascii", "ignore"),
        "seq": q(27, 35),
        "exchTs": q(35, 43) / 1000,
        "ltp": q(43, 51) / 100,
    }
    if mode in (2, 3) and len(b) >= 123:
        t.update(lastQty=q(51, 59), avgPrice=q(59, 67) / 100, volume=q(67, 75),
                 totBuyQty=int(d(75, 83)), totSellQty=int(d(83, 91)),
                 open=q(91, 99) / 100, high=q(99, 107) / 100, low=q(107, 115) / 100, close=q(115, 123) / 100)
    if mode == 3 and len(b) >= 379:
        t.update(lastTradeTs=q(123, 131), oi=q(131, 139))
        levels = []
        for i in range(10):
            p = b[147 + i * 20: 167 + i * 20]
            flag = struct.unpack("<H", p[0:2])[0]
            levels.append((flag, struct.unpack("<q", p[2:10])[0], struct.unpack("<q", p[10:18])[0] / 100))
        # Split by flag, then call whichever side is priced higher the asks.
        # (The SDK labels flag 0 as buy; we do not rely on that.)
        a = [x for x in levels if x[0] == levels[0][0] and x[2] > 0]
        c = [x for x in levels if x[0] != levels[0][0] and x[2] > 0]
        if a and c and max(x[2] for x in a) > max(x[2] for x in c):
            a, c = c, a
        bids, asks = sorted(a, key=lambda x: -x[2]), sorted(c, key=lambda x: x[2])
        t["bid"], t["bidQty"] = (bids[0][2], bids[0][1]) if bids else (0.0, 0)
        t["ask"], t["askQty"] = (asks[0][2], asks[0][1]) if asks else (0.0, 0)
    t["rx"] = time.time()
    return t


class AngelOne:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.http = requests.Session()
        self.jwt = self.refresh = self.feed_token = None
        self.logged_in_at = None
        self.lock = threading.RLock()
        self.last_error = None
        self._calls: dict[str, list[float]] = {}
        # instruments
        self.inst_day = None
        self.opts: dict[tuple, dict] = {}            # (symbol, expiry, strike, CE/PE) -> row
        self.expiries: dict[str, list[str]] = {}
        self.by_token: dict[str, tuple] = {}
        # streaming
        self.ticks: dict[str, dict] = {}
        self.oi_base: dict[str, tuple] = {}          # token -> (day, oi at first sight) for ΔOI
        self.want: dict[int, set] = {1: set(), 2: set()}
        self.ws = None
        self.ws_connected = False
        self.ws_thread = None
        self.ws_stop = threading.Event()
        self.ws_last_msg = None

    # ── config & auth ────────────────────────────────────────────────────────
    @staticmethod
    def configured():
        return all(os.environ.get(k) for k in ENV)

    @staticmethod
    def missing():
        return [k for k in ENV if not os.environ.get(k)]

    def _headers(self, auth=True):
        h = {"Content-Type": "application/json", "Accept": "application/json",
             "X-UserType": "USER", "X-SourceID": "WEB",
             "X-ClientLocalIP": "127.0.0.1", "X-ClientPublicIP": "127.0.0.1", "X-MACAddress": "00:00:00:00:00:00",
             "X-PrivateKey": os.environ.get("ANGEL_API_KEY", "")}
        if auth and self.jwt:
            h["Authorization"] = "Bearer " + self.jwt
        return h

    def login(self):
        if not self.configured():
            raise AngelError("Angel One is not configured. Missing: " + ", ".join(self.missing()))
        with self.lock:
            body = {"clientcode": os.environ["ANGEL_CLIENT_CODE"], "password": os.environ["ANGEL_MPIN"],
                    "totp": totp(os.environ["ANGEL_TOTP_SECRET"])}
            r = self.http.post(ROOT + LOGIN, data=json.dumps(body), headers=self._headers(auth=False), timeout=15)
            data = self._json(r)
            if not data.get("status"):
                raise AngelError(f"Login failed: {data.get('message')} ({data.get('errorcode')})")
            d = data["data"]
            self.jwt, self.refresh, self.feed_token = d["jwtToken"], d.get("refreshToken"), d.get("feedToken")
            self.logged_in_at = now_ist()
            self.last_error = None
            log.info("Angel One login OK")
            if self.ws_connected:
                self._restart_stream()

    def _ensure_login(self):
        # sessions end daily; log in again on a new trading day
        if not self.jwt or not self.logged_in_at or self.logged_in_at.date() != now_ist().date():
            self.login()

    @staticmethod
    def _json(r):
        try:
            return r.json()
        except ValueError:
            raise AngelError(f"Angel One returned HTTP {r.status_code} without JSON")

    def _throttle(self, bucket, per_sec):
        while True:
            with self.lock:
                now = time.time()
                calls = [t for t in self._calls.get(bucket, []) if now - t < 1]
                if len(calls) < per_sec:
                    calls.append(now)
                    self._calls[bucket] = calls
                    return
            time.sleep(0.05)

    def _post(self, path, body, bucket, per_sec):
        self._ensure_login()
        for attempt in (1, 2):
            self._throttle(bucket, per_sec)
            r = self.http.post(ROOT + path, data=json.dumps(body), headers=self._headers(), timeout=15)
            data = self._json(r)
            if r.status_code == 401 or (not data.get("status") and data.get("errorcode") in TOKEN_ERRORS):
                if attempt == 1:
                    self.login()
                    continue
            if not data.get("status"):
                self.last_error = f"{data.get('message')} ({data.get('errorcode')})"
                raise AngelError(self.last_error)
            return data.get("data")
        raise AngelError("Angel One session could not be renewed")

    # ── instruments ──────────────────────────────────────────────────────────
    def load_instruments(self, force=False):
        today = now_ist().strftime("%Y-%m-%d")
        if self.inst_day == today and not force:
            return
        path = self.data_dir / f"angel_instruments_{today}.json"
        rows = None
        if path.exists() and not force:
            rows = json.loads(path.read_text())
        if rows is None:
            log.info("Downloading Angel One instrument list…")
            master = requests.get(MASTER_URL, timeout=120).json()
            rows = [x for x in master if x.get("exch_seg") == "NFO" and x.get("instrumenttype") == "OPTIDX"
                    and x.get("name") in INDEX_TOKEN]
            self.data_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows))
            for old in self.data_dir.glob("angel_instruments_*.json"):
                if old != path:
                    old.unlink(missing_ok=True)
        self.index_rows(rows)
        self.inst_day = today

    def index_rows(self, rows):
        opts, exps, by_token = {}, {}, {}
        for x in rows:
            try:
                exp = datetime.strptime(x["expiry"], "%d%b%Y").strftime("%d-%b-%Y")
                strike = int(round(float(x["strike"]) / 100))
                opt = x["symbol"][-2:]
            except (KeyError, ValueError):
                continue
            row = {"token": x["token"], "symbol": x["symbol"], "lot": int(x["lotsize"]),
                   "tick": float(x.get("tick_size") or 5) / 100}
            key = (x["name"], exp, strike, opt)
            opts[key] = row
            by_token[x["token"]] = key
            exps.setdefault(x["name"], set()).add(exp)
        self.opts, self.by_token = opts, by_token
        today = now_ist().date()
        self.expiries = {k: sorted((e for e in v if datetime.strptime(e, "%d-%b-%Y").date() >= today),
                                   key=lambda e: datetime.strptime(e, "%d-%b-%Y")) for k, v in exps.items()}

    def token_for(self, symbol, expiry, strike, opt):
        r = self.opts.get((symbol, expiry, int(strike), opt))
        return r["token"] if r else None

    def strikes(self, symbol, expiry):
        return sorted({k[2] for k in self.opts if k[0] == symbol and k[1] == expiry})

    # ── quotes ───────────────────────────────────────────────────────────────
    def quotes(self, exchange, tokens):
        """FULL quotes for up to any number of tokens (sent in batches of 50)."""
        out = {}
        tokens = list(dict.fromkeys(tokens))
        for i in range(0, len(tokens), 50):
            data = self._post(QUOTE, {"mode": "FULL", "exchangeTokens": {exchange: tokens[i:i + 50]}}, "quote", 8)
            for q in (data or {}).get("fetched", []):
                out[str(q.get("symbolToken"))] = q
        return out

    @staticmethod
    def _side_from_quote(q):
        depth = q.get("depth") or {}
        b = (depth.get("buy") or [{}])[0]
        s = (depth.get("sell") or [{}])[0]
        return {"ltp": float(q.get("ltp") or 0), "bid": float(b.get("price") or 0), "ask": float(s.get("price") or 0),
                "bidQty": int(b.get("quantity") or 0), "askQty": int(s.get("quantity") or 0),
                "totBuyQty": int(q.get("totBuyQuan") or 0), "totSellQty": int(q.get("totSellQuan") or 0),
                "oi": int(q.get("opnInterest") or 0), "volume": int(q.get("tradeVolume") or 0),
                "change": float(q.get("netChange") or 0)}

    @staticmethod
    def _side_from_tick(t):
        return {"ltp": t.get("ltp", 0.0), "bid": t.get("bid", 0.0), "ask": t.get("ask", 0.0),
                "bidQty": t.get("bidQty", 0), "askQty": t.get("askQty", 0),
                "totBuyQty": t.get("totBuyQty", 0), "totSellQty": t.get("totSellQty", 0),
                "oi": t.get("oi", 0), "volume": t.get("volume", 0),
                "change": round(t.get("ltp", 0.0) - t.get("close", 0.0), 2) if t.get("close") else 0.0}

    def _fresh_tick(self, token, max_age=5):
        t = self.ticks.get(token)
        return t if t and time.time() - t["rx"] < max_age else None

    def spot(self, symbol):
        tok = INDEX_TOKEN[symbol]
        t = self._fresh_tick(tok)
        if t:
            return t["ltp"]
        q = self.quotes("NSE", [tok]).get(tok)
        if not q:
            raise AngelError(f"No index quote for {symbol}")
        return float(q["ltp"])

    def chain(self, symbol, expiry=None, band=40):
        """Option chain in the same shape as the NSE client's."""
        self.load_instruments()
        exps = self.expiries.get(symbol) or []
        if not exps:
            raise AngelError(f"No {symbol} options in the Angel One instrument list")
        expiry = expiry if expiry in exps else exps[0]
        spot = self.spot(symbol)
        strikes = self.strikes(symbol, expiry)
        if not strikes:
            raise AngelError(f"No strikes for {symbol} {expiry}")
        atm = min(strikes, key=lambda k: abs(k - spot))
        i = strikes.index(atm)
        sel = strikes[max(0, i - band): i + band + 1]
        toks = {(k, o): self.token_for(symbol, expiry, k, o) for k in sel for o in ("CE", "PE")}
        # stream what we show, so the next refresh comes from live ticks
        self.subscribe(2, [t for t in toks.values() if t])
        self.subscribe(1, [INDEX_TOKEN[symbol]])

        stale = [t for t in toks.values() if t and not self._fresh_tick(t)]
        rest = self.quotes("NFO", stale) if stale else {}
        T = analytics.years_to_expiry(expiry)
        day = now_ist().strftime("%Y-%m-%d")
        rows = []
        for k in sel:
            r = {"strike": k}
            for o in ("CE", "PE"):
                tok = toks[(k, o)]
                tick = self._fresh_tick(tok) if tok else None
                side = self._side_from_tick(tick) if tick else (self._side_from_quote(rest[tok]) if tok in rest else None)
                if side is None:
                    side = {"ltp": 0.0, "bid": 0.0, "ask": 0.0, "bidQty": 0, "askQty": 0, "totBuyQty": 0,
                            "totSellQty": 0, "oi": 0, "volume": 0, "change": 0.0}
                base = self.oi_base.get(tok)
                if side["oi"] and (not base or base[0] != day):
                    base = self.oi_base[tok] = (day, side["oi"])
                side["chgOi"] = side["oi"] - base[1] if base else 0
                iv = analytics.implied_vol(side["ltp"], spot, k, T, o) if side["ltp"] else None
                side["iv"] = round(iv * 100, 2) if iv else 0.0
                r[o] = side
            rows.append(r)
        return {"symbol": symbol, "expiry": expiry, "expiries": exps[:8], "spot": round(spot, 2),
                "timestamp": now_ist().strftime("%d-%b-%Y %H:%M:%S"), "source": "ANGEL",
                "step": min((b - a for a, b in zip(strikes, strikes[1:]) if b > a), default=50),
                "rows": rows, "atm": atm}

    # ── candles (indicator history, with volume) ─────────────────────────────
    def candles(self, exchange, token, tf_min, days_back=6):
        """[(epoch, o, h, l, c, v)] for the latest session only."""
        if tf_min not in INTERVAL:
            raise AngelError(f"Angel One has no {tf_min}-minute candles")
        end = now_ist()
        start = end - timedelta(days=days_back)
        data = self._post(CANDLES, {"exchange": exchange, "symboltoken": token, "interval": INTERVAL[tf_min],
                                    "fromdate": start.strftime("%Y-%m-%d 09:15"),
                                    "todate": end.strftime("%Y-%m-%d %H:%M")}, "candles", 2) or []
        out = []
        for row in data:
            ts = datetime.fromisoformat(row[0])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=IST)
            out.append((ts.timestamp(), float(row[1]), float(row[2]), float(row[3]), float(row[4]), int(row[5] or 0)))
        if not out:
            return out
        last_day = datetime.fromtimestamp(out[-1][0], IST).date()
        return [c for c in out if datetime.fromtimestamp(c[0], IST).date() == last_day]

    # ── streaming ────────────────────────────────────────────────────────────
    def subscribe(self, exch_type, tokens):
        new = [t for t in tokens if t and t not in self.want[exch_type]]
        if not new:
            return
        self.want[exch_type].update(new)
        if len(self.want[1]) + len(self.want[2]) > 900:      # Angel caps tokens per connection
            log.warning("Angel One stream: too many tokens subscribed; oldest kept")
        if self.ws_connected:
            self._send_sub(exch_type, new)
        else:
            self.start_stream()

    def _send_sub(self, exch_type, tokens):
        try:
            for i in range(0, len(tokens), 200):
                self.ws.send(json.dumps({"correlationID": "nsets", "action": 1,
                                         "params": {"mode": 3, "tokenList": [{"exchangeType": exch_type,
                                                                              "tokens": tokens[i:i + 200]}]}}))
        except Exception as e:
            log.warning("subscribe failed: %s", e)

    def start_stream(self):
        if self.ws_thread and self.ws_thread.is_alive():
            return
        if not self.configured():
            return
        self.ws_stop.clear()
        self.ws_thread = threading.Thread(target=self._stream_loop, name="angel-stream", daemon=True)
        self.ws_thread.start()

    def _restart_stream(self):
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass

    def stop_stream(self):
        self.ws_stop.set()
        self._restart_stream()

    def _stream_loop(self):
        import websocket   # websocket-client
        backoff = 2
        while not self.ws_stop.is_set():
            try:
                self._ensure_login()
                headers = {"Authorization": "Bearer " + self.jwt, "x-api-key": os.environ["ANGEL_API_KEY"],
                           "x-client-code": os.environ["ANGEL_CLIENT_CODE"], "x-feed-token": self.feed_token}

                def on_open(ws):
                    self.ws_connected = True
                    for et, toks in self.want.items():
                        if toks:
                            self._send_sub(et, list(toks))
                    log.info("Angel One stream connected")

                def on_message(ws, msg):
                    self.ws_last_msg = time.time()
                    if isinstance(msg, bytes):
                        t = parse_packet(msg)
                        if t:
                            prev = self.ticks.get(t["token"], {})
                            prev.update(t)
                            self.ticks[t["token"]] = prev

                def on_error(ws, err):
                    self.last_error = f"stream: {err}"

                def on_close(ws, *a):
                    self.ws_connected = False

                self.ws = websocket.WebSocketApp(WS_URL, header=headers, on_open=on_open, on_message=on_message,
                                                 on_error=on_error, on_close=on_close)
                self.ws.run_forever(ping_interval=10, ping_payload="ping")
                backoff = 2
            except Exception as e:
                self.last_error = f"stream: {e}"
                log.warning("Angel One stream error: %s", e)
            self.ws_connected = False
            if self.ws_stop.wait(backoff):
                break
            backoff = min(backoff * 2, 60)

    def status(self):
        last = self.ws_last_msg
        return {
            "configured": self.configured(),
            "missing": self.missing(),
            "loggedIn": bool(self.jwt),
            "loggedInAt": self.logged_in_at.isoformat() if self.logged_in_at else None,
            "streamConnected": self.ws_connected,
            "lastTickSecondsAgo": round(time.time() - last, 1) if last else None,
            "subscribed": len(self.want[1]) + len(self.want[2]),
            "instruments": len(self.opts),
            "lastError": self.last_error,
        }
