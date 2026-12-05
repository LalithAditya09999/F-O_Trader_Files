import React, { useState } from "react";
import OptionChain from "../components/OptionChain.jsx";
import StrategyPage from "./StrategyPage.jsx";
import { num } from "../format.js";

export default function ChainPage({ ctx }) {
  const { chain } = ctx;
  const [tab, setTab] = useState("chain");
  const s = chain?.summary;

  // the finding: positioning read in words (analytics, not advice)
  const lowerFirst = (t) => t.charAt(0).toLowerCase() + t.slice(1);
  const sub = s ? `Positioning reads ${s.bias.toLowerCase()}${s.biasReasons.length ? `: ${lowerFirst(s.biasReasons[0])}` : ""}.` : "Loading…";

  return (
    <div className="stack">
      <div className="title-row">
        <div>
          <h1>Option chain</h1>
          <p className="sub">{sub}</p>
        </div>
      </div>

      {s && (
        <div className="strip" style={{ gridTemplateColumns: "repeat(5, 1fr)" }}>
          <div><div className="l">Spot</div><div className="v">{num(chain.spot)}</div><div className="s">ATM {chain.atm} · {s.daysToExpiry} days to expiry</div></div>
          <div><div className="l">Put-call ratio (OI)</div><div className="v">{num(s.pcr, 2)}</div><div className="s">by volume {num(s.pcrVolume, 2)}</div></div>
          <div><div className="l">Max pain</div><div className="v">{s.maxPain ?? "—"}</div><div className="s">{s.maxPain ? `${num(Math.abs(chain.spot - s.maxPain), 0)} pts ${chain.spot >= s.maxPain ? "below" : "above"} spot` : ""}</div></div>
          <div><div className="l">Support · resistance</div><div className="v">{s.support} · {s.resistance}</div><div className="s">largest put · call OI</div></div>
          <div><div className="l">Expected move to expiry</div><div className="v">±{num((chain.spot * s.expectedMovePct) / 100, 0)}</div><div className="s">ATM IV {s.atmIV ? num(s.atmIV, 1) + "%" : "—"} · straddle {num(s.straddle)}</div></div>
        </div>
      )}

      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "chain"} className={tab === "chain" ? "on" : ""} onClick={() => setTab("chain")}>Chain</button>
        <button role="tab" aria-selected={tab === "strategy"} className={tab === "strategy" ? "on" : ""} onClick={() => setTab("strategy")}>Strategy builder</button>
      </div>
      {tab === "chain" ? <OptionChain ctx={ctx} /> : <StrategyPage ctx={ctx} />}
    </div>
  );
}
