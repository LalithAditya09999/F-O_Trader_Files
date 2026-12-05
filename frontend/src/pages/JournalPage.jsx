import React, { useEffect, useState } from "react";
import { api } from "../api.js";

const EMOTIONS = ["", "Calm", "Confident", "Unsure", "FOMO", "Fearful", "Revenge", "Bored"];

export default function JournalPage({ ctx }) {
  const { toast } = ctx;
  const [entries, setEntries] = useState([]);
  const [f, setF] = useState({ instrument: "", setup: "", reason: "", emotion: "", rating: "", lessons: "", tags: "" });
  const [edit, setEdit] = useState({});

  const load = () => api("/journal").then((r) => setEntries(r.entries)).catch((e) => toast("err", e.message));
  useEffect(() => { load(); }, []); // eslint-disable-line

  const add = async () => {
    try {
      await api("/journal", { method: "POST", body: { ...f, rating: f.rating ? Number(f.rating) : null } });
      setF({ instrument: "", setup: "", reason: "", emotion: "", rating: "", lessons: "", tags: "" });
      toast("ok", "Journal entry saved");
      load();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const saveReview = async (id) => {
    try {
      await api(`/journal/${id}`, { method: "PUT", body: edit[id] });
      setEdit((x) => { const y = { ...x }; delete y[id]; return y; });
      load();
    } catch (e) {
      toast("err", e.message);
    }
  };

  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const emoCount = entries.reduce((a, e) => (e.emotion ? { ...a, [e.emotion]: (a[e.emotion] || 0) + 1 } : a), {});

  return (
    <div className="grid" style={{ gridTemplateColumns: "340px minmax(0,1fr)", alignItems: "start" }}>
      <div className="stack">
        <div className="card">
          <div className="card-h"><h3>New entry</h3></div>
          <div className="card-b stack">
            <div className="field"><label>Instrument</label><input value={f.instrument} onChange={set("instrument")} placeholder="e.g. NIFTY 23400 CE" /></div>
            <div className="field"><label>Setup</label><input value={f.setup} onChange={set("setup")} placeholder="breakout, IV crush, premium > entry…" /></div>
            <div className="field"><label>Reason / plan</label><textarea value={f.reason} onChange={set("reason")} /></div>
            <div className="grid cols-2">
              <div className="field"><label>State of mind</label><select value={f.emotion} onChange={set("emotion")}>{EMOTIONS.map((x) => <option key={x}>{x}</option>)}</select></div>
              <div className="field"><label>Execution 1–5</label><input type="number" min="1" max="5" value={f.rating} onChange={set("rating")} /></div>
            </div>
            <div className="field"><label>Lessons</label><textarea value={f.lessons} onChange={set("lessons")} /></div>
            <div className="field"><label>Tags</label><input value={f.tags} onChange={set("tags")} /></div>
            <button className="btn" onClick={add}>Save entry</button>
          </div>
        </div>
        <div className="card">
          <div className="card-h"><h3>State of mind across trades</h3></div>
          <div className="card-b stack">
            {Object.keys(emoCount).length === 0 && <span className="muted">No data yet.</span>}
            {Object.entries(emoCount).map(([k, v]) => (
              <div key={k} className="row"><span style={{ width: 80 }} className={["FOMO", "Revenge", "Bored", "Fearful"].includes(k) ? "red" : "green"}>{k}</span>
                <div className="meter" style={{ flex: 1 }}><div style={{ width: (v / entries.length) * 100 + "%", background: "var(--neutral)" }} /></div><span>{v}</span></div>
            ))}
          </div>
        </div>
      </div>
      <div className="card">
        <div className="card-h"><h3>Trade journal</h3><span className="right small muted">Entries from the order ticket are added automatically. Add lessons after each trade.</span></div>
        <div className="table-wrap" style={{ maxHeight: 760 }}>
          <table>
            <thead><tr><th className="l">When</th><th className="l">Instrument</th><th className="l">Setup / reason</th><th className="l">Mind</th><th>Rating</th><th className="l">Lessons (post-trade review)</th><th></th></tr></thead>
            <tbody>
              {entries.length === 0 && <tr><td colSpan={7} className="empty">No entries yet.</td></tr>}
              {entries.map((e) => (
                <tr key={e.id}>
                  <td className="l muted">{e.ts.slice(5, 16).replace("T", " ")}</td>
                  <td className="l">{e.instrument}</td>
                  <td className="l" style={{ whiteSpace: "normal", maxWidth: 320 }}>{e.setup && <b>{e.setup}: </b>}{e.reason}</td>
                  <td className="l">{e.emotion}</td>
                  <td>{edit[e.id] ? <input type="number" min="1" max="5" style={{ width: 50 }} value={edit[e.id].rating ?? ""} onChange={(x) => setEdit({ ...edit, [e.id]: { ...edit[e.id], rating: Number(x.target.value) } })} /> : e.rating ?? "—"}</td>
                  <td className="l" style={{ whiteSpace: "normal", minWidth: 220 }}>
                    {edit[e.id] ? <textarea value={edit[e.id].lessons ?? ""} onChange={(x) => setEdit({ ...edit, [e.id]: { ...edit[e.id], lessons: x.target.value } })} /> : (e.lessons || <span className="faint">not reviewed</span>)}
                  </td>
                  <td>{edit[e.id] ? <button className="btn sm" onClick={() => saveReview(e.id)}>Save</button>
                    : <button className="btn sm ghost" onClick={() => setEdit({ ...edit, [e.id]: { lessons: e.lessons || "", rating: e.rating } })}>Review</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
