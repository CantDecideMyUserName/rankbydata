(function () {
  const { $, M, delta, empty, esc, go, ico, kpis, mid, num, sapi, seg, skel } = K;
  const SHOW = 5;
  const name = (s) => (s === "/" ? "Home page" : s),
    one = (n) => (n === 1 ? "" : "s"),
    // whole weeks read better
    long = (n) => (n % 7 ? `${n} days` : n === 7 ? "week" : `${n / 7} weeks`),
    first = (n) => (n % 7 || n > 7 ? `first ${long(n)}` : "first week");
  // finished, or the weeks so far
  const around = (t) =>
    !t
      ? null
      : t.state === "complete"
        ? { a: t.before_totals, b: t.after_totals, before: t.before, after: t.after, days: t.window }
        : t.so_far
          ? { a: t.so_far.before_totals, b: t.so_far.after_totals, before: t.so_far.before, after: t.so_far.after, days: t.so_far.days, early: 1 }
          : null;
  let L = [],
    all = [],
    o = null,
    at = 0,
    what = "pages",
    seq = 0;

  const dates = (x) => ({
    range: "custom",
    start: x.after.start,
    end: x.after.end,
    cmp: "custom",
    cstart: x.before.start,
    cend: x.before.end,
    f: K.qs.getAll("f"),
  });

  const also = (u, x) => {
    const n = all
      .filter((i) => i.id !== u.i.id && i.date <= x.after.end && (i.end_date || o.today) >= x.after.start)
      .map((i) => esc(o.title(i)));
    return n.length ? ` Also running in those ${x.days} days: ${n.join(", ")}.` : "";
  };
  function card() {
    const el = $("ef"),
      u = L[at];
    el.hidden = !u;
    if (!u) return;
    const x = u.x,
      running = !u.i.end_date;
    el.innerHTML = `<div class="ch"><h3>${ico("refresh")}${esc(o.title(u.i))}</h3><span class="muted dt0">${esc(o.span(u.i))}${running ? ", still rolling out" : ""}</span><span class="sp"></span>${
      L.length > 1
        ? `<div class="pg0"><button class="ib" type="button" data-go="-1" aria-label="Newer update"${at ? "" : " disabled"}>${ico("chevronRight")}</button><span class="muted"${all.length > L.length ? ` data-tip="${num(all.length - L.length)} more came before your data starts"` : ""}>${at + 1} of ${num(L.length)} with data</span><button class="ib" type="button" data-go="1" aria-label="Older update"${at < L.length - 1 ? "" : " disabled"}>${ico("chevronRight")}</button></div>`
        : ""
    }</div>${
      x
        ? `<p class="sum">The ${first(x.days)} after it started, against the ${long(x.days)} before.${also(u, x)}</p><div id="ek"></div><div class="wl"><div class="wh"><div id="ew" role="group" aria-label="Show"></div><span class="sp"></span><a class="lk" id="ea">${ico("analytics")}Compare in ${esc(o.label)}</a></div><div class="g2x" id="eg">${skel(5)}</div></div>`
        : empty("<b>No data yet</b>The numbers show once there is a full week of data after it started.")
    }`;
    el.querySelectorAll("[data-go]").forEach(
      (b) =>
        (b.onclick = () => {
          at += +b.dataset.go;
          card();
          const again = el.querySelector(`[data-go="${b.dataset.go}"]`);
          (again.disabled ? el.querySelector("[data-go]:not(:disabled)") : again).focus({ preventScroll: true });
        }),
    );
    if (!x) return;
    kpis(
      $("ek"),
      o.metrics.map((k) => [
        M[k].l,
        M[k].s(x.b[k]),
        `${delta(x.b[k], x.a[k], k)}<span class="was">from ${M[k].s(x.a[k])}</span>`,
      ]),
    );
    const q = new URLSearchParams();
    Object.entries(dates(x)).forEach(([k, z]) => [].concat(z).forEach((y) => q.append(k, y)));
    $("ea").href = go(`${o.page}?${q}`);
    pick();
    lists();
  }
  function pick() {
    seg(
      $("ew"),
      [
        ["pages", "Pages"],
        ["queries", "Queries"],
      ],
      what,
      (k) => {
        what = k;
        pick();
        lists();
      },
    );
    // Analytics has no queries
    $("ew").hidden = o.source === "ga4";
  }
  async function lists() {
    const me = ++seq,
      x = L[at].x,
      kind = o.source === "ga4" ? "pages" : what,
      k = o.metrics[0],
      el = $("eg");
    el.classList.add("old");
    const side = (tab, dir) =>
      sapi(`${o.path}expand/${kind}/`, { ...dates(x), tab, sort: "change", dir, chg: "abs", per: SHOW }, { state: false });
    let r;
    try {
      r = await Promise.all([side("decaying", "asc"), side("growing", "desc")]);
    } catch (e) {
      if (me === seq) el.innerHTML = empty(esc(e.message));
      return;
    }
    if (me !== seq) return;
    el.classList.remove("old");
    const word = M[k].l.toLowerCase(),
      thing = kind === "pages" ? "page" : "query",
      col = (d, lost) =>
        `<div><h4>${ico(lost ? "trendDown" : "trendUp")}${lost ? "Lost" : "Gained"} the most ${word}<span class="muted">${num(d.total_rows || 0)} ${d.total_rows === 1 ? thing : kind}</span></h4>${
          (d.rows || []).length
            ? d.rows
                .map(
                  (z) =>
                    `<a class="ro" href="${esc(open(z, x))}" title="${esc(z.url || z.label)}"><span class="nx">${mid(name(z.label))}</span><span class="muted">${num((z.prev && z.prev[k]) || 0)} to ${num((z.cur && z.cur[k]) || 0)}</span><b${lost ? "" : ' class="up"'}>${z.change.abs > 0 ? "+" : "−"}${num(Math.abs(z.change.abs))}</b></a>`,
                )
                .join("")
            : `<p class="muted no">${d.unavailable ? esc(d.unavailable.message) : `No ${thing} ${lost ? "lost" : "gained"} ${word}`}</p>`
        }</div>`;
    el.innerHTML = col(r[0], 1) + col(r[1], 0);
  }
  const open = (z, x) => {
    const q = new URLSearchParams();
    Object.entries(dates(x)).forEach(([k, v]) => k !== "f" && q.append(k, v));
    K.qs.getAll("f").concat(z.filter || []).forEach((f) => q.append("f", f));
    return go(`${o.page}?${q}`);
  };
  K.effects = {
    around,
    first,
    draw(items, opts) {
      const was = L[at] && L[at].i.id;
      o = opts;
      all = items;
      L = items.map((i) => ({ i, x: around(i.test) })).filter((u) => u.x || (u.i.test || {}).state === "waiting");
      const same = L.findIndex((u) => u.i.id === was),
        ready = L.findIndex((u) => u.x);
      at = same >= 0 ? same : Math.max(0, ready);
      card();
    },
  };
})();
