import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { num, pnlCls, rs, signed } from "../format.js";

function EquityCurve({ points }) {
  if (points.length < 2) return <div className="empty">Close a few trades to see the equity curve.</div>;
  const W = 800, H = 220, P = 40;
  const ys = points.map((p) => p.equityPaise / 100);
  const lo = Math.min(0, ...ys), hi = Math.max(0, ...ys);
  const sx = (i) => P + (i / (points.length - 1)) * (W - P - 10);
  const sy = (v) => 10 + ((hi - v) / (hi - lo || 1)) * (H - 30);
  const d = ys.map((v, i) => `${i ? "L" : "M"}${sx(i)},${sy(v)}`).join("");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }}>
      <line x1={P} x2={W - 10} y1={sy(0)} y2={sy(0)} stroke="#9aa0a6" />
      <text x={P - 4} y={sy(hi) + 4} fill="#6b6b6b" fontSize="11" textAnchor="end">{num(hi, 0)}</text>
      <text x={P - 4} y={sy(lo) + 4} fill="#6b6b6b" fontSize="11" textAnchor="end">{num(lo, 0)}</text>
      <path d={d} fill="none" stroke={ys[ys.length - 1] >= 0 ? "#247b50" : "#c4242a"} strokeWidth="2" />
    </svg>
  );
}

export default function ReportsPage({ ctx }) {
  const { toast } = ctx;
  const [r, setR] = useState(null);
  useEffect(() => { api("/reports/performance").then(setR).catch((e) => toast("err", e.message)); }, []); // eslint-disable-line
  if (!r) return <div className="empty">Loading…</div>;
  const a = r.account;
  const tiles = [
    ["Total P&L (net)", signed(a.totalPnlPaise), pnlCls(a.totalPnlPaise), `equity ${rs(a.equityPaise, 0)}`],
    ["Closed trades", r.trades, "", `${r.wins} won · ${r.losses} lost`],
    ["Win rate", r.trades ? r.winRate + "%" : "—", !r.trades ? "" : r.winRate >= 50 ? "green" : "red", r.trades ? "" : "no closed trades"],
    ["Profit factor", r.profitFactor ?? "—", r.profitFactor == null ? "" : r.profitFactor >= 1 ? "green" : "red", "gross wins ÷ gross losses"],
    ["Expectancy / trade", signed(r.expectancyPaise), pnlCls(r.expectancyPaise), "before charges"],
    ["Max drawdown", rs(r.maxDrawdownPaise, 0), r.maxDrawdownPaise < 0 ? "red" : "", "peak-to-trough, closed trades"],
    ["Avg win / avg loss", `${rs(r.avgWinPaise, 0)} / ${rs(r.avgLossPaise, 0)}`, "", ""],
    ["Charges paid", rs(a.chargesTotalPaise, 0), "", "brokerage, STT, exchange, GST, stamp"],
  ];
  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="grid cols-4">
        {tiles.map(([l, v, c, s]) => <div key={l} className="stat"><div className="l">{l}</div><div className={"v " + c} style={{ fontSize: 18 }}>{v}</div><div className="s">{s}</div></div>)}
      </div>
      <div className="grid cols-2" style={{ alignItems: "start" }}>
        <div className="card"><div className="card-h"><h3>Equity curve (closed trades)</h3>
          <div className="right"><a className="btn sm ghost" href="/api/reports/trades.csv">Export trades CSV</a></div></div>
          <div className="card-b"><EquityCurve points={r.equityCurve} /></div></div>
        <div className="card"><div className="card-h"><h3>P&amp;L by day</h3></div>
          <table><tbody>
            {r.byDay.length === 0 && <tr><td className="l empty">No closed trades yet.</td></tr>}
            {r.byDay.map((d) => <tr key={d.day}><td className="l">{d.day}</td><td className={pnlCls(d.pnlPaise)}>{signed(d.pnlPaise)}</td></tr>)}
          </tbody></table></div>
      </div>
      <div className="card"><div className="card-h"><h3>Closed round-trips</h3></div>
        <div className="table-wrap" style={{ maxHeight: 420 }}>
          <table><thead><tr><th className="l">Closed</th><th className="l">Instrument</th><th>Dir</th><th>Qty</th><th>Entry</th><th>Exit</th><th>P&amp;L</th></tr></thead>
            <tbody>{r.closed.length === 0 && <tr><td colSpan={7} className="l empty">No closed trades yet. Each trade appears here once its position is closed.</td></tr>}{r.closed.map((c, i) => (
              <tr key={i}><td className="l muted">{c.ts.slice(0, 19).replace("T", " ")}</td><td className="l">{c.instrument}</td><td>{c.direction}</td><td>{c.qty}</td>
                <td>{rs(c.entryPaise)}</td><td>{rs(c.exitPaise)}</td><td className={pnlCls(c.pnlPaise)}>{signed(c.pnlPaise)}</td></tr>))}
            </tbody></table></div></div>
    </div>
  );
}
