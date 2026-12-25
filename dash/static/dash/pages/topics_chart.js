(function () {
  const { esc, day, showTip, hideTip, card } = K;
  function lines(el, D, S, m, marks) {
    const W = el.clientWidth - 32,
      sm = W < 560,
      H = sm ? 230 : 300,
      n = D.length,
      L = sm ? 36 : 46,
      Rr = 8,
      T = 10,
      Bt = 28,
      x = (i) => L + (n > 1 ? (i * (W - L - Rr)) / (n - 1) : (W - L - Rr) / 2),
      al = S.flatMap((s) => s.v).filter((v) => v != null);
    const nice = (v) => {
        const p = 10 ** Math.floor(Math.log10(v || 1));
        return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((z) => z * p).find((z) => z >= v - 1e-12) || v;
      },
      top = Math.max(...al, m.k === "pp" ? 0.0001 : 0.01),
      lo = m.flip ? Math.max(1, Math.floor(Math.min(...al)) - 1) : 0,
      s0 = nice(((m.flip ? Math.ceil(top) : top) - lo) / 4),
      st = m.k === "pct" || m.flip ? Math.max(1, Math.ceil(s0)) : s0,
      hi = lo + st * 4,
      y = (v) => (m.flip ? T + ((v - lo) / (hi - lo)) * (H - T - Bt) : H - Bt - ((v - lo) / (hi - lo)) * (H - T - Bt));
    const ax = (v) =>
        m.k === "pp"
          ? `${+(100 * v).toFixed(2)}%`
          : v >= 1e6
            ? `${+(v / 1e6).toFixed(2)}M`
            : v >= 1e3
              ? `${+(v / 1e3).toFixed(1)}K`
              : String(+v.toFixed(2));
    let g = "",
      pins = "";
    [0, 1, 2, 3, 4]
      .map((z) => lo + z * st)
      .forEach(
        (v) =>
          (g += `<line x1="${L}" x2="${W - Rr}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 10}" y="${y(v) + 4}" text-anchor="end" fill="var(--muted)">${ax(v)}</text>`),
      );
    const tn = Math.min(sm ? 4 : 7, n);
    for (let t = 0; t < tn; t++) {
      const i = tn > 1 ? Math.round((t * (n - 1)) / (tn - 1)) : 0;
      g += `<text x="${x(i)}" y="${H - 6}" text-anchor="${tn === 1 ? "middle" : t === 0 ? "start" : t === tn - 1 ? "end" : "middle"}" fill="var(--muted)">${day(D[i].start)}</text>`;
    }
    const at = (d) => D.findIndex((b) => (b.end || b.start) >= d),
      pin = (i, ic, t) => {
        const px = Math.max(L + 13, x(i));
        return `<g data-tip="${esc(t)}"><circle cx="${px}" cy="${H - Bt}" r="11" fill="#fff" stroke="var(--ring)"/><svg x="${px - 6.5}" y="${H - Bt - 6.5}" width="13" height="13" style="color:var(--ic-${ic === "note" ? "amber" : "blue"})">${(window.ICONS[ic] || "").replace("<svg", '<svg width="13" height="13"')}</svg></g>`;
      };
    (marks.updates || []).forEach((u) => {
      const i = at(u.start);
      if (i < 0 || (u.start < D[0].start && u.end && u.end < D[0].start)) return;
      const e = u.end ? at(u.end) : -1,
        j = e < 0 ? n - 1 : e;
      g += `<rect x="${x(i)}" y="${T}" width="${Math.max(0, x(j) - x(i))}" height="${H - T - Bt}" fill="var(--ink)" opacity=".028"/><line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${H - Bt}" stroke="var(--faint)" stroke-dasharray="2 3"/>`;
      pins += pin(i, "refresh", `${u.name}|${day(u.start)}${u.end ? ` to ${day(u.end)}` : ", still rolling out"}`);
    });
    (marks.notes || []).forEach((t) => {
      const i = at(t.date);
      if (i >= 0 && t.date >= D[0].start) {
        g += `<line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${H - Bt}" stroke="var(--p)" stroke-opacity=".45" stroke-dasharray="2 3"/>`;
        pins += pin(i, "note", `${t.title}|${day(t.date)}`);
      }
    });
    const firm = n > 1 && D[n - 1].partial ? n - 1 : n,
      draw = (v, a, b) => {
        let s = "",
          on = false;
        v.forEach((q2, i) => {
          if (q2 == null || i < a || i > b) {
            on = false;
            return;
          }
          s += `${(on ? "L" : "M") + x(i).toFixed(1)} ${y(q2).toFixed(1)}`;
          on = true;
        });
        return s;
      };
    S.slice()
      .reverse()
      .forEach((s) => {
        g += `<path d="${draw(s.v, 0, firm - 1)}" fill="none" stroke="${s.c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>${firm < n ? `<path d="${draw(s.v, firm - 1, n)}" fill="none" stroke="${s.c}" stroke-width="2" stroke-dasharray="1 4" stroke-linecap="round"/>` : ""}`;
        s.v.forEach((v, i) => {
          if (v != null && s.v[i - 1] == null && s.v[i + 1] == null)
            g += `<circle cx="${x(i)}" cy="${y(v)}" r="2" fill="${s.c}"/>`;
        });
      });
    el.innerHTML = `<svg data-live width="${W}" height="${H}" role="img" aria-label="${m.l} over time for ${esc(S.map((s) => s.n).join(", "))}">${g}<g class="cur" opacity="0"><line y1="${T}" y2="${H - Bt}" stroke="var(--ink-2)" stroke-opacity=".45"/>${S.map((s) => `<circle r="4.5" fill="${s.c}" stroke="#fff" stroke-width="2"/>`).join("")}</g>${pins}</svg>`;
    const v = el.firstChild,
      c = v.querySelector(".cur");
    v.onpointerleave = () => {
      hideTip();
      c.setAttribute("opacity", 0);
    };
    v.onpointermove = (e) => {
      if (e.target.closest("[data-tip]")) return;
      const r = v.getBoundingClientRect(),
        i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - L) / (W - L - Rr || 1)) * (n - 1))));
      c.setAttribute("opacity", 1);
      c.setAttribute("transform", `translate(${x(i)} 0)`);
      c.querySelectorAll("circle").forEach((z, k) => z.setAttribute("cy", S[k].v[i] == null ? -99 : y(S[k].v[i])));
      showTip(
        card({
          title: K.when(D[i]),
          tag: i >= firm && "Not final",
          vs: m.l,
          rows: S.map((s) => ({ c: s.c, l: s.n, v: m.f(s.v[i]) })),
        }),
        r.left + x(i),
        r.top + 10,
        1,
      );
    };
  }
  window.TLINES = lines;
})();
