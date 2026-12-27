(function () {
  const {
    $,
    esc,
    num,
    short,
    day,
    ico,
    pc,
    M,
    delta,
    site,
    qs,
    set,
    sapi,
    metricsOn,
    chart,
    changesKey,
    list,
    kpis,
    tools,
    save,
    drawer,
    stat,
    note,
    empty,
    ga,
    go,
  } = K;
  const ALL = ["sessions", "users", "engaged", "eng_rate", "key_events", "revenue"],
    SUM = ["sessions", "users", "engaged", "key_events", "revenue"],
    // no money, no revenue column
    MS = () => ALL.filter((k) => k !== "revenue" || (meta && meta.has_revenue)),
    LM = () => ["sessions", "key_events", "engaged", "eng_rate", "revenue"].filter((k) => MS().includes(k));
  const TIP = {
    sessions: "Visits to the site",
    users: "Added up by Analytics, not by day",
    engaged: "Sessions over 10 seconds, with 2 or more pages, or with a key event",
    eng_rate: "Engaged sessions as a share of all sessions",
    key_events: "Actions marked as key in Analytics",
  };
  let meta,
    C = null,
    A = null,
    MK = {},
    run = 0,
    turn = 0;
  M.views = { l: "Views", i: "impressions", c: "var(--ic-teal)", f: num, s: short, k: "pct" };
  M.revenue.i = "tag";

  const off = (r) => !r.compare || r.compare.mode === "off";
  // comparison dates before any data
  const blank = () => C && (off(C) || (C.series.prev && C.series.prev.sessions.every((v) => v == null)));
  // live comparison days arrive zero
  async function daily(extra) {
    const c = await sapi("ga4/chart/", extra),
      S = c.series;
    if (!c.live || !S || !S.prev || !(c.totals.prev && c.totals.prev.sessions) || S.prev.sessions.some(Boolean))
      return c;
    const p = await sapi(
      "ga4/chart/",
      Object.assign({}, extra, {
        range: "custom",
        start: c.compare.start,
        end: c.compare.end,
        cmp: "off",
        cstart: null,
        cend: null,
        g: "day",
      }),
    ).catch(() => null);
    if (!p || !p.series || p.range.granularity !== "day") {
      S.prev = null;
      return c;
    }
    const one = c.range.granularity === "day",
      D = p.buckets.map((b, i) => [b.start, i]),
      pick = (b) => D.filter(([d]) => d >= b.start && d <= b.end).map((x) => x[1]),
      sum = (k, ix) => ix.reduce((a, i) => a + (p.series.cur[k][i] || 0), 0);
    S.prev = Object.fromEntries(
      MS().map((k) => [
        k,
        c.prev_buckets.map((b) => {
          const ix = b && b.start ? pick(b) : [];
          return !ix.length || (k === "users" && !one)
            ? null
            : k === "eng_rate"
              ? sum("sessions", ix)
                ? sum("engaged", ix) / sum("sessions", ix)
                : null
              : sum(k, ix);
        }),
      ]),
    );
    return c;
  }
  function only(text, act) {
    ["bar", "kp", "wn"].forEach((i) => ($(i).hidden = true));
    K.compare.end();
    $("sub").textContent = site;
    [...$("wrap").children].forEach((x) => (x.hidden = x.id !== "cc"));
    $("cc").querySelector(".ch").hidden = true;
    // else its button stays dead
    $("plot").classList.remove("old");
    $("plot").innerHTML = empty(text, act);
    return false;
  }
  function nothing(connected) {
    only("");
    $("plot").innerHTML = K.nodata("ga4", connected);
    return false;
  }

  function bar() {
    K.bar(meta, {
      metrics: MS(),
      dims: ["page", "group", "source", "country", "device", "event", "traffic", "priority"],
      names: { event: "Event", traffic: "Traffic", priority: "Starred pages" },
      hints: { source: meta.sources },
      opts: {
        device: meta.devices.map((x) => [`include:${x.code}`, x.label, ico(x.code.toLowerCase())]),
        event: meta.events.map((x) => [`include:${x.name}`, x.name + (x.is_key_event ? ", key event" : "")]),
        traffic: [
          ["=seo", "Organic search and AI"],
          ["=preset:organic", "Organic search"],
          ["=preset:llm", "AI assistants"],
          ["=preset:referral", "Referral"],
          ["=preset:social", "Social"],
        ],
        priority: (meta.groups || []).some((g) => g.priority) ? [["=priority", "Starred pages only"]] : [],
      },
    });
  }

  async function head(me) {
    const m = await sapi("ga4/meta/");
    if (me !== turn) return false;
    meta = m;
    if (!meta.connected)
      return nothing(false);
    bar();
    $("sub").textContent = `${site}, ${ga.span(meta.range, 1)}`;
    K.grain($("gr"), meta, meta.range.granularity);
    return true;
  }

  const load = () => Promise.all([daily(), sapi("markers/", { source: "ga4" }).catch(() => ({}))]);
  // two filters side by side
  const pair = () => K.compare.show({ metrics: MS(), columns: LM(), label, onNote: noteBox });
  async function main(given) {
    if (K.compare.on()) return (C = null), pair();
    const me = ++run,
      wait = (on) => ["plot", "kp"].forEach((i) => $(i).classList.toggle("old", on));
    wait(true);
    let c, mk;
    try {
      [c, mk] = await (given || load());
    } catch (e) {
      if (me !== run) return true;
      wait(false);
      C = null;
      K.failed($("plot"), e, all);
      return true;
    }
    if (me !== run) return true;
    wait(false);
    if (c.unavailable) {
      if (c.unavailable.code === "not_synced") return nothing(true);
      C = null;
      $("wn").hidden = true;
      $("kp").className = $("kp").innerHTML = $("lg").innerHTML = "";
      $("plot").innerHTML = empty(esc(c.unavailable.message));
      return true;
    }
    C = c;
    MK = mk;
    note(shown().length ? C : Object.assign({}, C, { warnings: C.warnings.filter((w) => !/^Users /.test(w)) }));
    const t = C.totals;
    kpis(
      $("kp"),
      MS().map((k) => [
        M[k].l,
        M[k].s(t.cur[k]),
        blank() || t.cur[k] == null
          ? ""
          : delta(t.cur[k], t.prev && t.prev[k] != null ? t.prev[k] : SUM.includes(k) ? 0 : null, k),
        TIP[k],
      ]),
    );
    draw();
    return true;
  }
  const shown = () => metricsOn(MS()).filter((k) => C.series.cur[k].some((v) => v != null));
  function draw() {
    if (!C) return;
    const on = shown(),
      o = blank() || !C.series.prev;
    if (on.length)
      chart($("plot"), {
        buckets: C.buckets,
        prevBuckets: C.prev_buckets,
        cur: C.series.cur,
        prev: o ? null : C.series.prev,
        metrics: on,
        updates: MK.updates,
        notes: MK.notes,
        changes: MK.changes,
        own: MK.own_site,
        onNote: noteBox,
      });
    else {
      const u = metricsOn(MS()).includes("users") && C.totals.cur.sessions,
        wk = u && C.range.granularity !== "day";
      $("plot").innerHTML = empty(
        wk ? "Users are counted by day" : u ? "No daily users with these filters" : "No data in these dates",
        wk ? '<button class="pill" id="byday" style="margin-top:8px;color:var(--ink)">Show days</button>' : "",
      );
      if (wk) $("byday").onclick = () => set({ g: "day" });
    }
    $("lg").innerHTML =
      on.map((k) => `<span style="--c:${M[k].c}"><i></i>${M[k].l}</span>`).join("") +
      (o || !on.length ? "" : `<span class="n"><i class="d"></i>${ga.span(C.compare)}</span>`);
    if (on.length) changesKey($("lg"), MK.changes, draw);
    tools($("cc"), "Traffic", () =>
      save(
        `${site}-traffic.csv`,
        [["date"].concat(MS())].concat(C.buckets.map((b, i) => [b.start].concat(MS().map((k) => C.series.cur[k][i])))),
      ),
    );
  }
  const noteBox = (n) => ga.noteBox(n, meta.range.end, () => main());
  $("an").onclick = () => noteBox();

  const L = (id, title, o) =>
    list(id, Object.assign({ title, section: id, src: "ga4/", metrics: LM(), after, onRow: panel }, o));
  function after(r, el) {
    const em = el.querySelector(".em span");
    if (em && r.notice) em.textContent = r.compare ? r.notice : "Pick a comparison first";
    el.classList.toggle("line", !(r.rows && r.rows.length));
    if (blank()) el.querySelectorAll(".rw .dl").forEach((x) => x.remove());
    if (r.auto && r.rows.length) el.querySelector(".ct").textContent += ", by folder";
  }
  async function panel(r, o) {
    const F = qs.getAll("f"),
      d = drawer(
        o.label ? o.label(r) : r.label,
        `<div class="dg">${o.metrics
          .slice(0, 4)
          .map((k) => stat(M[k].l, M[k].f(r.cur[k]), r.prev && !blank() ? delta(r.cur[k], r.prev[k], k) : ""))
          .join(
            "",
          )}</div><div class="plot" id="p-c"><div class="sk" style="height:200px"></div></div><div class="ac">${F.includes(r.filter) ? "" : `<button class="pill" id="p-f">${ico("filter")}Filter the page by this</button>`}${r.url ? `<a class="pill" target="_blank" rel="noopener" href="${esc(r.url)}">${ico("external")}Open page</a>` : ""}</div>`,
      ),
      el = $("p-c");
    if ($("p-f"))
      $("p-f").onclick = () => {
        d.close();
        set({ f: F.concat(r.filter) });
        scrollTo({ top: 0 });
      };
    let c;
    try {
      c = await daily({ f: r.filter });
      if (c.unavailable) throw new Error(c.unavailable.message);
    } catch (e) {
      if (el === $("p-c")) el.innerHTML = empty(esc(e.message));
      return;
    }
    if (el !== $("p-c")) return;
    const k = metricsOn(o.metrics)[0],
      q = c.series.cur[k].some((v) => v != null) ? k : o.metrics[0];
    chart(el, {
      buckets: c.buckets,
      prevBuckets: c.prev_buckets,
      cur: c.series.cur,
      prev: c.series.prev,
      metrics: [q],
      h: 210,
    });
  }
  const asKey = (c) => c && { key_events: c.event_count, users: c.users };
  const onEvent = (r) =>
    panel(Object.assign({}, r, { cur: asKey(r.cur), prev: asKey(r.prev) }), { metrics: ["key_events", "users"] });
  const onMissing = (r) =>
    drawer(
      r.label,
      `<div class="dg">${["sessions", "views"].map((k) => stat(M[k].l, M[k].f(r.cur[k]), r.prev && !blank() ? delta(r.cur[k], r.prev[k], k) : "")).join("")}</div><dl class="fm" style="margin:0">${[
        ["Page title", r.title],
        ["Source", r.source_medium],
      ]
        .filter((x) => x[1])
        .map(([l, v]) => `<div><dt class="muted">${l}</dt><dd style="margin:0">${esc(v)}</dd></div>`)
        .join(
          "",
        )}</dl>${r.url ? `<div class="ac"><a class="pill" target="_blank" rel="noopener" href="${esc(r.url)}">${ico("external")}Open page</a></div>` : ""}`,
    );
  const PLAIN = {
    "/": "Home page",
    "(not set)": "Page not recorded",
    "(direct) / (none)": "Direct, no source",
    "(not set) / (not set)": "Source not recorded",
  };
  const label = (r) => PLAIN[r.label] || r.label;
  function lists() {
    L("groups", "Sections", {
      label,
      empty: "No sections yet",
      add: `<a class="lk" href="${go("settings/groups/")}" style="display:inline-flex;align-items:center;margin:0">New section</a>`,
    });
    L("events", "Key events", {
      metrics: ["event_count", "users"],
      fixed: ["event_count", "users"],
      empty: meta.has_key_events
        ? "No key events in these dates"
        : "Mark an event as key in Analytics, such as a form or a sale, and it shows here",
      onRow: onEvent,
    });
    L("pages", "Landing pages", { label });
    L("sources", "Sources", { info: "Source and medium", label });
    L("countries", "Countries", { icon: K.flag });
    L("devices", "Devices", {
      icon: (r) => ico(["mobile", "tablet"].includes(r.code) ? r.code : "desktop"),
    });
    L("notfound", "Pages not found", {
      metrics: ["sessions", "views"],
      fixed: ["sessions", "views"],
      limit: 5,
      info: "Pages with 404 or not found in the title",
      empty: "No 404 pages",
      onRow: onMissing,
    });
  }

  async function assistants() {
    const el = $("ai");
    if (!el.querySelector(".ch h3"))
      el.innerHTML = `<div class="ch"><h3>Visits from AI assistants</h3><span class="sp"></span><a class="pill ex" href="${esc(go("ai-traffic/"))}">Open AI traffic</a></div><div class="bd">${K.skel(5)}</div>`;
    const bd = el.querySelector(".bd"),
      me = (el._n = (el._n || 0) + 1);
    bd.classList.add("old");
    let r;
    try {
      r = await sapi("ga4/ai/");
      if (r.unavailable) throw new Error(r.unavailable.message);
    } catch (e) {
      if (me === el._n) {
        A = null;
        bd.classList.remove("old");
        bd.innerHTML = empty(esc(e.message));
      }
      return;
    }
    if (me !== el._n) return;
    A = r;
    bd.classList.remove("old");
    aiDraw();
  }
  const share = (v, all) => (!all ? "-" : v && v / all < 0.005 ? "&lt;1%" : `${Math.round((100 * v) / all)}%`);
  function aiDraw() {
    if (!A) return;
    const el = $("ai"),
      bd = el.querySelector(".bd"),
      t = A.totals.cur,
      p = ga.compared(A) ? A.totals.prev : null,
      G = A.assistants.slice().sort((a, b) => t[b.id] - t[a.id]),
      none = !t.total && !(p && p.total);
    el.classList.toggle("line", none);
    if (none) {
      bd.innerHTML = empty(qs.getAll("f").length ? "No matches" : "No visits from AI assistants in these dates");
      return;
    }
    const mx = Math.max(...G.map((g) => t[g.id]), 1),
      ks = (l, v, d) => `<div><div class="l">${l}</div><div class="v"><strong>${v}</strong>${d}</div></div>`;
    bd.innerHTML = `<div class="two2"><div class="lf"><div class="ks">${ks("Sessions", num(t.total), p ? delta(t.total, p.total, "pct") : "")}${ks(
      "Share of all sessions",
      pc(A.share.cur),
      p && A.share.prev != null && A.share.cur != null ? delta(A.share.cur, A.share.prev, "pp") : "",
    )}</div>${t.total ? `<div class="plot"></div>` : empty("No visits in these dates")}</div><div class="ls"><div class="hd"><span></span><span>Sessions</span><span>Share</span></div>${G.map(
      (g) =>
        `<a class="rw" href="${esc(go(`ai-traffic/?who=${g.id}`))}"><span class="nm" style="--c:${ga.color(g.id)};--w:${((100 * t[g.id]) / mx).toFixed(1)}%"><i class="dt"></i>${ga.logo(g.id)}<span class="t">${esc(g.label)}</span></span><span class="vv">${short(t[g.id])}${p ? delta(t[g.id], p[g.id], "pct") : ""}</span><span class="vv">${share(t[g.id], t.total)}</span></a>`,
    ).join("")}</div></div>`;
    if (bd.querySelector(".plot")) {
      const on = G.filter((g) => t[g.id]),
        by = (s) => Object.fromEntries(on.map((g) => [`as-${g.id}`, s[g.id]])),
        was = p && A.series.prev;
      on.forEach((g) => (M[`as-${g.id}`] = { ...M.sessions, l: g.label, c: ga.color(g.id) }));
      chart(bd.querySelector(".plot"), {
        same: true,
        h: 220,
        buckets: A.buckets,
        prevBuckets: A.prev_buckets,
        cur: by(A.series.cur),
        prev: was ? by(was) : null,
        metrics: on.map((g) => `as-${g.id}`),
        more: (i) => {
          // only seen in the earlier dates
          const gone = was
            ? G.filter((g) => !on.includes(g) && was[g.id][i]).map((g) => [g.label, 0, was[g.id][i], null, ga.color(g.id)])
            : [];
          return on.length + gone.length > 1
            ? gone.concat([["Total", A.series.cur.total[i], was ? was.total[i] : null]])
            : [];
        },
      });
    }
    tools(el, "AI assistants", () =>
      save(
        `${site}-ai-assistants.csv`,
        [
          ["date"].concat(
            G.map((g) => g.label),
            "Total",
          ),
        ].concat(
          A.buckets.map((b, i) =>
            [b.start].concat(
              G.map((g) => A.series.cur[g.id][i]),
              A.series.cur.total[i],
            ),
          ),
        ),
      ),
    );
  }

  async function all() {
    const me = ++turn;
    ["plot", "kp"].forEach((i) => $(i).classList.add("old"));
    try {
      // numbers start with the settings
      const two = K.compare.start(),
        first = two ? null : load();
      if (first) first.catch(() => {});
      if (!(await head(me)) || (two && me !== turn) || !(await main(first)) || two || me !== turn) return;
    } catch (e) {
      if (me === turn) {
        $("plot").classList.remove("old");
        K.failed($("plot"), e, C ? all : () => location.reload());
        [...$("wrap").children].forEach((x) => (x.hidden = x.id !== "cc" && (x.hidden || !C)));
      }
      return;
    }
    lists();
    assistants();
  }
  $("kp").className = "kp";
  $("kp").innerHTML = K.skel(5, "kpi");
  $("plot").innerHTML = K.skel(0, "chart");
  K.hold(["groups", "events", "pages", "sources", "countries"]);
  K.hold(["ai", "devices", "notfound"], 5);
  K.fresh();
  K.on((ch) => {
    if ("f" in ch && $("k-full")) $("k-full").close();
    if ("m" in ch && Object.keys(ch).length === 1) {
      bar();
      if (K.compare.on()) return K.compare.draw();
      main();
      lists();
    } else all();
  });
  all();
  K.resize(() => {
    draw();
    aiDraw();
  });
})();
