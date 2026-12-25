import { el } from "./dom.js";

const num = (v) => (v == null ? "-" : v.toLocaleString("en-GB"));
const short = (v) => {
  if (v == null) return "-";
  if (v < 1e4) return num(v);
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 1 : 2)}M`;
  return `${(v / 1e3).toFixed(v >= 1e5 ? 0 : 1)}K`;
};
const pct = (v) => (v == null ? "-" : `${(100 * v).toFixed(100 * v < 10 ? 2 : 1)}%`);
const one = (v) => (v == null ? "-" : v.toFixed(1));

export const METRICS = {
  clicks: { label: "Clicks", show: short, full: num, kind: "pct" },
  impressions: { label: "Impressions", show: short, full: num, kind: "pct" },
  ctr: { label: "CTR", show: pct, full: pct, kind: "pp" },
  position: { label: "Position", show: one, full: one, kind: "pos" },
};

const mark = (cls, text) => el("span", { className: `dl ${cls}` }, text);

// same rules as the app
export function delta(now, before, kind) {
  if (now == null && before == null) return null;
  if (before == null) return mark("flat", "new");
  if (now == null) return mark("flat", "gone");
  if (kind === "pct" && before < 5) return before ? mark("flat", `was ${before}`) : now ? mark("flat", "new") : null;
  const v = kind === "pct" ? (100 * (now - before)) / before : kind === "pos" ? before - now : 100 * (now - before);
  const size = Math.abs(v);
  if (size < (kind === "pp" ? 0.005 : 0.05)) return mark("flat", kind === "pct" ? "0%" : "0");
  const cls = v > 0 ? "up" : "down";
  if (kind === "pos") return mark(cls, `${v > 0 ? "↑" : "↓"} ${size.toFixed(1)}`);
  const sign = v > 0 ? "+" : "−";
  if (kind === "pp") return mark(cls, `${sign}${size.toFixed(size < 1 ? 2 : 1)} pp`);
  return mark(cls, size > 999 ? `${v > 0 ? ">" : ""}${sign}999%` : `${sign}${size < 10 ? size.toFixed(1) : Math.round(size)}%`);
}

export function moved(n) {
  if (!n) return mark("flat", n === 0 ? "0" : "");
  return mark(n > 0 ? "up" : "down", `${n > 0 ? "+" : "−"}${short(Math.abs(n))}`);
}

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

export function day(iso) {
  const d = new Date(iso.length === 10 ? `${iso}T12:00:00` : iso);
  const old = d.getFullYear() !== new Date().getFullYear();
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${old ? ` ${d.getFullYear()}` : ""}`;
}

export function today() {
  const d = new Date();
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
}
