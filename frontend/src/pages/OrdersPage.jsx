import React, { useState } from "react";
import OrdersTable from "../components/OrdersTable.jsx";
import Positions from "../components/Positions.jsx";
import { num, pnlCls, rs, signed, time } from "../format.js";

export default function OrdersPage({ ctx }) {
  const { state } = ctx;
  const [tab, setTab] = useState("positions");
  const open = state?.positions.filter((p) => p.netQty) || [];
  const working = state?.orders.filter((o) => ["OPEN", "TRIGGER_PENDING", "PENDING"].includes(o.status)).length || 0;
  const trades = state?.trades || [];
  const acct = state?.account;

  const tabs = [["positions", `Positions (${open.length})`], ["open", `Open orders (${working})`], ["history", "Order history"], ["trades", `Trades (${trades.length})`]];

  return (
    <div className="stack">
      <div className="title-row">
        <div>
          <h1>Orders</h1>
          <p className="sub">
            {acct ? <>Today <span className={pnlCls(acct.dayPnlPaise)}>{signed(acct.dayPnlPaise)}</span> after {rs(acct.chargesTodayPaise)} in charges · {open.length} open position{open.length === 1 ? "" : "s"}</> : "Loading…"}
          </p>
        </div>
        <div className="actions"><a className="btn sm" href="/api/reports/trades.csv">Download trades (CSV)</a></div>
      </div>
      <div className="tabs" role="tablist">
        {tabs.map(([id, l]) => <button key={id} role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>{l}</button>)}
      </div>
      {tab === "positions" && <Positions ctx={ctx} />}
      {tab === "open" && <OrdersTable ctx={ctx} onlyWorking />}
      {tab === "history" && <OrdersTable ctx={ctx} />}
      {tab === "trades" && (
        <section className="panel" aria-label="Trades today">
          <div className="scroll"><table>
            <thead><tr><th>Time</th><th>Instrument</th><th>Side</th><th className="r">Qty</th><th className="r">Price</th><th className="r">Value</th><th className="r">Charges</th></tr></thead>
            <tbody>
              {trades.length === 0 && <tr><td colSpan={7} className="empty">No trades today.</td></tr>}
              {trades.map((t) => (
                <tr key={t.id}>
                  <td className="muted">{time(t.ts).slice(0, 5)}</td><td>{t.instrument}</td>
                  <td className={t.side === "BUY" ? "data" : "neg"}>{t.side === "BUY" ? "Buy" : "Sell"}</td>
                  <td className="r">{t.qty}</td><td className="r">{num(t.price_paise / 100)}</td>
                  <td className="r">{rs(t.qty * t.price_paise, 0)}</td><td className="r muted">{rs(t.charges_paise)}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </section>
      )}
    </div>
  );
}
