import React, { useState } from "react";
import { num } from "../format.js";

const W = 820, H = 300, PL = 64, PR = 16, PT = 14, PB = 28;

export default function PayoffChart({ payoff, spot }) {
  const [hover, setHover] = useState(null);
  if (!payoff) return <div className="empty">Add legs to see the payoff.</div>;
  const { x, expiry, today, breakevens } = payoff;
  const ys = [...expiry, ...today, 0];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.08 || 1;
  lo -= pad; hi += pad;
  const sx = (v) => PL + ((v - x[0]) / (x[x.length - 1] - x[0])) * (W - PL - PR);
  const sy = (v) => PT + ((hi - v) / (hi - lo)) * (H - PT - PB);
  const path = (arr) => arr.map((v, i) => `${i ? "L" : "M"}${sx(x[i]).toFixed(1)},${sy(v).toFixed(1)}`).join("");
  const area = `${path(expiry)}L${sx(x[x.length - 1])},${sy(0)}L${sx(x[0])},${sy(0)}Z`;
  const zeroY = sy(0);
  const yTicks = Array.from({ length: 5 }, (_, i) => lo + ((hi - lo) * i) / 4);
  const xTicks = Array.from({ length: 7 }, (_, i) => x[0] + ((x[x.length - 1] - x[0]) * i) / 6);

  const onMove = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const v = x[0] + ((px - PL) / (W - PL - PR)) * (x[x.length - 1] - x[0]);
    let idx = 0;
    for (let i = 0; i < x.length; i++) if (Math.abs(x[i] - v) < Math.abs(x[idx] - v)) idx = i;
    setHover(px >= PL && px <= W - PR ? idx : null);
  };

  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      <defs>
        <clipPath id="above"><rect x={0} y={0} width={W} height={zeroY} /></clipPath>
        <clipPath id="below"><rect x={0} y={zeroY} width={W} height={H} /></clipPath>
      </defs>
      {yTicks.map((t, i) => (
        <g key={i}>
          <line x1={PL} x2={W - PR} y1={sy(t)} y2={sy(t)} stroke="#e3e6ea" />
          <text x={PL - 6} y={sy(t) + 3} fill="#6b6b6b" fontSize="11" textAnchor="end">{num(t, 0)}</text>
        </g>
      ))}
      {xTicks.map((t, i) => (
        <text key={i} x={sx(t)} y={H - 8} fill="#6b6b6b" fontSize="11" textAnchor={i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle"}>{num(t, 0)}</text>
      ))}
      <path d={area} fill="rgba(36,123,80,0.12)" clipPath="url(#above)" />
      <path d={area} fill="rgba(196,36,42,0.10)" clipPath="url(#below)" />
      <line x1={PL} x2={W - PR} y1={zeroY} y2={zeroY} stroke="#9aa0a6" />
      <path d={path(today)} fill="none" stroke="#1d5fbf" strokeWidth="1.5" strokeDasharray="5 4" />
      <path d={path(expiry)} fill="none" stroke="#141414" strokeWidth="2" />
      {spot && (
        <g>
          <line x1={sx(spot)} x2={sx(spot)} y1={PT} y2={H - PB} stroke="#a16207" strokeDasharray="3 3" />
          <text x={sx(spot) + 4} y={PT + 10} fill="#a16207" fontSize="11">spot {num(spot, 0)}</text>
        </g>
      )}
      {breakevens.map((b, i) => (
        <g key={i}>
          <circle cx={sx(b)} cy={zeroY} r="3.5" fill="#c2410c" />
          <text x={sx(b)} y={zeroY + 14} fill="#c2410c" fontSize="11" textAnchor="middle">{num(b, 0)}</text>
        </g>
      ))}
      {hover != null && (
        <g>
          <line x1={sx(x[hover])} x2={sx(x[hover])} y1={PT} y2={H - PB} stroke="#7a96b0" strokeWidth="0.6" />
          <circle cx={sx(x[hover])} cy={sy(expiry[hover])} r="3" fill="#141414" />
          <circle cx={sx(x[hover])} cy={sy(today[hover])} r="3" fill="#1d5fbf" />
          <rect x={Math.min(sx(x[hover]) + 8, W - 190)} y={PT + 18} width="180" height="48" rx="4" fill="#ffffff" stroke="#e3e6ea" />
          <text x={Math.min(sx(x[hover]) + 16, W - 182)} y={PT + 34} fill="#141414" fontSize="11">At {num(x[hover], 0)}</text>
          <text x={Math.min(sx(x[hover]) + 16, W - 182)} y={PT + 48} fill={expiry[hover] >= 0 ? "#247b50" : "#c4242a"} fontSize="11">Expiry ₹{num(expiry[hover], 0)}</text>
          <text x={Math.min(sx(x[hover]) + 16, W - 182)} y={PT + 61} fill="#1d5fbf" fontSize="11">Today ₹{num(today[hover], 0)}</text>
        </g>
      )}
    </svg>
  );
}
