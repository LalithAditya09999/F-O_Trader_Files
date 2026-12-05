"""
Start the trading system:   python run.py        then open http://127.0.0.1:8000

Options:
  --port 8000            port to serve on
  --data-dir PATH        where the SQLite database lives (default: ./data)
  --host 127.0.0.1       interface to bind; anything public needs NSE_TS_ACCESS_KEY set

Hosts such as Render pass the port in $PORT; it is used when --port is not given.
"""

import argparse
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="NSE Options Trading System (paper)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("NSE_TS_PORT") or os.environ.get("PORT") or "8000"))
    ap.add_argument("--host", default=None)
    ap.add_argument("--data-dir", default=None)
    args = ap.parse_args()
    if args.host:
        os.environ["NSE_TS_HOST"] = args.host
    if os.environ.get("NSE_TS_HOST", "127.0.0.1") not in ("127.0.0.1", "localhost", "::1")             and not os.environ.get("NSE_TS_ACCESS_KEY", "").strip():
        sys.exit("Refusing to listen publicly without NSE_TS_ACCESS_KEY: anyone could use the app.")
    if args.data_dir:
        os.environ["NSE_TS_DATA_DIR"] = str(Path(args.data_dir).resolve())
    os.environ["NSE_TS_PORT"] = str(args.port)

    sys.path.insert(0, str(Path(__file__).parent / "backend"))
    import uvicorn
    from app.config import HOST, PORT, DB_PATH

    print("=" * 60)
    print("  NSE Options Trading System  (PAPER TRADING)")
    print(f"  Open:     http://{HOST}:{PORT}")
    print(f"  Database: {DB_PATH}")
    print("=" * 60)
    uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="warning")
