import React, { useEffect, useState } from "react";
import { api } from "../api.js";

export default function AuditPage({ ctx }) {
  const { toast } = ctx;
  const [rows, setRows] = useState([]);
  const [filter, setFilter] = useState("");
  const [verify, setVerify] = useState(null);

  const load = () => api(`/audit?limit=500${filter ? "&action=" + encodeURIComponent(filter) : ""}`).then((r) => setRows(r.entries)).catch((e) => toast("err", e.message));
  useEffect(() => { load(); }, [filter]); // eslint-disable-line

  const check = async () => {
    try { setVerify(await api("/audit/verify")); } catch (e) { toast("err", e.message); }
  };

  return (
    <div className="card">
      <div className="card-h">
        <h3>Audit trail</h3>
        <span className="small muted">append-only and hash-chained: any edit or deletion breaks the chain</span>
        <div className="right">
          <input placeholder="filter action (ORDER, KILL…)" value={filter} onChange={(e) => setFilter(e.target.value.toUpperCase())} style={{ width: 200 }} />
          <button className="btn sm" onClick={check}>Verify integrity</button>
          {verify && (verify.ok ? <span className="badge green">intact · {verify.checked} records</span> : <span className="badge red">BROKEN at #{verify.brokenAt}</span>)}
        </div>
      </div>
      <div className="table-wrap" style={{ maxHeight: 760 }}>
        <table>
          <thead><tr><th className="l">#</th><th className="l">Time</th><th className="l">Actor</th><th className="l">Action</th><th className="l">Detail</th><th className="l">Hash</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="l faint">{r.id}</td>
                <td className="l muted">{r.ts.slice(0, 19).replace("T", " ")}</td>
                <td className="l">{r.actor}</td>
                <td className={"l " + (r.action.includes("REJECT") || r.action.includes("KILL") ? "red" : r.action.includes("FILL") ? "green" : "")} title={r.action}>{r.action.charAt(0) + r.action.slice(1).toLowerCase().replaceAll("_", " ")}</td>
                <td className="l small muted" style={{ whiteSpace: "normal", maxWidth: 620, wordBreak: "break-word" }}>{JSON.stringify(r.detail)}</td>
                <td className="l faint small">{r.hash.slice(0, 10)}…</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
