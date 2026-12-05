const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const inr0 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/** paise (integer) → "₹1,23,456.70" */
export const rs = (paise, digits = 2) =>
  paise == null ? "—" : (paise < 0 ? "-" : "") + "₹" + (digits ? inrFmt : inr0).format(Math.abs(paise) / 100);

/** rupees (float) → "₹123.45" */
export const inr = (r, digits = 2) => (r == null || isNaN(r) ? "—" : (r < 0 ? "-" : "") + "₹" + (digits ? inrFmt : inr0).format(Math.abs(r)));

export const num = (n, d = 2) => (n == null || isNaN(n) ? "—" : Number(n).toLocaleString("en-IN", { maximumFractionDigits: d }));

/** 1234567 → "12.35L" (Indian lakh / crore shorthand) */
export const lakh = (n) => {
  if (n == null) return "—";
  const a = Math.abs(n);
  const s = n < 0 ? "-" : "";
  if (a >= 1e7) return s + (a / 1e7).toFixed(2) + "Cr";
  if (a >= 1e5) return s + (a / 1e5).toFixed(2) + "L";
  if (a >= 1e3) return s + (a / 1e3).toFixed(1) + "K";
  return s + a;
};

export const pnlCls = (v) => (v > 0 ? "green" : v < 0 ? "red" : "muted");
export const signed = (paise) => (paise > 0 ? "+" : "") + rs(paise);
export const time = (iso) => (iso ? iso.slice(11, 19) : "—");
export const toTick = (r, tick = 0.05) => Math.round(r / tick) * tick;
