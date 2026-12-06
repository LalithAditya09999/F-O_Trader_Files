import React, { useState } from "react";
import { api } from "../api.js";
import { pnlCls, signed } from "../format.js";

// The trader steps in on the algo, from any page:
//  - "Ask me first" BUY signals: Buy now / Skip, with a countdown
//  - each open algo trade: Book profit now, Book half, Stop to buy price, Take over

const rupees = (p) => (p == null ? "—" : "₹" + (p / 100).toFixed(2));

export default function AlgoControl({ ctx }) {
  const { state, toast, refresh } = ctx;
  const [busy, setBusy] = useState(null);
  const offers = state?.algoOffers || [];
  const trades = state?.algoTrades || [];
  if (!offers.length && !trades.length) return null;

  const run = async (id, fn) => {
    setBusy(id);
    try { await fn(); } catch (e) { toast("err", e.message); } finally { setBusy(null); refresh(); }
  };
  const answer = (o, buy) => run(o.id, () => api(`/algo/offers/${o.id}`, { method: "POST", body: { buy } }));
  const act = (t, action, ask) => run(t.key + action, async () => {
    if (ask && !confirm(ask)) return;
    const r = await api("/algo/trade", { method: "POST", body: { key: t.key, action } });
    toast("ok", r.message);
  });

  return (
    <div className="algo-control">
      {offers.map((o) => {
        const move = o.ltpPaise && o.pricePaise ? (o.ltpPaise - o.pricePaise) / 100 : 0;
        return (
          <div key={o.id} className="algo-card offer" role="alert">
            <div className="grow">
              <div className="small muted">BUY signal at {o.signalAt} · the algo is waiting for you{o.pausedReplay ? " · replay paused" : ""}</div>
              <div className="algo-title">{o.name}</div>
              <div className="small">
                Signal price <b>{rupees(o.pricePaise)}</b> · now <b>{rupees(o.ltpPaise)}</b>
                {move ? <span className={pnlCls(move)}> ({move > 0 ? "+" : ""}{move.toFixed(2)})</span> : null}
                {" "}· {o.qty} qty · <span className="muted">{o.secondsLeft}s left</span>
              </div>
            </div>
            <button className="btn buy" disabled={busy === o.id} onClick={() => answer(o, true)}>Buy now</button>
            <button className="btn" disabled={busy === o.id} onClick={() => answer(o, false)}>Skip</button>
          </div>
        );
      })}
      {trades.map((t) => (
        <div key={t.key} className="algo-card">
          <div className="grow">
            <div className="small muted">{t.manual ? "Algo trade · you are in control" : "Algo trade · the algo manages the exits"}</div>
            <div className="algo-title">
              {t.instrument} · {t.qty} qty
              <span className={"algo-pnl " + pnlCls(t.pnlPaise)}>{signed(t.pnlPaise)} ({t.points > 0 ? "+" : ""}{t.points} pts)</span>
            </div>
            <div className="small muted">
              bought {rupees(t.avgPaise)} · now {rupees(t.ltpPaise)} · stop {rupees(t.stopPaise)}{t.targetPaise ? ` · target ${rupees(t.targetPaise)}` : ""}
            </div>
          </div>
          <button className="btn sell" disabled={!!busy} onClick={() => act(t, "book", `Sell all ${t.qty} of ${t.instrument} at market now (${signed(t.pnlPaise)})?`)}>
            {t.pnlPaise > 0 ? "Book profit now" : "Exit now"}</button>
          <button className="btn" disabled={!!busy || t.lots < 2} title={t.lots < 2 ? "Needs 2 or more lots" : ""} onClick={() => act(t, "half")}>Book half</button>
          <button className="btn" disabled={!!busy || t.ltpPaise <= t.avgPaise || (t.stopPaise ?? 0) >= t.avgPaise}
            title="Move the stop-loss up to your buy price, so the trade can't turn into a loss" onClick={() => act(t, "breakeven")}>Stop to buy price</button>
          {!t.manual && <button className="btn ghost" disabled={!!busy} title="The algo stops trailing, half booking, time exit and selling on signals for this trade"
            onClick={() => act(t, "takeover", "Take over this trade? The algo will stop managing its exits; the stop-loss and target orders stay.")}>Take over</button>}
        </div>
      ))}
    </div>
  );
}
