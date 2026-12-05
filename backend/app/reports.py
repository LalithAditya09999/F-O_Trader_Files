"""Performance statistics and exports."""

import csv
import io


def performance(pf):
    closed = pf["closed"]
    pnls = [c["pnlPaise"] for c in closed]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    equity, peak, max_dd = 0, 0, 0
    curve = []
    for c in closed:
        equity += c["pnlPaise"]
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
        curve.append({"ts": c["ts"], "equityPaise": equity})
    n = len(pnls)
    win_rate = len(wins) / n * 100 if n else 0
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = sum(losses) / len(losses) if losses else 0
    by_day = {}
    for c in closed:
        d = c["ts"][:10]
        by_day[d] = by_day.get(d, 0) + c["pnlPaise"]
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "winRate": round(win_rate, 1),
        "avgWinPaise": int(avg_win),
        "avgLossPaise": int(avg_loss),
        "profitFactor": round(sum(wins) / -sum(losses), 2) if losses else None,
        "expectancyPaise": int(sum(pnls) / n) if n else 0,
        "grossPnlPaise": sum(pnls),
        "maxDrawdownPaise": max_dd,
        "largestWinPaise": max(wins) if wins else 0,
        "largestLossPaise": min(losses) if losses else 0,
        "equityCurve": curve,
        "byDay": [{"day": d, "pnlPaise": v} for d, v in sorted(by_day.items())],
    }


def to_csv(rows, columns):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(columns)
    for r in rows:
        w.writerow([r.get(c) for c in columns])
    return buf.getvalue()
