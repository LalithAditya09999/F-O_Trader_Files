import React, { useEffect, useState } from "react";

function AngelCard({ toast }) {
  const [st, setSt] = useState(null);
  const [test, setTest] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = () => api("/angelone/status").then(setSt).catch((e) => toast("err", e.message));
  useEffect(() => { load(); const id = setInterval(load, 5000); return () => clearInterval(id); }, []); // eslint-disable-line
  const run = async () => {
    setBusy(true); setTest(null);
    try { setTest(await api("/angelone/test", { method: "POST" })); load(); }
    catch (e) { setTest({ ok: false, error: e.message }); }
    finally { setBusy(false); }
  };
  if (!st) return null;
  return (
    <div className="card">
      <div className="card-h"><h3>Angel One market data</h3>
        <div className="right">
          {st.streamConnected ? <span className="badge green"><span className="dot" />streaming</span>
            : st.loggedIn ? <span className="badge gold">logged in</span>
            : st.configured ? <span className="badge grey">not connected</span> : <span className="badge red">not set up</span>}
          <button className="btn sm" disabled={!st.configured || busy} onClick={run}>{busy ? "Testing…" : "Test connection"}</button>
        </div></div>
      <div className="card-b stack small">
        {!st.configured && (
          <div className="msg warn">
            Set these environment variables on the server, then restart it: <b>{st.missing.join(", ")}</b>. Steps are in the README
            ("Angel One"). Credentials are never entered or stored in this app.
          </div>
        )}
        <table><tbody>
          <tr><td className="l muted">Logged in at</td><td>{st.loggedInAt ? st.loggedInAt.slice(0, 19).replace("T", " ") : "—"}</td></tr>
          <tr><td className="l muted">Live stream</td><td>{st.streamConnected ? `connected · last tick ${st.lastTickSecondsAgo ?? "—"}s ago` : "off"}</td></tr>
          <tr><td className="l muted">Contracts streaming</td><td>{st.subscribed}</td></tr>
          <tr><td className="l muted">Instruments loaded</td><td>{st.instruments}</td></tr>
          {st.lastError && <tr><td className="l muted">Last error</td><td className="red" style={{ whiteSpace: "normal" }}>{st.lastError}</td></tr>}
        </tbody></table>
        {test && (test.ok
          ? <div className="msg ok">Connected in {test.seconds}s: NIFTY {test.spot} · {test.expiry} {test.atm} CE ₹{test.atmCallLtp} · volume {test.atmCallVolume} · {test.candlesToday} candles today</div>
          : <div className="msg block">{test.error}</div>)}
        <span className="faint">Then choose "Angel One" as the data source above. If Angel One fails, the app shows delayed NSE data and says so; it never switches to simulated prices.</span>
      </div>
    </div>
  );
}
import { api } from "../api.js";
import { ReplayCard } from "../components/Replay.jsx";

export default function SettingsPage({ ctx }) {
  const { settings, loadSettings, toast, refresh } = ctx;
  const [s, setS] = useState(null);
  const [resetText, setResetText] = useState("");

  useEffect(() => { if (settings) setS(JSON.parse(JSON.stringify(settings.settings))); }, [settings]);
  if (!s) return <div className="empty">Loading…</div>;

  const save = async (patch, msg = "Settings saved") => {
    try {
      await api("/settings", { method: "PUT", body: patch });
      toast("ok", msg);
      await loadSettings();
      refresh();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const reset = async () => {
    try {
      await api("/paper/reset", { method: "POST", body: { confirm: resetText } });
      toast("ok", "Paper account reset. The audit trail is kept.");
      setResetText("");
      refresh();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const mapEditor = (key, label) => (
    <div className="card">
      <div className="card-h"><h3>{label}</h3><div className="right"><button className="btn sm" onClick={() => save({ [key]: s[key] })}>Save</button></div></div>
      <table><tbody>
        {Object.entries(s[key]).map(([k, v]) => (
          <tr key={k}><td className="l">{k}</td><td style={{ width: 120 }}>
            <input type="number" value={v} onChange={(e) => setS({ ...s, [key]: { ...s[key], [k]: Number(e.target.value) } })} /></td></tr>
        ))}
      </tbody></table>
    </div>
  );

  return (
    <div className="grid cols-2" style={{ alignItems: "start" }}>
      <div className="stack">
        <div className="card">
          <div className="card-h"><h3>Market data &amp; broker</h3></div>
          <div className="card-b stack">
            <div className="field"><label>Data source</label>
              <select value={s.data_source} onChange={(e) => save({ data_source: e.target.value }, "Data source changed")}>
                <option value="angelone">Angel One: live broker feed (recommended)</option>
                <option value="auto">Auto: NSE when reachable, else simulated</option>
                <option value="nse">NSE only (delayed; orders only in market hours)</option>
                <option value="sim">Simulated live market (practise any time)</option>
                {s.data_source === "replay" && <option value="replay">Demo replay of a real day (end it to switch)</option>}
              </select></div>
            <div className="field"><label>Default index</label>
              <select value={s.symbol} onChange={(e) => save({ symbol: e.target.value })}>
                {settings.symbols.map((x) => <option key={x}>{x}</option>)}</select></div>
            <div className="grid cols-2">
              <div className="field"><label>NSE refresh (s)</label><input type="number" value={s.nse_refresh_seconds} onChange={(e) => setS({ ...s, nse_refresh_seconds: Number(e.target.value) })} /></div>
              <div className="field"><label>Strikes each side of ATM</label><input type="number" value={s.band_strikes} onChange={(e) => setS({ ...s, band_strikes: Number(e.target.value) })} /></div>
            </div>
            <div className="field"><label>Broker</label>
              <select value={s.broker} onChange={(e) => save({ broker: e.target.value })}>
                {settings.brokers.map((b) => <option key={b.id} value={b.id} disabled={!b.enabled}>{b.label}</option>)}</select></div>
            <div className="field"><label>Algo / strategy tag (sent with every order)</label><input value={s.algo_tag} onChange={(e) => setS({ ...s, algo_tag: e.target.value })} /></div>
            <div className="grid cols-2">
              <div className="field"><label>Paper slippage (ticks)</label><input type="number" value={s.paper.slippage_ticks} onChange={(e) => setS({ ...s, paper: { ...s.paper, slippage_ticks: Number(e.target.value) } })} /></div>
              <div className="field"><label>Paper capital ₹</label><input type="number" value={s.starting_capital_paise / 100} onChange={(e) => setS({ ...s, starting_capital_paise: Math.round(Number(e.target.value) * 100) })} /></div>
            </div>
            <button className="btn" onClick={() => {
              const patch = { nse_refresh_seconds: s.nse_refresh_seconds, band_strikes: s.band_strikes, algo_tag: s.algo_tag, paper: s.paper };
              if (s.starting_capital_paise !== settings.settings.starting_capital_paise) patch.starting_capital_paise = s.starting_capital_paise;
              save(patch);
            }}>Save</button>
          </div>
        </div>
        <div className="card">
          <div className="card-h"><h3>Reset paper account</h3></div>
          <div className="card-b stack">
            <span className="muted small">Deletes all paper orders and trades. The audit trail is never deleted.</span>
            <div className="row"><input placeholder="type RESET" value={resetText} onChange={(e) => setResetText(e.target.value)} />
              <button className="btn danger" disabled={resetText !== "RESET"} onClick={reset}>Reset</button></div>
          </div>
        </div>
      </div>
      <div className="stack">
        <ReplayCard ctx={ctx} />
        <AngelCard toast={toast} />
        {mapEditor("lot_sizes", "Lot sizes (verify against NSE circulars)")}
        {mapEditor("freeze_qty", "Freeze quantity (max per order)")}
        {mapEditor("charges", "Charges model (edit to match your broker)")}
      </div>
    </div>
  );
}
