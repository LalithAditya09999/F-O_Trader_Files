import React, { useEffect, useState } from "react";
import { api } from "../api.js";

// Demo mode: a real recorded NSE day played back fast. Everything (chart, signals,
// paper algo, stops) runs on the replayed clock; orders stay paper orders.

const fmtDay = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short", year: "numeric" });
const minutesFor = (speed) => Math.round(375 / speed);

export async function startReplay(ctx, { day, speed = 30, at = "09:15" }) {
  const { toast, loadSettings, changeSymbol, refresh } = ctx;
  const r = await api("/replay/start", { method: "POST", body: { day, speed, at } });
  await loadSettings();
  changeSymbol(r.status.symbol);
  refresh();
  toast("ok", `Replaying ${r.status.symbol} on ${fmtDay(r.status.date)} at ${speed}x from ${at}. Paper money only.`);
  return r;
}

// The strip under the top bar while a replay runs.
export function ReplayBar({ ctx }) {
  const { chain, toast, loadSettings, refresh } = ctx;
  const st = chain?.replay;
  const [speeds, setSpeeds] = useState([1, 5, 10, 30, 60, 120]);
  const [jump, setJump] = useState("");
  useEffect(() => { api("/replay").then((r) => setSpeeds(r.speeds)).catch(() => {}); }, []);
  if (!st?.active) return null;

  const control = async (body) => {
    try { await api("/replay/control", { method: "POST", body }); refresh(); }
    catch (e) { toast("err", e.message); }
  };
  const restart = async () => {
    if (!confirm("Start this day again from 09:15? The replay's open trades are closed first.")) return;
    try { await startReplay(ctx, { day: st.day, speed: st.speed }); } catch (e) { toast("err", e.message); }
  };
  const exit = async () => {
    if (!confirm("End the demo replay? Its open paper trades are closed at the replayed price, and the app goes back to the real market.")) return;
    try {
      await api("/replay/stop", { method: "POST" });
      await loadSettings(); refresh();
      toast("ok", "Demo replay ended. Back to the real market data.");
    } catch (e) { toast("err", e.message); }
  };

  return (
    <div className="notice replay" role="status">
      <span className="badge blue"><span className="dot" />Demo replay</span>
      <span className="grow">
        <b style={{ fontWeight: 500 }}>{st.symbol} · {fmtDay(st.date)}</b>
        <span className="muted"> · real NSE prices, played back · </span>
        <b className="mono" style={{ fontWeight: 500 }}>{st.time}</b>
        {st.finished ? <span className="muted"> · day over</span> : st.paused ? <span className="muted"> · paused</span> : null}
        <div className="meter" style={{ marginTop: 6, maxWidth: 420 }}><div style={{ width: st.progress + "%", background: "var(--data)" }} /></div>
      </span>
      <label className="small muted" style={{ display: "flex", gap: 6, alignItems: "center" }}>Speed
        <select value={st.speed} onChange={(e) => control({ speed: Number(e.target.value) })}>
          {speeds.map((s) => <option key={s} value={s}>{s}x{s > 1 ? ` (day in ${minutesFor(s)} min)` : " (real time)"}</option>)}
        </select></label>
      <button className="btn sm" disabled={st.finished} onClick={() => control({ paused: !st.paused })}>{st.paused ? "Play" : "Pause"}</button>
      <form style={{ display: "flex", gap: 6 }} onSubmit={(e) => { e.preventDefault(); if (jump) control({ at: jump }); }}>
        <input type="time" min="09:15" max="15:30" value={jump} onChange={(e) => setJump(e.target.value)} style={{ width: 110 }} aria-label="Jump ahead to" />
        <button className="btn sm" disabled={!jump || st.finished}>Jump</button>
      </form>
      <button className="btn sm" onClick={restart}>Restart</button>
      <button className="btn sm danger" onClick={exit}>End demo</button>
    </div>
  );
}

// The card in Account → Data and settings.
export function ReplayCard({ ctx }) {
  const { toast, chain } = ctx;
  const [info, setInfo] = useState(null);
  const [day, setDay] = useState("");
  const [speed, setSpeed] = useState(30);
  const [at, setAt] = useState("09:15");
  const [busy, setBusy] = useState(false);
  const load = () => api("/replay").then((r) => { setInfo(r); setDay((d) => d || r.days[0]?.id || ""); }).catch((e) => toast("err", e.message));
  useEffect(() => { load(); }, []); // eslint-disable-line

  const record = async () => {
    setBusy(true);
    try {
      const r = await api("/replay/record", { method: "POST", body: { symbol: ctx.symbol } });
      toast("ok", `Saved ${r.day.symbol} ${fmtDay(r.day.date)} (${r.day.strikes} strikes) for replay.`);
      setDay(r.day.id); load();
    } catch (e) { toast("err", e.message); }
    finally { setBusy(false); }
  };
  const start = async () => {
    setBusy(true);
    try { await startReplay(ctx, { day, speed, at }); ctx.go("watch"); }
    catch (e) { toast("err", e.message); }
    finally { setBusy(false); }
  };
  if (!info) return null;
  const running = chain?.source === "REPLAY";

  return (
    <div className="card">
      <div className="card-h"><h3>Demo mode: replay a real day</h3>
        {running && <div className="right"><span className="badge blue"><span className="dot" />running</span></div>}</div>
      <div className="card-b stack small">
        <div className="muted" style={{ lineHeight: 1.5 }}>
          Plays back a real NSE trading day, fast, so you can watch the chart, the BUY / SELL signals, the alerts and the paper algo
          (stop-loss, target, trailing stop, time exit) work, even when the market is closed. The app's clock follows the replayed day.
          Paper money only. Trades from an earlier run of the same day count toward that day's limits; reset the paper account for a clean run.
        </div>
        {info.days.length === 0 ? <div className="msg warn">No recorded day yet. Record one after the market closes.</div> : (
          <>
            <div className="field"><label>Day</label>
              <select value={day} onChange={(e) => setDay(e.target.value)}>
                {info.days.map((d) => <option key={d.id} value={d.id}>{d.symbol} · {fmtDay(d.date)} · expiry {d.expiry} · {d.strikes} strikes</option>)}
              </select></div>
            <div className="grid cols-2">
              <div className="field"><label>Speed</label>
                <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
                  {info.speeds.map((s) => <option key={s} value={s}>{s}x{s > 1 ? ` (day in ${minutesFor(s)} min)` : " (real time)"}</option>)}
                </select></div>
              <div className="field"><label>Start at</label>
                <input type="time" min="09:15" max="15:30" value={at} onChange={(e) => setAt(e.target.value || "09:15")} /></div>
            </div>
            <button className="btn primary" disabled={busy || !day} onClick={start}>{running ? "Restart the replay" : "Start the replay"}</button>
          </>
        )}
        <div className="row" style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <button className="btn sm" disabled={busy || running} onClick={record}>{busy ? "Working…" : `Record the last session (${ctx.symbol})`}</button>
          <span className="faint">Saves the latest day's real prices from NSE (after 15:30; may not work from cloud servers).</span>
        </div>
      </div>
    </div>
  );
}
