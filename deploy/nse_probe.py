"""
Can this machine's IP read the NSE endpoints the trading terminal needs?
Uses the same HTTP client and headers as the app (backend/app/marketdata.py).
Read-only. Usage:  python3 nse_probe.py      (needs: pip install requests, or apt install python3-requests)
"""
import re
import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept": "application/json, text/plain, */*",
                  "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/option-chain"})
try:
    print("Public IP:", requests.get("https://api.ipify.org", timeout=10).text)
except Exception as e:
    print("Public IP: unknown", e)

ok = True


def probe(name, url, need_json=True):
    global ok
    try:
        r = s.get(url, timeout=20)
        is_json = "json" in r.headers.get("content-type", "")
        print(f"{name:32} HTTP {r.status_code}  {len(r.content):8} bytes  {'json' if is_json else 'html'}")
        if need_json and not (r.status_code == 200 and is_json):
            ok = False
        return r
    except Exception as e:
        print(f"{name:32} FAILED  {e}")
        ok = False
        return None


probe("home page (cookies)", "https://www.nseindia.com/", need_json=False)
probe("option-chain page", "https://www.nseindia.com/option-chain", need_json=False)
r = probe("expiries (contract-info)", "https://www.nseindia.com/api/option-chain-contract-info?symbol=NIFTY")
exp = None
if r is not None and r.status_code == 200:
    m = re.search(r'"(\d\d-[A-Z][a-z]{2}-20\d\d)"', r.text)
    exp = m.group(1) if m else None
print("  nearest expiry:", exp)
if exp:
    r = probe("option chain v3", f"https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol=NIFTY&expiry={exp}")
    if r is not None and r.status_code == 200:
        try:
            print("  spot:", r.json()["records"]["underlyingValue"])
        except Exception:
            pass
probe("NIFTY intraday (indicator)", "https://www.nseindia.com/api/chart-databyindex-dynamic?index=NIFTY%2050&type=index")
print("\nRESULT:", "PASS - NSE data is reachable from this IP" if ok else "BLOCKED - NSE refuses this IP (or network error)")
