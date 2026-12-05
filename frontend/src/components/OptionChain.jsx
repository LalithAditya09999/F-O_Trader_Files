import React, { useState } from "react";
import { lakh, num } from "../format.js";

// Seven columns by default (OI, change in OI, LTP on each side of the strike); IV, delta and bid/ask on request.
export default function OptionChain({ ctx }) {
  const { chain, setExpiry, openTicket } = ctx;
  const [more, setMore] = useState(false);
  if (!chain) return <div className="panel empty">Loading the option chain…</div>;

  const maxOI = Math.max(1, ...chain.rows.flatMap((r) => [r.CE.oi, r.PE.oi]));
  const pick = (r, opt, side) => openTicket({ symbol: chain.symbol, expiry: chain.expiry, strike: r.strike, optType: opt, side });
  const bs = (r, opt) => (
    <span className="bs">
      <button className="b" aria-label={`Buy ${r.strike} ${opt}`} onClick={() => pick(r, opt, "BUY")}>B</button>
      <button className="s" aria-label={`Sell ${r.strike} ${opt}`} onClick={() => pick(r, opt, "SELL")}>S</button>
    </span>
  );

  return (
    <section className="panel" aria-labelledby="chain-h">
      <div className="panel-h">
        <h2 id="chain-h">Calls and puts</h2>
        <span className="muted hide-sm">Lot {chain.lotSize} · data at {chain.timestamp}</span>
        <div className="right">
          <label className="check"><input type="checkbox" checked={more} onChange={(e) => setMore(e.target.checked)} />More columns</label>
          <select aria-label="Expiry" value={chain.expiry} onChange={(e) => setExpiry(e.target.value)} style={{ width: 140 }}>
            {chain.expiries.map((e) => <option key={e}>{e}</option>)}
          </select>
        </div>
      </div>
      <div className="scroll">
        <table className="chain">
          <thead>
            <tr>
              {more && <><th className="r">IV</th><th className="r">Delta</th><th className="r">Bid / ask</th></>}
              <th className="r">Call OI</th><th className="r">Change in OI</th><th className="r">Call LTP</th>
              <th className="c">Strike</th>
              <th>Put LTP</th><th>Change in OI</th><th>Put OI</th>
              {more && <><th>Bid / ask</th><th>Delta</th><th>IV</th></>}
            </tr>
          </thead>
          <tbody>
            {chain.rows.map((r) => {
              const ceItm = r.strike < chain.spot, peItm = r.strike > chain.spot;
              return (
                <tr key={r.strike} className={r.isATM ? "atm" : ""}>
                  {more && <>
                    <td className={"r" + (ceItm ? " itm" : "")}>{num(r.CE.iv, 1)}</td>
                    <td className={"r muted" + (ceItm ? " itm" : "")}>{num(r.CE.delta, 2)}</td>
                    <td className={"r muted" + (ceItm ? " itm" : "")}>{num(r.CE.bid)} / {num(r.CE.ask)}</td>
                  </>}
                  <td className={"r oi" + (ceItm ? " itm" : "")}><i style={{ right: 12, width: `${(r.CE.oi / maxOI) * 70}%` }} /><span>{lakh(r.CE.oi)}</span></td>
                  <td className={"r " + (r.CE.chgOi < 0 ? "neg" : "muted") + (ceItm ? " itm" : "")}>{r.CE.chgOi > 0 ? "+" : ""}{lakh(r.CE.chgOi)}</td>
                  <td className={"r" + (ceItm ? " itm" : "")}>{bs(r, "CE")}{num(r.CE.ltp)}</td>
                  <td className="strike">{r.strike}</td>
                  <td className={peItm ? "itm" : ""}>{num(r.PE.ltp)}{bs(r, "PE")}</td>
                  <td className={(r.PE.chgOi < 0 ? "neg" : "muted") + (peItm ? " itm" : "")}>{r.PE.chgOi > 0 ? "+" : ""}{lakh(r.PE.chgOi)}</td>
                  <td className={"oi" + (peItm ? " itm" : "")}><i style={{ left: 12, width: `${(r.PE.oi / maxOI) * 70}%` }} /><span>{lakh(r.PE.oi)}</span></td>
                  {more && <>
                    <td className={"muted" + (peItm ? " itm" : "")}>{num(r.PE.bid)} / {num(r.PE.ask)}</td>
                    <td className={"muted" + (peItm ? " itm" : "")}>{num(r.PE.delta, 2)}</td>
                    <td className={peItm ? "itm" : ""}>{num(r.PE.iv, 1)}</td>
                  </>}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="small muted" style={{ padding: "12px 20px" }}>Point at a row and press B or S to place an order. Shaded cells are in the money. OI is in contracts.</p>
    </section>
  );
}
