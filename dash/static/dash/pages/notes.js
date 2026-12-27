(function () {
  const { $, esc, num, day, path, ico, seg, menu, tools, save, toast, dialog, drawer, empty, skel, site } = K;
  const { qs, set, api, sapi, go, M, delta, chart, spark } = K,
    FIX = window.FIX;
  const RG = {
      "28d": "Last 28 days",
      "90d": "Last 90 days",
      "3m": "Last 3 months",
      "6m": "Last 6 months",
      "12m": "Last 12 months",
      tm: "This month",
      lm: "Last month",
      tq: "This quarter",
      lq: "Last quarter",
    },
    // name, icon, API path, page
    SR = {
      google: ["Search Console", "search", "", "google/"],
      bing: ["Bing", "bing", "bing/", "bing/"],
      ga4: ["Analytics", "analytics", "ga4/", "analytics/"],
    };
  const EV = [
    ["all", "All"],
    ["content", "Text"],
    ["status", "Status"],
    ["pages", "New, removed"],
  ];
  const LN = ["before", "after", "lost", "gained"];
  // the four worth a row
  const META = {
    google: ["clicks", "impressions", "ctr", "position"],
    bing: ["clicks", "impressions", "ctr", "position"],
    ga4: ["sessions", "engaged", "eng_rate", "key_events", "revenue"],
  };
  const NO = { state: false },
    v = (k, d) => qs.get(k) || d || "",
    src = () => (SR[qs.get("src")] ? qs.get("src") : "google"),
    bad = (e) => toast(e.message.replace(/\.$/, ""), 1);
  let meta = null,
    T = null,
    C = null,
    mk = { u: [], n: [] },
    seq = 0,
    cs = 0,
    R = null,
    told;
  const months = () => v("view") === "results";
  $("cta").onclick = () => noteBox();
  if ($("tm-a")) $("tm-a").onclick = () => noteBox();
  if (v("impact")) qs.set("view", "results");
  $("cc").querySelector(".ch").hidden = true;
  $("plot").innerHTML = skel(0, "chart");
  $("tm").querySelector(".bd").innerHTML = skel(8);
  $("rm").querySelector(".bd").innerHTML = skel(8);
  const views = () => {
    const on = months();
    ["cc", "tm", "b-date", "b-f", "b-win", "chips"].forEach((i) => ($(i).hidden = on));
    $("rm").hidden = !on;
    if (on) $("ef").hidden = true;
    $("vw")
      .querySelectorAll("a")
      .forEach((a, i) => (!i === !on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    ["tq", "rq"].forEach((x) => ($(x).value = v("q")));
  };
  $("vw")
    .querySelectorAll("a")
    .forEach(
      (a, i) =>
        (a.onclick = (e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey) return;
          e.preventDefault();
          if (!i === !months()) return;
          ["q", "kind", "view"].forEach((k) => qs.delete(k));
          if (i) qs.set("view", "results");
          const q = qs.toString();
          K.address(location.pathname + (q ? `?${q}` : ""), 1);
          views();
          all();
        }),
    );
  views();
  const picked = () => {
      const ok = (meta.sources.find((s) => s.id === src()) || {}).metrics || [],
        m = v("m").split(","),
        on = ok.filter((k) => m.includes(k));
      return on.length ? on : ok.slice(0, 1);
    },
    metric = () => {
      const m = v("m").split(",")[0],
        ok = meta && (meta.sources.find((s) => s.id === src()) || {}).metrics;
      return ok ? picked()[0] : m;
    };
  // other pages reject 90d
  function state(x) {
    const r = v("d90") ? "90d" : { "1d": "28d", "7d": "28d", "14d": "28d", lw: "28d" }[v("range")] || v("range"),
      o = { range: RG[r] || (r === "custom" && v("start") && v("end")) ? r : "12m", src: src(), f: qs.getAll("f") };
    if (o.range === "custom") {
      o.start = v("start");
      o.end = v("end");
    }
    if (metric()) o.m = metric();
    ["changes", "ev", "auto", "q", "kind"].forEach((k) => v(k) && (o[k] = v(k)));
    return Object.assign(o, x);
  }
  const get = (p, x) => sapi(`tracking/${p}`, x, NO),
    items = (r) => r.groups.flatMap((g) => g.items);

  async function head() {
    meta = await get("meta/", state({ q: null, kind: null, m: null }));
    // one source, one date
    if (told !== src()) K.fresh((told = src()));
    const st = meta.state,
      s = meta.sources.find((z) => z.id === src());
    K.dateMenu($("b-date"), {
      now: st.range === "custom" ? `${day(meta.range.start)} to ${day(meta.range.end)}` : RG[st.range],
      on: st.range,
      range: meta.range,
      list: ["28d", "90d", "6m", "12m", "tm", "lm", "tq", "lq"]
        .map((k) => ({ ...meta.presets.find((p) => p.id === k), label: RG[k] }))
        .filter((p) => p.start),
      min: "2000-01-01",
      max: meta.today,
      pick: (k) => set({ range: k === "90d" ? null : k, d90: k === "90d" ? "1" : null, start: null, end: null }),
      own: (x, y) => set({ range: "custom", d90: null, start: x, end: y }),
    });
    menu(
      $("b-src"),
      SR[src()][1],
      SR[src()][0],
      meta.sources.map((z) => [
        z.id,
        SR[z.id][0],
        z.connected ? (z.through ? `to ${day(z.through)}` : "No data yet") : "Not connected",
        !z.connected,
      ]),
      src(),
      (k) => set({ src: k === "google" ? null : k, m: null }),
    );
    menu(
      $("b-win"),
      "split",
      `${meta.window} days before and after`,
      meta.windows.map((w) => [w, `${w} days`]),
      meta.window,
      (w) =>
        sapi("tracking/settings/", {}, { method: "PUT", body: { window_days: +w }, state: false }).then(() => {
          toast("Saved");
          all();
        }, bad),
    );
    if (months()) {
      const all = s.metrics.filter((k) => META[src()].includes(k));
      $("ms").className = "";
      seg(
        $("ms"),
        all.map((k) => [k, M[k].l]),
        all.includes(metric()) ? metric() : all[0],
        (k) => set({ m: k }),
      );
      $("sub").textContent =
        "Each month is 28 days. It starts when Google read the page again, or on the day the change was found.";
      $("wn").hidden = true;
      return;
    }
    K.picks($("ms"), s.metrics, picked(), (n) => set({ m: n.join(",") }));
    $("sub").textContent =
      `${K.nm(site)}, ${day(meta.range.start, meta.range.start.slice(0, 4) !== meta.range.end.slice(0, 4))} to ${day(meta.range.end, 1)}`;
    $("wn").textContent = meta.warnings.concat(meta.chips.map((c) => c.error).filter(Boolean)).join(" ");
    $("wn").hidden = !$("wn").textContent;
    filters();
  }
  function filters() {
    const pick = (nm, name, a, on) =>
      `<h6>${name}</h6><div class="g2" data-x="${nm}">${a.map(([k, l]) => `<button class="o" type="button" data-v="${k}" aria-pressed="${k === on}">${l}</button>`).join("")}</div>`;
    K.filters(meta, {
      source: src(),
      dims: ["page", "group", "priority"],
      names: { priority: "Starred pages" },
      opts: { priority: meta.groups.length ? [["=priority", "Starred pages only"]] : [] },
      extra: {
        n: (v("changes") ? 1 : 0) + (v("ev") ? 1 : 0) + (v("auto") ? 1 : 0),
        html: `${pick("ev", "Page changes", EV, v("ev", "all"))}${pick(
          "changes",
          "Whose changes",
          [
            ["all", "Everyone"],
            ["own", "This site"],
          ],
          v("changes", "all"),
        )}${meta.has_automated || v("auto") ? `<label class="ck"><input type="checkbox" id="auto"${v("auto") ? " checked" : ""}>Show automatic changes</label>` : ""}`,
      },
    });
    const el = $("b-f");
    el.querySelectorAll("[data-x] .o").forEach(
      (b) =>
        (b.onclick = () => {
          el.open = false;
          set({ [b.parentNode.dataset.x]: b.dataset.v === "all" ? null : b.dataset.v });
        }),
    );
    if ($("auto")) $("auto").onchange = (e) => set({ auto: e.target.checked ? "1" : null });
  }

  async function graph() {
    const me = ++cs,
      el = $("plot"),
      s = meta.sources.find((z) => z.id === src()),
      R = meta.range;
    el.classList.add("old");
    const [n, u, c] = await Promise.all([
      get("timeline/", state({ kind: "notes", q: null, per: 200 })).then(items, () => []),
      api(K.url("google-updates/", { start: R.start, end: R.end }, false)).then(
        (r) => r.items.filter((x) => x.start >= R.start),
        () => [],
      ),
      !s.earliest || R.start > s.through
        ? null
        : sapi(
            `${SR[src()][2]}chart/`,
            { range: "custom", start: R.start, end: R.end, cmp: "off", f: qs.getAll("f") },
            NO,
          ).catch((e) => e),
    ]);
    if (me !== cs) return;
    mk = { n, u: u.slice().sort((a, b) => (a.start < b.start ? -1 : 1)) };
    C = c instanceof Error ? null : c;
    el.classList.remove("old");
    if (!C || C.unavailable) {
      C = null;
      el.innerHTML = empty(
        c instanceof Error
          ? esc(c.message)
          : !s.connected
            ? `<b>${SR[src()][0]} is not connected</b>Connect it under Account, Connections, to see the numbers.`
            : `<b>No data yet</b>${SR[src()][0]} has nothing in these dates.`,
      );
      $("cc").firstElementChild.hidden = true;
      return;
    }
    $("cc").firstElementChild.hidden = false;
    draw();
  }
  const plus = (d, n) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10),
    gap = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
  function draw() {
    if (!C) return;
    const el = $("plot"),
      P = picked(),
      k = P[0],
      H = el.clientWidth < 592 ? 230 : 310,
      marks = mk.n
        .map((n) => n.date)
        .concat(mk.u.map((u) => u.start))
        .sort();
    let B = C.buckets.slice();
    const Z = P.map((x) => C.series.cur[x].slice());
    let A = Z[0];
    // keep every mark on the chart
    const last = marks[marks.length - 1],
      len = gap(B[B.length - 1].start, B[B.length - 1].end) + 1;
    while (last && B[B.length - 1].end < last && B.length < 800) {
      const s = plus(B[B.length - 1].end, 1);
      B.push({ start: s, end: plus(s, len - 1) });
      Z.forEach((z) => z.push(null));
    }
    const f = A.findIndex((z) => z != null),
      m0 = marks.length ? B.findIndex((b) => b.end >= marks[0]) : f,
      cut = Math.max(0, (f < 0 ? m0 : Math.min(f, m0 < 0 ? f : m0)) - 1);
    B = B.slice(cut);
    const cur = Object.fromEntries(P.map((x, i) => [x, Z[i].slice(cut)]));
    A = cur[k];
    chart(el, {
      buckets: B,
      cur,
      metrics: P,
      h: H,
      updates: mk.u,
      notes: mk.n.map((n) => ({ id: n.note_id, date: n.date, title: n.title })),
      onNote: (n) => open(`note:${n.id}`),
    });
    const svg = el.firstChild,
      ln = svg.querySelector('path[stroke-width="2"]'),
      g = svg.querySelector("linearGradient");
    if (P.length < 2 && ln && g && !M[k].flip && A.includes(null))
      ln.insertAdjacentHTML(
        "beforebegin",
        ln
          .getAttribute("d")
          .split("M")
          .filter((z) => z.includes("L"))
          .map((z) => {
            const p = z.split("L");
            return `<path d="M${z}L${p[p.length - 1].split(" ")[0]} ${H - 28}L${p[0].split(" ")[0]} ${H - 28}Z" fill="url(#${g.id})"/>`;
          })
          .join(""),
      );
    const seen = [];
    let ui = 0;
    svg.querySelectorAll("g[data-tip]").forEach((z) => {
      const x = +z.querySelector("circle").getAttribute("cx");
      let lv = 0;
      while (seen.some((q) => q[1] === lv && Math.abs(q[0] - x) < 23)) lv++;
      seen.push([x, lv]);
      if (lv) z.setAttribute("transform", `translate(0 ${-24 * lv})`);
      z.setAttribute("role", "button");
      z.setAttribute("tabindex", "0");
      z.setAttribute("aria-label", z.dataset.tip.replace("|", ", "));
      if (z.dataset.note && mk.n.some((n) => String(n.note_id) === z.dataset.note && task(n))) tick(z);
      if (!z.dataset.note) {
        const u = mk.u[ui++];
        z.onclick = () => open(`update:${u.external_id}`);
      }
      z.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          z.dispatchEvent(new MouseEvent("click", { bubbles: true }));
        }
      };
    });
    const mi = (i, n, one) =>
      n ? `<span class="m">${ico(i)}${num(n)} ${one}${n === 1 ? "" : "s"}</span>` : "";
    $("lg").innerHTML =
      P.map((x) => `<span style="--c:${M[x].c}"><i></i>${M[x].l}</span>`).join("") +
      mi("note", mk.n.filter((n) => !task(n)).length, "note") +
      mi("check", mk.n.filter(task).length, "finished task") +
      mi("refresh", mk.u.length, "Google update");
    tools($("cc"), "Updates and effects", () =>
      save(
        `${site}-notes-chart.csv`,
        [["date", ...P, "marks"]].concat(
          B.map((b, i) => [
            b.start,
            ...P.map((x) => cur[x][i]),
            mk.n
              .filter((n) => n.date >= b.start && n.date <= b.end)
              .map((n) => n.title)
              .concat(mk.u.filter((u) => u.start >= b.start && u.start <= b.end).map((u) => u.name))
              .join("; "),
          ]),
        ),
      ),
    );
  }

  const IC = {
      note: ["note", "Note"],
      update: ["refresh", "Google update"],
      change: ["page", "Page change"],
    },
    task = (i) => i.type === "note" && i.description.startsWith(FIX.TAG),
    key = (i) => FIX.taskOf(i).key,
    desc = (i) => (!task(i) ? i.description : /^https?:/.test(key(i)) ? `Page: ${home(path(key(i)))}` : `Query: ${key(i)}`),
    linked = (i) => i.kind === "links",
    icon = (i) => ico(task(i) ? "check" : linked(i) ? "link" : IC[i.type][0]),
    kind = (i) =>
      i.type === "update"
        ? { core: "Core update", spam: "Spam update" }[i.kind] || "Google update"
        : i.type === "change"
          ? i.subtitle.replace(/ · /g, ", ")
          : task(i)
            ? "Finished task"
            : "Note";
  const yr = (d) => day(d, d.slice(0, 4) !== meta.today.slice(0, 4)),
    span = (i) =>
      !i.end_date
        ? yr(i.date)
        : `${i.date.slice(0, 7) === i.end_date.slice(0, 7) ? +i.date.slice(8) : yr(i.date)} to ${yr(i.end_date)}`,
    home = (s) => (s === "/" ? "Home page" : s),
    title = (i) => home(i.title.replace(/\s*[\u2013\u2014]\s*/g, ", "));
  const wait = (t) =>
    !t
      ? ""
      : t.state === "waiting"
        ? `${num(t.wait_days) + (t.wait_days === 1 ? " day" : " days")} to go`
        : t.state === "no_data"
          ? "No data yet"
          : "";
  const val = (t, w) => {
      const o = t && t[`${w}_totals`];
      return o && t.state !== "no_data" ? M[t.metric].f(o[t.metric]) : "-";
    },
    diff = (t, k) => {
      const h =
        t && t.state === "complete"
          ? delta(t.after_totals[k || t.metric], t.before_totals[k || t.metric], k || t.metric)
          : "";
      return />[^<]+</.test(h) ? h : "";
    };
  const both = (t, k, first) => {
    const x = K.effects.around(t),
      a = x ? x.a : t && t.state !== "no_data" && t.before_totals;
    return x
      ? `<span>${M[k].s(a[k])} to ${M[k].s(x.b[k])}</span>${delta(x.b[k], a[k], k) || '<span class="muted">0</span>'}`
      : a
        ? `<span>${M[k].s(a[k])}</span>${first ? `<span class="muted">${wait(t)}</span>` : ""}`
        : `<span class="muted">${(first && wait(t)) || "-"}</span>`;
  };
  const early = (t) => (t && t.so_far ? `, ${K.effects.first(t.so_far.days)}` : "");
  const cells = (t) => (t && t.series ? t.series.values.filter((z, i, a) => a.slice(i).some((q) => q != null)) : []);
  async function list(more) {
    const me = ++seq,
      el = $("tm"),
      bd = el.querySelector(".bd");
    if (!T) bd.innerHTML = skel(8);
    else bd.classList.add("old");
    let r;
    try {
      r = await get("timeline/", state({ per: 50, page: more ? T.page + 1 : 1 }));
    } catch (e) {
      bd.classList.remove("old");
      bd.innerHTML = empty(esc(e.message));
      return;
    }
    if (me !== seq) return;
    bd.classList.remove("old");
    T = Object.assign(r, { rows: more ? T.rows.concat(items(r)) : items(r) });
    const c = r.counts,
      P = meta.sources.find((s) => s.id === src()).metrics,
      multi = P.length > 1,
      k = metric() || r.metric,
      on = v("kind", "all");
    seg(
      $("kd"),
      [
        ["all", "All", c.all],
        ["notes", "Notes", c.notes],
        ["updates", "Google updates", c.updates],
        ["changes", "Page changes", c.changes],
        ["links", "Internal links", c.links],
      ].map(([a, l, n]) => [a, `${l} <span class="n">${num(n)}</span>`]),
      on,
      (z) => set({ kind: z === "all" ? null : z }),
    );
    bd.innerHTML = T.rows.length
      ? `<table class="tb"><thead><tr><th scope="col">What</th>${multi ? `<th scope="col" class="l hs">Date</th>${P.map((x, n) => `<th scope="col"${n ? ' class="hs"' : ""}>${M[x].l}</th>`).join("")}` : `<th scope="col" class="l md">Applies to</th><th scope="col" class="l hs">Date</th><th scope="col" class="hs">${M[k].l} before</th><th scope="col" class="hs">${M[k].l} after</th><th scope="col">Change</th><th scope="col" class="md"><span class="sr">Chart</span></th>`}</tr></thead><tbody>${T.rows.map((i, n) => `<tr data-i="${n}"><td class="w"><button class="ev">${icon(i)}<span><b class="t">${esc(title(i))}</b><span class="muted t"><span class="ph">${esc(span(i))}, </span>${linked(i) ? esc(i.description) : `${esc(kind(i))}${i.type === "update" ? "" : `, ${esc(home(i.scope.label))}`}`}${early(i.test)}</span></span></button></td>${multi ? `<td class="l hs">${esc(span(i))}</td>${P.map((x, n) => `<td class="two${n ? " hs" : ""}">${both(i.test, x, !n)}</td>`).join("")}</tr>` : `<td class='l md ap'>${esc(home(i.scope.label))}</td><td class="l hs">${esc(span(i))}</td><td class="hs">${val(i.test, "before")}</td><td class="hs">${val(i.test, "after")}</td><td>${diff(i.test) || `<span class="muted">${wait(i.test) || "-"}</span>`}</td><td class="md sk1">${spark(cells(i.test), 130, 34, i.type === "note" ? "var(--p)" : "var(--faint)")}</td></tr>`}`).join("")}</tbody></table>`
      : empty(
          v("q") || qs.getAll("f").length
            ? "<b>No matches</b>Try other words or a wider filter."
            : on === "notes"
              ? "<b>No notes in these dates</b>Add one when you change something."
              : on === "links"
                ? "<b>No page gained or lost internal links in these dates</b>Pick longer dates to look further back."
                : on === "changes"
                  ? "<b>No page changes in these dates</b>Pick longer dates to look further back."
                  : "<b>Nothing in these dates</b>Pick longer dates to look further back.",
          on === "notes" && !v("q") ? '<button class="lk" id="en" style="margin:0">Add note</button>' : "",
        );
    if ($("en")) $("en").onclick = () => noteBox();
    bd.querySelectorAll("tbody tr").forEach((t) => (t.onclick = () => open(T.rows[t.dataset.i].id)));
    el.querySelector(".ct").textContent = T.rows.length ? `${num(T.rows.length)} of ${num(r.total)}` : "";
    $("mo").hidden = r.page >= r.pages;
    $("mo").onclick = () => list(1);
    tools(
      el,
      "Timeline",
      T.rows.length
        ? () =>
            save(
              `${site}-timeline.csv`,
              [
                [
                  "date",
                  "end",
                  "type",
                  "title",
                  "details",
                  "applies to",
                  ...P.flatMap((x) => [`${x} before`, `${x} after`]),
                  ...LN.map((x) => `links ${x}`),
                ],
              ].concat(
                T.rows.map((i) => [
                  i.date,
                  i.end_date,
                  task(i) ? "Finished task" : linked(i) ? "Internal links" : IC[i.type][1],
                  i.title,
                  desc(i),
                  i.scope.label,
                  ...P.flatMap((x) =>
                    ["before", "after"].map((w) => i.test && i.test[`${w}_totals`] && i.test[`${w}_totals`][x]),
                  ),
                  ...LN.map((x) => i.change && i.change.links && i.change.links[x]),
                ]),
              ),
            )
        : null,
    );
  }

  // pages that started or stopped linking
  async function linking(el, c) {
    let r;
    try {
      r = await sapi(`competitors/changes/${+c.id}/`, {}, NO);
    } catch (e) {
      el.innerHTML = "";
      return;
    }
    const rows = (nm, t) => ((r.fields.find((f) => f.name === nm) || {}).rows || []).filter((x) => !t || x.t === t),
      field = (nm) => r.fields.find((f) => f.name === nm) || {},
      n = r.pages > 1 ? field("inbound") : { minus: r.links.lost, plus: r.links.gained },
      part = (h, a, all) => {
        if (!a.length) return "";
        const li = (x) => {
          const at = x.text.lastIndexOf(" -> ");
          return `<li><span>${esc(home(path(x.text.slice(at + 4))))}</span><small class="muted">${esc(x.text.slice(0, at))}</small></li>`;
        };
        return `<div class="sh"><h4>${h}</h4></div><ul class="ul on">${a.slice(0, 8).map(li).join("")}</ul>${
          a.length > 8 ? `<details class="ml"><summary>Show ${num(a.length - 8)} more</summary><ul class="ul on">${a.slice(8).map(li).join("")}</ul></details>` : ""
        }${all > a.length ? `<p class="ds muted">${num(all - a.length)} more are not listed</p>` : ""}`;
      },
      on = (k) => `on ${num(k)} ${k === 1 ? "page" : "pages"}`;
    el.innerHTML =
      part("Linked pages", rows("linked"), r.pages) +
      part(`Lost ${on(n.minus)}`, rows("inbound", "del"), n.minus) +
      part(`Gained ${on(n.plus)}`, rows("inbound", "add"), n.plus);
  }

  const tick = (g) => {
    const v = g.querySelector("svg");
    v.innerHTML = window.ICONS.check.replace("<svg", '<svg width="13" height="13"');
  };
  const see = (t) => {
    const q = (t.dashboard_url || "").split("?")[1];
    return go(SR[src()][3] + (q ? `?${q}` : ""));
  };
  async function open(id) {
    let i = ((T && T.rows) || []).concat(mk.n).find((z) => z.id === id);
    const d = drawer(i ? title(i) : "Loading", skel(7)),
      box = d.querySelector(".db"),
      me = (d._u = id + Date.now());
    let t;
    try {
      if (!i)
        i = items(await get("timeline/", state({ q: null, per: 200, kind: `${id.split(":")[0]}s` }))).find(
          (z) => z.id === id,
        );
      if (!i && /^note:\d+$/.test(id)) {
        const r = await sapi(`notes/${id.slice(5)}/test/`, { src: src(), m: metric() }, NO),
          n = r.item;
        i = {
          id,
          type: "note",
          note_id: n.id,
          title: n.title,
          description: n.description,
          date: n.date,
          end_date: n.end_date,
          scope: { kind: n.scope, label: n.scope_label, pages: n.pages, group: n.group && { id: n.group } },
          test: r.test,
        };
      }
      if (!i) throw new Error("Not found");
      t = i.test;
      if (i.type === "note" && !t) t = (await sapi(`notes/${i.note_id}/test/`, { src: src(), m: metric() }, NO)).test;
    } catch (e) {
      d.querySelector("h3").textContent = i ? title(i) : "Note";
      box.innerHTML = empty(esc(e.message));
      return;
    }
    if (d._u !== me) return;
    d.querySelector("h3").textContent = title(i);
    const ks = meta.sources.find((s) => s.id === src()).metrics,
      sc = i.scope,
      c = i.change,
      // the title already says it
      pg = (linked(i) ? [] : c ? c.urls : sc.pages || []).filter((u) => path(u) !== (task(i) ? path(key(i)) : i.title)),
      tot = c ? c.pages : pg.length,
      w = (p) => `${day(p.start, p.start.slice(0, 4) !== p.end.slice(0, 4))} to ${day(p.end)}`;
    const ok = t && t.before_totals && t.state !== "no_data",
      x = K.effects.around(t),
      msg = !t
        ? ""
        : t.state === "waiting"
          ? `${x ? `The ${K.effects.first(x.days)} so far. ` : ""}${num(t.wait_days)} more ${t.wait_days === 1 ? "day" : "days"} of data needed for ${x ? `all ${t.window} days` : "the after numbers"}`
          : t.state === "no_data"
            ? esc(t.message.replace(/\.$/, ""))
            : "",
      // two answers over other days
      span2 = ok
        ? `This compares ${num(x ? x.days : t.window)} days before with ${num(x ? x.days : t.window)} days after.${i.type === "note" || (c && c.own_site) ? " Results by month compares the 28 days before with each 28 days after, so it can give another answer." : ""}`
        : "";
    box.innerHTML = `<div class="mt"><span class="lb${i.type === "note" ? " p" : ""}">${esc(kind(i))}</span><span>${esc(span(i))}${i.type === "update" && !i.end_date ? ", still rolling out" : ""}</span><span>${esc(home(sc.label))}</span></div>${desc(i) ? `<p class="ds">${esc(desc(i))}</p>` : ""}${c && (c.words || c.status) ? `<p class="ds">${c.words ? `${(c.words > 0 ? "+" : "-") + num(Math.abs(c.words))} words` : esc(c.status) + (c.redirect_to ? ` → ${esc(path(c.redirect_to))}` : "")}</p>` : ""}${
      pg.length
        ? `<ul class="ul">${pg
            .slice(0, 8)
            .map((u) => `<li>${esc(home(path(u)))}</li>`)
            .join(
              "",
            )}${tot > Math.min(8, pg.length) ? `<li class="muted">and ${num(tot - Math.min(8, pg.length))} more</li>` : ""}</ul>`
        : ""
    }${
      ok
        ? K.table(
            [[""], [`Before<small>${w((x || t).before)}</small>`], [`After<small>${w((x || t).after)}</small>`], ["Change"]],
            ks.map((k) => [
              M[k].l,
              M[k].f((x ? x.a : t.before_totals)[k]),
              x ? M[k].f(x.b[k]) : "-",
              (x && x.early ? delta(x.b[k], x.a[k], k) : diff(t, k)) || "-",
            ]),
          )
        : ""
    }${linked(i) ? '<div id="ln"></div>' : ""}${span2 ? `<p class="ds muted">${span2}</p>` : ""}${msg ? `<p class="ds muted">${msg}</p>` : ""}${t && t.series && cells(t).some((z) => z != null) ? '<div class="plot" id="dp" style="margin-top:16px"></div>' : ""}<div class="ac">${task(i) ? `<a class="pill" href="${go(`opportunities/?view=done&open=${i.note_id}`)}">${ico("idea")}Result in Opportunities</a>` : ""}${i.type === "note" ? `<button class="pill" id="ne">${ico("edit")}Edit</button><button class="pill" id="nx">${ico("trash")}Delete</button>` : ""}${i.type === "note" || (c && c.own_site) ? `<button class="pill" id="nr">${ico("calendar")}Results by month</button>` : ""}${t && t.dashboard_url ? `<a class="pill" href="${esc(see(t))}">${ico("analytics")}See the full chart</a>` : ""}${i.type === "update" && i.url ? `<a class="pill" href="${esc(i.url)}" target="_blank" rel="noopener">${ico("external")}Google's page</a>` : ""}${c ? `<a class="pill" href="${go(`competitors/?change=${+c.id}`)}">${ico("competitors")}See what changed</a>${K.boot.role === "viewer" ? "" : `<button class="pill" id="mt0">${ico("users")}New task</button>`}` : ""}</div>`;
    if (linked(i)) linking($("ln"), c);
    if ($("mt0"))
      $("mt0").onclick = () => {
        d.close();
        K.task.box({ site, title: `Look at the change on ${c.urls.length ? home(path(c.urls[0])) : title(i)}`.slice(0, 200), about: `${title(i)}, ${kind(i)}`, from: { change: +c.id } });
      };
    if ($("dp")) {
      const S = t.series,
        a = cells(t);
      let n = a.length;
      while (n <= S.end_index) a[n++] = null;
      chart($("dp"), {
        buckets: a.map((_, z) => ({ start: plus(S.start, z), end: plus(S.start, z) })),
        cur: { [t.metric]: a.map((z) => (z === undefined ? null : z)) },
        metrics: [t.metric],
        h: 210,
        updates: i.type === "update" ? [{ name: title(i), start: i.date, end: i.end_date || i.date }] : [],
        notes: i.type === "note" ? [{ title: title(i), date: i.date, id: i.note_id }] : [],
      });
      if (task(i) && $("dp").querySelector("g[data-note]")) tick($("dp").querySelector("g[data-note]"));
    }
    if ($("nr")) $("nr").onclick = () => story(i.id);
    if ($("ne"))
      $("ne").onclick = () => {
        d.close();
        noteBox(i);
      };
    if ($("nx"))
      $("nx").onclick = (e) => {
        const b = e.currentTarget;
        if (!b.dataset.sure) {
          b.dataset.sure = 1;
          b.innerHTML = `${ico("trash")}Confirm delete`;
          b.setAttribute("aria-pressed", "true");
          return;
        }
        sapi(`notes/${i.note_id}/`, {}, { method: "DELETE", state: false }).then(() => {
          d.close();
          toast("Deleted");
          all();
        }, bad);
      };
  }

  const PARTS = [
      ["before", "Before"],
      ["m1", "Month 1"],
      ["m2", "Month 2"],
      ["m3", "Month 3"],
    ],
    SAY = {
      better: "Better",
      worse: "Worse",
      not_sure: "Not sure",
      no_clear_change: "No clear change",
      too_early: "Too early to say",
      too_little_data: "Too little traffic to say",
    },
    SURE = { high: "High confidence", medium: "Medium confidence", low: "Low confidence" },
    LEVEL = { critical: "Critical", important: "Important", minor: "Minor" };
  // holes before or in month 1
  const hole = (r) => r.verdict.label === "too_little_data" && r.periods.slice(0, 2).some((q) => q.missing > 3),
    said = (r) => {
      const l = r.verdict.label;
      return r.state === "no_data"
        ? "No data yet"
        : r.uncounted_from || hole(r)
        ? "Not enough data"
        : l === "too_little_data" && r.new_page
          ? "New page"
          : SAY[l];
    },
    badge = (r) => {
      const l = r.verdict.label,
        clear = l === "better" || l === "worse";
      return `<span class="vd ${clear ? l : `soft${l === "not_sure" ? " ns" : ""}`}${r.verdict.confidence === "low" ? " lo" : ""}">${
        clear ? ico(l === "better" ? "trendUp" : "trendDown") : ""
      }${said(r)}</span>`;
    },
    flat = (k) => M[k].k !== "pct",
    // unfinished months at their daily pace
    pace = (q, k) => (!q || !q.days || q[k] == null ? null : flat(k) || q.complete ? q[k] : (q[k] / q.days) * 28),
    against = (q, b, k) => (b && b.complete && pace(q, k) != null ? delta(pace(q, k), b[k], k) : ""),
    inside = (q) => `${q.days} of 28 days`,
    none = (q) => (q.missing ? "No data" : "Not started"),
    whens = (q) => `${day(q.start, q.start.slice(0, 4) !== q.end.slice(0, 4))} to ${day(q.end)}`,
    cell = (q, b, k) => {
      if (!q || !q.days) return '<span class="muted">-</span>';
      const more = q === b ? "" : against(q, b, k);
      return q.complete
        ? `<span>${M[k].s(q[k])}</span>${more}`
        : `<span${more ? ` data-tip="${esc(`At this pace: ${M[k].f(pace(q, k))}, ${more.replace(/<[^>]+>/g, "")}`)}"` : ""}>${M[k].s(q[k])}</span><span class="muted">${q.days}<span class="hs"> of 28</span> days</span>`;
    },
    left = (r) => `${num(r.wait_days)} ${r.wait_days === 1 ? "day" : "days"} to go`,
    under = (r, k) => {
      const c = r.verdict.confidence,
        b = r.periods[0],
        last = r.periods.filter((q) => q.key !== "before" && q.complete).pop(),
        d = last && !r.uncounted_from ? against(last, b, k) : "";
      return r.state === "waiting"
        ? r.uncounted_from || hole(r)
          ? ""
          : `<span class="muted">${left(r)}</span>`
        : c
          ? `<span class="muted">${SURE[c]}</span>`
          : d
            ? `<span class="muted cn">${last.label} ${d}</span>`
            : "";
    },
    what = (i) => (i.change && i.change.kind_label) || (task(i) ? "Finished task" : "Note");
  const HEAD = { date: "Date", page: "What", verdict: "Result", links: "Broken links" },
    // the result never follows the metric
    judged = (k, main) => (k === main ? HEAD.verdict : `${HEAD.verdict} for ${M[main].l.toLowerCase()}`);
  async function results(more) {
    const me = ++seq,
      el = $("rm"),
      bd = el.querySelector(".bd"),
      kind = ["changes", "links", "notes"].includes(v("kind")) ? v("kind") : "all",
      ask = {
        src: src(),
        sort: v("sort", "date"),
        dir: v("dir", "desc"),
        q: v("q"),
        kind,
        m: metric(),
      };
    if (!R) bd.innerHTML = skel(8);
    else bd.classList.add("old");
    seg(
      $("rk"),
      [
        ["all", "All"],
        ["changes", "Page changes"],
        ["links", "Internal links"],
        ["notes", "Notes"],
      ],
      kind,
      (z) => set({ kind: z === "all" ? null : z }),
    );
    let r;
    try {
      r = await get("results/", { ...ask, per: 50, page: more ? R.page + 1 : 1 });
    } catch (e) {
      if (me !== seq) return;
      bd.classList.remove("old");
      R = null;
      bd.innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="ra">Try again</button>');
      $("ra").onclick = () => results();
      return;
    }
    if (me !== seq) return;
    bd.classList.remove("old");
    R = Object.assign(r, { rows: more ? R.rows.concat(r.rows) : r.rows });
    const k = r.metric,
      broken = R.rows.some((x) => x.item.change && x.item.change.broken_links),
      th = (key, l, cls) =>
        `<th scope="col" class="${cls || ""}"${r.sort === key ? ` aria-sort="${r.desc ? "descending" : "ascending"}"` : ""}><button type="button" data-k="${key}" aria-pressed="${r.sort === key}">${l}${r.sort === key ? (r.desc ? " ↓" : " ↑") : ""}</button></th>`;
    bd.innerHTML = R.rows.length
      ? `<table class="tb"><thead><tr>${th("page", HEAD.page)}${th("date", HEAD.date, "l md")}${PARTS.map(([a, l]) => th(a, l, "hs")).join("")}${th("verdict", judged(k, r.judged))}${broken ? th("links", HEAD.links, "md bk") : ""}</tr></thead><tbody>${R.rows
          .map((x, n) => {
            const i = x.item,
              c = i.change,
              by = Object.fromEntries(x.periods.map((q) => [q.key, q]));
            return `<tr data-i="${n}"><td class="w"><button class="ev" title="${esc(i.title)}">${icon(i)}<span><b class="t">${/^\/./.test(i.title) ? K.mid(i.title) : esc(title(i))}</b><span class="muted t"><span class="nd">${esc(yr(i.date))}, </span>${esc(linked(i) ? i.description : what(i))}${c && c.broken_links ? `<span class="nd">, ${num(c.broken_links)} broken ${c.broken_links === 1 ? "link" : "links"}</span>` : ""}${c && c.severity === "critical" ? '<span class="lb">Critical</span>' : ""}</span></span></button></td><td class="l md">${esc(yr(i.date))}</td>${PARTS.map(([a]) => `<td class="two hs">${cell(by[a], by.before, k)}</td>`).join("")}<td class="two">${badge(x)}${under(x, k)}</td>${broken ? `<td class="md bk">${c && c.broken_links ? `<a class="lk" href="${go(`links/?change=${+c.id}`)}">${num(c.broken_links)}</a>` : ""}</td>` : ""}</tr>`;
          })
          .join("")}</tbody></table>`
      : empty(
          v("q") ? "<b>No matches</b>Try other words." : `<b>${kind === "notes" ? "No notes yet" : kind === "changes" ? "No page changes seen yet" : kind === "links" ? "No page gained or lost internal links yet" : "No page changes or notes yet"}</b>${kind === "links" ? "Each check of your own site is compared with the one before." : "Add a note when you change something."}`,
          v("q") || kind === "links" ? "" : '<button class="lk" id="re" type="button" style="margin:0">Add note</button>',
        );
    if ($("re")) $("re").onclick = () => noteBox();
    bd.querySelectorAll("th button").forEach(
      (b) =>
        (b.onclick = () => {
          const z = b.dataset.k,
            up = z === "page" || z === "verdict",
            dir = z === r.sort ? (r.desc ? "asc" : "desc") : up ? "asc" : "desc";
          set({ sort: z === "date" && dir === "desc" ? null : z, dir: dir === "desc" ? null : dir });
        }),
    );
    bd.querySelectorAll("tbody tr").forEach(
      (t) => (t.onclick = (e) => e.target.closest("a") || story(R.rows[t.dataset.i].item.id)),
    );
    el.querySelector(".ct").textContent = R.rows.length
      ? `${num(R.rows.length)} of ${num(r.total)}${r.capped ? ", newest only when sorted this way" : ""}`
      : "";
    $("rn").hidden = r.page >= r.pages;
    $("rn").onclick = () => results(1);
    tools(el, "Results by month", R.rows.length ? () => sheet(ask, r.metrics) : null);
  }
  async function sheet(ask, ms) {
    const all = [];
    try {
      for (let p = 1, n = 1; p <= n; p++) {
        const r = await get("results/", { ...ask, per: 200, page: p });
        all.push(...r.rows);
        n = r.pages;
      }
    } catch (e) {
      return bad(e);
    }
    save(
      `${site}-results-by-month.csv`,
      [
        [
          "date",
          "what",
          "kind",
          "applies to",
          "severity",
          "broken links",
          "result",
          "confidence",
          "change %",
          "typical unchanged page %",
          "months start",
          ...PARTS.flatMap(([, l]) => ["days", ...ms].map((k) => `${l.toLowerCase()} ${k}`)),
          "why",
        ],
      ].concat(
        all.map((r) => [
          r.item.date,
          r.item.title,
          what(r.item),
          r.item.scope.label,
          r.item.change && r.item.change.severity,
          r.item.change && r.item.change.broken_links,
          said(r),
          r.verdict.confidence,
          r.verdict.change_pct,
          r.verdict.expected_pct,
          r.start,
          ...PARTS.flatMap(([a]) => {
            const q = r.periods.find((z) => z.key === a) || {};
            return ["days", ...ms].map((k) => q[k]);
          }),
          r.verdict.reasons.join(" "),
        ]),
      ),
    );
  }

  // this year beside last year
  function bars(el, r, k) {
    const P = r.periods,
      Y = r.last_year,
      W = el.clientWidth - parseFloat(getComputedStyle(el).paddingLeft) * 2,
      H = 218,
      T = 40,
      B = 40,
      S = W / 4,
      w = Y ? Math.min(30, S / 3) : Math.min(44, S / 2.4),
      base = H - B,
      line = M[k].flip,
      vals = P.concat(Y || [])
        .map((q) => pace(q, k))
        .filter((z) => z != null),
      hi = Math.max(...vals, line ? 1.5 : 0) || 1,
      lo = line ? Math.max(0, Math.min(...vals, hi) - (hi - Math.min(...vals, hi)) * 0.6 - 0.5) : 0,
      top = line ? hi + 0.5 : hi,
      y = (z) => (line ? T + ((z - lo) / (top - lo)) * (base - T) : base - (z / top) * (base - T)),
      mid = (i) => S * i + S / 2,
      box = (x, z, c, more) => {
        const h = base - y(z),
          a = Math.min(4, h, w / 2);
        return h < 0.5
          ? `<rect x="${x}" y="${base - 2}" width="${w}" height="2" fill="var(--track)"/>`
          : `<path d="M${x} ${base}v${-(h - a)}q0 ${-a} ${a} ${-a}h${w - 2 * a}q${a} 0 ${a} ${a}v${h - a}z" fill="${c}"${more || ""}/>`;
      },
      trace = (a) =>
        a
          .map((q, i) => [pace(q, k), i])
          .filter(([z]) => z != null)
          .map(([z, i], n) => `${n ? "L" : "M"}${mid(i)} ${y(z)}`)
          .join("");
    let g = `<line x1="0" x2="${W}" y1="${base}" y2="${base}" stroke="var(--line)"/><line x1="${S}" x2="${S}" y1="14" y2="${base}" stroke="var(--faint)" stroke-dasharray="2 3"/><text x="${S + 7}" y="12" fill="var(--muted)">${r.recrawl ? "Google read it" : r.item.type === "note" ? "Note" : "Seen"} ${day(r.start)}</text>`;
    if (line) {
      if (Y) g += `<path d="${trace(Y)}" fill="none" stroke="var(--p300)" stroke-width="2" stroke-dasharray="4 4"/>`;
      g += `<path d="${trace(P)}" fill="none" stroke="var(--p)" stroke-width="2"/>`;
    }
    P.forEach((q, i) => {
      const z = pace(q, k),
        o = Y && Y[i],
        p = o ? pace(o, k) : null,
        x = Y ? mid(i) + 1 : mid(i) - w / 2,
        tip = [
          `${q.label}, ${whens(q)}`,
          q.days ? `${M[k].f(q[k])}${q.complete ? "" : ` in ${inside(q)}`}` : none(q),
          ...(q.missing ? [`${num(q.missing)} ${q.missing === 1 ? "day has" : "days have"} no data`] : []),
          ...(q.days && !q.complete && !flat(k) ? [`At this pace ${M[k].f(z)}`] : []),
          ...(p != null ? [`Same weeks last year ${M[k].f(o[k])}`] : []),
        ].join("|");
      let m = "";
      if (line) {
        if (p != null) m += `<circle cx="${mid(i)}" cy="${y(p)}" r="4" fill="var(--p300)" stroke="#fff" stroke-width="2"/>`;
        if (z != null) m += `<circle cx="${mid(i)}" cy="${y(z)}" r="5" fill="var(--p)" stroke="#fff" stroke-width="2"/>`;
      } else {
        if (p != null) m += box(mid(i) - w - 1, p, "var(--p300)");
        if (z != null) {
          if (!q.complete && !flat(k))
            m += box(x, z, "#fff", ' stroke="var(--p400)" stroke-dasharray="3 3"') + box(x, q[k], "var(--p)");
          else m += box(x, z, "var(--p)");
        }
      }
      // unfinished: label on the solid part
      if (z != null)
        m += `<text x="${line ? mid(i) : x + w / 2}" y="${y(line || flat(k) ? z : q[k]) - (line ? 12 : 7)}" text-anchor="middle" fill="var(--ink)" font-weight="600">${M[k].s(q[k])}</text>`;
      g += `<g data-tip="${esc(tip)}"><rect x="${S * i}" y="0" width="${S}" height="${H}" fill="transparent"/>${m}<text x="${mid(i)}" y="${base + 17}" text-anchor="middle" fill="var(--ink-2)">${q.label}</text><text x="${mid(i)}" y="${base + 33}" text-anchor="middle" fill="var(--muted)">${q.complete ? "" : q.days ? inside(q) : none(q).toLowerCase()}</text></g>`;
    });
    el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="${M[k].l} before and in each month after">${g}</svg>`;
  }
  async function story(id) {
    const [kind, pk] = id.split(":"),
      had = R && R.rows.find((x) => x.item.id === id),
      d = drawer(had ? title(had.item) : "Loading", `<div class="vb"><div>${skel(1)}</div></div>${skel(7)}`),
      box = d.querySelector(".db"),
      me = (d._u = id + Date.now());
    let r;
    try {
      r = await get("impact/", { [kind]: pk, src: src() });
    } catch (e) {
      if (d._u !== me) return;
      d.querySelector("h3").textContent = "Results by month";
      box.innerHTML = empty(esc(e.message), e.status === 404 ? "" : '<button class="pill" type="button" id="sa">Try again</button>');
      if ($("sa")) $("sa").onclick = () => story(id);
      return;
    }
    if (d._u !== me) return;
    const i = r.item,
      c = i.change,
      P = r.periods,
      b = P[0],
      Y = r.last_year,
      ks = META[src()].filter((k) => P.length && P.some((q) => q[k] != null)),
      urls = (linked(i) ? [] : c ? c.urls : i.scope.pages || []).filter((u) => path(u) !== i.title),
      tot = c ? c.pages : urls.length,
      u = r.overlaps.updates,
      also = r.overlaps.changes,
      n = r.controls,
      last = P.find((q) => q.key === r.queries_period),
      signed = (x) => (x == null ? "-" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(x).toFixed(Math.abs(x) < 10 ? 1 : 0)}%`);
    let k = ks.includes(metric()) ? metric() : ks[0];
    d.querySelector("h3").textContent = title(i);
    const facts = [
      [c ? "Change seen" : "Date of the note", esc(span(i))],
      r.state === "no_data" && !P.length
        ? null
        : i.scope.kind === "site"
          ? ["Months start", `${yr(r.start)}, the whole site has no single reading day`]
          : i.type === "note" && (i.scope.kind === "group" || i.scope.pages.length > 50)
            ? ["Months start", `${yr(r.start)}, the date of the note`]
            : linked(i)
              ? ["Months start", `${yr(r.start)}, when the links changed`]
            : [
              "Google read it again",
              r.recrawl
                ? `${yr(r.recrawl)}, months start here`
                : r.read_by
                  ? `Between ${day(r.read_from)} and ${yr(r.read_by)}. The exact day is not known, so months start on ${day(r.start)}`
                  : `Not known yet, so months start on ${day(r.start)}`,
            ],
      n && ["Unchanged pages", `${num(n.pages)} ${n.pages === 1 ? "page" : "pages"}, ${M[r.metric].l.toLowerCase()} of ${n.groups ? "similar groups" : "a typical one"} ${signed(n.change_pct)} in the same weeks`],
      src() === "bing" && P.length && ["Bing", "Counts by week, so a month can shift by up to 6 days"],
      P.length && [
        "Google updates",
        u.length
          ? u.map((x) => `<span>${esc(x.name)}, ${day(x.start)}${x.end ? ` to ${day(x.end)}` : ", still rolling out"}</span>`).join("")
          : "None in these weeks",
      ],
      P.length && [
        "Other changes",
        also.length
          ? also
              .slice(0, 8)
              .map(
                (x) =>
                  `<span><button class="lk" type="button" data-o="${esc(x.id)}">${esc(day(x.date))}, ${esc(x.summary && x.type === "change" ? x.summary : x.title)}</button>${x.site_wide ? ' <span class="muted">many pages</span>' : ""}</span>`,
              )
              .join("") + (also.length > 8 ? `<span class="muted">and ${num(also.length - 8)} more</span>` : "")
          : `None on ${tot > 1 || i.scope.kind !== "pages" ? "these pages" : "this page"} in these weeks`,
      ],
    ].filter(Boolean);
    const asked = (rows, t, no) =>
      `<div class="sh"><h4>${t}</h4></div>${
        rows.length
          ? K.table(
              [["Query"], ["Before"], [last ? last.label : "After"]],
              rows.map((q) => [
                `<span title="${esc(q.query)}">${esc(q.query)}</span>`,
                q.before ? num(q.before.clicks) : "-",
                q.after ? num(q.after.clicks) : "-",
              ]),
            ).replace('"tb"', '"tb qt"')
          : `<p class="ds muted">${no}</p>`
      }`;
    box.innerHTML = `<div class="mt"><span class="lb${i.type === "note" ? " p" : ""}">${esc(what(i))}</span>${c ? `<span class="lb">${LEVEL[c.severity]}</span>` : ""}<span>${esc(span(i))}</span><span>${esc(home(i.scope.label))}</span></div>${desc(i) ? `<p class="ds">${esc(desc(i))}</p>` : ""}${c && (c.words || c.status) ? `<p class="ds muted">${[c.words && `${(c.words > 0 ? "+" : "−") + num(Math.abs(c.words))} ${Math.abs(c.words) === 1 ? "word" : "words"}`, c.status && `Status ${esc(c.status)}${c.redirect_to ? `, now goes to ${esc(path(c.redirect_to))}` : ""}`].filter(Boolean).join(", ")}</p>` : ""}${
      urls.length && !(c && c.is_file)
        ? `<ul class="ul">${urls
            .slice(0, 8)
            .map((z) => `<li>${esc(home(path(z)))}</li>`)
            .join("")}${tot > Math.min(8, urls.length) ? `<li class="muted">and ${num(tot - Math.min(8, urls.length))} more</li>` : ""}</ul>`
        : ""
    }${
      c || i.type === "note"
        ? `<div class="ac" style="padding-bottom:0">${c ? `<a class="pill" href="${go(`competitors/?change=${+c.id}`)}">${ico("page")}See what changed</a>` : `<button class="pill" type="button" id="se">${ico("edit")}Edit note</button>`}${c && c.broken_links ? `<a class="pill" href="${go(`links/?change=${+c.id}`)}">${ico("link")}${num(c.broken_links)} broken ${c.broken_links === 1 ? "link" : "links"}</a>` : ""}</div>`
        : ""
    }<div class="vb"><div>${badge(r)}${ks.length && metric() !== r.metric ? `<span class="muted">${judged(metric(), r.metric)}</span>` : ""}${r.verdict.confidence ? `<span class="muted">${SURE[r.verdict.confidence]}</span>` : ""}</div>${r.verdict.reasons.map((x) => `<p>${esc(x)}</p>`).join("")}</div>${
      ks.length
        ? `<div class="sh"><h4>Month by month</h4><div class="sc"><div id="sm" role="group" aria-label="Metric"></div></div></div><div class="plot mb" id="sb"></div><div class="lg" id="sl"></div><div id="st"></div>`
        : ""
    }${linked(i) ? '<div id="ln"></div>' : ""}<div class="sh"><h4>How it was measured</h4></div><dl class="fa">${facts.map(([a, z]) => `<dt>${a}</dt><dd>${z}</dd>`).join("")}</dl>${
      src() !== "google" || !P.length
        ? '<div style="height:24px"></div>'
        : !last
          ? '<div class="sh"><h4>Queries gained and lost</h4></div><p class="ds muted" style="padding-bottom:24px">Shown when month 1 is complete.</p>'
          : `${asked(r.queries.gained, "Queries with more clicks", "None")}${asked(r.queries.lost, "Queries with fewer clicks", "None")}<p class="ds muted" style="padding-bottom:24px">Clicks in the 28 days before and in ${last.label.toLowerCase()}. Google does not name rare queries, so these do not add up to the total. A dash means it was not seen.</p>`
    }`;
    const paint = () => {
      seg(
        $("sm"),
        ks.map((z) => [z, M[z].l]),
        k,
        (z) => {
          k = z;
          paint();
          $("sm").querySelector(`[data-k="${z}"]`).focus({ preventScroll: true });
        },
      );
      bars($("sb"), r, k);
      $("sl").innerHTML = `${Y ? '<span style="--c:var(--p)"><i></i>This year</span><span style="--c:var(--p300)"><i></i>Same weeks last year</span>' : ""}${M[k].flip ? '<span class="n">Higher up is a better position</span>' : ""}`;
      $("sl").hidden = !$("sl").innerHTML;
      $("st").innerHTML = K.table(
        [[""], ...P.map((q) => [`${q.label}<small>${day(q.start)} to ${day(q.end)}</small>`])],
        ks.flatMap((z) => [
          [M[z].l, ...P.map((q) => cell(q, b, z))],
          ...(Y && z === k ? [["Same weeks last year", ...Y.map((q) => cell(q, Y[0], k))]] : []),
          ...(r.moved && z === k ? [["Old address alone", ...r.moved.periods.map((q) => cell(q, r.moved.periods[0], k))]] : []),
        ]),
      )
        .replace('"tb"', '"tb mt4"')
        .replace(/<td class="">(?=<)/g, '<td class="two">');
      if (Y) $("st").querySelectorAll("tbody tr")[ks.indexOf(k) + 1].className = "ly";
    };
    if (ks.length) paint();
    if (linked(i)) linking($("ln"), c);
    box.querySelectorAll("[data-o]").forEach((x) => (x.onclick = () => story(x.dataset.o)));
    if ($("se"))
      $("se").onclick = () => {
        d.close();
        noteBox(i);
      };
  }

  function noteBox(i) {
    const today = meta ? meta.today : new Date().toLocaleDateString("sv-SE"),
      dt = (n, x, more) =>
        `<input class="in" type="date" name="${n}" min="2000-01-01" max="${today}" value="${x || ""}"${more || ""}>`,
      G = meta ? meta.groups : [],
      sc = i ? i.scope : { kind: "site", pages: [] };
    let mode = "one",
      scope = sc.kind;
    const row = (r) =>
      `<div class="nr">${dt("d", r[0] || today, ' aria-label="Date"')}<input class="in" name="t" maxlength="200" placeholder="What changed" aria-label="What changed" autocomplete="off" value="${esc(r[1])}"><button type="button" class="ib" aria-label="Remove row">${ico("close")}</button><input class="in" name="x" placeholder="Details" aria-label="Details" autocomplete="off" value="${esc(r[2])}"></div>`;
    const d = dialog(
      "nd",
      "sm",
      `<form class="fm"><div class="nh"><h3>${i ? "Edit note" : "Add note"}</h3>${i ? "" : '<div id="nm" role="group" aria-label="How many"></div>'}</div><div class="bx1" id="n1"><label>What changed<input class="in" name="title" maxlength="200" autocomplete="off" value="${esc(i ? i.title : "")}"></label><label${i && task(i) ? " hidden" : ""}>Details<textarea class="in" name="description" rows="3">${esc(i ? i.description : "")}</textarea></label><div class="two"><label>Date${dt("date", i ? i.date : today)}</label><label>End date, optional${dt("end", i && i.end_date)}</label></div></div><div id="n2" hidden><div id="nrs"></div><div class="nh"><button type="button" class="pill" id="na">${ico("plus")}Add a row</button><span class="muted" style="font-size:13px">Or paste rows: date, title, details</span></div></div><fieldset><legend>Applies to</legend><div id="ns" role="group" aria-label="Applies to"></div></fieldset><label id="np">Pages, one per line<textarea class="in" name="pages" rows="4" placeholder="/calculators/example">${esc((sc.pages || []).join("\n"))}</textarea></label><label id="ng">Section<select class="in" name="group">${G.length ? G.map((g) => `<option value="${g.id}"${sc.group && sc.group.id === g.id ? " selected" : ""}>${esc(g.name)}</option>`).join("") : '<option value="">No sections yet</option>'}</select></label><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go" id="nsv">${i ? "Save" : "Add"}</button></div></form>`,
    );
    const f = d.querySelector("form"),
      rows = () => [...$("nrs").children],
      count = () => {
        const n = rows().filter((r) => r.querySelector("[name=t]").value.trim()).length;
        $("nsv").textContent = mode === "many" && n > 1 ? `Add ${n} notes` : i ? "Save" : "Add";
      },
      wire = () => {
        rows().forEach(
          (r) =>
            (r.querySelector(".ib").onclick = () => {
              if (rows().length > 1) r.remove();
              count();
            }),
        );
        count();
      },
      add = (a) => {
        $("nrs").insertAdjacentHTML("beforeend", a.map(row).join(""));
        wire();
      };
    const ps = () => {
        seg(
          $("ns"),
          [
            ["site", "All pages"],
            ["pages", "Pages"],
            ["group", "Section"],
          ],
          scope,
          (k) => {
            scope = k;
            ps();
            $("ns").querySelector(`[data-k="${k}"]`).focus();
          },
        );
        $("np").hidden = scope !== "pages";
        $("ng").hidden = scope !== "group";
      },
      pm = () => {
        seg(
          $("nm"),
          [
            ["one", "One"],
            ["many", "Several"],
          ],
          mode,
          (k) => {
            mode = k;
            pm();
            if (k === "many" && !rows().length)
              add([
                [f.date.value, f.title.value, f.description.value],
                [today, "", ""],
                [today, "", ""],
              ]);
            count();
          },
        );
        $("n1").hidden = mode !== "one";
        $("n2").hidden = mode !== "many";
      };
    ps();
    if (!i) pm();
    f.title.focus();
    $("na").onclick = () => {
      add([[today, "", ""]]);
      rows().pop().querySelector("[name=t]").focus();
    };
    $("nrs").oninput = count;
    $("nrs").onpaste = (e) => {
      const t = e.clipboardData.getData("text");
      if (!/[\n\t]/.test(t)) return;
      e.preventDefault();
      rows().forEach((r) => {
        if (!r.querySelector("[name=t]").value.trim() && !r.querySelector("[name=x]").value.trim()) r.remove();
      });
      add(
        t
          .split(/\r?\n/)
          .filter((l) => l.trim())
          .slice(0, 100)
          .map((l) => {
            const m = l.trim().match(/^(?:(\d{4})-(\d\d)-(\d\d)|(\d{1,2})[\/.](\d{1,2})[\/.](\d{4}))[\s,;]+(.*)$/),
              z = m ? m[7] : l.trim(),
              k = z.includes("\t") ? z.indexOf("\t") : z.indexOf(","),
              p2 = (q) => q.padStart(2, "0");
            return [
              m ? (m[1] ? `${m[1]}-${m[2]}-${m[3]}` : `${m[6]}-${p2(m[5])}-${p2(m[4])}`) : today,
              (k < 0 ? z : z.slice(0, k)).trim(),
              k < 0 ? "" : z.slice(k + 1).trim(),
            ];
          }),
      );
    };
    f.onsubmit = async (e) => {
      e.preventDefault();
      const s = {
          scope,
          pages: scope === "pages" ? f.pages.value : "",
          group: scope === "group" && f.group.value ? +f.group.value : null,
        },
        b = $("nsv");
      if (scope === "pages" && !s.pages.trim()) return toast("Add at least one page", 1);
      if (scope === "group" && !s.group) return toast("Pick a section", 1);
      let sent = [];
      b.disabled = true;
      try {
        if (mode === "many") {
          sent = rows().filter((r) => {
            r.classList.remove("bad");
            return r.querySelector("[name=t]").value.trim() || r.querySelector("[name=x]").value.trim();
          });
          if (!sent.length) throw new Error("Add a title");
          const blank = sent.findIndex(
            (r) => !r.querySelector("[name=t]").value.trim() || !r.querySelector("[name=d]").value,
          );
          if (blank >= 0) {
            sent[blank].classList.add("bad");
            throw new Error(
              `Row ${blank + 1}: add a ${sent[blank].querySelector("[name=d]").value ? "title" : "date"}`,
            );
          }
          await sapi(
            "notes/batch/",
            {},
            {
              state: false,
              body: {
                items: sent.map((r) =>
                  Object.assign(
                    {
                      date: r.querySelector("[name=d]").value,
                      end_date: null,
                      title: r.querySelector("[name=t]").value.trim(),
                      description: r.querySelector("[name=x]").value.trim(),
                    },
                    s,
                  ),
                ),
              },
            },
          );
        } else {
          if (!f.title.value.trim()) {
            f.title.focus();
            throw new Error("Add a title");
          }
          await sapi(
            `notes/${i ? `${i.note_id}/` : ""}`,
            {},
            {
              method: i ? "PATCH" : "POST",
              state: false,
              body: Object.assign(
                {
                  title: f.title.value.trim(),
                  description: f.description.value.trim(),
                  date: f.date.value,
                  end_date: f.end.value || null,
                },
                s,
              ),
            },
          );
        }
        d.close();
        toast(sent.length > 1 ? `${sent.length} notes added` : i ? "Saved" : "Added");
        all();
      } catch (x) {
        bad(x);
      }
      b.disabled = false;
    };
  }
  async function effects() {
    try {
      const r = await get("timeline/", state({ kind: "updates", q: null, per: 50 })),
        [label, , path, page] = SR[src()];
      if (months()) return;
      K.effects.draw(items(r), {
        title,
        span,
        today: meta.today,
        label: src() === "google" ? "Performance" : label,
        path,
        page,
        source: src(),
        metrics: meta.sources.find((s) => s.id === src()).metrics,
      });
    } catch (e) {
      $("ef").hidden = true;
    }
  }
  async function all() {
    try {
      await head();
    } catch (e) {
      ["bar", "tm", "rm"].forEach((i) => ($(i).hidden = true));
      $("cc").hidden = false;
      $("cc").firstElementChild.hidden = true;
      $("plot").innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = () => location.reload();
      return;
    }
    $("bar").classList.remove("wait");
    if (months()) return void results();
    effects();
    graph();
    list();
  }
  let qt;
  ["tq", "rq"].forEach((x) => {
    $(x).oninput = () => {
      clearTimeout(qt);
      qt = setTimeout(() => set({ q: $(x).value.trim() || null }), 250);
    };
  });
  const first = v("open"),
    asked1 = /^(change|note):\d+$/.test(v("impact")) && v("impact");
  if (first || v("impact")) {
    ["open", "impact"].forEach((k) => qs.delete(k));
    K.address(`?${qs}`);
  }
  K.on((ch) => {
    if ("view" in ch) views();
    if ("q" in ch) ["tq", "rq"].forEach((x) => $(x).value.trim() !== v("q") && ($(x).value = v("q")));
    const own = ["q", "kind", "sort", "dir"];
    if (Object.keys(ch).every((k) => own.includes(k))) return months() ? results() : list();
    return all();
  });
  K.resize(() => (months() ? 0 : draw()));
  all().then(() => meta && (asked1 ? story(asked1) : first && open(first)));
})();
