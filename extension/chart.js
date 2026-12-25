import { el, svg } from "./dom.js";
import { METRICS, day } from "./format.js";

const W = 374, H = 150, LEFT = 34, RIGHT = 8, TOP = 10, BOTTOM = 22;

function steps(low, high, whole) {
  const raw = (high - low) / 3 || 1;
  const size = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max([1, 2, 2.5, 5, 10].find((m) => m * size >= raw) * size, whole ? 1 : 0);
  const from = Math.floor(low / step) * step;
  const out = [];
  for (let v = from; out.length < 2 || out.at(-1) < high; v += step) out.push(+v.toFixed(6));
  return out;
}

const axis = { clicks: count, impressions: count, ctr: (v) => `${+(100 * v).toFixed(2)}%`, position: (v) => String(v) };
function count(v) {
  return v >= 1e6 ? `${+(v / 1e6).toFixed(1)}M` : v >= 1e4 ? `${+(v / 1e3).toFixed(1)}K` : v.toLocaleString("en-GB");
}

const path = (points) =>
  points.reduce((s, p, i) => s + (p ? `${points[i - 1] ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}` : ""), "");

export function chart(numbers, metric) {
  const { full } = METRICS[metric];
  const week = numbers.range.granularity === "week" ? "Week of " : "";
  const now = numbers.now[metric];
  const before = numbers.comparable ? numbers.before[metric] || [] : [];
  const all = [...now, ...before].filter((v) => v != null);
  const flip = metric === "position";
  const marks = steps(flip ? Math.min(...all, 1) : 0, Math.max(...all, flip ? 2 : metric === "ctr" ? 0.001 : 1), metric !== "ctr");
  // rank 1 is the top
  if (flip) marks[0] = Math.max(marks[0], 1);
  const lowest = marks[0], highest = marks.at(-1);
  const x = (i, n) => LEFT + ((W - LEFT - RIGHT) * i) / Math.max(n - 1, 1);
  const y = (v) => {
    const at = (v - lowest) / (highest - lowest);
    return TOP + (H - TOP - BOTTOM) * (flip ? at : 1 - at);
  };
  const line = (values) => values.map((v, i) => (v == null ? null : [x(i, values.length), y(v)]));
  const points = line(now);
  const floor = H - BOTTOM;
  const solid = points.filter(Boolean);
  const fill = `fill-${metric}`;

  const art = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: `m-${metric}`, role: "img", "aria-label": `${METRICS[metric].label} by ${week ? "week" : "day"}` },
    svg("defs", {}, svg("linearGradient", { id: fill, x1: 0, x2: 0, y1: 0, y2: 1 },
      svg("stop", { offset: "0", class: "s1" }), svg("stop", { offset: "1", class: "s2" }))),
    marks.map((v) => svg("line", { class: "grid", x1: LEFT, x2: W - RIGHT, y1: y(v), y2: y(v) })),
    marks.map((v) => svg("text", { class: "ax", x: LEFT - 8, y: y(v) + 4, "text-anchor": "end" }, axis[metric](v))),
    svg("path", { class: "was", d: path(line(before)) }),
    solid.length > 1 && !flip && svg("path", { fill: `url(#${fill})`, d: `${path(solid)}L${solid.at(-1)[0]} ${floor}L${solid[0][0]} ${floor}Z` }),
    svg("path", { class: "is", d: path(points) }),
  );
  const last = now.length - 1;
  for (const [i, anchor] of [[0, "start"], [Math.round(last / 2), "middle"], [last, "end"]]) {
    if (numbers.days[i] && (i || anchor === "start")) {
      art.append(svg("text", { class: "ax", x: anchor === "start" ? LEFT : x(i, now.length), y: H - 5, "text-anchor": anchor }, day(numbers.days[i])));
    }
  }

  const rule = svg("line", { class: "rule", y1: TOP, y2: floor, visibility: "hidden" });
  const dot = svg("circle", { class: "dot", r: 3.5, visibility: "hidden" });
  art.append(rule, dot);
  const tip = el("div", { className: "tip", hidden: true });
  const box = el("div", { className: "chart" }, art, tip);
  const leave = () => {
    tip.hidden = true;
    rule.setAttribute("visibility", "hidden");
    dot.setAttribute("visibility", "hidden");
  };
  box.onpointermove = (e) => {
    const size = art.getBoundingClientRect();
    const at = ((e.clientX - size.left) * W) / size.width;
    const i = Math.max(0, Math.min(last, Math.round(((at - LEFT) / (W - LEFT - RIGHT)) * last)));
    const p = points[i];
    rule.setAttribute("x1", x(i, now.length));
    rule.setAttribute("x2", x(i, now.length));
    rule.setAttribute("visibility", "visible");
    dot.setAttribute("visibility", p ? "visible" : "hidden");
    if (p) (dot.setAttribute("cx", p[0]), dot.setAttribute("cy", p[1]));
    tip.replaceChildren(
      el("span", {}, week + day(numbers.days[i])), el("b", {}, full(now[i])),
      ...(before[i] != null && numbers.days_before[i] ? [el("span", {}, week + day(numbers.days_before[i])), el("b", {}, full(before[i]))] : []),
    );
    tip.hidden = false;
    const left = (x(i, now.length) * size.width) / W;
    tip.style.left = `${left > size.width / 2 ? left - tip.offsetWidth - 10 : left + 10}px`;
  };
  box.onpointerleave = leave;
  return box;
}
