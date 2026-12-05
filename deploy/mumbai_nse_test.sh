#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Test whether NSE allows data requests from a Google Cloud VM in Mumbai.
#
# Run in Google Cloud Shell (https://shell.cloud.google.com), which is already
# logged in to your account:
#
#   1. Upload this file (Cloud Shell menu ⋮ → Upload) or paste it into a file.
#   2. bash mumbai_nse_test.sh <your-project-id>            # test, then delete the VM
#      bash mumbai_nse_test.sh <your-project-id> --keep     # keep the VM afterwards
#
# Creates: one e2-micro VM "nse-probe" in asia-south1-a (Mumbai), Debian 12.
# Cost: about ₹1 for a 10-minute test. The VM is deleted at the end unless --keep.
# The VM only downloads public NSE pages; nothing else is sent anywhere.
# ---------------------------------------------------------------------------
set -euo pipefail

PROJECT="${1:?usage: bash mumbai_nse_test.sh <project-id> [--keep]}"
KEEP="${2:-}"
ZONE="asia-south1-a"
VM="nse-probe"

gcloud config set project "$PROJECT" >/dev/null
gcloud services enable compute.googleapis.com --quiet

STARTUP=$(cat <<'EOS'
#!/bin/bash
apt-get update -qq && apt-get install -y -qq python3-requests >/dev/null
cat > /tmp/nse_probe.py <<'PY'
import re, requests
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept": "application/json, text/plain, */*",
                  "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/option-chain"})
ok = True
def probe(name, url, need_json=True):
    global ok
    try:
        r = s.get(url, timeout=20)
        j = "json" in r.headers.get("content-type", "")
        print(f"NSEPROBE {name:30} HTTP {r.status_code} {len(r.content):9} bytes {'json' if j else 'html'}", flush=True)
        if need_json and not (r.status_code == 200 and j): ok = False
        return r
    except Exception as e:
        print(f"NSEPROBE {name:30} FAILED {e}", flush=True); ok = False
try: print("NSEPROBE public IP", requests.get("https://api.ipify.org", timeout=10).text, flush=True)
except Exception: pass
probe("home page", "https://www.nseindia.com/", False)
probe("option-chain page", "https://www.nseindia.com/option-chain", False)
r = probe("expiries", "https://www.nseindia.com/api/option-chain-contract-info?symbol=NIFTY")
exp = None
if r is not None and r.status_code == 200:
    m = re.search(r'"(\d\d-[A-Z][a-z]{2}-20\d\d)"', r.text); exp = m.group(1) if m else None
if exp: probe("option chain v3", f"https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol=NIFTY&expiry={exp}")
probe("NIFTY intraday", "https://www.nseindia.com/api/chart-databyindex-dynamic?index=NIFTY%2050&type=index")
print("NSEPROBE RESULT", "PASS" if ok else "BLOCKED", flush=True)
PY
# run three times, 60 s apart, to catch intermittent blocking
for i in 1 2 3; do python3 /tmp/nse_probe.py > /dev/ttyS0 2>&1; sleep 60; done
echo "NSEPROBE DONE" > /dev/ttyS0
EOS
)

echo "Creating $VM in $ZONE (Mumbai)…"
gcloud compute instances create "$VM" --zone "$ZONE" --machine-type e2-micro \
  --image-family debian-12 --image-project debian-cloud --boot-disk-size 10GB \
  --metadata startup-script="$STARTUP" --quiet >/dev/null

echo "Waiting for the probe to finish (about 4 minutes)…"
for _ in $(seq 1 40); do
  sleep 15
  OUT=$(gcloud compute instances get-serial-port-output "$VM" --zone "$ZONE" 2>/dev/null | grep "NSEPROBE" || true)
  if grep -q "NSEPROBE DONE" <<<"$OUT"; then break; fi
done

echo
echo "=================== RESULTS (3 runs) ==================="
grep "NSEPROBE" <<<"$OUT" | sed 's/.*NSEPROBE /  /' | grep -v DONE || echo "  no output (startup script did not finish)"
echo "========================================================"

if [ "$KEEP" != "--keep" ]; then
  echo "Deleting $VM…"
  gcloud compute instances delete "$VM" --zone "$ZONE" --quiet
  echo "Deleted."
else
  echo "Kept $VM running (it costs money while it runs). Delete later with:"
  echo "  gcloud compute instances delete $VM --zone $ZONE"
fi
