import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import StackedChart from "../components/StackedChart.jsx";
import { num, pnlCls, rs, signed } from "../format.js";

// The trader's script inputs (see docs/trader-scripts). Defaults reproduce his scripts.
export const IND_DEFAULTS = {
  tf: 5, mode: "Normalized", length: 20, scale: 10, t1Mult: 1.2, t2Mult: 1.5, signalVersion: "filtered",
  ivFormula: "trader", ivAngle: 0.5, probRsiLen: 7, volMult: 2, adxLen: 14, pivotLen: 14, rsi2Len: 9,
  midZonePct: 0.1, preOpen: "", advanced: true, advRsiLen: 7, slPoints: 10, targetPoints: 0, algoHours: "",
  trailStartPoints: 0, trailGapPoints: 10, partialBooking: false, exitTime: "", maxTradesPerDay: 0, algoLots: 1,
  askFirst: false,
};
// Defaults follow the trader's email of 13 May 2026: set 1 IV/TV, set 2 Call IV/Put IV, set 3 Premium/Entry; no T1/T2 lines.
const VIEW_DEFAULTS = { ivtv: true, callput: true, itm: false, targets: false, allSignals: false, candles: "ivtv", shade: false };
const STORE = "drb-watch-v2";

// The scripts' neon candle paints, toned for a light screen (same meaning, readable on white).
const PAINT = { "#00e676": "#1d5fbf", "#ffeb3b": "#a16207", "#39ff14": "#247b50", "#9c27b0": "#7b1fa2", "#ff9800": "#a16207" };
const MAIN_SIGNALS = new Set(["BUY", "SELL", "EXIT", "T1", "SL", "CALL>PUT", "PUT>CALL", "STRONG CALL", "STRONG PUT"]);
const WHY = {
  BUY: "premium crossed above entry, Call IV above Put IV",
  SELL: "premium crossed below entry, Put IV above Call IV",
  EXIT: "premium crossed below entry",
  T1: "premium reached Target 1",
  SL: "stop-loss: fell 10 points under the BUY price",
};

const hhmm = (t) => new Date(t * 1000).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

function loadSaved() {
  try { return JSON.parse(localStorage.getItem(STORE)) || {}; } catch { return {}; }
}

export default function WatchPage({ ctx }) {
  const { chain, state, toast, openTicket, setExpiry, go } = ctx;
  const saved = useMemo(loadSaved, []);
  const [p, setP] = useState({ ...IND_DEFAULTS, ...(saved.p || {}) });
  const [view, setView] = useState({ ...VIEW_DEFAULTS, ...(saved.view || {}) });
  const [pick, setPick] = useState({ strike: saved.strike || null, optType: saved.optType || "CE" });
  const [side, setSide] = useState("selected");
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [events, setEvents] = useState([]);
  const [rules, setRules] = useState([]);
  const [showInputs, setShowInputs] = useState(false);

  const strikes = chain?.rows?.map((r) => r.strike) || [];
  const strike = pick.strike && strikes.includes(pick.strike) ? pick.strike : chain?.atm;

  useEffect(() => {
    localStorage.setItem(STORE, JSON.stringify({ p, view, strike: pick.strike, optType: pick.optType }));
  }, [p, view, pick]);

  const replaying = chain?.source === "REPLAY";
  const query = useMemo(() => {
    if (!chain || !strike) return null;
    const q = new URLSearchParams({ symbol: chain.symbol, expiry: chain.expiry, strike, optType: pick.optType });
    Object.entries(p).forEach(([k, v]) => v !== "" && v != null && q.set(k, v));
    return q.toString();
  }, [chain?.symbol, chain?.expiry, strike, pick.optType, p]); // eslint-disable-line

  useEffect(() => {
    if (!query) return;
    let live = true;
    const load = async () => {
      try { const r = await api(`/indicator?${query}`); if (live) { setData(r); setErr(null); } }
      catch (e) { if (live) setErr(e.message); }
    };
    const t = setTimeout(load, 200);
    const id = setInterval(load, replaying ? 3000 : 15000);   // a replay moves many minutes a second
    return () => { live = false; clearTimeout(t); clearInterval(id); };
  }, [query, replaying]);

  useEffect(() => {
    const load = () => api("/alerts").then((r) => { setEvents(r.events); setRules(r.alerts.filter((a) => a.active)); }).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  if (!chain) return <div className="panel empty">Loading market data…</div>;

  const shown = data?.[side];
  const optShown = shown?.optType || pick.optType;
  const row = chain.rows.find((r) => r.strike === strike);
  const ltp = row?.[optShown]?.ltp ?? shown?.bars?.at(-1)?.c;
  const open = shown?.bars?.[0]?.o;
  const chg = ltp != null && open ? ltp - open : null;
  const name = `${chain.symbol} ${strike} ${optShown}`;

  // the finding: the latest signal on the contract shown
  const sigs = (shown?.markers || []).filter((m) => ["BUY", "SELL", "EXIT", "SL"].includes(m.type) || (m.type === "T1" && m.first));
  const last = sigs.at(-1);
  const finding = !shown ? "Loading signals…" : last
    ? `Last signal: ${last.type} at ${hhmm(last.t)}, ${WHY[last.type] || ""}.`
    : `No BUY or SELL yet this session on ${name} (${p.tf} min).`;

  const markers = (shown?.markers || []).filter((m) => view.allSignals || MAIN_SIGNALS.has(m.type));
  const candleColors = view.candles === "plain" ? null : (shown?.candleColors || []).map((c) => PAINT[c?.[view.candles]] || c?.[view.candles] || null);
  const bg = view.shade ? (shown?.premium || []).map((v, i) => (shown.entry?.[i] == null ? null : v > shown.entry[i] ? "rgba(36,123,80,0.06)" : "rgba(196,36,42,0.05)")) : null;
  // The trader's three sets, in his order, each in its own panel so no line crosses the candles.
  const panels = [];
  if (view.ivtv) panels.push({ title: `Set 1 · IV (intrinsic value) and TV (time value) of ${strike} ${optShown}`, height: 72, series: [
    { label: "IV", data: shown?.intrinsic || [], color: "#1d5fbf" },
    { label: "TV", data: shown?.timeValue || [], color: "#c4242a" }] });
  if (view.callput) panels.push({ title: `Set 2 · Call IV (${strike} CE) and Put IV (${strike} PE)`, height: 72, markers: (shown?.markers || []).filter((m) => m.group === "cross"), series: [
    { label: "CallIV", data: shown?.callIntrinsic || [], color: "#247b50" },
    { label: "PutIV", data: shown?.putIntrinsic || [], color: "#7b1fa2" }] });
  panels.push({ title: `Set 3 · Premium and Entry of ${strike} ${optShown}` + (view.targets ? " · T1 · T2" : ""), height: 90, series: [
    { label: "Premium", data: shown?.premium || [], color: "#141414" },
    { label: "Entry", data: shown?.entry || [], color: "#a16207" },
    ...(view.targets ? [{ label: "T1", data: shown?.t1 || [], color: "#247b50" }, { label: "T2", data: shown?.t2 || [], color: "#247b50", dash: "4 3" }] : []),
  ] });
  if (view.itm) panels.push({ title: "ATM script · ITM Call IV, ITM Put IV and safe middle line", height: 72, series: [
    { label: "ITM C", data: shown?.itmCallIntrinsic || [], color: "#247b50" },
    { label: "ITM P", data: shown?.itmPutIntrinsic || [], color: "#7b1fa2" },
    { label: "Safe", data: shown?.safeMiddle || [], color: "#a16207" }] });

  const acct = state?.account;
  const openPos = state?.positions?.filter((x) => x.netQty) || [];
  const d = shown?.dashboard || {};
  const ticket = (s) => openTicket({ symbol: chain.symbol, expiry: chain.expiry, strike, optType: optShown, side: s });

  const addAlert = async () => {
    try {
      const inputs = Object.fromEntries(Object.entries(p).filter(([, v]) => v !== "" && v != null));
      await api("/alerts", { method: "POST", body: { kind: "INDICATOR_SIGNAL", label: `${chain.symbol} ${strike} ${pick.optType} and opposite, ${p.tf} min`,
        params: { symbol: chain.symbol, expiry: chain.expiry, strike, optType: pick.optType, tf: p.tf, length: p.length, watch: "both", inputs } } });
      toast("ok", `You'll be alerted on BUY, SELL and T1 for ${chain.symbol} ${strike} CE and PE.`);
    } catch (e) { toast("err", e.message); }
  };
  // Algo (paper): the same signal rule, but it also buys on BUY and sells on SELL / stop-loss
  const algo = rules.find((a) => a.kind === "INDICATOR_SIGNAL" && a.params?.autoTrade);
  const startAlgo = async () => {
    const lots = Math.max(1, Number(p.algoLots) || 1);
    const exits = [
      `a ${p.slPoints || 10}-point stop-loss`,
      Number(p.trailStartPoints) ? `a trailing stop once it is up ${p.trailStartPoints} points (${p.trailGapPoints} points behind the best price)` : "",
      Number(p.targetPoints) ? (p.partialBooking && lots >= 2 ? `booking half at +${p.targetPoints} points (the rest runs with the stop at the buy price)` : `booking profit at +${p.targetPoints} points`) : "",
      "the SELL signal",
      p.exitTime ? `a time exit at ${p.exitTime}` : "",
    ].filter(Boolean);
    if (!confirm(`Start the paper algo on ${chain.symbol} ${strike} ${pick.optType} (${p.tf} min)?

On every BUY signal${p.algoHours ? ` in the hours ${p.algoHours}` : ""} it ${p.askFirst ? "asks you first (Buy now / Skip, 90 seconds) and then " : ""}buys ${lots} lot${lots > 1 ? "s" : ""} (paper money)${Number(p.maxTradesPerDay) ? `, at most ${p.maxTradesPerDay} trade(s) a day` : ""}. It exits on ${exits.join(", ")}. Results build up in Account → Funds and performance.`)) return;
    try {
      const inputs = Object.fromEntries(Object.entries(p).filter(([, v]) => v !== "" && v != null));
      await api("/alerts", { method: "POST", body: { kind: "INDICATOR_SIGNAL", label: `Algo (paper): ${chain.symbol} ${strike} ${pick.optType}, ${p.tf} min`,
        params: { symbol: chain.symbol, expiry: chain.expiry, strike, optType: pick.optType, tf: p.tf, length: p.length, watch: "selected", inputs, autoTrade: true, algoLots: lots, confirm: !!p.askFirst } } });
      // the order exits follow the chart's inputs (locked while the kill switch / cool-off is on)
      await api("/settings", { method: "PUT", body: { risk: {
        auto_stop_loss_points: Number(p.slPoints || 10), algo_target_points: Number(p.targetPoints || 0),
        algo_trail_start_points: Number(p.trailStartPoints || 0), algo_trail_gap_points: Number(p.trailGapPoints || 0),
        algo_partial_booking: !!p.partialBooking, algo_exit_time: p.exitTime || "", algo_max_trades_per_day: Number(p.maxTradesPerDay || 0),
      } } }).catch((e) => toast("warn", `Algo exits not saved: ${e.message}`));
      toast("ok", `Algo started on ${chain.symbol} ${strike} ${pick.optType}. It trades in paper money only.`);
      const r = await api("/alerts"); setRules(r.alerts.filter((a) => a.active));
    } catch (e) { toast("err", e.message); }
  };
  const stopAlgo = async () => {
    try {
      await api(`/alerts/${algo.id}`, { method: "DELETE" });
      toast("ok", "Algo stopped. Any open algo position stays open with its stop-loss; close it from Orders.");
      const r = await api("/alerts"); setRules(r.alerts.filter((a) => a.active));
    } catch (e) { toast("err", e.message); }
  };
  const setNum = (k) => (e) => setP({ ...p, [k]: e.target.value === "" ? "" : Number(e.target.value) });

  return (
    <div className="stack">
      <div className="title-row">
        <div>
          <h1>Watch</h1>
          <p className="sub">{finding}</p>
        </div>
        <div className="actions">
          <button className="btn" onClick={addAlert}>Alert me on signals</button>
          {algo
            ? <button className="btn danger" onClick={stopAlgo} title={algo.label}>Stop algo</button>
            : <button className="btn" onClick={startAlgo}>Start algo (paper)</button>}
          <button className="btn buy" onClick={() => ticket("BUY")}>Buy</button>
          <button className="btn sell" onClick={() => ticket("SELL")}>Sell</button>
        </div>
      </div>

      <div className="strip" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
        <div><div className="l">Day P&amp;L, after charges</div><div className={"v " + pnlCls(acct?.dayPnlPaise)}>{acct ? signed(acct.dayPnlPaise) : "—"}</div></div>
        <div><div className="l">Available funds</div><div className="v">{acct ? rs(acct.availablePaise, 0) : "—"}</div></div>
        <div><div className="l">Open positions</div><div className="v">{openPos.length}</div>
          <div className="s">{openPos.length ? <button className="link" onClick={() => go("orders")}>View positions</button> : "None open"}</div></div>
        <div><div className="l">Daily loss limit used</div><div className="v">{state ? `${state.risk.lossUsedPct}%` : "—"}</div>
          <div className="s">of {state ? rs(state.risk.limits.max_daily_loss_paise, 0) : "—"}</div></div>
      </div>

      <div className="grid watch-grid">
        <section className="panel watch-feed" aria-labelledby="feed-h">
          <div className="panel-h"><h2 id="feed-h">Alerts today</h2>
            <div className="right"><button className="link" onClick={() => go("alerts")}>All alerts</button></div></div>
          <div className="panel-b flush">
            {events.length === 0 && <p className="muted" style={{ padding: "0 20px 12px" }}>Nothing has fired yet today.</p>}
            <ul style={{ listStyle: "none" }}>
              {events.slice(0, 8).map((e) => (
                <li key={e.id} style={{ padding: "10px 20px", borderTop: "1px solid var(--rule)", display: "grid", gridTemplateColumns: "44px 1fr", gap: 8 }}>
                  <span className="muted">{e.ts.slice(11, 16)}</span>
                  <span className={e.level === "crit" ? "neg" : ""} style={{ whiteSpace: "normal" }}>{e.message.replace(/^\W+/, "")}</span>
                </li>
              ))}
            </ul>
            <h3 style={{ padding: "16px 20px 6px", borderTop: "1px solid var(--rule)" }}>Watching</h3>
            {rules.length === 0 && <p className="muted" style={{ padding: "0 20px 16px" }}>No alert rules yet. "Alert me on signals" adds one for this strike.</p>}
            <ul style={{ listStyle: "none", paddingBottom: 8 }}>
              {rules.slice(0, 6).map((a) => (
                <li key={a.id} style={{ padding: "6px 20px", display: "flex", gap: 8, alignItems: "baseline" }}>
                  <span style={{ flex: 1, whiteSpace: "normal" }}>{a.label || a.kindLabel}</span>
                  <span className={"pill " + (a.armed ? "neutral" : "warn")}>{a.armed ? "Waiting" : "Fired"}</span>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="panel" aria-labelledby="contract-h">
          <div className="panel-h" style={{ flexWrap: "wrap", gap: 16 }}>
            <div>
              <h2 id="contract-h">{name} <span className="muted" style={{ fontWeight: 400 }}>· {chain.expiry}</span></h2>
              <div className="row" style={{ alignItems: "baseline", gap: 10 }}>
                <span style={{ fontSize: "var(--fs-kpi)", lineHeight: "38px" }}>{ltp != null ? num(ltp) : "—"}</span>
                {chg != null && <span className={chg >= 0 ? "pos" : "neg"}>{chg >= 0 ? "+" : ""}{num(chg)} since open</span>}
              </div>
            </div>
            <div className="right row wrap">
              <select aria-label="Strike" value={strike} onChange={(e) => setPick({ ...pick, strike: Number(e.target.value) })} style={{ width: 140 }}>
                {chain.rows.map((r) => <option key={r.strike} value={r.strike}>{r.strike}{r.isATM ? " (ATM)" : ""}</option>)}
              </select>
              <div className="seg" role="group" aria-label="Option type">
                {["CE", "PE"].map((o) => <button key={o} className={pick.optType === o ? "on" : ""} onClick={() => { setPick({ ...pick, optType: o }); setSide("selected"); }}>{o}</button>)}
              </div>
              <select aria-label="Expiry" value={chain.expiry} onChange={(e) => setExpiry(e.target.value)} style={{ width: 130 }}>
                {chain.expiries.map((x) => <option key={x}>{x}</option>)}
              </select>
              <select aria-label="Timeframe" value={p.tf} onChange={setNum("tf")} style={{ width: 90 }}>
                {[1, 3, 5, 15, 30].map((x) => <option key={x} value={x}>{x} min</option>)}
              </select>
            </div>
          </div>

          <div className="panel-b">
            <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 8 }}>
              <div className="seg" role="group" aria-label="Contract shown">
                <button className={side === "selected" ? "on" : ""} onClick={() => setSide("selected")}>{strike} {pick.optType}</button>
                <button className={side === "opposite" ? "on" : ""} onClick={() => setSide("opposite")}>{strike} {pick.optType === "CE" ? "PE" : "CE"} (opposite)</button>
              </div>
              <button className="btn ghost sm" onClick={() => setShowInputs((x) => !x)}>{showInputs ? "Hide chart settings" : "Chart settings"}</button>
            </div>

            {showInputs && (
              <div className="msg info stack" style={{ marginBottom: 12 }}>
                <div className="row wrap" style={{ gap: 16 }}>
                  <span className="muted">Lines</span>
                  {[["ivtv", "Set 1: IV / TV"], ["callput", "Set 2: Call IV / Put IV"], ["targets", "T1 / T2 lines"], ["itm", "ATM-ITM safe middle"]].map(([k, l]) => (
                    <label key={k} className="check"><input type="checkbox" checked={!!view[k]} onChange={(e) => setView({ ...view, [k]: e.target.checked })} />{l}</label>))}
                  <label className="check"><input type="checkbox" checked={view.allSignals} onChange={(e) => setView({ ...view, allSignals: e.target.checked })} />All script signals (DRB buys, VWAP, mid-line)</label>
                  <label className="check"><input type="checkbox" checked={view.shade} onChange={(e) => setView({ ...view, shade: e.target.checked })} />Shade premium vs entry</label>
                </div>
                <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))" }}>
                  <div className="field"><label>Candle colours</label>
                    <select value={view.candles} onChange={(e) => setView({ ...view, candles: e.target.value })}>
                      <option value="ivtv">IV &gt; TV paint (DRB)</option><option value="rsi">RSI EMA3 / WMA21</option><option value="atm">Buyers inflow (ATM)</option><option value="plain">Plain</option></select></div>
                  <div className="field"><label>Signal rules</label>
                    <select value={p.signalVersion} onChange={(e) => setP({ ...p, signalVersion: e.target.value })}>
                      <option value="filtered">BUY / SELL / T1 (latest)</option><option value="original">Plain BUY / EXIT</option></select></div>
                  <div className="field"><label>IV formula</label>
                    <select value={p.ivFormula} onChange={(e) => setP({ ...p, ivFormula: e.target.value })}>
                      <option value="trader">|Spot − Strike| (script)</option><option value="perSide">Per side</option></select></div>
                  <div className="field"><label>Premium mode</label>
                    <select value={p.mode} onChange={(e) => setP({ ...p, mode: e.target.value })}>{["Normalized", "Raw", "Scaled"].map((x) => <option key={x}>{x}</option>)}</select></div>
                  {[["slPoints", "Stop-loss (points)"], ["targetPoints", "Book profit at (points, 0 = off)"], ["length", "Entry length"], ["t1Mult", "Target 1 ×"], ["t2Mult", "Target 2 ×"], ["scale", "Scale ×"], ["ivAngle", "IV slope threshold"],
                    ["adxLen", "ADX length"], ["advRsiLen", "RSI length"], ["pivotLen", "Pivot lookback"], ["midZonePct", "Mid zone %"], ["preOpen", "Pre-open level"]].map(([k, l]) => (
                    <div key={k} className="field"><label>{l}</label><input type="number" step="any" value={p[k]} onChange={setNum(k)} /></div>))}
                  <div className="field"><label>Trade only these hours (e.g. 10,11,14; blank = all)</label>
                    <input value={p.algoHours || ""} placeholder="all hours" onChange={(e) => setP({ ...p, algoHours: e.target.value.replace(/[^0-9,]/g, "") })} /></div>
                  {[["trailStartPoints", "Trail the stop once up (points, 0 = off)"], ["trailGapPoints", "Trailing gap (points behind best price)"],
                    ["maxTradesPerDay", "Trades per day (0 = no cap)"], ["algoLots", "Lots per trade"]].map(([k, l]) => (
                    <div key={k} className="field"><label>{l}</label><input type="number" step="any" min="0" value={p[k]} onChange={setNum(k)} /></div>))}
                  <div className="field"><label>Close the trade at (HH:MM, blank = off)</label>
                    <input type="time" value={p.exitTime || ""} onChange={(e) => setP({ ...p, exitTime: e.target.value })} /></div>
                  <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={!!p.partialBooking} onChange={(e) => setP({ ...p, partialBooking: e.target.checked })} />Book half at the profit target (needs 2+ lots)</label>
                  <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={!!p.askFirst} onChange={(e) => setP({ ...p, askFirst: e.target.checked })} />Ask me before each buy (Buy now / Skip)</label>
                </div>
                <div><button className="btn sm" onClick={() => { setP(IND_DEFAULTS); setView(VIEW_DEFAULTS); }}>Reset to the script's defaults</button></div>
              </div>
            )}

            {err && <div className="msg block">{err}</div>}
            {shown ? (
              <div className="chart-frame"><StackedChart bars={shown.bars} candleMarkers={markers} panels={panels} candleColors={candleColors} bg={bg} /></div>
            ) : !err && <div className="empty">Loading the chart…</div>}
          </div>

          <div className="strip" style={{ gridTemplateColumns: "repeat(5, 1fr)", border: 0, borderTop: "1px solid var(--rule)", borderRadius: "0 0 8px 8px" }}>
            <div><div className="l">Last BUY</div><div className="v">{d.lastBuy && d.lastBuy !== "NA" ? d.lastBuy : "—"}</div></div>
            <div><div className="l">Last {p.signalVersion === "original" ? "EXIT" : "SELL"}</div><div className="v">{d.lastExit && d.lastExit !== "NA" ? d.lastExit : "—"}</div></div>
            <div><div className="l">Call IV crossed above Put IV</div><div className="v">{d.lastBullCross && d.lastBullCross !== "NA" ? d.lastBullCross : "—"}</div></div>
            <div><div className="l">Put IV crossed above Call IV</div><div className="v">{d.lastBearCross && d.lastBearCross !== "NA" ? d.lastBearCross : "—"}</div></div>
            <div><div className="l">Cross strength</div><div className="v" style={{ fontSize: 16 }}>Call {d.callScore ?? "—"}/6 · Put {d.putScore ?? "—"}/6</div>
              <div className="s">ADX {num(d.adx, 1)} · RSI {num(d.rsi, 1)}</div></div>
          </div>
          <StrategyTest st={shown?.strategy} name={`${strike} ${optShown}`} tf={p.tf} onHours={(h) => setP({ ...p, algoHours: h })} />
        </section>
      </div>
    </div>
  );
}

// The trader's strategy replayed over the bars on the chart: BUY in, stop-loss or SELL out.
function StrategyTest({ st, name, tf, onHours }) {
  const [open, setOpen] = useState(false);
  if (!st) return null;
  const has = st.trades > 0;
  const pct = (v) => (v == null ? "—" : (v > 0 ? "+" : "") + num(v, 2) + "%");
  const hm = (iso) => (iso ? iso.slice(11, 16) : "—");
  return (
    <div style={{ borderTop: "1px solid var(--rule)", padding: "14px 16px" }}>
      <div className="row wrap" style={{ gap: 8, alignItems: "baseline" }}>
        <h3 style={{ margin: 0 }}>Strategy test on this chart</h3>
        <span className="small muted">
          {name} · {tf} min · BUY signal in{st.hours ? ` (only ${st.hours.map((h) => h + ":00").join(", ")} hours)` : ""}, out at {num(st.slPoints, 1)}-point stop-loss{st.targetPoints ? `, +${num(st.targetPoints, 1)}-point profit` : ""} or SELL · 1 lot ({st.lot}) · on {rs(st.capitalPaise, 0)}
        </span>
      </div>
      {!has ? (
        <div className="small muted" style={{ marginTop: 8 }}>No BUY signal on these {st.bars} bars, so no trades to measure yet.</div>
      ) : (
        <>
          <div className="strip" style={{ gridTemplateColumns: "repeat(6, minmax(0,1fr))", marginTop: 10 }}>
            <div><div className="l">Trades</div><div className="v">{st.trades}</div><div className="s">{st.wins} won · {st.losses} lost</div></div>
            <div><div className="l">Winning %</div><div className={"v " + (st.isGood ? "green" : "red")}>{st.winRate}%</div>
              <div className="s">{st.isGood ? "above" : "below"} the {st.goodWinRate}% mark</div></div>
            <div><div className="l">Net result</div><div className={"v " + pnlCls(st.netPnlPaise)}>{signed(st.netPnlPaise)}</div><div className="s">{pct(st.netPct)} · after {rs(st.chargesPaise, 0)} charges</div></div>
            <div><div className="l">Max drawdown</div><div className={"v " + (st.maxDrawdownPaise ? "red" : "muted")}>{st.maxDrawdownPaise ? rs(st.maxDrawdownPaise, 0) : "—"}</div><div className="s">{st.maxDrawdownPaise ? pct(st.maxDrawdownPct) : "no fall from a peak"}</div></div>
            <div><div className="l">Avg invested</div><div className="v">{rs(st.avgInvestedPaise, 0)}</div><div className="s">entry price × {st.lot}</div></div>
            <div><div className="l">Period</div><div className="v" style={{ fontSize: 15 }}>{st.periodFrom === st.periodTo ? st.periodFrom : `${st.periodFrom} to ${st.periodTo}`}</div><div className="s">{st.tradingDays} day{st.tradingDays === 1 ? "" : "s"} of bars</div></div>
          </div>
          <HourTable rows={st.byHour} chosen={st.hours} onHours={onHours} />
          <button className="btn sm ghost" style={{ marginTop: 8 }} onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"} the {st.trades} trades</button>
          {open && (
            <div className="table-wrap" style={{ maxHeight: 300, marginTop: 6 }}>
              <table><thead><tr><th className="l">In</th><th className="l">Out</th><th>Entry</th><th>Exit</th><th className="l">Why out</th><th>Invested</th><th>Points</th><th>P&amp;L</th><th>Return</th></tr></thead>
                <tbody>{st.closed.map((c, i) => (
                  <tr key={i}><td className="l">{hm(c.entryTs)}</td><td className="l">{hm(c.ts)}</td><td>{rs(c.entryPaise)}</td><td>{rs(c.exitPaise)}</td>
                    <td className={"l " + (c.exitReason === "Stop-loss" ? "red" : "")}>{c.exitReason}</td><td>{rs(c.investedPaise, 0)}</td>
                    <td className={pnlCls(c.points)}>{c.points > 0 ? "+" : ""}{num(c.points, 2)}</td>
                    <td className={pnlCls(c.pnlPaise)}>{signed(c.pnlPaise)}</td><td className={pnlCls(c.returnPct)}>{pct(c.returnPct)}</td></tr>))}
                </tbody></table></div>)}
        </>
      )}
    </div>
  );
}

// Which hour of the day the strategy makes money in: winning % and drawdown per hour.
export function HourTable({ rows, chosen, onHours, note }) {
  if (!rows) return null;
  const used = rows.filter((r) => r.trades);
  if (!used.length) return null;
  const good = rows.filter((r) => r.profitable).map((r) => r.hour);
  const pctS = (v) => (v == null ? "—" : num(v, 1) + "%");
  return (
    <div style={{ marginTop: 12 }}>
      <div className="row wrap" style={{ gap: 8, alignItems: "baseline" }}>
        <b style={{ fontWeight: 500 }}>By hour</b>
        <span className="small muted">{note || "by the hour each trade was entered · profitable = net gain and winning % above 35%"}</span>
        {onHours && (
          <span className="spacer" />
        )}
        {onHours && good.length > 0 && (
          <button className="btn sm" onClick={() => onHours(good.join(","))}>Trade only the profitable hours ({good.map((h) => h + ":00").join(", ")})</button>
        )}
        {onHours && chosen && <button className="btn sm ghost" onClick={() => onHours("")}>Back to all hours</button>}
      </div>
      <div className="table-wrap" style={{ marginTop: 6 }}>
        <table><thead><tr><th className="l">Hour</th><th>Trades</th><th>Won</th><th>Lost</th><th>Winning %</th><th>Net</th><th>Max drawdown</th><th className="l"></th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.hour} style={r.profitable ? { background: "rgba(36,123,80,0.06)" } : undefined}>
              <td className="l">{r.label}{chosen && !chosen.includes(r.hour) ? <span className="small muted"> · not traded</span> : null}</td>
              <td className={r.trades ? "" : "muted"}>{r.trades}</td><td className={r.trades ? "" : "muted"}>{r.wins}</td><td className={r.trades ? "" : "muted"}>{r.losses}</td>
              <td className={r.winRate == null ? "muted" : r.winRate > 35 ? "green" : "red"}>{pctS(r.winRate)}</td>
              <td className={r.trades ? pnlCls(r.netPaise) : "muted"}>{r.trades ? signed(r.netPaise) : "—"}</td>
              <td className={r.maxDrawdownPaise ? "red" : "muted"}>{r.maxDrawdownPaise ? `${rs(r.maxDrawdownPaise, 0)} (${num(r.maxDrawdownPct, 2)}%)` : "—"}</td>
              <td className="l small">{r.profitable ? <span className="green">profitable</span> : r.trades ? <span className="muted">avoid</span> : ""}</td>
            </tr>))}
          </tbody></table></div>
    </div>
  );
}
