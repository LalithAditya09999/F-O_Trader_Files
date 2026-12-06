import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { pnlCls, rs, signed } from "../format.js";

// [key, label, kind, help]
const FIELDS = [
  ["max_daily_loss_paise", "Max daily loss (₹)", "rupees", "New positions are blocked past this loss; with auto-kill on, everything is squared off and the day is locked."],
  ["auto_kill_on_max_loss", "Auto kill switch at max loss", "bool", "Square off and lock the day automatically when the daily loss limit is hit."],
  ["max_lots_per_order", "Max lots per order", "int", "Stops fat-finger quantity mistakes."],
  ["max_open_lots_per_symbol", "Max open lots per index", "int", "Caps total exposure in one underlying."],
  ["max_orders_per_second", "Max orders / second", "int", "SEBI's retail-algo framework treats more than 10 orders/sec as an algo needing registration."],
  ["max_orders_per_minute", "Max orders / minute", "int", ""],
  ["max_orders_per_day", "Max orders / day", "int", "Overtrading guard."],
  ["price_band_pct", "Fat-finger band (% of LTP)", "int", "Limit prices further than this from LTP are blocked (stop triggers get a wider band)."],
  ["allow_naked_short", "Allow naked option selling", "bool", "Off = every short option must be covered by a long of the same expiry and type."],
  ["short_margin_pct", "Short margin estimate (% notional)", "int", "Rough SPAN + exposure estimate used for the margin check."],
  ["require_journal_note", "Require a reason for every trade", "bool", "Forces a written plan before risking money."],
  ["require_stop_loss", "Require a stop-loss on entries", "bool", "Every new position must carry a bracket stop-loss."],
  ["auto_stop_loss_points", "Automatic stop-loss (points)", "float", "Every buy gets a stop this many points under its fill price; when hit, it exits and alerts you. 0 turns it off."],
  ["algo_target_points", "Algo profit target (points)", "float", "The paper algo books profit this many points over its buy price. 0 turns it off."],
  ["algo_trail_start_points", "Algo trailing stop starts at (points)", "float", "Once the algo's trade is up this many points, its stop follows the price. 0 turns it off."],
  ["algo_trail_gap_points", "Algo trailing gap (points)", "float", "How far under the best price the trailing stop stays. It only ever moves up."],
  ["algo_partial_booking", "Algo books half at the target", "bool", "With 2+ lots: sell half at the profit target and move the stop for the rest up to the buy price."],
  ["algo_exit_time", "Algo closes its trade at (HH:MM IST)", "text", "Blank = off. After this time the algo also takes no new trade."],
  ["algo_max_trades_per_day", "Algo trades per day", "int", "0 = no cap."],
  ["loss_streak_cooloff", "Losing streak before cool-off", "int", "0 disables. After this many consecutive losing trades, new trades pause."],
  ["cooloff_minutes", "Cool-off length (minutes)", "int", ""],
  ["enforce_market_hours", "Enforce NSE market hours", "bool", "Blocks orders outside 09:15–15:30 IST when using NSE data."],
  ["auto_square_off_time", "MIS auto square-off (HH:MM IST)", "text", "Intraday positions are closed at this time."],
  ["min_premium_warn_paise", "Warn below premium (₹)", "rupees", "Flags far-OTM 'lottery ticket' buys."],
  ["cancel_ratio_warn", "Cancel/fill ratio warning", "float", "High cancel rates can look like spoofing to the exchange."],
  ["duplicate_window_seconds", "Duplicate-order window (s)", "int", ""],
];

const GUARDS = [
  ["Kill switch", "One click cancels all orders, closes all positions and blocks new trades for the day. Tripped automatically at the daily loss limit, and then it cannot be turned off until tomorrow."],
  ["Exits always allowed", "Loss limits, cool-offs and the kill switch block new exposure only. Reducing a position is never blocked, so you can always get flat."],
  ["Pre-trade risk checks", "Lot size, per-order lots, open-lot cap, funds and margin, fat-finger price band and tick size are checked on every order, with a live preview in the ticket."],
  ["Self-trade prevention", "An order that would match your own resting order on the other side is blocked: wash trades are prohibited by SEBI's PFUTP regulations."],
  ["Anti-spoofing monitor", "The cancel-to-fill ratio is tracked and you are warned before order behaviour starts to look like layering or spoofing."],
  ["Order-rate throttle", "Orders per second, minute and day are capped. SEBI's retail algo framework requires registration above 10 orders/second."],
  ["Algo tag on every order", "Each order carries the configured algo/strategy id, as SEBI requires for API orders, and is written to the tamper-evident audit trail."],
  ["Freeze-quantity slicing", "Orders above the exchange freeze limit are split into compliant slices automatically."],
  ["No naked shorts by default", "Short options must be hedged; strategy baskets send hedge legs first and square-off buys back shorts first."],
  ["Behavioural guards", "Mandatory trade reason, state-of-mind check, losing-streak cool-off and overtrading limits target the habits behind most F&O losses."],
  ["Rules locked when tilted", "Risk limits cannot be edited while the kill switch or a cool-off is active."],
];

export default function RiskPage({ ctx }) {
  const { state, settings, loadSettings, toast, refresh } = ctx;
  const [form, setForm] = useState(null);

  useEffect(() => {
    if (settings) setForm({ ...settings.settings.risk });
  }, [settings]);

  if (!state || !form) return <div className="empty">Loading…</div>;
  const r = state.risk;
  const a = state.account;

  const save = async () => {
    try {
      await api("/settings", { method: "PUT", body: { risk: form } });
      toast("ok", "Risk limits saved (logged in the audit trail).");
      await loadSettings();
      refresh();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const input = ([k, , kind]) => {
    const v = form[k];
    if (kind === "bool") return <input type="checkbox" checked={!!v} onChange={(e) => setForm({ ...form, [k]: e.target.checked })} />;
    if (kind === "rupees") return <input type="number" value={v / 100} onChange={(e) => setForm({ ...form, [k]: Math.round(Number(e.target.value) * 100) })} />;
    if (kind === "text") return <input value={v} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />;
    return <input type="number" step={kind === "float" ? "0.5" : "1"} value={v} onChange={(e) => setForm({ ...form, [k]: Number(e.target.value) })} />;
  };

  const locked = r.killSwitch || r.cooloffActive;

  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="grid cols-6">
        <div className="stat"><div className="l">Day P&amp;L (net of charges)</div><div className={"v " + pnlCls(a.dayPnlPaise)}>{signed(a.dayPnlPaise)}</div>
          <div className="s">realised {rs(a.realizedTodayPaise, 0)} · charges {rs(a.chargesTodayPaise, 0)}</div></div>
        <div className="stat"><div className="l">Daily loss limit used</div><div className={"v " + (r.lossUsedPct > 75 ? "red" : r.lossUsedPct > 40 ? "gold" : "")}>{r.lossUsedPct}%</div>
          <div className="meter" style={{ marginTop: 6 }}><div style={{ width: Math.min(100, r.lossUsedPct) + "%", background: r.lossUsedPct > 75 ? "var(--put)" : "var(--gold)" }} /></div></div>
        <div className="stat"><div className="l">Margin used (est.)</div><div className="v">{rs(a.marginUsedPaise, 0)}</div><div className="s">available {rs(a.availablePaise, 0)}</div></div>
        <div className="stat"><div className="l">Orders today</div><div className="v">{r.orderStats.total}</div>
          <div className="s">{r.orderStats.filled} filled · {r.orderStats.cancelled} cancelled · {r.orderStats.rejected} rejected</div></div>
        <div className="stat"><div className="l">Cancel / fill ratio</div><div className={"v " + (r.orderStats.cancelRatio >= form.cancel_ratio_warn ? "red" : "")}>{r.orderStats.cancelRatio}</div></div>
        <div className="stat"><div className="l">Losing streak</div><div className={"v " + (a.lossStreak ? "red" : "")}>{a.lossStreak}</div>
          <div className="s">{r.cooloffActive ? `cool-off until ${r.cooloffUntil?.slice(11, 16)}` : `cool-off at ${form.loss_streak_cooloff || "off"}`}</div></div>
      </div>

      <div className="grid cols-2" style={{ alignItems: "start" }}>
        <div className="card">
          <div className="card-h"><h3>Risk limits</h3>
            <div className="right">{locked && <span className="badge red">locked: kill switch / cool-off</span>}
              <button className="btn sm" onClick={save} disabled={locked}>Save limits</button></div></div>
          <table>
            <tbody>
              {FIELDS.map((f) => (
                <tr key={f[0]}>
                  <td className="l" style={{ whiteSpace: "normal" }}>{f[1]}{f[3] && <div className="small faint">{f[3]}</div>}</td>
                  <td style={{ width: 140 }}>{input(f)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card">
          <div className="card-h"><h3>Trading conduct &amp; compliance guards</h3></div>
          <div className="card-b stack">
            {GUARDS.map(([t, d]) => (
              <div key={t}><b style={{ fontWeight: 500 }}>{t}</b><div className="muted small" style={{ marginTop: 2, lineHeight: 1.5 }}>{d}</div></div>
            ))}
            <div className="msg warn">
              Paper mode. Before connecting a live broker: register the static IP and algo with the broker, keep API keys in
              environment variables, and verify lot and freeze sizes against the latest NSE circulars.
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
