(function () {
  const { $, esc, num, day, path, ico, M, delta, site, qs, set, sapi, metricsOn, seg, menu, chart, list, kpis, tools, save, toast, dialog, empty, skel, go } = K;
  const q = (qs.get("q") || "").toLowerCase().trim().replace(/\s+/g, " "),
    bing = qs.get("src") === "bing",
    source = bing ? "bing" : "google",
    src = bing ? "bing/" : "",
    MS = ["clicks", "impressions", "ctr", "position"];
  if (!K.from) $("bk").href = go("keywords/");
  if (!q) return location.replace(go("keywords/"));
  // every section reads this filter
  K.always(() => qs.set("f", `query:equals:${q}`));
  document.title = `${q} | Rank by Data`;
  $("h1").textContent = q;
  let C = null,
    MK = {},
    meta = null,
    H = null,
    run = 0;
  const home = (u) => (path(u) === "/" ? "Home page" : path(u)),
    had = (r) => !!r.compare && r.compare.mode !== "off" && !(meta.earliest && r.compare.end < meta.earliest),
    span = (r, y) => `${r.start === r.end ? "" : `${day(r.start, r.start.slice(0, 4) !== r.end.slice(0, 4))} to `}${day(r.end, y || r.start.slice(0, 4) !== r.end.slice(0, 4))}`,
    send = (p, method, body) => sapi(p, {}, { method, body, state: false }),
    page = (s) => {
      const u = new URLSearchParams({ q });
      if (s === "bing") u.set("src", s);
      return go(`keyword/?${u}`);
    };
  $("serp").innerHTML = `${ico("external")}See on ${bing ? "Bing" : "Google"}`;
  $("serp").href = bing ? `https://www.bing.com/search?${new URLSearchParams({ q })}` : `https://www.google.com/search?${new URLSearchParams({ q, pws: 0 })}`;

  function top() {
    seg(
      $("src"),
      [
        ["google", "Google", meta && !meta.site.gsc],
        ["bing", "Bing", meta && !meta.site.bing],
      ],
      source,
      (k) => k !== source && (location.href = page(k)),
    );
    const t = H && H.tracked;
    $("sub").textContent = [H && (t ? (t.group ? `Tracked in ${t.group.name}` : "Tracked") : "Not tracked"), t && t.volume != null && `${num(t.volume)} searches a month`, meta && meta.earliest && span(meta.range, 1)]
      .filter(Boolean)
      .join(", ");
    $("cta").hidden = !H || !!t;
    $("tr").hidden = !t;
    if (!t) return;
    menu(
      $("tr"),
      "folder",
      t.group ? esc(t.group.name) : "No group",
      H.groups.map((g) => [String(g.id), esc(g.name)]).concat(H.groups.length ? [null] : [], [["", "No group"], null, ["drop", "Stop tracking"]]),
      t.group ? String(t.group.id) : "",
      (k) => (k === "drop" ? drop() : move(k)),
    );
  }
  const track = async (item) => {
    try {
      await send("tracked-keywords/", "POST", item ? { items: [item] } : { keywords: q });
      await tracked();
      toast("Tracked");
    } catch (e) {
      toast(e.message, 1);
    }
  };
  $("cta").onclick = async () => {
    $("cta").disabled = true;
    await track();
    $("cta").disabled = false;
  };
  async function move(k) {
    const t = H.tracked;
    if (k === String(t.group ? t.group.id : "")) return;
    try {
      await send("tracked-keywords/", "PATCH", { ids: [t.id], group: k ? +k : null });
      await tracked();
      toast("Moved");
    } catch (e) {
      toast(e.message, 1);
    }
  }
  async function drop() {
    const t = H.tracked,
      old = { text: q, group: t.group && t.group.id, volume: t.volume };
    try {
      await send("tracked-keywords/", "DELETE", { ids: [t.id] });
      await tracked();
    } catch (e) {
      return toast(e.message, 1);
    }
    document.querySelectorAll(".toast").forEach((x) => x.remove());
    const e = document.createElement("div");
    e.className = "toast un";
    e.setAttribute("role", "status");
    e.innerHTML = '<span>Not tracked now</span><button type="button">Undo</button>';
    document.body.append(e);
    const z = setTimeout(() => e.remove(), 9000);
    e.querySelector("button").onclick = () => {
      clearTimeout(z);
      e.remove();
      track(old);
    };
  }
  const history_ = () => sapi("keyword-history/", { q, source }, { state: false });
  async function tracked() {
    H = await history_();
    top();
  }

  async function all() {
    const me = ++run;
    try {
      const m = await sapi(`${src}meta/`);
      if (me !== run) return;
      meta = m;
    } catch (e) {
      if (me === run) stop(empty(esc(e.message), '<button class="pill" id="again" type="button">Try again</button>'));
      if ($("again")) $("again").onclick = () => location.reload();
      return;
    }
    top();
    const name = bing ? "Bing" : "Google";
    const linked = meta.site[bing ? "bing" : "gsc"];
    if (!linked || !meta.earliest) return stop(K.nodata(bing ? "bing" : "google", linked));
    K.bar(meta, { metrics: MS, filters: false });
    lists();
    main(me);
    todo(me);
  }
  const stop = (h) => {
    $("bar").hidden = $("kp").hidden = true;
    $("wr").innerHTML = `<section class="card full">${h}</section>`;
  };
  async function main(me) {
    let c, k;
    $("plot").classList.add("old");
    const load = (x) => sapi(`${src}chart/`, x || {});
    try {
      [c, k] = await Promise.all([load(), sapi("markers/", { source }).catch(() => ({}))]);
      if (c.unavailable) throw new Error(c.unavailable.message || "No data yet");
      let g = c.range.granularity;
      // few days seen, widen buckets
      while (!qs.get("g") && c.totals.cur.impressions && c.series.cur.position.filter((v) => v == null).length > c.buckets.length / 3) {
        const up = meta.granularities[meta.granularities.indexOf(g) + 1];
        if (!up || (up === "week" && c.range.days < 21)) break;
        g = up;
        c = await load({ g });
      }
    } catch (e) {
      if (me !== run) return;
      C = null;
      $("plot").classList.remove("old");
      $("lg").innerHTML = "";
      kpis($("kp"), MS.map((m) => [M[m].l, "-"]));
      $("plot").innerHTML = empty(esc(e.message), '<button class="pill" type="button">Try again</button>');
      $("plot").querySelector(".pill").onclick = all;
      return;
    }
    if (me !== run) return;
    C = c;
    MK = k;
    $("plot").classList.remove("old");
    K.note(C);
    const t = C.totals,
      off = !had(C);
    kpis(
      $("kp"),
      MS.map((m) => [
        M[m].l,
        t.cur.impressions || m === "clicks" || m === "impressions" ? M[m].s(t.cur[m]) : "-",
        off ? "" : delta(t.cur[m], (t.prev && t.prev[m]) || (m === "clicks" || m === "impressions" ? 0 : null), m),
        m === "position" ? "Average position, 1 is best" : "",
      ]),
    );
    draw();
  }
  function draw() {
    if (!C) return;
    const on = metricsOn(MS),
      off = !had(C),
      any = C.totals.cur.impressions || (!off && C.totals.prev && C.totals.prev.impressions);
    $("wr").classList.toggle("none", !any);
    K.grain($("gr"), meta, C.range.granularity);
    $("lg").innerHTML = any ? on.map((k) => `<span style="--c:${M[k].c}"><i></i>${M[k].l}</span>`).join("") + (off ? "" : `<span class="n"><i class="d"></i>${span(C.compare)}</span>`) : "";
    if (any)
      chart($("plot"), {
        buckets: C.buckets,
        prevBuckets: C.prev_buckets,
        cur: C.series.cur,
        prev: off ? null : C.series.prev,
        metrics: on,
        updates: MK.updates,
        notes: MK.notes,
        onNote: () => (location.href = go("notes/")),
      });
    else $("plot").innerHTML = empty("Nobody saw your site for this keyword in these dates");
    tools($("cc"), q, any ? () => save(`${site}-${q.replace(/\W+/g, "-")}.csv`, [["date"].concat(MS)].concat(C.buckets.map((b, i) => [b.start].concat(MS.map((k) => C.series.cur[k][i]))))) : null);
  }
  function lists() {
    const L = (id, title, o) =>
      list(
        id,
        Object.assign(
          {
            title,
            section: id,
            src,
            metrics: MS,
            fixed: ["clicks", "impressions"],
            tabs: null,
            rank: 1,
            // it filters by this keyword already
            onRow: (r, x) => {
              K.detail(r, x);
              if ($("k-f")) $("k-f").remove();
            },
            after: (r, el) => {
              if (r.rows && !r.rows.length && !r.unavailable) el.querySelector(".bd").innerHTML = empty("No data in these dates");
            },
          },
          o,
        ),
      );
    const wait = [L("pages", "Pages that rank", { label: (r) => (r.url ? home(r.url) : r.label) })];
    $("countries").hidden = $("devices").hidden = bing;
    if (!bing)
      wait.push(
        L("countries", "Countries", { icon: K.flag }),
        L("devices", "Devices", { icon: (r) => ico((r.code || r.key || "").toLowerCase()) }),
      );
    Promise.all(wait).then(fit);
  }

  // last weeks and the same weeks a year before
  const table = (R, old) =>
      `<div class="wk0"><table class="qt"><thead><tr><th scope="col">Week of</th><th scope="col">Position</th>${old ? '<th scope="col" class="y">Year before</th>' : ""}<th scope="col">Clicks</th><th scope="col">Impressions</th></tr></thead><tbody>${R.map((w) => {
        const c = w.cur,
          y = w.year_before;
        return `<tr><td>${day(w.start, 1)}</td><td><b>${c ? c.position.toFixed(1) : "-"}</b></td>${old ? `<td class="y">${y ? y.position.toFixed(1) : "-"}</td>` : ""}<td>${c ? num(c.clicks) : "-"}</td><td>${c ? num(c.impressions) : "-"}</td></tr>`;
      }).join("")}</tbody></table></div>`,
    csv = (W) => save(`${site}-${q.replace(/\W+/g, "-")}-weeks.csv`, [["week of", "position", "clicks", "impressions", "position a year before"]].concat(W.map((w) => [w.start, w.cur && w.cur.position, w.cur && w.cur.clicks, w.cur && w.cur.impressions, w.year_before && w.year_before.position])));
  async function weeks() {
    const el = $("weeks");
    el.innerHTML = `<div class="ch"><h3>By week</h3></div>${skel(10)}`;
    try {
      await tracked();
    } catch (e) {
      el.innerHTML = `<div class="ch"><h3>By week</h3></div>${empty(esc(e.message), '<button class="pill" type="button">Try again</button>')}`;
      el.querySelector(".pill").onclick = weeks;
      return;
    }
    fit();
  }
  // as many weeks as the left side has room for
  function fit() {
    const el = $("weeks");
    if (!el || !H) return;
    // Bing keeps the top 100 of each week
    const W = bing ? H.weeks.filter((w) => (w.cur || w.year_before) && !(meta && w.start > meta.through)) : H.weeks,
      any = W.some((w) => w.cur || w.year_before),
      old = W.some((w) => w.year_before),
      [a, b] = document.querySelectorAll(".kc"),
      wide = b.offsetTop === a.offsetTop,
      free = wide ? [...a.children].reduce((n, x) => n + x.offsetHeight, 0) - $("devices").offsetHeight - 142 : 0,
      n = wide ? Math.min(20, Math.max(6, Math.round(free / 37))) : 8;
    // the oldest empty weeks say nothing
    el.hidden = !any && !!C;
    while (any && !W[W.length - 1].cur && !W[W.length - 1].year_before) W.pop();
    el.innerHTML = `<div class="ch"><h3>By week</h3><span class="sp"></span><span class="tools"></span></div>${any ? table(W.slice(0, n), old) : empty("No data yet")}${any ? `<div class="cf">${W.length > n ? '<button class="lk" type="button">Show all</button>' : ""}<span class="ct">${num(Math.min(n, W.length))} of ${num(W.length)}</span><span class="sp"></span></div>` : ""}`;
    if (!any) return;
    if (W.length > n)
      el.querySelector(".lk").onclick = () =>
        dialog(
          "kw-w",
          "big",
          `<div class="fw"><div class="fb"><h3>By week</h3><span class="muted">${num(W.length)}</span><span class="sp"></span><button class="ib" type="button" data-close aria-label="Close">${ico("close")}</button></div><div class="fs">${table(W, old)}</div></div>`,
        );
    tools(el, "By week", () => csv(W));
  }
  // same tasks as Opportunities
  async function todo(me) {
    if (bing) return;
    const dates = Object.fromEntries(["range", "start", "end"].map((k) => [k, qs.get(k)])),
      r = await sapi("opps/action/", dates, { state: false }).catch(() => ({})),
      t = (r.items || []).find((x) => (x.queries || []).some((y) => y.query === q)),
      el = $("todo");
    if (!el || me !== run) return;
    el.hidden = !t;
    if (!t) return;
    el.innerHTML = `<div><b>${esc(t.steps[0].title)}</b><span>${esc(t.page ? `${t.new_page ? "New page" : home(t.page.key)}` : "")}${t.impact ? `, likely +${num(t.impact)} clicks in 28 days` : ""}</span></div><a class="pill" href="${esc(go(`opportunities/?${new URLSearchParams({ task: t.key })}`))}">Open in Opportunities</a>`;
  }

  K.on((ch) => {
    const k = Object.keys(ch);
    if (k.length === 1 && k[0] === "m" && meta) {
      K.bar(meta, { metrics: MS, filters: false });
      draw();
    } else all();
  });
  K.resize(() => {
    draw();
    fit();
  });
  kpis($("kp"), MS.map((m) => [M[m].l, "-"]));
  $("plot").innerHTML = skel(310, "chart");
  K.hold(["pages", "countries", "devices"], 10);
  top();
  K.fresh(source);
  all();
  weeks();
})();
