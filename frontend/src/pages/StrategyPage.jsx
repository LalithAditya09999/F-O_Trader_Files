import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import PayoffChart from "../components/PayoffChart.jsx";
import { inr, num, pnlCls } from "../format.js";

// Defined-risk templates only: every short leg is paired with a long hedge.
// [side, type, offset in strike steps (multiplied by wing width where noted)]
const TEMPLATES = {
  "Long Straddle": (w) => [["BUY", "CE", 0], ["BUY", "PE", 0]],
  "Long Strangle": (w) => [["BUY", "CE", w], ["BUY", "PE", -w]],
  "Bull Call Spread": (w) => [["BUY", "CE", 0], ["SELL", "CE", w]],
  "Bear Put Spread": (w) => [["BUY", "PE", 0], ["SELL", "PE", -w]],
  "Bull Put Spread": (w) => [["SELL", "PE", -1], ["BUY", "PE", -1 - w]],
  "Bear Call Spread": (w) => [["SELL", "CE", 1], ["BUY", "CE", 1 + w]],
  "Iron Condor": (w) => [["SELL", "CE", w], ["BUY", "CE", 2 * w], ["SELL", "PE", -w], ["BUY", "PE", -2 * w]],
  "Iron Butterfly": (w) => [["SELL", "CE", 0], ["SELL", "PE", 0], ["BUY", "CE", w], ["BUY", "PE", -w]],
};

export default function StrategyPage({ ctx }) {
  const { chain, refresh, toast } = ctx;
  const [mode, setMode] = useState("build");
  const [name, setName] = useState("Custom");
  const [wing, setWing] = useState(4);
  const [legs, setLegs] = useState([]);
  const [result, setResult] = useState(null);
  const [posRisk, setPosRisk] = useState(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const applyTemplate = (t) => {
    if (!chain) return;
    setName(t);
    setLegs(TEMPLATES[t](Number(wing)).map(([side, optType, off]) => ({
      side, optType, strike: chain.atm + off * chain.step, expiry: chain.expiry, lots: 1, price: "",
    })));
  };

  useEffect(() => {
    if (mode !== "build" || !chain) return;
    if (!legs.length) { setResult(null); return; }
    const t = setTimeout(async () => {
      try {
        setResult(await api("/strategy/payoff", { method: "POST", body: { symbol: chain.symbol, legs } }));
        setErr(null);
      } catch (e) {
        setErr(e.message);
      }
    }, 300);
    return () => clearTimeout(t);
  }, [legs, mode, chain?.symbol, Math.round((chain?.spot || 0) / 5)]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (mode !== "positions" || !chain) return;
    let live = true;
    const load = () => api(`/positions/payoff?symbol=${chain.symbol}`).then((r) => live && setPosRisk(r)).catch((e) => setErr(e.message));
    load();
    const id = setInterval(load, 5000);
    return () => { live = false; clearInterval(id); };
  }, [mode, chain?.symbol]); // eslint-disable-line react-hooks/exhaustive-deps

  const upd = (i, k, v) => setLegs((ls) => ls.map((l, j) => (j === i ? { ...l, [k]: v } : l)));

  const place = async () => {
    if (!confirm(`Place ${name} (${legs.length} legs) at market? Hedge (BUY) legs are sent first.`)) return;
    setBusy(true);
    try {
      const r = await api("/orders/basket", {
        method: "POST",
        body: { strategy: name, note, legs: legs.map((l) => ({ ...l, symbol: chain.symbol, orderType: "MARKET", product: "NRML" })) },
      });
      if (r.blocks.length) r.blocks.forEach((b) => toast("err", b));
      else {
        toast("ok", `${name}: ${r.placed.length} legs sent (${r.placed.map((o) => o.status).join(", ")})`);
        setNote("");
      }
      r.warnings.forEach((w) => toast("warn", w));
      refresh();
    } catch (e) {
      toast("err", e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!chain) return <div className="empty">Loading market…</div>;
  const view = mode === "build" ? result : posRisk;
  const p = view?.payoff;
  const rr = p && p.maxProfit != null && p.maxLoss ? Math.abs(p.maxProfit / p.maxLoss) : null;

  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="row">
        <div className="tabs-inline">
          <button className={mode === "build" ? "on" : ""} onClick={() => setMode("build")}>Build a strategy</button>
          <button className={mode === "positions" ? "on" : ""} onClick={() => setMode("positions")}>Risk of my open {chain.symbol} positions</button>
        </div>
      </div>

      {mode === "build" && (
        <div className="card">
          <div className="card-h">
            <h3>Templates</h3>
            <span className="small muted">defined-risk only: every short is hedged</span>
            <div className="right">
              <label className="small muted">Wing width (strikes)</label>
              <input type="number" min="1" max="8" value={wing} onChange={(e) => setWing(e.target.value)} style={{ width: 60 }} />
            </div>
          </div>
          <div className="card-b row wrap">
            {Object.keys(TEMPLATES).map((t) => (
              <button key={t} className={"btn sm " + (name === t ? "" : "ghost")} onClick={() => applyTemplate(t)}>{t}</button>
            ))}
            <button className="btn sm ghost" onClick={() => { setName("Custom"); setLegs([]); }}>Clear</button>
          </div>
        </div>
      )}

      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.6fr) minmax(0,1fr)", alignItems: "start" }}>
        <div className="card">
          <div className="card-h"><h3>Payoff · {mode === "build" ? name : "open positions"}</h3>
            <span className="right small muted">black = at expiry · blue dashed = today · orange dots = breakevens</span></div>
          <div className="card-b"><PayoffChart payoff={p} spot={view?.spot || chain.spot} /></div>
        </div>
        <div className="stack">
          <div className="grid cols-2">
            <div className="stat"><div className="l">Max profit</div><div className="v green">{p ? (p.maxProfit == null ? "Unlimited" : inr(p.maxProfit, 0)) : "—"}</div></div>
            <div className="stat"><div className="l">Max loss</div><div className="v red">{p ? (p.maxLoss == null ? "Unlimited" : inr(p.maxLoss, 0)) : "—"}</div></div>
            <div className="stat"><div className="l">Net premium</div><div className={"v " + pnlCls(p?.netPremium)}>{p ? inr(p.netPremium, 0) : "—"}</div>
              <div className="s">{p ? (p.netPremium >= 0 ? "credit received" : "debit paid") : ""}</div></div>
            <div className="stat"><div className="l">Prob. of profit</div><div className="v blue">{p ? p.pop + "%" : "—"}</div><div className="s">lognormal, at expiry</div></div>
            <div className="stat"><div className="l">Breakevens</div><div className="v" style={{ fontSize: 14 }}>{p?.breakevens.length ? p.breakevens.map((b) => num(b, 0)).join(" / ") : "—"}</div></div>
            <div className="stat"><div className="l">Reward : risk</div><div className="v">{rr ? num(rr, 2) : "—"}</div></div>
          </div>
          {p && (
            <div className="msg info">
              Net Greeks: Δ <b>{num(p.greeks.delta, 1)}</b> · Γ <b>{num(p.greeks.gamma, 3)}</b> · Θ <b className={pnlCls(p.greeks.theta)}>₹{num(p.greeks.theta, 0)}/day</b> · Vega <b>₹{num(p.greeks.vega, 0)}</b> per 1% IV
            </div>
          )}
          {p && (p.maxLoss == null) && <div className="msg block">This position has unlimited loss on one side.</div>}
          {err && <div className="msg block">{err}</div>}
        </div>
      </div>

      {mode === "build" && (
        <div className="card">
          <div className="card-h"><h3>Legs</h3>
            <div className="right">
              <button className="btn sm" disabled={legs.length >= 8} onClick={() => setLegs((l) => [...l, { side: "BUY", optType: "CE", strike: chain.atm, expiry: chain.expiry, lots: 1, price: "" }])}>+ Add leg</button>
            </div>
          </div>
          <table>
            <thead><tr><th className="l">Side</th><th className="l">Type</th><th className="l">Expiry</th><th className="l">Strike</th><th>Lots</th><th>Price ₹ (blank = market)</th><th>LTP</th><th>IV</th><th></th></tr></thead>
            <tbody>
              {legs.length === 0 && <tr><td colSpan={9} className="empty">Pick a template or add legs.</td></tr>}
              {legs.map((l, i) => {
                const info = result?.legs?.[i];
                return (
                  <tr key={i}>
                    <td className="l"><div className="seg" style={{ width: 110 }}>
                      <button className={l.side === "BUY" ? "on buy" : ""} onClick={() => upd(i, "side", "BUY")}>B</button>
                      <button className={l.side === "SELL" ? "on sell" : ""} onClick={() => upd(i, "side", "SELL")}>S</button></div></td>
                    <td className="l"><div className="seg" style={{ width: 100 }}>
                      <button className={l.optType === "CE" ? "on" : ""} onClick={() => upd(i, "optType", "CE")}>CE</button>
                      <button className={l.optType === "PE" ? "on" : ""} onClick={() => upd(i, "optType", "PE")}>PE</button></div></td>
                    <td className="l"><select value={l.expiry} onChange={(e) => upd(i, "expiry", e.target.value)} style={{ width: 130 }}>
                      {chain.expiries.map((e) => <option key={e}>{e}</option>)}</select></td>
                    <td className="l"><select value={l.strike} onChange={(e) => upd(i, "strike", Number(e.target.value))} style={{ width: 110 }}>
                      {chain.rows.map((r) => <option key={r.strike} value={r.strike}>{r.strike}{r.isATM ? " ATM" : ""}</option>)}</select></td>
                    <td><input type="number" min="1" value={l.lots} onChange={(e) => upd(i, "lots", Math.max(1, Number(e.target.value)))} style={{ width: 60 }} /></td>
                    <td><input type="number" step="0.05" value={l.price} placeholder={info ? info.price : ""} onChange={(e) => upd(i, "price", e.target.value)} style={{ width: 100 }} /></td>
                    <td>{info ? num(info.ltp) : "—"}</td>
                    <td>{info?.iv ? num(info.iv, 1) : "—"}</td>
                    <td><button className="btn sm ghost" onClick={() => setLegs((ls) => ls.filter((_, j) => j !== i))}>✕</button></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {legs.length > 0 && (
            <div className="card-b stack">
              <div className="field">
                <label>Why this strategy? (journal, required)</label>
                <textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="View on the market, invalidation, exit plan…" />
              </div>
              <div className="row">
                <span className="small muted">Sent as one basket: all legs pass risk checks or none are sent. Buys go first so shorts are always hedged.</span>
                <div className="spacer" />
                <button className="btn buy" disabled={busy || !legs.length} onClick={place}>{busy ? "Sending…" : `Place ${name}`}</button>
              </div>
            </div>
          )}
        </div>
      )}
      {mode === "positions" && posRisk && !posRisk.legs.length && <div className="empty">No open {chain.symbol} positions.</div>}
    </div>
  );
}
