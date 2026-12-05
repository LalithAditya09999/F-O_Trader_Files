import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { time } from "../format.js";

const NEEDS_VALUE = ["SPOT_ABOVE", "SPOT_BELOW", "PCR_ABOVE", "PCR_BELOW", "PNL_BELOW", "PNL_ABOVE"];

function AlertsBody({ ctx }) {
  const { chain, toast } = ctx;
  const [data, setData] = useState(null);
  const [f, setF] = useState({ kind: "INDICATOR_SIGNAL", value: "", strike: "ATM", optType: "CE", low: "", high: "", label: "", tf: 5, length: 20, watch: "both", signals: null });

  const load = () => api("/alerts").then(setData).catch((e) => toast("err", e.message));
  useEffect(() => { load(); const id = setInterval(load, 4000); return () => clearInterval(id); }, []); // eslint-disable-line

  const create = async () => {
    const sym = chain?.symbol || "NIFTY";
    let params;
    if (NEEDS_VALUE.includes(f.kind)) params = { symbol: sym, value: Number(f.value) };
    else if (f.kind === "PREMIUM_ZONE") params = { symbol: sym, strike: f.strike, optType: f.optType, low: Number(f.low), high: Number(f.high) };
    else params = { symbol: sym, expiry: chain?.expiry, strike: f.strike, optType: f.optType, tf: Number(f.tf), length: Number(f.length),
      watch: f.watch, signals: f.signals || data.defaultIndicatorSignals };
    try {
      await api("/alerts", { method: "POST", body: { kind: f.kind, params, label: f.label || null } });
      toast("ok", "Alert created");
      load();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const toggle = async (a) => { await api(`/alerts/${a.id}`, { method: "PUT", body: { active: !a.active } }).catch((e) => toast("err", e.message)); load(); };
  const del = async (a) => { if (!confirm("Delete this alert?")) return; await api(`/alerts/${a.id}`, { method: "DELETE" }).catch((e) => toast("err", e.message)); load(); };

  if (!data) return <div className="empty">Loading…</div>;
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  return (
    <div className="grid cols-2" style={{ alignItems: "start" }}>
      <div className="stack">
        <div className="card">
          <div className="card-h"><h3>New alert on {chain?.symbol}</h3></div>
          <div className={"msg " + (data.telegram ? "ok" : "info")} style={{ margin: "10px 12px 0" }}>
            Delivery: on-screen toast + sound{typeof Notification !== "undefined" && Notification.permission === "granted" ? " + desktop notification" : " (enable desktop alerts in the top bar)"}
            {data.telegram ? " + Telegram ✓" : ". Telegram to phone: not set up (see README)."}
          </div>
          <div className="card-b stack">
            <div className="field"><label>Condition</label>
              <select value={f.kind} onChange={set("kind")}>
                {Object.entries(data.kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select></div>
            {NEEDS_VALUE.includes(f.kind) && <div className="field"><label>Value</label><input type="number" value={f.value} onChange={set("value")} /></div>}
            {(f.kind === "PREMIUM_ZONE" || f.kind === "INDICATOR_SIGNAL") && (
              <div className="grid cols-2">
                <div className="field"><label>Strike</label>
                  <select value={f.strike} onChange={set("strike")}>
                    <option value="ATM">ATM (follows spot)</option>
                    {chain?.rows.map((r) => <option key={r.strike} value={r.strike}>{r.strike}</option>)}
                  </select></div>
                <div className="field"><label>Option</label>
                  <select value={f.optType} onChange={set("optType")}><option>CE</option><option>PE</option></select></div>
              </div>
            )}
            {f.kind === "PREMIUM_ZONE" && (
              <div className="grid cols-2">
                <div className="field"><label>Zone low ₹</label><input type="number" value={f.low} onChange={set("low")} /></div>
                <div className="field"><label>Zone high ₹</label><input type="number" value={f.high} onChange={set("high")} /></div>
              </div>
            )}
            {f.kind === "INDICATOR_SIGNAL" && (
              <>
              <div className="field"><label>Alert me on</label>
                <div className="row wrap small" style={{ gap: 10 }}>
                  {data.indicatorSignals.map((x) => {
                    const cur = f.signals || data.defaultIndicatorSignals;
                    return (
                      <label key={x} className="row"><input type="checkbox" checked={cur.includes(x)}
                        onChange={(e) => setF({ ...f, signals: e.target.checked ? [...cur, x] : cur.filter((y) => y !== x) })} />{x}</label>
                    );
                  })}
                </div></div>
              <div className="field"><label>Watch</label>
                <select value={f.watch} onChange={set("watch")}>
                  <option value="both">Selected option + opposite option (same strike)</option>
                  <option value="selected">Selected option only</option>
                  <option value="opposite">Opposite option only</option>
                </select></div>
              </>
            )}
            {f.kind === "INDICATOR_SIGNAL" && (
              <div className="grid cols-2">
                <div className="field"><label>Timeframe (min)</label>
                  <select value={f.tf} onChange={set("tf")}>{[1, 3, 5, 15].map((x) => <option key={x}>{x}</option>)}</select></div>
                <div className="field"><label>Entry length</label><input type="number" value={f.length} onChange={set("length")} /></div>
              </div>
            )}
            <div className="field"><label>Label (optional)</label><input value={f.label} onChange={set("label")} /></div>
            <button className="btn" onClick={create}>Create alert</button>
          </div>
        </div>
      </div>
      <div className="stack">
        <div className="card">
          <div className="card-h"><h3>Alert rules</h3></div>
          <table>
            <tbody>
              {data.alerts.length === 0 && <tr><td className="empty">No alerts.</td></tr>}
              {data.alerts.map((a) => (
                <tr key={a.id} style={!a.active ? { opacity: 0.5 } : undefined}>
                  <td className="l" style={{ whiteSpace: "normal" }}>
                    <b>{a.label || a.kindLabel}</b>
                    <div className="small muted">{a.kindLabel} · {Object.entries(a.params).filter(([k]) => k !== "inputs").map(([k, v]) => (Array.isArray(v) ? v.join(", ") : `${k} ${v}`)).join(" · ")}</div>
                  </td>
                  <td>{a.active ? (a.armed ? <span className="badge green">armed</span> : <span className="badge gold">fired</span>) : <span className="badge grey">off</span>}</td>
                  <td><span className="row" style={{ justifyContent: "flex-end" }}>
                    <button className="btn sm ghost" onClick={() => toggle(a)}>{a.active ? "Disable" : "Enable"}</button>
                    <button className="btn sm danger" onClick={() => del(a)}>Delete</button></span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      <div className="card">
        <div className="card-h"><h3>Alert history</h3></div>
        <div className="table-wrap" style={{ maxHeight: 700 }}>
          <table>
            <tbody>
              {data.events.length === 0 && <tr><td className="empty">Nothing yet.</td></tr>}
              {data.events.map((e) => (
                <tr key={e.id}>
                  <td className="l muted" style={{ width: 70 }}>{time(e.ts)}</td>
                  <td className={"l " + (e.level === "crit" ? "red" : e.level === "warn" ? "gold" : "muted")} style={{ whiteSpace: "normal" }}>{e.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      </div>
    </div>
  );
}

export default function AlertsPage({ ctx }) {
  return (
    <div className="stack">
      <div className="title-row">
        <div>
          <h1>Alerts</h1>
          <p className="sub">Rules that watch the market for you. They notify you; they never place orders.</p>
        </div>
      </div>
      <div className="legacy"><AlertsBody ctx={ctx} /></div>
    </div>
  );
}
