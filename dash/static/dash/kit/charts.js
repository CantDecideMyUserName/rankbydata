(function () {
  const { I, M, day, esc, showTip, hideTip, card, line, when, words } = K;
  const lineOf = (p) => {
    let s = "",
      on = false;
    p.forEach((q) => {
      if (!q) {
        on = false;
        return;
      }
      s += `${(on ? "L" : "M") + q[0].toFixed(1)} ${q[1].toFixed(1)}`;
      on = true;
    });
    return s;
  };
  // whole or part months
  const monthly = (B) =>
    B.every((b) => b.end && b.start.slice(0, 7) === b.end.slice(0, 7)) &&
    B.slice(1).every((b) => b.start.endsWith("-01")) &&
    B.some((b) => Date.parse(b.end) - Date.parse(b.start) > 7 * 864e5);
  const full = (b) => {
    const d = new Date(Date.parse(b.end) + 864e5);
    return b.start.endsWith("-01") && d.getUTCDate() === 1;
  };
  const month = (b, y) => day(b.start, y).replace(/^\d+ /, "");
  let uid = 0;

  // page changes above the lines
  const LANE = 26,
    CSS = `.cml { position: absolute; height: 20px; }
.cml button { position: absolute; top: 0; min-width: 20px; height: 20px; margin-left: -10px; padding: 0 4px; display: grid; place-items: center; border-radius: 6px; background: var(--p2); color: var(--p700); box-shadow: inset 0 0 0 1px var(--p250); font: 600 11.5px/20px var(--font), sans-serif; text-align: center; }
.cml button svg { width: 12px; height: 12px; }
.cml button::after { content: ""; position: absolute; inset: -6px -2px -4px; }
.cml button:hover, .cml [aria-expanded="true"] { background: var(--p180); }
.cml .cr { background: var(--p900); color: #fff; box-shadow: none; border-radius: 6px 6px 2px 2px; font-weight: 700; }
.cml .cr::before { content: ""; position: absolute; left: 50%; top: 19px; margin-left: -4px; border: 4px solid transparent; border-top-color: var(--p900); border-bottom: 0; }
.cml .cr:hover, .cml .cr[aria-expanded="true"] { background: var(--p800); }
.cmp { position: absolute; z-index: 12; width: 330px; max-width: calc(100% - 16px); background: #fff; border-radius: 12px; box-shadow: 0 0 0 1px rgb(27 29 34 / .07), 0 14px 36px -10px rgb(27 29 34 / .22); font-size: 13px; }
.cmp header { display: flex; justify-content: space-between; gap: 12px; padding: 10px 14px 9px; border-bottom: 1px solid var(--hair); }
.cmp header b { font-weight: 600; }
.cmp ul { list-style: none; margin: 0; padding: 0; max-height: 232px; overflow-y: auto; }
.cmp li { padding: 10px 14px 11px; }
.cmp li + li { border-top: 1px solid var(--hair); }
.cmp .a { display: flex; align-items: center; gap: 8px; font-weight: 600; }
.cmp .a .mid { flex: 0 1 auto; }
.cmp .a > .lb { margin-left: auto; flex: none; }
.cmp p { margin: 1px 0 4px; color: var(--muted); overflow-wrap: anywhere; }
.cmp .g { display: flex; gap: 16px; }
.cmp a { color: var(--p); font-weight: 500; }
.cmp a:hover { text-decoration: underline; }
.cmp footer { padding: 9px 14px 10px; border-top: 1px solid var(--hair); }
.lb.crit { background: var(--p900); color: #fff; font-weight: 600; }
.lg .cmk { display: inline-flex; align-items: center; gap: 7px; height: 26px; padding: 0 9px; border-radius: 8px; background: var(--side); font-size: 13px; font-weight: 500; white-space: nowrap; }
.lg .cmk i { width: 11px; height: 11px; border-radius: 3.5px; background: var(--p2); box-shadow: inset 0 0 0 1.5px var(--p400); }
.lg .cmk:hover { background: var(--soft); }
.lg .cmk em { font-style: normal; font-weight: 400; color: var(--muted); }
.lg .cmk[aria-pressed="false"] { background: none; color: var(--muted); box-shadow: inset 0 0 0 1px var(--ring); }
.lg .cmk[aria-pressed="false"] i { background: none; box-shadow: inset 0 0 0 1.5px var(--off); }`;
  document.head.insertAdjacentHTML("beforeend", `<style>${CSS}</style>`);
  // storage can be blocked
  let hidden = null;
  const off = () => {
    if (hidden != null) return hidden;
    try {
      return localStorage.getItem("rbd-changes") === "off";
    } catch (e) {
      return false;
    }
  };
  const tally = (a) => a.reduce((x, c) => x + c.count, 0),
    said = (n) => `${K.num(n)} page change${n === 1 ? "" : "s"}`;
  // critical first, neighbours join them
  function gather(list, at, x, gap) {
    const spots = [];
    list
      .map((c) => ({ i: at(c.date), c }))
      .filter((z) => z.i >= 0)
      .sort((a, b) => !!b.c.critical - !!a.c.critical || a.i - b.i)
      .forEach(({ i, c }) => {
        const near = spots
          .filter((s) => Math.abs(x(s.i) - x(i)) < gap)
          .sort((a, b) => Math.abs(x(a.i) - x(i)) - Math.abs(x(b.i) - x(i)))[0];
        if (near) near.all.push({ i, c });
        else spots.push({ i, all: [{ i, c }] });
      });
    return spots
      .sort((a, b) => a.i - b.i)
      .map((s) => ({
        i: s.i,
        days: [...new Set(s.all.map((z) => z.i))],
        count: tally(s.all.map((z) => z.c)),
        critical: s.all.reduce((v, z) => v + (z.c.critical || 0), 0),
        first: s.all.map((z) => z.c.first).sort()[0],
        last: s.all.map((z) => z.c.last).sort().pop(),
        items: s.all
          .flatMap((z) => z.c.items)
          .sort((a, b) => (b.severity === "critical") - (a.severity === "critical") || (a.date < b.date ? 1 : -1)),
      }));
  }
  const dates = (m) => (m.first === m.last ? day(m.first) : `${day(m.first)} to ${day(m.last)}`);
  function changeCard(m, own) {
    const one = m.first === m.last,
      more = m.count > m.items.length;
    return `<header><b>${dates(m)}</b><span class="muted">${said(m.count)}</span></header><ul>${m.items
      .map(
        (t) =>
          `<li><div class="a">${K.mid(t.title)}${
            t.severity === "critical" ? `<span class="lb crit">Critical</span>` : ""
          }</div><p>${[t.what, t.pages > 1 ? `${K.num(t.pages)} pages` : t.pages ? "" : "Whole site", one ? "" : day(t.date)]
            .filter((v) => v && v !== t.title)
            .map(esc)
            .join(" · ")}</p><div class="g"><a href="${esc(K.go(`competitors/?change=${t.id}`))}">What changed</a><a href="${esc(
            K.go(`notes/?impact=change:${t.id}`),
          )}">Result by month</a></div></li>`,
      )
      .join("")}</ul>${
      more ? `<footer><a href="${esc(K.go(`competitors/?status=all${own ? `&c=${own}` : ""}`))}">All page changes</a></footer>` : ""
    }`;
  }
  let shut = null;
  document.addEventListener("pointerdown", (e) => shut && !shut.box.contains(e.target) && shut());
  document.addEventListener("keydown", (e) => e.key === "Escape" && shut && shut(1));
  function lane(el, marks, x, W, own) {
    const svg = el.firstChild,
      a = el.getBoundingClientRect(),
      b = svg.getBoundingClientRect(),
      left = b.left - a.left,
      top = b.top - a.top,
      box = document.createElement("div");
    el.style.position = "relative";
    box.innerHTML = `<div class="cml" role="toolbar" aria-label="Page changes" style="left:${left}px;top:${
      top - 4
    }px;width:${W}px">${marks
      .map(
        (m, k) =>
          `<button type="button"${m.critical ? ' class="cr"' : ""} style="left:${x(m.i).toFixed(1)}px" tabindex="${
            k ? -1 : 0
          }" aria-expanded="false" aria-label="${esc(
            `${dates(m)}, ${said(m.count)}${m.critical ? `, ${K.num(m.critical)} critical` : ""}`,
          )}">${m.count > 1 ? K.num(m.count) : (I.edit || "").replace("<svg", '<svg aria-hidden="true"')}</button>`,
      )
      .join("")}</div><div class="cmp" role="group" aria-label="Page changes" hidden></div>`;
    el.append(box);
    const [bar, pop] = box.children,
      B = [...bar.children],
      stems = (k, on) =>
        svg.querySelectorAll(`.st [data-k="${k}"]`).forEach((l) => l.setAttribute("opacity", on ? 1 : l.dataset.o));
    let now = -1,
      held = false,
      quiet = false,
      t;
    const close = (back) => {
      clearTimeout(t);
      if (now < 0) return;
      B[now].setAttribute("aria-expanded", "false");
      stems(now, 0);
      if (back && box.contains(document.activeElement)) {
        quiet = true;
        B[now].focus({ preventScroll: true });
        quiet = false;
      }
      now = -1;
      held = false;
      pop.hidden = true;
      if (shut === close) shut = null;
    };
    close.box = box;
    const open = (k) => {
      clearTimeout(t);
      if (now === k) return;
      if (shut) shut();
      now = k;
      shut = close;
      pop.innerHTML = changeCard(marks[k], own);
      pop.hidden = false;
      B[k].setAttribute("aria-expanded", "true");
      stems(k, 1);
      const w = pop.offsetWidth;
      pop.style.top = `${top + LANE - 2}px`;
      pop.style.left = `${Math.max(8, Math.min(el.clientWidth - w - 8, left + x(marks[k].i) - w / 2))}px`;
      hideTip();
    };
    const later = (e) => {
      if (e.pointerType !== "mouse" || held) return;
      clearTimeout(t);
      t = setTimeout(close, 220);
    };
    pop.onpointerenter = () => clearTimeout(t);
    pop.onpointerleave = later;
    B.forEach((b, k) => {
      b.onpointerenter = (e) => {
        if (e.pointerType !== "mouse" || held) return;
        clearTimeout(t);
        t = setTimeout(() => open(k), now < 0 ? 60 : 140);
      };
      b.onpointerleave = later;
      b.onfocus = () => {
        B.forEach((z) => (z.tabIndex = z === b ? 0 : -1));
        if (!quiet && b.matches(":focus-visible")) open(k);
      };
      b.onclick = () => {
        if (held && now === k) return close();
        open(k);
        held = true;
      };
      b.onkeydown = (e) => {
        const to = { ArrowRight: k + 1, ArrowLeft: k - 1, Home: 0, End: B.length - 1 }[e.key];
        if (to == null) return;
        e.preventDefault();
        if (B[to]) B[to].focus();
      };
    });
    box.addEventListener("focusout", (e) => {
      if (e.relatedTarget && !box.contains(e.relatedTarget)) close();
    });
  }
  // remembered on this device
  function changesKey(lg, list, redraw) {
    if (!list || !list.length) return;
    lg.insertAdjacentHTML(
      "beforeend",
      `<button type="button" class="cmk" aria-pressed="${!off()}" data-tip="${
        off() ? "Show page changes" : "Hide page changes"
      }"><i></i>Page changes<em>${K.num(tally(list))}</em></button>`,
    );
    lg.querySelector(".cmk").onclick = () => {
      hidden = !off();
      try {
        localStorage.setItem("rbd-changes", hidden ? "off" : "on");
      } catch (e) {}
      hideTip();
      redraw();
      const b = lg.querySelector(".cmk");
      if (b) b.focus({ preventScroll: true });
    };
  }

  // pins that touch move apart
  function spread(pins, lo, hi) {
    const gap = Math.min(23, (hi - lo) / Math.max(1, pins.length - 1)),
      half = (r) => ((r.p.length - 1) * gap) / 2,
      runs = [];
    pins
      .sort((a, b) => a.px - b.px)
      .forEach((p) => {
        runs.push({ p: [p], c: p.px });
        for (let k = runs.length - 1; k > 0; k--) {
          const a = runs[k - 1],
            b = runs[k];
          if (b.c - half(b) - a.c - half(a) >= gap - 0.01) break;
          a.p.push(...b.p);
          a.c = a.p.reduce((s, q) => s + q.px, 0) / a.p.length;
          a.c = Math.max(lo + half(a), Math.min(hi - half(a), a.c));
          runs.pop();
        }
      });
    runs.forEach((r) => r.p.forEach((p, k) => (p.px = r.c - half(r) + k * gap)));
  }

  // o: buckets, prevBuckets, cur, prev, metrics, updates, notes, changes, own, h, firm, onNote, tip(i), pair (two sides), same (one axis), more(i): [label, now, before, metric, colour]
  function chart(el, o) {
    const W = el.clientWidth - 32,
      sm = W < 560,
      n = o.buckets.length,
      many = o.metrics.length > 2,
      bare = many && !o.same,
      L = bare ? 14 : sm ? 36 : 46,
      R = o.metrics.length > 1 && !o.same ? L : 8,
      // too few for a line
      few = n < 4,
      band = (W - L - R) / n,
      x = (i) => (few ? L + (i + 0.5) * band : L + (n > 1 ? (i * (W - L - R)) / (n - 1) : (W - L - R) / 2)),
      at = (d) => o.buckets.findIndex((b) => (b.end || b.start) >= d),
      marks = off() ? [] : gather(o.changes || [], at, x, sm ? 30 : 24),
      up = marks.length ? LANE : 0,
      H = (o.h || (sm ? 230 : 310)) + up,
      T = 10 + up,
      B = 28,
      id = ++uid,
      mon = monthly(o.buckets);
    const q = (v) => {
      const p = 10 ** Math.floor(Math.log10(v || 1));
      return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((z) => z * p).find((z) => z >= v - 1e-12) || v;
    };
    const both = o.same && o.metrics.flatMap((k) => (o.cur[k] || []).concat((!many && o.prev && o.prev[k]) || []));
    const S = o.metrics.map((k) => {
      const m = M[k],
        a = o.cur[k] || [],
        b = (o.prev && o.prev[k]) || [],
        al = (both || a.concat(b)).filter((v) => v != null),
        hi0 = Math.max(...al, m.k === "pp" ? 0.0001 : 0.01),
        lo = m.flip ? Math.max(1, Math.floor(Math.min(...al, hi0)) - 1) : 0,
        s0 = q(((m.flip ? Math.ceil(hi0) : hi0) - lo) / 4),
        st = m.k === "pct" || m.flip ? Math.max(1, Math.ceil(s0)) : s0,
        hi = lo + st * 4,
        y = (v) => (m.flip ? T + ((v - lo) / (hi - lo)) * (H - T - B) : H - B - ((v - lo) / (hi - lo)) * (H - T - B)),
        pt = (z) => Array.from({ length: n }, (_, i) => (z[i] == null ? null : [x(i), y(z[i])]));
      return { k, m, a, b, y, tk: [0, 1, 2, 3, 4].map((z) => lo + z * st), pa: pt(a), pb: pt(b) };
    });
    const ax = (m, v) =>
        m.k === "pp"
          ? `${+(100 * v).toFixed(2)}%`
          : v >= 1e6
            ? `${+(v / 1e6).toFixed(2)}M`
            : v >= 1e3
              ? `${+(v / 1e3).toFixed(1)}K`
              : String(+v.toFixed(2)),
      lb = (b) => (!b ? "" : mon && b.end && full(b) ? month(b, 1) : b.start === b.end || !b.end ? day(b.start) : `${day(b.start)} to ${day(b.end)}`);
    const two = o.prev && !many ? 2 : 1,
      mid = few && two * S.length % 2 ? S[(S.length - 1) / 2] : null,
      // stops above a middle bar
      foot = (i) => (mid && mid.pa[i] ? Math.max(T - 2, mid.pa[i][1] - (mid.m.flip ? 10 : 5)) : H - B);
    let g = "",
      top = marks.length
        ? `<g class="st" pointer-events="none">${marks
            .map((m, k) =>
              m.days
                .map((i) => {
                  const o1 = m.critical && i === m.i ? 0.5 : 0;
                  return `<line x1="${x(i)}" x2="${x(i)}" y1="${T - 2}" y2="${foot(i)}" stroke="var(--p)" data-k="${k}" data-o="${o1}" opacity="${o1}"/>`;
                })
                .join(""),
            )
            .join("")}</g>`
        : "",
      df = "";
    S[0].tk.forEach(
      (v) =>
        (g += `<line x1="${L}" x2="${W - R}" y1="${S[0].y(v)}" y2="${S[0].y(v)}" stroke="var(--line)"/>${
          bare
            ? ""
            : `<text x="${L - 10}" y="${S[0].y(v) + 4}" text-anchor="end" fill="var(--muted)">${ax(S[0].m, v)}</text>`
        }`),
    );
    if (S[1] && !many && !o.same)
      S[1].tk.forEach(
        (v) => (g += `<text x="${W - R + 10}" y="${S[1].y(v) + 4}" fill="var(--muted)">${ax(S[1].m, v)}</text>`),
      );
    const tn = Math.min(sm ? 4 : 7, n),
      first = o.buckets[0].start,
      last = o.buckets[n - 1].start,
      long = Date.parse(last) - Date.parse(first) > 4e10,
      tick = (b) =>
        few && !(sm && n > 2)
          ? lb(b)
          : mon || long
            ? month(b, long || first.slice(0, 4) !== last.slice(0, 4))
            : day(b.start);
    for (let t = 0; t < tn; t++) {
      const i = tn > 1 ? Math.round((t * (n - 1)) / (tn - 1)) : 0;
      g += `<text x="${x(i)}" y="${H - 6}" text-anchor="${
        few ? "middle" : t === 0 ? "start" : t === tn - 1 ? "end" : "middle"
      }" fill="var(--muted)">${tick(o.buckets[i])}</text>`;
    }
    const pins = [],
      pin = (i, ic, t, id2) =>
        pins.push({
          i,
          ic,
          t,
          id2,
          px: few ? L + i * band + 14 + 23 * pins.filter((p) => p.i === i).length : Math.max(L + 13, x(i)),
        }),
      drawn = ({ px, ic, t, id2 }) =>
        `<g data-tip="${esc(t)}"${id2 ? ` data-note="${id2}" style="cursor:pointer"` : ""}><circle cx="${px}" cy="${
          H - B
        }" r="11" fill="#fff" stroke="var(--ring)"/><svg x="${px - 6.5}" y="${
          H - B - 6.5
        }" width="13" height="13" style="color:var(--ic-${ic === "note" ? "amber" : "blue"})">${(I[ic] || "").replace(
          "<svg",
          '<svg width="13" height="13"',
        )}</svg></g>`;
    (o.updates || []).forEach((u) => {
      const i = Math.max(0, at(u.start));
      if (at(u.start) < 0 || (u.start < o.buckets[0].start && u.end && u.end < o.buckets[0].start)) return;
      const e = u.end ? at(u.end) : -1,
        j = e < 0 ? n - 1 : e;
      if (!few) g += `<rect x="${x(i)}" y="${T}" width="${Math.max(0, x(j) - x(i))}" height="${
        H - T - B
      }" fill="var(--ink)" opacity=".028"/><line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${
        H - B
      }" stroke="var(--faint)" stroke-dasharray="2 3"/>`;
      pin(i, "refresh", `${u.name}|${u.end ? `${u.start.slice(0, 7) === u.end.slice(0, 7) ? +u.start.slice(8) : day(u.start)} to ${day(u.end)}` : `From ${day(u.start)}`}`);
    });
    (o.notes || []).forEach((t) => {
      const i = at(t.date);
      if (i < 0 || t.date < o.buckets[0].start) return;
      if (!few) g += `<line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${
        H - B
      }" stroke="var(--p)" stroke-opacity=".45" stroke-dasharray="2 3"/>`;
      pin(i, "note", `${t.title}|${day(t.date)}`, t.id);
    });
    spread(pins, L + 13, W - 12);
    top += pins.map(drawn).join("");
    const firm =
      o.firm == null
        ? (() => {
            const i = o.buckets.length - 1;
            return i > 0 && o.buckets[i].partial ? i : n;
          })()
        : o.firm;
    S.slice()
      .reverse()
      .forEach((s) => {
        const gd = `g${id}${s.k}`;
        df += `<linearGradient id="${gd}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${
          s.m.c
        }" stop-opacity=".16"/><stop offset=".95" stop-color="${s.m.c}" stop-opacity="0"/></linearGradient>`;
        if (many || few) return;
        if (!s.m.flip && n > 1 && !s.pa.includes(null))
          g += `<path d="${lineOf(s.pa)}L${x(n - 1)} ${H - B}L${x(0)} ${H - B}Z" fill="url(#${gd})"/>`;
        g += `<path class="pv" d="${lineOf(s.pb)}" fill="none" stroke="${
          s.m.c
        }" stroke-opacity=".55" stroke-width="1.25" stroke-dasharray="4 4"/>`;
      });
    if (few) {
      const w = Math.min(56, (band * 0.7) / (S.length * two)),
        gap = 4;
      S.forEach((s, k) =>
        o.buckets.forEach((_, i) =>
          (o.pair ? [s.pa, s.pb] : [s.pb, s.pa]).slice(-two).forEach((p, j) => {
            if (!p[i]) return;
            const px = x(i) + (k * two + j - (S.length * two) / 2) * w + gap / 2,
              bw = Math.max(2, w - gap),
              h = H - B - p[i][1],
              r = Math.min(4, h, bw / 2),
              old = two > 1 && !j === !o.pair;
            const sum = !old && o.parts ? o.parts.reduce((a, q) => a + (q.v[i] || 0), 0) : 0;
            if (sum) {
              // stacked, first at the bottom
              let y0 = H - B;
              const P = o.parts.filter((q) => (q.v[i] || 0) / sum > 0.002);
              P.forEach((q, z) => {
                const u = (h * q.v[i]) / sum,
                  e = z === P.length - 1 ? Math.min(r, u) : 0,
                  t = Math.max(1, u - (z ? 1.5 : 0));
                g += `<path d="M${px} ${y0 - (z ? 1.5 : 0)}v${-(t - e)}q0 ${-e} ${e} ${-e}h${bw - 2 * e}q${e} 0 ${e} ${e}v${t - e}z" fill="${q.c}"/>`;
                y0 -= u;
              });
              return;
            }
            g += s.m.flip
              ? `<circle cx="${px + bw / 2}" cy="${p[i][1]}" r="5" fill="${old ? "#fff" : s.m.c}" stroke="${s.m.c}" stroke-width="2"${old ? ' stroke-opacity=".5"' : ""}/>`
              : `<path d="M${px} ${H - B}v${-(h - r)}q0 ${-r} ${r} ${-r}h${bw - 2 * r}q${r} 0 ${r} ${r}v${h - r}z" fill="${s.m.c}"${old ? ' fill-opacity=".28"' : ""}/>`;
          }),
        ),
      );
    }
    (few ? [] : S.slice())
      .reverse()
      .forEach((s) => {
        g += `<path d="${lineOf(s.pa.map((p, i) => (i < firm ? p : null)))}" fill="none" stroke="${
          s.m.c
        }" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
        if (firm < n)
          g += `<path d="${lineOf(s.pa.map((p, i) => (i >= firm - 1 ? p : null)))}" fill="none" stroke="${
            s.m.c
          }" stroke-width="2" stroke-dasharray="1 4" stroke-linecap="round"/>`;
        s.pa.forEach((p, i) => {
          if (p && !s.pa[i - 1] && !s.pa[i + 1])
            g += `<circle cx="${p[0]}" cy="${p[1]}" r="2" fill="${s.m.c}"/>`;
        });
      });
    const cd = el.closest(".card");
    if (cd) (cd.classList.toggle("many", many), cd.classList.toggle("few", few));
    el.innerHTML = `<svg data-live width="${W}" height="${H}" role="img" aria-label="${S.map((s) => s.m.l).join(
      " and ",
    )} over time"><defs>${df}</defs>${g}<g class="cur" opacity="0">${
      few
        ? `<rect x="${-band / 2}" y="${T}" width="${band}" height="${H - T - B}" fill="var(--ink)" opacity=".04"/>`
        : `<line y1="${T}" y2="${H - B}" stroke="var(--ink-2)" stroke-opacity=".45"/>${S.map(
            (s) => `<circle r="4.5" fill="${s.m.c}" stroke="#fff" stroke-width="2"/>`,
          ).join("")}`
    }</g>${top}</svg>`;
    const v = el.firstChild,
      c = v.querySelector(".cur");
    v.onpointermove = (e) => {
      if (e.target.closest("[data-tip]")) return;
      const r = v.getBoundingClientRect(),
        i = Math.max(
          0,
          Math.min(
            n - 1,
            few
              ? Math.floor((e.clientX - r.left - L) / band)
              : Math.round(((e.clientX - r.left - L) / (W - L - R || 1)) * (n - 1)),
          ),
        );
      c.setAttribute("opacity", 1);
      c.setAttribute("transform", `translate(${x(i)} 0)`);
      c.querySelectorAll("circle").forEach((z, k) => z.setAttribute("cy", S[k].pa[i] ? S[k].pa[i][1] : -99));
      const pb = o.prevBuckets && o.prevBuckets[i];
      const early = i >= firm,
        name = (b, p) => (mon && b.end && full(b) ? lb(b) : when(b, p));
      showTip(
        o.tip
          ? o.tip(i)
          : card({
              title: name(o.buckets[i]),
              tag: early && "Not final",
              vs: pb && o.prev && `vs ${name(pb, 1)}`,
              rows: S.map((s) => line(s.m, s.a[i], s.b[i], !!o.prev, early)).concat(
                (o.more ? o.more(i) : []).map(([l, a, b, m, c], k, all) => ({ ...line({ ...(m || S[0].m), l, c: c || null }, a, b, !!o.prev, early), sum: k === all.length - 1 })),
              ),
            }),
        r.left + x(i),
        r.top + 10,
        few ? Math.min(band / 2, 28 * S.length * (o.prev && !many ? 2 : 1)) : 1,
      );
    };
    v.onpointerleave = () => {
      hideTip();
      c.setAttribute("opacity", 0);
    };
    v.querySelectorAll("[data-note]").forEach(
      (z) => (z.onclick = () => o.onNote && o.onNote(o.notes.find((t) => String(t.id) === z.dataset.note))),
    );
    if (marks.length) lane(el, marks, x, W, o.own);
  }
  const spark = (v, w, h, c) => {
    const a = (v || []).map((q) => q || 0);
    if (a.length < 2) return "";
    const hi = Math.max(...a, 1),
      p = a
        .map(
          (q, i) =>
            `${(i ? "L" : "M") + ((w * i) / (a.length - 1)).toFixed(1)} ${(h - 2 - ((h - 5) * q) / hi).toFixed(1)}`,
        )
        .join("");
    return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" style="display:block;width:100%;height:${
      h
    }px" aria-hidden="true"><path d="${p}L${w} ${h}L0 ${h}Z" fill="${c || "var(--p)"}" opacity=".07"/><path d="${
      p
    }" fill="none" stroke="${
      c || "var(--p)"
    }" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
  };
  // stacked columns, first colour at the bottom
  function cols(el, data, colors, tips, h) {
    const W = el.clientWidth,
      H = h || 190,
      n = data.length || 1,
      gap = W / n > 14 ? 3 : W / n > 7 ? 2 : W / n > 4 ? 1 : 0,
      w = Math.min(64, (W - gap * (n - 1)) / n),
      stp = n > 1 ? (W - w) / (n - 1) : 0,
      tot = (d) => d.reduce((a, b) => a + (b || 0), 0),
      mx = Math.max(...data.map(tot), 1);
    el.innerHTML = `<svg class="tip-c" data-live width="${W}" height="${H}" aria-hidden="true">${data
      .map((d, i) => {
        const t = tot(d),
          X = i * stp,
          c = `k${++uid}`;
        if (!t) return `<g><rect x="${X}" y="${H - 2}" width="${w}" height="2" fill="var(--track)"/></g>`;
        let y = H;
        return `<g><clipPath id="${c}"><rect x="${X}" y="${H - (t / mx) * H}" width="${w}" height="${
          H
        }" rx="${Math.min(3, w / 3)}"/></clipPath><g clip-path="url(#${c})">${d
          .map((v, k) => {
            const q = ((v || 0) / mx) * H;
            y -= q;
            return q ? `<rect x="${X}" y="${y}" width="${w}" height="${q + 0.3}" fill="${colors[k]}"/>` : "";
          })
          .join("")}</g></g>`;
      })
      .join("")}</svg>`;
    const v = el.firstChild,
      G = [...v.children],
      lit = (i) => (v.classList.toggle("on", i >= 0), G.forEach((g, k) => g.classList.toggle("at", k === i)));
    v.onpointermove = (e) => {
      const r = v.getBoundingClientRect(),
        i = Math.max(0, Math.min(data.length - 1, Math.round((e.clientX - r.left - w / 2) / (stp || 1))));
      lit(i);
      const h = tips(i);
      showTip(h[0] === "<" ? h : words(h, 1), r.left + i * stp + w / 2, r.top + 6, Math.max(1, w / 2));
    };
    v.onpointerleave = () => {
      hideTip();
      lit(-1);
    };
  }
  const ends = (b) =>
    `<div class="ends"><span>${day(b[0].start)}</span><span>${day(
      b[b.length - 1].end || b[b.length - 1].start,
    )}</span></div>`;
  Object.assign(K, { chart, changesKey, spark, cols, ends });
})();
