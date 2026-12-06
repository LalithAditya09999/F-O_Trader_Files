import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { PAGES } from "../App.jsx";
import { num } from "../format.js";

// The product's mark: two candles, the rising one in the data blue.
const Mark = () => (
  <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
    <rect x="4" y="7" width="5" height="9" rx="1" fill="#141414" />
    <rect x="6" y="4" width="1" height="15" fill="#141414" />
    <rect x="13" y="5" width="5" height="11" rx="1" fill="#1d5fbf" />
    <rect x="15" y="2" width="1" height="17" fill="#1d5fbf" />
  </svg>
);

export default function TopBar({ ctx, page }) {
  const { state, chain, settings, symbol, changeSymbol, refresh, toast, go } = ctx;
  const [clock, setClock] = useState("");
  const [notif, setNotif] = useState(typeof Notification === "undefined" ? "unsupported" : Notification.permission);

  useEffect(() => {
    const tick = () => setClock(new Date().toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false, hour: "2-digit", minute: "2-digit" }));
    tick();
    const id = setInterval(tick, 10000);
    return () => clearInterval(id);
  }, []);

  const askNotif = async () => {
    const r = await Notification.requestPermission();
    setNotif(r);
    if (r === "granted") new Notification("Desktop alerts are on", { body: "Alerts will reach you even when this tab is in the background." });
    else toast("warn", "Desktop notifications are blocked. Allow them in the browser's site settings.");
  };

  const risk = state?.risk;
  const toggleKill = async () => {
    if (risk?.killSwitch) {
      if (!confirm("Turn the kill switch off and allow new trades again today?")) return;
      try { await api("/risk/kill-switch", { method: "POST", body: { on: false } }); toast("ok", "Kill switch off."); }
      catch (e) { toast("err", e.message); }
    } else {
      const reason = prompt("Kill switch: cancels all working orders, closes all positions at market and blocks new trades for the rest of the day.\n\nReason:", "Stopping for the day");
      if (reason === null) return;
      try {
        const r = await api("/risk/kill-switch", { method: "POST", body: { on: true, reason } });
        toast("crit", `Kill switch on. ${r.cancelled} orders cancelled, ${r.squaredOff.length} positions closed.`);
      } catch (e) { toast("err", e.message); }
    }
    refresh();
  };

  const src = chain?.source;
  const live = src === "ANGEL" || (src === "NSE" && chain?.marketOpen && !chain?.fallback);
  const srcText = !chain ? "Connecting" : src === "ANGEL" ? "Angel One live" : src === "SIM" ? "Simulated" : src === "REPLAY" ? `Replay ${chain.replay?.date?.slice(5) ?? ""}` :
    chain.fallback ? "NSE delayed (fallback)" : chain.marketOpen ? "NSE delayed" : "Market closed";
  const unread = state?.events?.filter((e) => e.level !== "info").length || 0;

  return (
    <header className="topbar">
      <div className="topbar-inner">
        <div className="brand"><Mark /><span className="brand-name">DRB Desk</span></div>
        <nav className="nav" aria-label="Main">
          {PAGES.map(([id, label]) => (
            <button key={id} className={page === id ? "on" : ""} onClick={() => go(id)} aria-current={page === id ? "page" : undefined}>
              {label}{id === "alerts" && unread > 0 && page !== "alerts" ? <span className="count">{unread}</span> : null}
            </button>
          ))}
        </nav>
        <div className="spacer" />
        <div className="index-pick">
          <select aria-label="Index" value={symbol || ""} onChange={(e) => changeSymbol(e.target.value)}>
            {(settings?.symbols || []).map((s) => <option key={s}>{s}</option>)}
          </select>
          <span>{chain ? num(chain.spot) : "—"}</span>
        </div>
        <span className="status-text hide-sm"><span className={"status-dot" + (live ? " live" : "")} />{srcText} · {src === "REPLAY" ? chain.replay?.time?.slice(0, 5) : clock}</span>
        {notif === "default" && <button className="btn sm hide-md" onClick={askNotif}>Turn on desktop alerts</button>}
        <button className={"btn sm" + (risk?.killSwitch ? "" : " danger")} onClick={toggleKill} title="Emergency stop for today">
          {risk?.killSwitch ? "Kill switch on" : "Kill switch"}
        </button>
      </div>
    </header>
  );
}
