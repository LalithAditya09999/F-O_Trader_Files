import React, { useState } from "react";
import { api } from "../api.js";
import { num, pnlCls, rs, signed } from "../format.js";

export default function Positions({ ctx }) {
  const { state, settings, refresh, toast, openTicket } = ctx;
  const [greeks, setGreeks] = useState(false);
  if (!state) return null;
  const open = state.positions.filter((p) => p.netQty !== 0);
  const closed = state.positions.filter((p) => p.netQty === 0 && p.realizedPaise !== 0);
  const lotOf = (s) => settings?.settings.lot_sizes[s] || 1;

  const exit = async (p) => {
    if (!confirm(`Exit ${p.instrument} (${p.netQty}) at market?`)) return;
    try {
      const r = await api("/positions/square-off", { method: "POST", body: { key: p.key } });
      r.results.forEach((x) => toast(x.status === "FILLED" ? "ok" : "err", `${x.instrument}: ${x.status.toLowerCase()}${x.reason ? ". " + x.reason : ""}`));
    } catch (e) { toast("err", e.message); }
    refresh();
  };
  const exitAll = async () => {
    if (!confirm(`Exit all ${open.length} open positions at market?`)) return;
    try { const r = await api("/positions/square-off", { method: "POST", body: {} }); toast("ok", `Closed ${r.results.length} positions.`); }
    catch (e) { toast("err", e.message); }
    refresh();
  };
  const addStop = (p) => openTicket({
    symbol: p.symbol, expiry: p.expiry, strike: p.strike, optType: p.optType, product: p.product,
    side: p.netQty > 0 ? "SELL" : "BUY", lots: Math.abs(p.netQty) / lotOf(p.symbol), orderType: "SL-M",
    triggerPrice: ((p.ltpPaise / 100) * (p.netQty > 0 ? 0.7 : 1.3)).toFixed(1),
  });

  const total = open.reduce((a, p) => a + p.unrealizedPaise, 0);
  const g = open.reduce((a, p) => { if (p.greeks) for (const k of ["delta", "theta", "vega"]) a[k] += p.greeks[k]; return a; }, { delta: 0, theta: 0, vega: 0 });

  return (
    <section className="panel" aria-labelledby="pos-h">
      <div className="panel-h">
        <h2 id="pos-h">Positions</h2>
        <span className="muted">{open.length} open</span>
        <div className="right">
          <label className="check"><input type="checkbox" checked={greeks} onChange={(e) => setGreeks(e.target.checked)} />Greeks</label>
          {open.length > 0 && <button className="btn sm danger" onClick={exitAll}>Exit all</button>}
        </div>
      </div>
      <div className="scroll">
        <table>
          <thead><tr>
            <th>Instrument</th><th>Product</th><th className="r">Qty</th><th className="r">Avg</th><th className="r">LTP</th><th className="r">P&amp;L</th>
            {greeks && <><th className="r">Delta</th><th className="r">Theta / day</th></>}<th></th>
          </tr></thead>
          <tbody>
            {open.length + closed.length === 0 && <tr><td colSpan={9} className="empty">No positions yet today.</td></tr>}
            {[...open, ...closed].map((p) => {
              const pnl = p.netQty ? p.unrealizedPaise : p.realizedPaise;
              return (
                <tr key={p.key} className={p.netQty ? "" : "muted"}>
                  <td>{p.instrument}{p.expired && <span className="pill warn" style={{ marginLeft: 8 }}>Expired</span>}</td>
                  <td className="muted">{p.product === "MIS" ? "Intraday" : "Overnight"}</td>
                  <td className="r">{p.netQty}</td>
                  <td className="r">{num(p.avgPaise / 100)}</td>
                  <td className="r">{num(p.ltpPaise / 100)}</td>
                  <td className={"r " + pnlCls(pnl)}>{signed(pnl)}</td>
                  {greeks && <><td className="r">{p.greeks ? num(p.greeks.delta, 1) : "—"}</td><td className="r">{p.greeks ? num(p.greeks.theta, 0) : "—"}</td></>}
                  <td className="r">
                    {p.netQty !== 0 && (
                      <span className="row" style={{ justifyContent: "flex-end" }}>
                        <button className="btn sm" onClick={() => addStop(p)}>Add stop-loss</button>
                        <button className="btn sm danger" onClick={() => exit(p)}>Exit</button>
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
          {open.length > 0 && (
            <tfoot><tr>
              <td colSpan={5} className="muted">Open P&amp;L</td>
              <td className={"r " + pnlCls(total)} style={{ fontWeight: 500 }}>{signed(total)}</td>
              {greeks && <><td className="r">{num(g.delta, 1)}</td><td className="r">{num(g.theta, 0)}</td></>}<td></td>
            </tr></tfoot>
          )}
        </table>
      </div>
    </section>
  );
}
