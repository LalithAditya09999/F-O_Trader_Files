import React, { useState } from "react";
import ReportsPage from "./ReportsPage.jsx";
import RiskPage from "./RiskPage.jsx";
import JournalPage from "./JournalPage.jsx";
import SettingsPage from "./SettingsPage.jsx";
import AuditPage from "./AuditPage.jsx";
import { pnlCls, rs, signed } from "../format.js";

const TABS = [
  ["performance", "Funds and performance"],
  ["risk", "Risk limits"],
  ["journal", "Journal"],
  ["settings", "Data and settings"],
  ["audit", "Audit trail"],
];

export default function AccountPage({ ctx }) {
  const [tab, setTab] = useState("performance");
  const a = ctx.state?.account;
  return (
    <div className="stack">
      <div className="title-row">
        <div>
          <h1>Account</h1>
          <p className="sub">
            {a ? <>Paper account · equity {rs(a.equityPaise, 0)} · total <span className={pnlCls(a.totalPnlPaise)}>{signed(a.totalPnlPaise)}</span> since start</> : "Loading…"}
          </p>
        </div>
      </div>
      <div className="tabs" role="tablist">
        {TABS.map(([id, l]) => <button key={id} role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>{l}</button>)}
      </div>
      <div className="legacy">
        {tab === "performance" && <ReportsPage ctx={ctx} />}
        {tab === "risk" && <RiskPage ctx={ctx} />}
        {tab === "journal" && <JournalPage ctx={ctx} />}
        {tab === "settings" && <SettingsPage ctx={ctx} />}
        {tab === "audit" && <AuditPage ctx={ctx} />}
      </div>
    </div>
  );
}
