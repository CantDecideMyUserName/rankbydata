(function () {
  const { $, M, boot, chart, cols, day, delta, empty, ends, esc, list, metricsOn, note, path, qs, sapi, seg, set, short, site, tools } = K;
  const { save, skel, kpis } = K;
  const MS = ["clicks", "impressions", "ctr", "position"],
    RC = ["var(--p700)", "var(--p500)", "var(--p300)", "var(--p100)"],
    show = boot.show,
    pick = { branded: "clicks" };
  let meta,
    run = 0,
    C = null,
    // filters taken off
    gone = [],
    MK = {};
  K.always(() => !qs.has("m") && boot.metrics && qs.set("m", boot.metrics));
  const ai = () => !!meta && meta.state.type in K.HIDES,
    // no position, no queries
    flat = () => ai() || (!!meta && meta.state.type === "discover"),
    ms = () => (flat() ? MS.slice(0, 3) : MS),
    web = () => meta.state.type === "web",
    had = (r) =>
      !!r.compare &&
      !(meta.earliest && r.compare.end < meta.earliest) &&
      // part of a period misleads
      !(meta.earliest > r.compare.start || meta.earliest > meta.range.start),
    // nothing earlier to compare with
    bare = () => meta.state.cmp !== "off" && !had(meta),
    span = (r, y) =>
      (r.start === r.end ? "" : `${day(r.start, r.start.slice(0, 4) !== r.end.slice(0, 4))} to `) +
      day(r.end, y || r.start.slice(0, 4) !== r.end.slice(0, 4)),
    label = (r) => (r.url ? path(r.url) : r.label);

  const CARDS = {
    queries: ["Queries", { rank: 1 }],
    pages: ["Pages", { label }],
    clusters: ["Topics", { empty: "No topics" }],
    groups: ["Sections", { empty: "No sections" }],
    branded: 0,
    counting: 0,
    countries: ["Countries", { icon: K.flag }],
    devices: ["Devices", { icon: (r) => K.ico((r.code || r.key || "").toLowerCase()) }],
    new: [
      "New rankings",
      {
        label,
        info: "Not seen in the dates compared with",
        tabs: [
          ["queries", "Queries"],
          ["pages", "Pages"],
        ],
        tabKey: "kind",
        fixed: ["impressions", "clicks"],
        params: { sm: "impressions" },
        expand: false,
      },
    ],
    tracked: ["Tracked keywords", { rank: 1, empty: "No tracked keywords" }],
  };
  const page = Object.keys(CARDS).filter((k) => show.includes(k)),
    // cards that need web search
    onlyWeb = (k) => k !== "pages" && k !== "groups" && !(ai() && (k === "countries" || (k === "devices" && !K.HIDES[meta.state.type].dims.includes("device"))));
  $("cards").insertAdjacentHTML("beforeend", page.map((k) => `<section class="card" id="${k}"></section>`).join(""));
  $("kp").innerHTML = MS.map(
    (k) =>
      `<div class="k"><div class="l">${M[k].l}</div><div class="v"><span class="sk" style="width:96px"></span></div></div>`,
  ).join("");
  $("plot").innerHTML = skel(0, "chart");
  K.hold(page);
  // no position in panel and table
  document.head.insertAdjacentHTML(
    "beforeend",
    "<style>.np #k-dr .dg > :nth-child(4), .np #k-full tr > :nth-child(5) { display: none; } .np #k-dr .dg > :nth-child(3) { grid-column: 1 / -1; }</style>",
  );

  const ks = (A) =>
    `<div class="ks">${A.map(([l, v, d, c]) => `<div style="--c:${c}"><div class="l"><i></i>${l}</div><div class="v"><strong>${v}</strong>${d}</div></div>`).join("")}</div>`;
  async function fig(id, title, tabs, load) {
    const el = $(id),
      me = (el._n = (el._n || 0) + 1);
    if (!el.querySelector(".ch"))
      el.innerHTML = `<div class="ch"><h3>${title}</h3><span class="sp"></span>${
        tabs ? `<div role="group" aria-label="${title}"></div>` : ""
      }</div><div class="bd">${skel(6)}</div><div class="cf"><span class="ct"></span></div>`;
    if (tabs)
      seg(el.querySelector("[role=group]"), tabs, pick[id], (k) => {
        pick[id] = k;
        cards[id]();
      });
    const bd = el.querySelector(".bd");
    bd.classList.add("old");
    try {
      const r = await sapi(`${id}/`, { sm: pick[id] || "clicks" });
      if (me !== el._n) return;
      if (r.unavailable) throw new Error(r.unavailable.message);
      load(bd, r, el);
    } catch (e) {
      if (me !== el._n) return;
      bd.innerHTML = empty(esc(e.message));
    }
    bd.classList.remove("old");
  }
  const bars = (bd, r, G, colors, value) => {
    bd.innerHTML = `${ks(G.map(([k, l], i) => [l, short(value("cur", k)), had(r) && r[value.of].prev ? delta(value("cur", k), value("prev", k), "pct") : "", colors[i]]))}<div class="fg"><div class="fig"></div>${ends(r.buckets)}</div>`;
    cols(
      bd.querySelector(".fig"),
      r.buckets.map((_, i) => G.map(([k]) => r.series.cur[k][i])),
      colors,
      (i) => K.card({ title: K.when(r.buckets[i]), rows: G.map(([k, l], j) => ({ c: colors[j], l, n: r.series.cur[k][i] })) }),
    );
  };
  const csv = (r, G, name) => () =>
    save(
      `${site}-${name}.csv`,
      [["date"].concat(G.map((g) => g[1]))].concat(
        r.buckets.map((b, i) => [b.start].concat(G.map(([k]) => r.series.cur[k][i]))),
      ),
    );
  const cards = {
    branded: () =>
      fig(
        "branded",
        "Branded and other",
        [
          ["clicks", "Clicks"],
          ["impressions", "Impressions"],
        ],
        (bd, r, el) => {
          const G = [
              ["branded", "Branded"],
              ["non_branded", "Other"],
              ["anonymized", "Hidden"],
              ["other", "Hidden"],
            ].filter(([k]) => r.series.cur[k]),
            value = (t, k) => r.totals[t] && r.totals[t][k];
          value.of = "totals";
          bars(bd, r, G, ["var(--p700)", "var(--p400)", "var(--p-grey)"], value);
          tools(el, "Branded", csv(r, G, "branded"));
        },
      ),
    counting: () =>
      fig("counting", "Queries by position", null, (bd, r, el) => {
        const G = ["1-3", "4-10", "11-20", "21+"].map((k) => [k, k.replace("-", " to ")]),
          value = (t, k) => r.avg[t] && r.avg[t][k];
        value.of = "avg";
        bars(bd, r, G, RC, value);
        tools(el, "Queries by position", csv(r, G, "queries-by-rank"));
      }),
  };
  // the server says why
  const why = (r) =>
    r.notice ||
    (r.unavailable && r.unavailable.message) ||
    (r.warnings || []).find((w) => /first day of data|^Data starts on/.test(w)) ||
    "No earlier data to compare with";
  const card = (id) => {
    if (cards[id]) return cards[id]();
    const [title, o] = CARDS[id],
      // rows without the change
      now = bare() ? { label: (q) => ((q.prev = null), o.label ? o.label(q) : q.label) } : {};
    return list(
      id,
      Object.assign({ title, section: id, metrics: ms() }, o, now, {
        after: (r, el) => {
          const u = r.unavailable,
            bd = el.querySelector(".bd");
          if (bare() && r.rows && r.tab !== "all") {
            bd.innerHTML = empty(esc(why(r)));
            el.querySelector(".ct").textContent = "";
            el.querySelector(".cf .lk").hidden = true;
            tools(el, title);
          } else if (id === "new" && !had(meta)) bd.innerHTML = empty("No earlier dates to compare with");
          else if (u && u.code === "no_clusters") bd.innerHTML = empty(o.empty);
          else if (id === "new" && r.rows && r.total_rows > r.rows.length) {
            const b = el.querySelector(".cf .lk");
            b.hidden = false;
            b.onclick = () =>
              K.full(Object.assign({}, o, { title, section: `new_${r.kind}` }), r.kind, ["impressions", "clicks"]);
          }
        },
      }),
    );
  };

  function draw() {
    if (!C) return;
    const on = metricsOn(ms());
    if (!C.totals.cur.impressions && !(C.totals.prev && C.totals.prev.impressions)) {
      $("lg").innerHTML = "";
      $("plot").innerHTML = empty("No data in these dates");
      return;
    }
    chart($("plot"), {
      buckets: C.buckets,
      prevBuckets: C.prev_buckets,
      cur: C.series.cur,
      prev: had(C) ? C.series.prev : null,
      metrics: on,
      updates: MK.updates,
      notes: MK.notes,
    });
    $("lg").innerHTML =
      on.map((k) => `<span style="--c:${M[k].c}"><i></i>${M[k].l}</span>`).join("") +
      (had(C) ? `<span class="n"><i class="d"></i>${span(C.compare)}</span>` : "");
    tools($("cc"), "Chart", () =>
      save(
        `${site}-chart.csv`,
        [["date"].concat(ms())].concat(C.buckets.map((b, i) => [b.start].concat(ms().map((k) => C.series.cur[k][i])))),
      ),
    );
  }
  const blank = () =>
    kpis(
      $("kp"),
      ms().map((x) => [M[x].l, "-"]),
    );
  async function main(me) {
    $("plot").classList.add("old");
    let c, k;
    try {
      [c, k] = await Promise.all([sapi("chart/"), sapi("markers/").catch(() => ({}))]);
      if (c.unavailable) throw new Error(c.unavailable.message);
    } catch (e) {
      if (me !== run) return;
      C = null;
      blank();
      $("plot").innerHTML = empty(esc(e.message));
      $("plot").classList.remove("old");
      return;
    }
    if (me !== run) return;
    C = c;
    MK = k;
    $("plot").classList.remove("old");
    const off = gone.length > 1 ? `${gone.length} filters` : `Filter "${gone[0]}"`;
    note({
      warnings: (gone.length ? [`${off} removed. ${K.HIDES[meta.state.type].why}.`] : []).concat(
        C.warnings || [],
      ),
    });
    kpis(
      $("kp"),
      ms().map((x) => [
        M[x].l,
        M[x].s(C.totals.cur[x]),
        had(C)
          ? delta(C.totals.cur[x], C.totals.prev && C.totals.prev[x], x)
          : bare() && x === "clicks"
            ? '<span class="dl flat">no earlier data</span>'
            : "",
        x === "position" ? "Average position, 1 is best" : "",
      ]),
    );
    draw();
  }
  // filters only for cards shown
  const dims = () =>
    [
      ["queries", "query"],
      ["pages", "page"],
      ["countries", "country"],
      ["devices", "device"],
      ["queries", "pos"],
      ["branded", "brand"],
      ["queries", "preset"],
      ["clusters", "cluster"],
      ["groups", "group"],
    ]
      .filter(([c, d]) => show.includes(c) && (web() || !onlyWeb(c)))
      .filter(([, d]) => d !== "cluster" || meta.clusters.length)
      .filter(([, d]) => d !== "group" || meta.groups.length)
      .map(([, d]) => d);
  // dates asked for, even without data
  const asked = (m) => {
    const st = m.state,
      c = m.compare_options.find((x) => x.id === st.cmp && x.start);
    return m.compare || st.cmp === "off" ? m : { ...m, compare: c || { start: st.cstart, end: st.cend } };
  };
  // the file holds what is on screen
  document.querySelectorAll("[data-file]").forEach((a) =>
    a.addEventListener("click", () => {
      const q = new URLSearchParams(qs);
      q.delete("embed");
      q.delete("n");
      a.href = `${a.pathname}?${q}`;
    }),
  );
  const bar = () => {
    const d = dims();
    K.keepDates($("back"));
    K.files();
    K.bar(asked(meta), { metrics: ms(), filters: d.length ? undefined : false, dims: d });
  };
  // Google shares no searches here
  function trim(m) {
    const no = K.HIDES[m.state.type];
    if (!no) return [];
    const F = qs.getAll("f"),
      of = (f) => m.chips.find((c) => c.f === f) || {},
      bad = (f) => no.dims.includes(of(f).level) && !of(f).error,
      names = F.filter(bad).map((f) => of(f).label);
    if (!names.length) return [];
    qs.delete("f");
    F.filter((f) => !bad(f)).forEach((f) => qs.append("f", f));
    K.address(`${location.pathname}?${qs}`);
    return names;
  }
  const shown = () => page.filter((id) => !$(id).hidden);
  async function all() {
    const me = ++run;
    $("plot").classList.add("old");
    try {
      let m = await sapi("meta/");
      if (me !== run) return;
      gone = trim(m);
      if (gone.length) {
        m = await sapi("meta/");
        if (me !== run) return;
      }
      meta = m;
    } catch (e) {
      if (me !== run) return;
      // link ended while open
      if (e.status === 404 && !(await fetch(location.href).catch(() => ({ ok: true }))).ok) return location.reload();
      $("plot").classList.remove("old");
      $("plot").innerHTML = empty(esc(e.message));
      $("lg").innerHTML = "";
      blank();
      page.forEach((id) => ($(id).hidden = true));
      return;
    }
    bar();
    $("sub").textContent = [
      flat() ? meta.search_types[0].label : "",
      span(meta.range, 1),
      had(meta) ? `compared with ${span(meta.compare)}` : "",
      meta.only.length ? `showing ${meta.only.join(", ")}` : "",
    ]
      .filter(Boolean)
      .join(", ");
    if ($("to")) $("to").textContent = meta.through ? `Data to ${day(meta.through)}` : "";
    K.grain($("gr"), meta, meta.range.granularity);
    page.forEach((id) => ($(id).hidden = !meta.earliest || (!web() && onlyWeb(id)) || (id === "clusters" && !meta.clusters.length)));
    document.body.classList.toggle("np", flat());
    // no hole after the last card
    const up = shown();
    page.forEach(
      (id) => ($(id).style.gridColumn = up.length % 2 && id === up[up.length - 1] ? "1 / -1" : "auto"),
    );
    main(me);
    shown().forEach(card);
  }
  K.on((ch) => {
    if (!meta || !C || Object.keys(ch).join() !== "m") return all();
    bar();
    shown()
      .filter((id) => !cards[id])
      .forEach(card);
    draw();
  });
  K.resize(() => {
    draw();
    shown()
      .filter((id) => cards[id])
      .forEach(card);
  });
  all();
})();
