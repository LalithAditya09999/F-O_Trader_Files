import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import TopBar from "./components/TopBar.jsx";
import Toasts from "./components/Toasts.jsx";
import OrderTicket from "./components/OrderTicket.jsx";
import WatchPage from "./pages/WatchPage.jsx";
import ChainPage from "./pages/ChainPage.jsx";
import AlertsPage from "./pages/AlertsPage.jsx";
import OrdersPage from "./pages/OrdersPage.jsx";
import AccountPage from "./pages/AccountPage.jsx";
import { ReplayBar, startReplay } from "./components/Replay.jsx";
import AlgoControl from "./components/AlgoControl.jsx";

// Five places, named in words (Kite's principle: a few plain destinations).
export const PAGES = [
  ["watch", "Watch"],
  ["chain", "Option chain"],
  ["alerts", "Alerts"],
  ["orders", "Orders"],
  ["account", "Account"],
];

function beep(level) {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const tones = level === "crit" ? [660, 440, 660, 440] : [880, 1100, 880];
    tones.forEach((f, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.connect(g); g.connect(ctx.destination);
      o.frequency.value = f; g.gain.value = 0.08;
      o.start(ctx.currentTime + i * 0.25); o.stop(ctx.currentTime + i * 0.25 + 0.18);
    });
  } catch { /* audio is blocked until the user interacts with the page */ }
}

export default function App() {
  const [page, setPage] = useState(() => (location.hash.slice(1) || "watch"));
  const [state, setState] = useState(null);
  const [chain, setChain] = useState(null);
  const [settings, setSettings] = useState(null);
  const [symbol, setSymbol] = useState(null);
  const [expiry, setExpiry] = useState(null);
  const [offline, setOffline] = useState(null);
  const [chainErr, setChainErr] = useState(null);
  const [toasts, setToasts] = useState([]);
  const [ticket, setTicket] = useState(null);
  const lastEvent = useRef(null);

  const go = useCallback((p) => { setPage(p); location.hash = p; window.scrollTo(0, 0); }, []);
  useEffect(() => {
    const onHash = () => setPage(location.hash.slice(1) || "watch");
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const toast = useCallback((kind, text) => {
    const id = Math.random().toString(36).slice(2);
    setToasts((t) => [...t.slice(-4), { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "crit" || kind === "err" ? 12000 : 6000);
  }, []);

  const loadSettings = useCallback(async () => {
    const s = await api("/settings");
    setSettings(s);
    setSymbol((cur) => cur || s.settings.symbol);
    return s;
  }, []);

  const refreshState = useCallback(async () => {
    try {
      const s = await api(`/state?since_event=${lastEvent.current ?? 0}`);
      setOffline(null);
      if (s.events.length) {
        const maxId = Math.max(...s.events.map((e) => e.id));
        if (lastEvent.current !== null) {
          [...s.events].reverse().forEach((e) => {
            toast(e.level, e.message);
            // desktop notification: reaches the trader even when this tab is in the background
            if ("Notification" in window && Notification.permission === "granted" && e.level !== "info") {
              try {
                const n = new Notification(e.level === "crit" ? "Trading alert: action needed" : "Trading alert", {
                  body: e.message, tag: "evt-" + e.id, requireInteraction: e.level === "crit",
                });
                n.onclick = () => { window.focus(); n.close(); };   // jump straight to the Buy / Skip buttons
              } catch { /* some browsers only allow notifications from a service worker */ }
            }
          });
          beep(s.events.some((e) => e.level === "crit") ? "crit" : "warn");
        }
        lastEvent.current = Math.max(lastEvent.current ?? 0, maxId);
      } else if (lastEvent.current === null) {
        lastEvent.current = 0;
      }
      setState(s);
    } catch (e) {
      setOffline(e.message);
    }
  }, [toast]);

  const refreshChain = useCallback(async () => {
    if (!symbol) return;
    try {
      const q = new URLSearchParams({ symbol });
      if (expiry) q.set("expiry", expiry);
      setChain(await api(`/market/chain?${q}`));
      setChainErr(null);
    } catch (e) {
      setChainErr(e.message);
    }
  }, [symbol, expiry]);

  useEffect(() => { loadSettings().catch((e) => setOffline(e.message)); }, [loadSettings]);
  useEffect(() => { refreshState(); const id = setInterval(refreshState, 2000); return () => clearInterval(id); }, [refreshState]);
  useEffect(() => { refreshChain(); const id = setInterval(refreshChain, 3000); return () => clearInterval(id); }, [refreshChain]);

  const refresh = useCallback(() => { refreshState(); refreshChain(); }, [refreshState, refreshChain]);
  const openTicket = useCallback((prefill) => setTicket({ ...prefill, _n: Date.now() }), []);
  const changeSymbol = (s) => { setSymbol(s); setExpiry(null); setChain(null); };

  const ctx = { state, chain, settings, symbol, expiry, setExpiry, changeSymbol, refresh, toast, openTicket, loadSettings, go };

  const switchToSim = async () => {
    try {
      await api("/settings", { method: "PUT", body: { data_source: "sim" } });
      await loadSettings();
      toast("ok", "Switched to the simulated market for practice. Nothing here is real money.");
      refresh();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const replayLatest = async () => {
    try {
      const r = await api("/replay");
      if (!r.days.length) { toast("warn", "No recorded day to replay yet. Record one in Account → Data and settings."); return; }
      await startReplay(ctx, { day: r.days[0].id, speed: 30 });
      go("watch");
    } catch (e) {
      toast("err", e.message);
    }
  };

  // One notice at a time, most serious first.
  const risk = state?.risk;
  let notice = null;
  if (offline) notice = { cls: "bad", text: offline };
  else if (risk?.killSwitch) notice = { cls: "bad", text: `Kill switch is on (${risk.killReason}). New trades are blocked for today; exits still work.` };
  else if (risk?.cooloffActive) notice = { cls: "warn", text: `Cool-off after a losing streak until ${risk.cooloffUntil?.slice(11, 16)}. Take a break and review your journal.` };
  else if (chainErr) notice = { cls: "bad", text: `Market data: ${chainErr}` };
  else if (chain?.fallback) notice = { cls: "warn", text: `${chain.fallback}.`, action: ["Check connection", () => go("account")] };
  else if (chain && chain.source === "NSE" && !chain.marketOpen)
    notice = { cls: "", text: "Market is closed. Prices are from the last close and orders are blocked.", action: ["Practise on the simulated market", switchToSim],
      action2: ["Replay a real day (demo)", replayLatest] };

  return (
    <>
      <TopBar ctx={ctx} page={page} />
      {notice && (
        <div className={"notice " + notice.cls} role="status">
          <span className="grow">{notice.text}</span>
          {notice.action2 && <button className="btn sm" onClick={notice.action2[1]}>{notice.action2[0]}</button>}
          {notice.action && <button className="btn sm" onClick={notice.action[1]}>{notice.action[0]}</button>}
        </div>
      )}
      <ReplayBar ctx={ctx} />
      <AlgoControl ctx={ctx} />
      <main className="page">
        {page === "watch" && <WatchPage ctx={ctx} />}
        {page === "chain" && <ChainPage ctx={ctx} />}
        {page === "alerts" && <AlertsPage ctx={ctx} />}
        {page === "orders" && <OrdersPage ctx={ctx} />}
        {page === "account" && <AccountPage ctx={ctx} />}
      </main>
      <p className="footer-note">
        Paper trading. Signals are analytics, not investment advice. In SEBI's study, 9 in 10 individual F&amp;O traders lost money.
      </p>
      {ticket && <OrderTicket ctx={ctx} ticket={ticket} onClose={() => setTicket(null)} />}
      <Toasts toasts={toasts} onClose={(id) => setToasts((t) => t.filter((x) => x.id !== id))} />
    </>
  );
}
