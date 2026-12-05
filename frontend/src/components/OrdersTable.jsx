import React, { useState } from "react";
import { api } from "../api.js";
import { num, time } from "../format.js";

const WORKING = ["OPEN", "TRIGGER_PENDING", "PENDING"];
const STATUS = {
  FILLED: ["Filled", "ok"], OPEN: ["Open", "data"], TRIGGER_PENDING: ["Waiting for trigger", "data"], PENDING: ["Sending", "neutral"],
  CANCELLED: ["Cancelled", "neutral"], REJECTED: ["Rejected", "bad"],
};
const TYPE = { MARKET: "Market", LIMIT: "Limit", SL: "Stop-limit", "SL-M": "Stop-market" };
const ROLE = { SL: "Stop-loss", TARGET: "Target", SQUAREOFF: "Square-off", EXIT: "Exit" };

export default function OrdersTable({ ctx, onlyWorking }) {
  const { state, refresh, toast } = ctx;
  const [editing, setEditing] = useState(null);
  if (!state) return null;
  const orders = onlyWorking ? state.orders.filter((o) => WORKING.includes(o.status)) : state.orders.filter((o) => !WORKING.includes(o.status));

  const cancel = async (o) => {
    try { await api(`/orders/${o.id}/cancel`, { method: "POST" }); toast("ok", `Cancelled ${o.instrument}`); }
    catch (e) { toast("err", e.message); }
    refresh();
  };
  const saveEdit = async () => {
    try {
      const body = { qty: Number(editing.qty) };
      if (editing.limit !== "") body.limitPrice = editing.limit;
      if (editing.trigger !== "") body.triggerPrice = editing.trigger;
      await api(`/orders/${editing.id}`, { method: "PUT", body });
      toast("ok", "Order modified");
      setEditing(null);
    } catch (e) { toast("err", e.message); }
    refresh();
  };
  const cancelAll = async () => {
    if (!confirm("Cancel all open orders, including stop-losses?")) return;
    try { const r = await api("/orders/cancel-all", { method: "POST" }); toast("ok", `Cancelled ${r.cancelled} orders`); }
    catch (e) { toast("err", e.message); }
    refresh();
  };

  return (
    <section className="panel" aria-label={onlyWorking ? "Open orders" : "Order history"}>
      {onlyWorking && orders.length > 0 && (
        <div className="panel-h"><span className="muted">{orders.length} open</span>
          <div className="right"><button className="btn sm danger" onClick={cancelAll}>Cancel all</button></div></div>
      )}
      <div className="scroll">
        <table>
          <thead><tr>
            <th>Time</th><th>Instrument</th><th>Side</th><th>Type</th><th className="r">Qty</th><th className="r">Price</th><th className="r">Avg</th><th>Status</th><th></th>
          </tr></thead>
          <tbody>
            {orders.length === 0 && <tr><td colSpan={9} className="empty">{onlyWorking ? "No open orders." : "No orders today."}</td></tr>}
            {orders.map((o) => {
              const isEdit = editing?.id === o.id;
              const [label, cls] = STATUS[o.status] || [o.status, "neutral"];
              return (
                <tr key={o.id}>
                  <td className="muted">{time(o.created_at).slice(0, 5)}</td>
                  <td>{o.instrument}{ROLE[o.role] && <span className="muted"> · {ROLE[o.role]}</span>}</td>
                  <td className={o.side === "BUY" ? "data" : "neg"}>{o.side === "BUY" ? "Buy" : "Sell"}</td>
                  <td className="muted">{TYPE[o.order_type]} · {o.product === "MIS" ? "Intraday" : "Overnight"}</td>
                  <td className="r">{isEdit ? <input style={{ width: 80 }} value={editing.qty} onChange={(e) => setEditing({ ...editing, qty: e.target.value })} /> : `${o.filled_qty} / ${o.qty}`}</td>
                  <td className="r">
                    {isEdit ? (
                      <span className="row" style={{ justifyContent: "flex-end" }}>
                        {o.limit_paise != null && <input aria-label="Limit price" style={{ width: 90 }} value={editing.limit} onChange={(e) => setEditing({ ...editing, limit: e.target.value })} />}
                        {o.trigger_paise != null && <input aria-label="Trigger price" style={{ width: 90 }} value={editing.trigger} onChange={(e) => setEditing({ ...editing, trigger: e.target.value })} />}
                      </span>
                    ) : <>{o.limit_paise ? num(o.limit_paise / 100) : "Market"}{o.trigger_paise ? <span className="muted"> · trigger {num(o.trigger_paise / 100)}</span> : ""}</>}
                  </td>
                  <td className="r">{o.avg_paise ? num(o.avg_paise / 100) : "—"}</td>
                  <td><span className={"pill " + cls} title={o.reject_reason || ""}>{label}</span>
                    {o.status === "REJECTED" && o.reject_reason && <div className="small muted" style={{ whiteSpace: "normal", maxWidth: 360, padding: "2px 0 6px" }}>{o.reject_reason}</div>}</td>
                  <td className="r">
                    {WORKING.includes(o.status) && (
                      <span className="row" style={{ justifyContent: "flex-end" }}>
                        {isEdit ? <>
                          <button className="btn sm primary" onClick={saveEdit}>Save</button>
                          <button className="btn sm ghost" onClick={() => setEditing(null)}>Cancel edit</button>
                        </> : <button className="btn sm" onClick={() => setEditing({ id: o.id, qty: o.qty,
                          limit: o.limit_paise != null ? (o.limit_paise / 100).toFixed(2) : "",
                          trigger: o.trigger_paise != null ? (o.trigger_paise / 100).toFixed(2) : "" })}>Modify</button>}
                        <button className="btn sm danger" onClick={() => cancel(o)}>Cancel</button>
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
