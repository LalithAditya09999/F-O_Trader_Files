import React, { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api.js";
import { num, rs, toTick } from "../format.js";

const EMOTIONS = ["Calm", "Confident", "Unsure", "FOMO", "Fearful", "Revenge", "Bored"];
const RISKY = { FOMO: "fear of missing out", Revenge: "trying to win back a loss", Bored: "trading for action" };

// A small order window over the current screen. Everything an order needs is visible;
// the bracket stop-loss / target and the state-of-mind check sit under "More options".
export default function OrderTicket({ ctx, ticket, onClose }) {
  const { chain, state, refresh, toast } = ctx;
  const [f, setF] = useState(() => ({
    symbol: ticket.symbol || chain?.symbol, expiry: ticket.expiry || chain?.expiry, strike: ticket.strike || chain?.atm,
    optType: ticket.optType || "CE", side: ticket.side || "BUY", lots: ticket.lots || 1, product: ticket.product || "NRML",
    orderType: ticket.orderType || "MARKET", limitPrice: "", triggerPrice: ticket.triggerPrice || "",
    stopLoss: "", target: "", note: "", emotion: "Calm", confirmDuplicate: false,
  }));
  const [more, setMore] = useState(false);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const clientId = useRef(crypto.randomUUID());   // one id per window: a double click cannot send twice
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));

  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const lot = chain?.lotSize || 1;
  const row = chain?.rows.find((r) => r.strike === Number(f.strike));
  const quote = row && chain.expiry === f.expiry ? row[f.optType] : preview?.quote;
  const position = state?.positions.find((p) => p.symbol === f.symbol && p.expiry === f.expiry && p.strike === Number(f.strike)
    && p.optType === f.optType && p.product === f.product && p.netQty);

  const payload = useMemo(() => ({
    symbol: f.symbol, expiry: f.expiry, strike: Number(f.strike), optType: f.optType, side: f.side,
    qty: Number(f.lots) * lot, orderType: f.orderType, product: f.product,
    limitPrice: ["LIMIT", "SL"].includes(f.orderType) ? f.limitPrice : undefined,
    triggerPrice: ["SL", "SL-M"].includes(f.orderType) ? f.triggerPrice : undefined,
    stopLoss: f.stopLoss || undefined, target: f.target || undefined,
    note: f.note, emotion: f.emotion, confirmDuplicate: f.confirmDuplicate,
  }), [f, lot]);

  useEffect(() => {
    if (!(Number(f.lots) > 0)) return;
    const t = setTimeout(async () => {
      try { setPreview(await api("/orders/preview", { method: "POST", body: payload })); }
      catch (e) { setPreview({ blocks: [e.message], warnings: [] }); }
    }, 300);
    return () => clearTimeout(t);
  }, [payload, f.lots]);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await api("/orders", { method: "POST", body: { ...payload, clientOrderId: clientId.current } });
      const o = r.order;
      if (o.status === "REJECTED") toast("err", `Order rejected: ${o.reject_reason}`);
      else {
        toast("ok", `${o.side} ${o.qty} ${o.symbol} ${o.strike} ${o.opt_type}: ${o.status.toLowerCase().replace("_", " ")}${o.avg_paise ? " at " + rs(o.avg_paise) : ""}`);
        onClose();
      }
      (r.warnings || []).forEach((w) => toast("warn", w));
      refresh();
    } catch (err) {
      toast("err", err.message);
    } finally {
      setBusy(false);
    }
  };

  const blocks = preview?.blocks || [];
  // "write a reason" is shown on the field itself, not as an error before the trader has typed
  const noteMissing = blocks.some((b) => b.startsWith("Write the reason"));
  const shownBlocks = blocks.filter((b) => !b.startsWith("Write the reason"));
  const warns = preview?.warnings || [];
  const entry = preview && !preview.reducing;
  const buy = f.side === "BUY";
  const priceFill = (k) => quote && set(k, toTick(quote.ltp).toFixed(2));

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form className="order-window" role="dialog" aria-modal="true" aria-label={`${f.side} order`} onSubmit={submit}>
        <div className={"order-head " + (buy ? "buy" : "sell")}>
          <div>
            <div style={{ fontWeight: 500 }}>{f.side === "BUY" ? "Buy" : "Sell"} {f.symbol} {f.strike} {f.optType}</div>
            <div className="small" style={{ opacity: 0.9 }}>{f.expiry} · LTP {num(quote?.ltp)} · bid {num(quote?.bid)} / ask {num(quote?.ask)}</div>
          </div>
          <div className="seg" role="group" aria-label="Side" style={{ marginLeft: "auto", background: "rgba(255,255,255,.2)" }}>
            {["BUY", "SELL"].map((s) => <button type="button" key={s} className={f.side === s ? "on" : ""} style={f.side === s ? undefined : { color: "#fff" }} onClick={() => set("side", s)}>{s === "BUY" ? "Buy" : "Sell"}</button>)}
          </div>
          <button type="button" className="close" aria-label="Close" onClick={onClose}>×</button>
        </div>

        <div className="order-body">
          {position && (
            <div className="msg info">
              You hold {position.netQty > 0 ? "a long" : "a short"} position of {Math.abs(position.netQty)} at {rs(position.avgPaise)}.
              {preview?.reducing ? " This order reduces it." : ""}
            </div>
          )}

          <div className="grid two">
            <div className="field"><label htmlFor="lots">Lots</label>
              <input id="lots" type="number" min="1" value={f.lots} onChange={(e) => set("lots", e.target.value)} />
              <span className="help">{Number(f.lots) * lot || 0} qty · lot size {lot}</span></div>
            <div className="field"><label htmlFor="strike">Strike</label>
              <div className="row">
                <select id="strike" value={f.strike} onChange={(e) => set("strike", Number(e.target.value))}>
                  {chain?.rows.map((r) => <option key={r.strike} value={r.strike}>{r.strike}</option>)}
                </select>
                <div className="seg" role="group" aria-label="Option type">
                  {["CE", "PE"].map((o) => <button type="button" key={o} className={f.optType === o ? "on" : ""} onClick={() => set("optType", o)}>{o}</button>)}
                </div>
              </div></div>
          </div>

          <div className="field"><label>Price</label>
            <div className="seg" role="group" aria-label="Order type">
              {[["MARKET", "Market"], ["LIMIT", "Limit"], ["SL", "Stop-limit"], ["SL-M", "Stop-market"]].map(([v, l]) => (
                <button type="button" key={v} className={f.orderType === v ? "on" : ""} onClick={() => set("orderType", v)}>{l}</button>))}
            </div></div>
          {f.orderType !== "MARKET" && (
            <div className="grid two">
              {["SL", "SL-M"].includes(f.orderType) && (
                <div className="field"><label htmlFor="trg">Trigger price</label>
                  <input id="trg" type="number" step="0.05" value={f.triggerPrice} onChange={(e) => set("triggerPrice", e.target.value)} />
                  <button type="button" className="link small" style={{ alignSelf: "start" }} onClick={() => priceFill("triggerPrice")}>Use LTP</button></div>)}
              {["LIMIT", "SL"].includes(f.orderType) && (
                <div className="field"><label htmlFor="lim">Limit price</label>
                  <input id="lim" type="number" step="0.05" value={f.limitPrice} onChange={(e) => set("limitPrice", e.target.value)} />
                  <button type="button" className="link small" style={{ alignSelf: "start" }} onClick={() => priceFill("limitPrice")}>Use LTP</button></div>)}
            </div>
          )}

          <div className="field"><label>Product</label>
            <div className="seg" role="group" aria-label="Product">
              <button type="button" className={f.product === "NRML" ? "on" : ""} onClick={() => set("product", "NRML")}>Overnight (NRML)</button>
              <button type="button" className={f.product === "MIS" ? "on" : ""} onClick={() => set("product", "MIS")}>Intraday (MIS)</button>
            </div></div>

          {entry && (
            <div className="field"><label htmlFor="why">Why this trade?</label>
              <textarea id="why" aria-describedby="why-help" value={f.note} placeholder="Setup, reason, where you'd be wrong" onChange={(e) => set("note", e.target.value)} />
              <span id="why-help" className="help">{noteMissing ? "Required before a new trade. It goes into your journal." : "Saved to your journal."}</span>
            </div>
          )}

          {entry && (
            <button type="button" className="link" style={{ alignSelf: "start" }} onClick={() => setMore((m) => !m)} aria-expanded={more}>
              {more ? "Fewer options" : "More options: stop-loss, target, state of mind"}
            </button>
          )}
          {entry && more && (
            <>
              <div className="grid two">
                <div className="field"><label htmlFor="sl">Stop-loss price</label>
                  <input id="sl" type="number" step="0.05" placeholder="Optional" value={f.stopLoss} onChange={(e) => set("stopLoss", e.target.value)} /></div>
                <div className="field"><label htmlFor="tg">Target price</label>
                  <input id="tg" type="number" step="0.05" placeholder="Optional" value={f.target} onChange={(e) => set("target", e.target.value)} /></div>
              </div>
              {f.stopLoss && quote?.ltp > 0 && (
                <p className="muted">Risk if stopped about {rs(Math.abs(quote.ltp - Number(f.stopLoss)) * Number(f.lots) * lot * 100, 0)}
                  {f.target ? `, reward about ${rs(Math.abs(Number(f.target) - quote.ltp) * Number(f.lots) * lot * 100, 0)}` : ""}.</p>
              )}
              <div className="field"><label htmlFor="mind">State of mind</label>
                <select id="mind" value={f.emotion} onChange={(e) => set("emotion", e.target.value)}>{EMOTIONS.map((x) => <option key={x}>{x}</option>)}</select></div>
              {RISKY[f.emotion] && <div className="msg warn">{f.emotion} ({RISKY[f.emotion]}) is behind many losing trades. Consider waiting ten minutes.</div>}
            </>
          )}

          {shownBlocks.map((b, i) => <div key={i} className="msg block">{b}</div>)}
          {warns.map((w, i) => <div key={i} className="msg warn">{w}</div>)}
          {blocks.some((b) => b.includes("duplicate")) && (
            <label className="check"><input type="checkbox" checked={f.confirmDuplicate} onChange={(e) => set("confirmDuplicate", e.target.checked)} />Send it anyway</label>
          )}
        </div>

        <div className="order-foot">
          <div className="small muted" style={{ flex: 1 }}>
            {preview && !shownBlocks.length ? <>Value {rs(preview.estValuePaise, 0)} · charges about {rs(preview.estChargesPaise)}</> : "Checking the order…"}
          </div>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className={"btn " + (buy ? "buy" : "sell")} disabled={busy || !preview || blocks.length > 0}>
            {busy ? "Sending…" : buy ? "Buy" : "Sell"}
          </button>
        </div>
      </form>
    </div>
  );
}
