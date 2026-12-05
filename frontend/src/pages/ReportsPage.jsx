import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { num, pnlCls, rs, signed } from "../format.js";
import { HourTable } from "./WatchPage.jsx";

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

const pct = (v) => (v == null ? "—" : (v > 0 ? "+" : "") + num(v, 2) + "%");
const day = (d) => (d ? new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const iso = (d) => d.toISOString().slice(0, 10);

export default function ReportsPage({ ctx }) {
  const { toast } = ctx;
  const [r, setR] = useState(null);
  const [range, setRange] = useState({ start: "", end: "" });

  useEffect(() => {
    const q = new URLSearchParams();
    if (range.start) q.set("start", range.start);
    if (range.end) q.set("end", range.end);
    api("/reports/performance" + (q.toString() ? "?" + q : "")).then(setR).catch((e) => toast("err", e.message));
  }, [range.start, range.end]); // eslint-disable-line

  if (!r) return <div className="empty">Loading…</div>;
  const a = r.account;
  const today = new Date();
  const presets = [
    ["All", "", ""],
    ["This month", iso(new Date(today.getFullYear(), today.getMonth(), 1)), iso(today)],
    ["Last 30 days", iso(new Date(today - 29 * 864e5)), iso(today)],
    ["Last 90 days", iso(new Date(today - 89 * 864e5)), iso(today)],
  ];
  const has = r.trades > 0;
  const w = r.worstDay;

  const tiles = [
    ["Total trades", has ? r.trades : "0", "", has ? `over ${r.tradingDays} trading day${r.tradingDays === 1 ? "" : "s"}` : "no closed trades in this period"],
    ["Winning trades", r.wins, has && r.wins ? "green" : "muted", has ? `avg win ${rs(r.avgWinPaise, 0)}` : ""],
    ["Losing trades", r.losses, has && r.losses ? "red" : "muted", has ? `avg loss ${rs(r.avgLossPaise, 0)}` : ""],
    ["Winning %", has ? r.winRate + "%" : "—", !has ? "muted" : r.isGood ? "green" : "red",
      has ? (r.isGood ? `above ${r.goodWinRate}%: good strategy` : `below the ${r.goodWinRate}% mark`) : `good strategy: above ${r.goodWinRate}%`],
    ["Net result", has ? signed(r.netPnlPaise) : "—", has ? pnlCls(r.netPnlPaise) : "muted",
      has ? `${pct(r.netPct)} of ${rs(r.capitalPaise, 0)} · after ${rs(r.chargesPaise, 0)} charges` : `on ${rs(r.capitalPaise, 0)} capital`],
    ["Maximum drawdown", has && r.maxDrawdownPaise ? rs(r.maxDrawdownPaise, 0) : "—", has && r.maxDrawdownPaise ? "red" : "muted",
      has && r.maxDrawdownPaise ? `${pct(r.maxDrawdownPct)} · ${day(r.maxDrawdownFrom?.slice(0, 10))} to ${day(r.maxDrawdownTo?.slice(0, 10))}` : "biggest fall from a peak"],
    ["Worst day", w && w.pnlPaise < 0 ? signed(w.pnlPaise) : "—", w && w.pnlPaise < 0 ? "red" : "muted",
      w && w.pnlPaise < 0 ? `${pct(w.pct)} on ${day(w.day)} · ${w.trades} trade${w.trades === 1 ? "" : "s"}` : "no losing day"],
    ["Profit factor", r.profitFactor ?? "—", r.profitFactor == null ? "muted" : r.profitFactor >= 1 ? "green" : "red", "total won ÷ total lost"],
  ];

  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="card">
        <div className="card-h">
          <h3>Performance summary</h3>
          <span className="small muted">
            {has ? `${day(r.periodFrom)} to ${day(r.periodTo)}` : "No closed trades yet"} · capital {rs(r.capitalPaise, 0)}
          </span>
        </div>
        <div className="card-b row wrap" style={{ gap: 6, paddingBottom: has ? 0 : undefined }}>
          {presets.map(([l, s0, e0]) => (
            <button key={l} className={"btn sm " + (range.start === s0 && range.end === e0 ? "" : "ghost")} onClick={() => setRange({ start: s0, end: e0 })}>{l}</button>
          ))}
          <label className="small muted">From</label>
          <input type="date" value={range.start} max={range.end || undefined} onChange={(e) => setRange({ ...range, start: e.target.value })} style={{ width: 140 }} />
          <label className="small muted">To</label>
          <input type="date" value={range.end} min={range.start || undefined} onChange={(e) => setRange({ ...range, end: e.target.value })} style={{ width: 140 }} />
        </div>
        {has && (
          <div className="card-b">
            <div className={"msg " + (r.isGood && r.netPnlPaise >= 0 ? "ok" : "warn")}>
              From {day(r.periodFrom)} to {day(r.periodTo)}: <b>{r.trades}</b> trades, <b>{r.wins}</b> won and <b>{r.losses}</b> lost, a winning
              rate of <b>{r.winRate}%</b> ({r.isGood ? "above" : "below"} the {r.goodWinRate}% mark). Net result <b>{signed(r.netPnlPaise)}</b> ({pct(r.netPct)}) on {rs(r.capitalPaise, 0)}, so
              the account stands at <b>{rs(r.endingCapitalPaise, 0)}</b>.
            </div>
          </div>
        )}
      </div>

      <div className="grid cols-4">
        {tiles.map(([l, v, c, s]) => <div key={l} className="stat"><div className="l">{l}</div><div className={"v " + c} style={{ fontSize: 18 }}>{v}</div><div className="s">{s}</div></div>)}
      </div>

      <div className="grid cols-2" style={{ alignItems: "start" }}>
        <div className="card"><div className="card-h"><h3>Equity curve (closed trades)</h3>
          <div className="right"><a className="btn sm ghost" href="/api/reports/trades.csv">Export trades CSV</a></div></div>
          <div className="card-b"><EquityCurve points={r.equityCurve} /></div></div>
        <div className="card"><div className="card-h"><h3>Result by day</h3></div>
          <table>
            {r.byDay.length > 0 && <thead><tr><th className="l">Day</th><th>Trades</th><th>Charges</th><th>Net</th><th>% of account</th></tr></thead>}
            <tbody>
              {r.byDay.length === 0 && <tr><td className="l empty">No closed trades in this period.</td></tr>}
              {r.byDay.map((d) => (
                <tr key={d.day} style={w && d.day === w.day && w.pnlPaise < 0 ? { background: "rgba(196,36,42,0.06)" } : undefined}>
                  <td className="l">{day(d.day)}{w && d.day === w.day && w.pnlPaise < 0 ? <span className="small red"> · worst day</span> : null}</td>
                  <td>{d.trades}</td><td className="muted">{rs(d.chargesPaise, 0)}</td>
                  <td className={pnlCls(d.pnlPaise)}>{signed(d.pnlPaise)}</td><td className={pnlCls(d.pct)}>{pct(d.pct)}</td>
                </tr>))}
            </tbody></table></div>
      </div>

      {has && <div className="card"><div className="card-b" style={{ paddingTop: 4 }}><HourTable rows={r.byHour} note="by the hour each trade closed · profitable = net gain and winning % above 35%" /></div></div>}

      <div className="card"><div className="card-h"><h3>Trades</h3>
        <span className="small muted">invested = entry price × quantity · profit = points × quantity</span></div>
        <div className="table-wrap" style={{ maxHeight: 420 }}>
          <table><thead><tr><th className="l">Closed</th><th className="l">Instrument</th><th>Dir</th><th>Qty</th><th>Entry</th><th>Exit</th><th>Invested</th><th>Points</th><th>P&amp;L</th><th>Return</th></tr></thead>
            <tbody>{r.closed.length === 0 && <tr><td colSpan={10} className="l empty">No closed trades in this period. Each trade appears here once its position is closed.</td></tr>}{r.closed.map((c, i) => (
              <tr key={i}><td className="l muted">{c.ts.slice(0, 16).replace("T", " ")}</td><td className="l">{c.instrument}</td><td>{c.direction}</td><td>{c.qty}</td>
                <td>{rs(c.entryPaise)}</td><td>{rs(c.exitPaise)}</td><td>{rs(c.investedPaise, 0)}</td>
                <td className={pnlCls(c.points)}>{c.points > 0 ? "+" : ""}{num(c.points, 2)}</td>
                <td className={pnlCls(c.pnlPaise)}>{signed(c.pnlPaise)}</td><td className={pnlCls(c.returnPct)}>{pct(c.returnPct)}</td></tr>))}
            </tbody></table></div></div>
      <div className="small muted">Account now: {rs(a.equityPaise, 0)} equity · {rs(a.chargesTotalPaise, 0)} total charges paid.</div>
    </div>
  );
}
