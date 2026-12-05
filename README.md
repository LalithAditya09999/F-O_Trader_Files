# NSE Options Trading Terminal (paper trading)

Personal trading terminal and **alert system** for NIFTY / BANKNIFTY / FINNIFTY / MIDCPNIFTY
options. It runs the trader's own TradingView indicators on live data and alerts on
the signals he chooses. It also has a full paper-trading desk with risk controls.

> Paper trading only. No real orders are sent. Signals are analytics, not advice.

---

## Run it

```
pip install -r requirements.txt
cd frontend
npm install
npm run build
cd ..
python run.py
```

Open **http://127.0.0.1:8000**. Options: `python run.py --port 8000 --data-dir D:\trading-data`.

Frontend development with hot reload: `python run.py` in one terminal and
`cd frontend && npm run dev` in another, then open http://localhost:5173.

---

## What's in it

| Screen | What it does |
|---|---|
| **Terminal** | Live option chain (OI bars, ΔOI, IV, delta, bid/ask), market summary (PCR, max pain, support/resistance, ATM IV, expected move, positioning bias), one-click B/S into the order ticket, positions with Greeks, working orders |
| **Indicator** | The trader's merged TradingView indicator on live data: selected option **and** the opposite option at the same strike and expiry. Each line group (IV/TV, CallIV/PutIV, ATM-ITM safe middle line, Premium/Entry/T1/T2) has its own panel, so lines and labels never overlap the candles or each other. All script inputs are editable and saved |
| **Alerts** | The core feature. Indicator signals (BUY, SELL, T1 reached, EXIT, DRB buys, Call/Put IV crossovers, STRONG CALL/PUT, VWAP follow-through, mid-line), premium zones (the original ₹170–178 ATM alert carries over), spot levels, PCR and P&L. Delivered as on-screen toast + sound, desktop notifications, and Telegram (optional) |
| **Strategy Builder** | Defined-risk templates (spreads, condors, butterflies, straddles/strangles), payoff at expiry and today, breakevens, POP, net Greeks, one-click basket order. Also a risk graph of open positions |
| **Orders & Trades** | Order book with modify/cancel, trade book with charges, CSV export |
| **Risk Center** | All risk limits plus the list of conduct and compliance guards |
| **Journal** | Every trade's reason and state of mind are recorded automatically; add post-trade lessons |
| **Performance** | Win rate, profit factor, expectancy, drawdown, equity curve, P&L by day, charges paid |
| **Audit Trail** | Append-only, hash-chained log of every action, with a one-click integrity check |
| **Settings** | Data source (Angel One / NSE / simulated) with connection test, lot sizes, freeze quantities, charges model, paper capital, reset |

### Data sources
- **NSE** (delayed, public site API `option-chain-v3`). The old `option-chain-indices`
  endpoint that the first dashboard used now returns 404.
- **Simulated market**: a live-moving market for practice at any time (nights, weekends).
- **Auto** (default): NSE when reachable, simulated otherwise.

Indicator history comes from NSE's intraday chart API for the contract and the index.
That history has **no volume**, so on NSE data the volume-based items (buy/sell volume,
delta, VWAP weighting) fall back and are labelled as such in the UI.

---

## The trader's indicators

Original scripts are in `docs/trader-scripts/`:

- **A**: Smart Nifty Option Indicator DRB V2 (selected strike details)
- **B**: LIVE ATM Average Time Value Dashboard with ITM Lines, and **C**: Premium Wala
- **M**: the merged "Visual Compression" script
- **M2**: "Merged … + Signals", the latest version and the **default signal rules**:
  filtered BUY / SELL and a T1 marker. See `docs/trader-scripts/SIGNAL_GUIDE.md`.

The port in `backend/app/indicator.py` keeps the logic **unchanged by default**, as the
trader asked. Points the trader may want to decide on (each is a setting, nothing was
changed silently):

1. **IV formula.** The scripts use `IV = |spot − strike|` for both calls and puts. For an
   out-of-the-money option this is not its intrinsic value: an OTM call's intrinsic value
   is 0, but the formula gives a positive number. Setting: *IV formula → Per side*.
2. **CallIV/PutIV crossover** at the same strike happens exactly when spot crosses the strike.
3. **BUY's "Premium > 80% of T1" filter never blocks a signal** at the default T1
   multiplier (1.2): 0.96 × Entry is always below a premium that has just crossed Entry.
4. **"Call IV > Put IV" at the same strike just means spot > strike.** So BUY can only fire
   on strikes below spot and SELL only on strikes above spot (confirmed on NSE data).
5. **T1** marks every bar while Premium ≥ Target 1, as in the script. Alerts fire only on
   the first bar it is reached.
6. **Pre-open level** was a fixed 25000 input in script A. Here it defaults to the session's
   first spot value and can be typed in.
7. The **probability** in script A uses a placeholder pivot term (`close > open ? 0.75 : 0.25`,
   marked "dummy" in the script). It is reproduced as written.

---

## Angel One live data (recommended)

NSE's public website gives one option price every ~10 s and no volume. Angel One's
SmartAPI streams prices as they trade, with volume, and gives intraday candles for the
indicator. Choose **Settings → Data source → Angel One**. If Angel One fails, the app
shows delayed NSE data with a warning banner; it never switches to simulated prices.

**One-time setup by the account holder (the trader):**
1. Log in at **https://smartapi.angelone.in** with the Angel One client ID → *My Apps* →
   create an app (type: Trading/Market feeds). Copy the **API key**.
2. Open **https://smartapi.angelone.in/enable-totp**, enable TOTP, and copy the **secret
   text** shown under the QR code (also scan the QR into an authenticator app).
3. On the machine that runs the server, set (PowerShell):
   ```
   $env:ANGEL_API_KEY = "<api key>"
   $env:ANGEL_CLIENT_CODE = "<client id>"
   $env:ANGEL_MPIN = "<4-digit MPIN>"
   $env:ANGEL_TOTP_SECRET = "<TOTP secret>"
   python run.py
   ```
4. **Settings → Angel One market data → Test connection**: it should show NIFTY spot, an
   ATM call price with volume, and today's candle count.

**Security:** SmartAPI has no read-only key; these four values can place trades on the
account. They are read from environment variables only, never stored in the database or
sent to the browser. Keep the server private (it listens on 127.0.0.1) and never commit them.

What it uses: login with TOTP (renewed daily), the instrument list (downloaded once a day),
FULL quotes for the visible strikes (batches of 50, rate-limited), WebSocket 2.0 streaming
in SnapQuote mode (LTP, best bid/ask, volume, OI), and intraday candles for the indicator.
Implemented from Angel's official `smartapi-python` 1.5.5, except that TLS certificates are
verified (the SDK disables that).

**Tested offline only** (no credentials yet): TOTP against the RFC 6238 test vectors,
the binary feed decoder, the instrument index against Angel's real list, and the
chain/indicator against mocked responses. The first live login is the real test.

## Telegram alerts (phone)

1. In Telegram, message **@BotFather** → `/newbot` → copy the token.
2. Send your new bot any message, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
3. Set them before starting the server (PowerShell):
   ```
   $env:TELEGRAM_BOT_TOKEN = "<token>"
   $env:TELEGRAM_CHAT_ID = "<chat id>"
   python run.py
   ```
The Alerts screen shows "Telegram ✓" when it is configured.

---

## Risk and conduct guards

Kill switch (auto-trips at the daily loss limit and locks the day). Exits are never
blocked. Lot-size, fat-finger, funds and margin checks. Self-trade (wash trade)
prevention. Cancel-ratio spoofing warning. Order-rate throttle (SEBI retail-algo limit:
10 orders/sec). Algo tag on every order. Freeze-quantity slicing. No naked shorts by
default. Mandatory trade reason. Losing-streak cool-off. Risk limits are locked while
tilted. Tamper-evident audit trail.

**Verify lot sizes and freeze quantities against the latest NSE circulars**
(Settings screen). Defaults: NIFTY 65, BANKNIFTY 30, FINNIFTY 60, MIDCPNIFTY 120.

---

## Project layout

```
run.py                     start the server
backend/app/
  main.py                  API + background market loop (every 2 s)
  marketdata.py            NSE client + simulated market
  indicator.py             trader's TradingView indicators (port)
  alerts.py, notifier.py   alert rules, desktop/Telegram delivery
  oms.py                   order management (brackets, OCO, slicing, baskets, kill switch)
  risk.py                  pre-trade risk and conduct checks
  portfolio.py             positions, P&L, charges, margin (money in integer paise)
  analytics.py             Black-Scholes, Greeks, IV, chain analytics, payoff
  brokers/                 paper broker; Dhan / Angel One placeholders (not enabled)
  audit.py, reports.py, db.py, config.py
frontend/                  React + Vite UI (npm run build → frontend/dist)
docs/trader-scripts/       the trader's original Pine Scripts
legacy/                    the original dashboard.html + server.py
data/trading.db            created on first run (orders, trades, alerts, journal, audit)
```

## Not built yet
- Live order routing (Dhan / Angel One): needs the trader's API keys and SEBI algo
  registration via the broker.
- Login: the server listens on 127.0.0.1 only. Add authentication before exposing it
  on any network.
- Exchange holiday calendar (market hours check covers weekdays 09:15–15:30 IST only).

## Sharing a preview link

The server is local-only. To let someone else try it, put it behind an access key and a tunnel:

```powershell
$env:NSE_TS_ACCESS_KEY = "<a long random key>"
python run.py --port 8090 --data-dir data/share     # separate database from your own
tailscale funnel --bg 8090                          # or: ngrok http 8090
```

Send `https://<your-funnel-address>/?key=<the key>`. The key is swapped for a cookie (60 days)
and removed from the address bar; without it every page and API call returns 401. On a phone,
"Add to Home screen" installs it as the **DRB Desk** app. The link works only while this
computer is on and the server is running. Stop sharing with `tailscale funnel reset`.

## Hosting on Render (always-on link)

`Dockerfile` builds the front end and serves everything from one Python process; `render.yaml`
is the blueprint. Push this folder to its own (private) GitHub repo, then in Render choose
**New > Blueprint** and pick the repo. Render generates `NSE_TS_ACCESS_KEY`; share
`https://<service>.onrender.com/?key=<that key>`. `run.py` refuses to listen publicly without a key.

Free plan caveats: the service sleeps after 15 minutes idle (first visit then takes ~1 minute,
and alerts don't run while asleep), and the disk is wiped on every restart or deploy, so paper
trades and settings reset. A paid instance with a persistent disk mounted at `/app/data` keeps them.
NSE often blocks cloud servers' IPs; if it does, the app shows the simulated market, and Angel One
(see above) is the reliable live feed from a server.
