"""
Measure how fresh NSE's public data is DURING MARKET HOURS (Mon–Fri 09:15–15:30 IST).

Polls every 3 s for 10 minutes (about 200 requests per endpoint, gentle on NSE) and reports:
  • option chain: how often its timestamp / prices actually change, and how far its
    "timestamp" field lags the real clock
  • option contract chart: age of its newest point (= delay vs real time)
  • spot chart: age of its newest point

Usage:  python nse_latency.py            (optional: --minutes 5 --strike 25700)
"""

import argparse
import statistics as st
import time
from datetime import datetime, timedelta, timezone

import requests

IST = timezone(timedelta(hours=5, minutes=30))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

ap = argparse.ArgumentParser()
ap.add_argument("--minutes", type=float, default=10)
ap.add_argument("--strike", type=int, default=None, help="defaults to ATM")
ap.add_argument("--every", type=float, default=3.0)
a = ap.parse_args()

s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept": "application/json, text/plain, */*",
                  "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/option-chain"})
s.get("https://www.nseindia.com", timeout=10)
s.get("https://www.nseindia.com/option-chain", timeout=10)

exp = s.get("https://www.nseindia.com/api/option-chain-contract-info?symbol=NIFTY", timeout=15).json()["expiryDates"][0]
chain_url = f"https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol=NIFTY&expiry={exp}"
first = s.get(chain_url, timeout=15).json()
spot0 = first["records"]["underlyingValue"]
strike = a.strike or int(round(spot0 / 50) * 50)
d = datetime.strptime(exp, "%d-%b-%Y").strftime("%d-%m-%Y")
opt_url = f"https://www.nseindia.com/api/chart-databyindex?index=OPTIDXNIFTY{d}CE{strike}.00"
spot_url = "https://www.nseindia.com/api/chart-databyindex-dynamic?index=NIFTY%2050&type=index"
print(f"Expiry {exp}, strike {strike} CE. Polling every {a.every}s for {a.minutes} min…\n")


def now_ist():
    return datetime.now(IST)


def chart_age(url):
    g = s.get(url, timeout=20).json().get("grapthData") or []
    if not g:
        return None
    newest = datetime.fromtimestamp(g[-1][0] / 1000 - 19800, IST)   # NSE stores IST as UTC
    return (now_ist() - newest).total_seconds()


chain_lags, chain_changes, last_sig, last_change_at, change_gaps = [], 0, None, None, []
opt_ages, spot_ages, errors = [], [], 0
end = time.time() + a.minutes * 60
n = 0
while time.time() < end:
    n += 1
    try:
        rec = s.get(chain_url, timeout=15).json()["records"]
        ts = datetime.strptime(rec["timestamp"], "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        chain_lags.append((now_ist() - ts).total_seconds())
        sig = (rec["timestamp"], rec["underlyingValue"])
        if last_sig is not None and sig != last_sig:
            chain_changes += 1
            if last_change_at:
                change_gaps.append(time.time() - last_change_at)
            last_change_at = time.time()
        last_sig = sig
        if n % 3 == 0:   # charts are larger; sample them less often
            age = chart_age(opt_url)
            if age is not None:
                opt_ages.append(age)
            age = chart_age(spot_url)
            if age is not None:
                spot_ages.append(age)
    except Exception as e:
        errors += 1
        print("  error:", e)
    time.sleep(a.every)


def summary(name, xs, unit="s"):
    if not xs:
        print(f"{name:42} no data")
        return
    xs = sorted(xs)
    print(f"{name:42} median {st.median(xs):6.1f}{unit}   p90 {xs[int(len(xs) * .9)]:6.1f}{unit}   max {xs[-1]:6.1f}{unit}")


print(f"\nRequests: {n} chain polls, {errors} errors")
summary("Option chain: delay of its timestamp", chain_lags)
summary("Option chain: time between updates", change_gaps)
summary("Option contract chart: age of newest point", opt_ages)
summary("NIFTY spot chart: age of newest point", spot_ages)
print("\nIf the market was closed, the delays above are just the time since the close.")
