import React, { useState } from "react";
import { num } from "../format.js";

/**
 * Candles on top + any number of line panels below, sharing one time axis.
 * Each panel scales on its own, so line groups can never overlap the candles
 * or each other (the problem the "compression/offset" inputs tried to solve).
 */
const W = 760, PL = 8, PR = 96, GAP = 8;
const MARK = {
  BUY: { c: "#1d5fbf", up: true }, EXIT: { c: "#6b6b6b", up: false }, SELL: { c: "#c4242a", up: false },
  T1: { c: "#a16207", up: false, tri: true },
  SL: { c: "#c4242a", up: false },
  "Buy TV×IV": { c: "#247b50", up: true }, "Buy IV angle": { c: "#247b50", up: true }, "Buy IV>TV": { c: "#247b50", up: true },
  "VWAP BUY": { c: "#3d3d3d", up: true }, "VWAP SELL": { c: "#3d3d3d", up: false },
  "MID ▲": { c: "#6b6b6b", up: true }, "MID ▼": { c: "#6b6b6b", up: false },
  "STRONG CALL": { c: "#1d5fbf", up: true }, "STRONG PUT": { c: "#c4242a", up: false },
  "CALL>PUT": { c: "#247b50", up: true }, "PUT>CALL": { c: "#7b1fa2", up: false },
};
const hhmm = (t) => new Date(t * 1000).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

export default function StackedChart({ bars, candleMarkers = [], panels, candleColors, bg, overlays = [], levels = [] }) {
  const [hover, setHover] = useState(null);
  if (!bars?.length) return <div className="empty">No intraday history for this contract yet.</div>;
  const n = bars.length;
  const step = (W - PL - PR) / n;
  const cx = (i) => PL + i * step + step / 2;
  const idxOf = Object.fromEntries(bars.map((b, i) => [b.t, i]));

  const layout = [];
  let y = 4;
  const candleH = 190;
  layout.push({ y, h: candleH });
  y += candleH + GAP + 18;
  panels.forEach((p) => { layout.push({ y, h: p.height || 80 }); y += (p.height || 80) + GAP + 18; });
  const H = y + 16;

  // candle scale
  const ovVals = overlays.flatMap((o) => o.data.filter((v) => v != null));
  const lo = Math.min(...bars.map((b) => b.l), ...ovVals), hi = Math.max(...bars.map((b) => b.h), ...ovVals);
  const pad = (hi - lo) * 0.12 || 1;
  const cy = (v) => layout[0].y + ((hi + pad - v) / (hi - lo + 2 * pad)) * layout[0].h;

  const onMove = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.floor((px - PL) / step);
    setHover(i >= 0 && i < n ? i : null);
  };

  const tag = (yy, color, text, key, dark) => (
    <g key={key}>
      <rect x={W - PR + 4} y={yy - 8} width={PR - 6} height={16} rx="3" fill={color} />
      <text x={W - PR + 8} y={yy + 4} fontSize="11" fill={dark ? "#000" : "#fff"}>{text}</text>
    </g>
  );

  const xTicks = bars.map((b, i) => [b, i]).filter(([, i]) => i % Math.max(1, Math.round(n / 8)) === 0);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      {bg && bars.map((b, i) => bg[i] && (
        <rect key={"bg" + b.t} x={PL + i * step} width={step + 0.5} y={layout[0].y} height={layout[0].h} fill={bg[i]} />
      ))}
      {levels.map((lv, k) => {
        const i0 = idxOf[lv.fromT] ?? 0;
        const i1 = lv.toT != null ? (idxOf[lv.toT] ?? n - 1) : n - 1;
        const yy = cy(lv.price);
        if (yy < layout[0].y || yy > layout[0].y + layout[0].h) return null;
        return <line key={"lv" + k} x1={cx(i0)} x2={cx(i1)} y1={yy} y2={yy} stroke={lv.color} strokeWidth="1" strokeDasharray={lv.toT != null ? "4 3" : undefined} opacity="0.8" />;
      })}
      {overlays.map((ov, k) => {
        const d = ov.data.map((v, i) => (v == null ? null : `${cx(i).toFixed(1)},${cy(v).toFixed(1)}`))
          .reduce((acc, pt, i, arr) => (pt == null ? acc : acc + (i && arr[i - 1] != null ? "L" : "M") + pt), "");
        return <path key={"ov" + k} d={d} fill="none" stroke={ov.color} strokeWidth="1.3" strokeDasharray={ov.dash || undefined} />;
      })}
      {/* candles */}
      {bars.map((b, i) => {
        const up = b.c >= b.o;
        const col = candleColors?.[i] || (up ? "#247b50" : "#c4242a");
        return (
          <g key={b.t}>
            <line x1={cx(i)} x2={cx(i)} y1={cy(b.h)} y2={cy(b.l)} stroke={col} />
            <rect x={cx(i) - Math.max(1, step * 0.32)} width={Math.max(2, step * 0.64)} y={Math.min(cy(b.o), cy(b.c))}
              height={Math.max(1, Math.abs(cy(b.o) - cy(b.c)))} fill={col} />
          </g>
        );
      })}
      {(() => { const stack = {}; return candleMarkers.map((m, k) => {
        const i = idxOf[m.t];
        if (i == null || !MARK[m.type]) return null;
        const { c, up, tri } = MARK[m.type];
        if (tri) {   // T1: small triangle right above the candle (repeats while premium ≥ T1)
          const ty = cy(bars[i].h) - 4;
          return <path key={k} d={`M${cx(i) - 3},${ty} L${cx(i) + 3},${ty} L${cx(i)},${ty - 5}Z`} fill={c}><title>T1 reached</title></path>;
        }
        const sk = m.t + (up ? "u" : "d");
        const lvl = (stack[sk] = (stack[sk] ?? -1) + 1);
        const yy = up ? cy(bars[i].l) + 14 + lvl * 18 : cy(bars[i].h) - 14 - lvl * 18;
        const w = m.type.length * 6.4 + 10;
        return (
          <g key={k}>
            <rect x={cx(i) - w / 2} y={yy - 8} width={w} height={16} rx="3" fill={c} />
            <text x={cx(i)} y={yy + 3} fontSize="11" textAnchor="middle" fill="#fff">{m.type}</text>
          </g>
        );
      }); })()}
      {tag(cy(bars[n - 1].c), bars[n - 1].c >= bars[n - 1].o ? "#247b50" : "#c4242a", num(bars[n - 1].c), "last")}

      {/* line panels */}
      {panels.map((p, pi) => {
        const L = layout[pi + 1];
        const vals = p.series.flatMap((s) => s.data.filter((v) => v != null));
        let plo = Math.min(...vals), phi = Math.max(...vals);
        if (!vals.length) { plo = 0; phi = 1; }
        const pp = (phi - plo) * 0.1 || 1;
        const sy = (v) => L.y + ((phi + pp - v) / (phi - plo + 2 * pp)) * L.h;
        return (
          <g key={pi}>
            <rect x={PL} y={L.y} width={W - PL - PR} height={L.h} fill="none" stroke="#e3e6ea" />
            <text x={PL + 4} y={L.y - 3} fontSize="11" fill="#5f6368">{p.title}</text>
            {p.series.map((s, si) => {
              const d = s.data.map((v, i) => (v == null ? null : `${cx(i).toFixed(1)},${sy(v).toFixed(1)}`))
                .reduce((acc, pt, i, arr) => (pt == null ? acc : acc + (i && arr[i - 1] != null ? "L" : "M") + pt), "");
              return <path key={si} d={d} fill="none" stroke={s.color} strokeWidth="1.6" strokeDasharray={s.dash || undefined} />;
            })}
            {(() => {
              // value tags: placed at each line's last value, then pushed apart so no two ever overlap
              const tags = p.series.map((s, si) => {
                const last = [...s.data].reverse().find((v) => v != null);
                return last == null ? null : { y: sy(last), s, si, last };
              }).filter(Boolean).sort((a, b) => a.y - b.y);
              const minGap = 17, top = L.y + 7, bottom = L.y + L.h - 7;
              tags.forEach((t, k) => { t.y = Math.max(t.y, top, k ? tags[k - 1].y + minGap : top); });
              for (let k = tags.length - 1; k >= 0; k--) {
                const limit = k === tags.length - 1 ? bottom : tags[k + 1].y - minGap;
                if (tags[k].y > limit) tags[k].y = limit;
              }
              return tags.map((t) => tag(t.y, t.s.color, `${t.s.label} ${num(t.last, 1)}`, "t" + t.si, t.s.dark));
            })()}
            {(p.markers || []).map((m, k) => {
              const i = idxOf[m.t];
              if (i == null) return null;
              const c = MARK[m.type]?.c || "#fff";
              return <circle key={k} cx={cx(i)} cy={L.y + 6} r="3.5" fill={c}><title>{m.type} {hhmm(m.t)}</title></circle>;
            })}
          </g>
        );
      })}

      {xTicks.map(([b, i]) => (
        <text key={b.t} x={cx(i)} y={H - 3} fontSize="11" fill="#6b6b6b" textAnchor="middle">{hhmm(b.t)}</text>
      ))}

      {hover != null && (
        <g pointerEvents="none">
          <line x1={cx(hover)} x2={cx(hover)} y1={0} y2={H - 14} stroke="#9aa0a6" strokeWidth="0.5" />
          <rect x={cx(hover) + 6 > W - 250 ? cx(hover) - 246 : cx(hover) + 6} y={6} width="240" height={14 + 14 * (2 + panels.reduce((a, p) => a + p.series.length, 0))} rx="4" fill="#ffffff" stroke="#e3e6ea" />
          {(() => {
            const x0 = (cx(hover) + 6 > W - 250 ? cx(hover) - 246 : cx(hover) + 6) + 8;
            const b = bars[hover];
            const lines = [[`${hhmm(b.t)}  O ${num(b.o)} H ${num(b.h)} L ${num(b.l)} C ${num(b.c)}`, "#0a0a0a"]];
            lines.push([`Spot ${num(b.spot)}`, "#5f6368"]);
            panels.forEach((p) => p.series.forEach((s) => lines.push([`${s.label}: ${num(s.data[hover])}`, s.color])));
            return lines.map(([t, c], k) => <text key={k} x={x0} y={22 + k * 14} fontSize="11" fill={c}>{t}</text>);
          })()}
        </g>
      )}
    </svg>
  );
}
