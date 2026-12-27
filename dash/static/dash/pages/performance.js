(function () {
  const {
    $,
    esc,
    num,
    short,
    day,
    path,
    ico,
    info,
    M,
    delta,
    site,
    qs,
    set,
    sapi,
    metricsOn,
    seg,
    chart,
    changesKey,
    cols,
    ends,
    list,
    kpis,
    tools,
    save,
    toast,
    dialog,
    note,
    empty,
    go,
  } = K;
  const bing = K.page === "bing",
    src = bing ? "bing/" : "",
    MS = ["clicks", "impressions", "ctr", "position"],
    RC = ["var(--p800)", "var(--p500)", "var(--p400)", "var(--p200)"];
  let C = null,
    MK = {},
    RK = null,
    // one group of positions
    only = null,
    run = 0,
    meta,
    // filters taken off for AI answers
    gone = [],
    tk = { b: "clicks", c: "rank", t: "all" };
  // comparison dates hold data
  const had = (r) =>
    !!r.compare &&
    !(meta.earliest && r.compare.end < meta.earliest) &&
    // part of a period misleads
    !(!bing && (meta.earliest > r.compare.start || meta.earliest > meta.range.start));
  const type = () => (bing ? "web" : meta ? meta.state.type : qs.get("type") || "web"),
    web = () => type() === "web",
    hides = (d) => K.HIDES[type()].dims.includes(d),
    ai = () => type() in K.HIDES,
    // no position, no queries
    flat = () => ai() || type() === "discover",
    ms = () => (flat() ? MS.slice(0, 3) : MS),
    // nothing earlier to compare with
    bare = () => !bing && meta.state.cmp !== "off" && !had(meta),
    CARDS = [
      "clusters",
      "groups",
      "queries",
      "pages",
      "branded",
      "counting",
      "countries",
      "devices",
      "new",
      "lost",
      "tracked",
    ],
    WEB = CARDS.filter((id) => id !== "groups" && id !== "pages"),
    PLACES = { countries: "country", devices: "device" },
    out = (id) => (PLACES[id] ? bing || !(web() || (ai() && !hides(PLACES[id]))) : !web() && WEB.includes(id)),
    span = (r, y) =>
      (r.start === r.end ? "" : `${day(r.start, r.start.slice(0, 4) !== r.end.slice(0, 4))} to `) +
      day(r.end, y || r.start.slice(0, 4) !== r.end.slice(0, 4));
  // dates asked for, even without data
  const asked = (m) => {
    const st = m.state,
      c = m.compare_options.find((x) => x.id === st.cmp && x.start);
    return m.compare || st.cmp === "off" ? m : { ...m, compare: c || { start: st.cstart, end: st.cend } };
  };
  const bar = () => {
    const dims = !web()
      ? ["page"].concat(ai() ? ["country", "device"].filter((d) => !hides(d)) : [], ["group"])
      : ["query", "page"].concat(
          bing ? [] : ["country", "device"],
          ["pos"],
          meta.brand_configured === false ? [] : ["brand"],
          ["preset", "cluster", "group"],
        );
    K.bar(asked(meta), { metrics: ms(), types: !bing && meta.search_types, dims });
  };
  // address changes, Back still works
  function trim(m) {
    const no = !bing && K.HIDES[m.state.type];
    if (!no) return [];
    const F = qs.getAll("f"),
      of = (f, i) => m.chips.find((c) => c.f === f) || m.chips[i] || {},
      bad = (f, i) => no.dims.includes(of(f, i).level) && !of(f, i).error,
      names = F.filter(bad).map((f) => of(f, F.indexOf(f)).label);
    if (!names.length) return [];
    qs.delete("f");
    F.filter((f, i) => !bad(f, i)).forEach((f) => qs.append("f", f));
    K.address(`${location.pathname}?${qs}`);
    return names;
  }
  async function head(me) {
    let m = await sapi(`${src}meta/`);
    if (me !== run) return;
    gone = trim(m);
    if (gone.length) {
      m = await sapi(`${src}meta/`);
      if (me !== run) return;
    }
    meta = m;
    bar();
    $("sub").textContent = `${K.nm(site)}, ${span(meta.range, 1)}`;
    K.grain($("gr"), meta, meta.range.granularity);
  }
  const blank = (html) => {
    $("plot").classList.remove("old");
    kpis(
      $("kp"),
      ms().map((k) => [M[k].l, "-"]),
    );
    $("plot").innerHTML = html;
    $("lg").innerHTML = $("vw").innerHTML = "";
    $("vw").className = "";
    const t = $("cc").querySelector(".tools");
    if (t) t.innerHTML = "";
  };
  // nothing to draw for these settings
  function why() {
    const name = bing
        ? "Bing"
        : web()
          ? "Google"
          : (meta.search_types.find((t) => t.id === meta.state.type) || {}).label,
      bad = (meta.chips || []).find((c) => c.error);
    const linked = meta.site[bing ? "bing" : "gsc"];
    const some = web() || (ai() && !meta.search_types.some((t) => t.id === "web" && t.has_data));
    if (!linked || (!meta.earliest && some)) return K.nodata(bing ? "bing" : "google", linked);
    if (!meta.earliest) return empty(`No ${name} data for this site`);
    if (bad) return K.nothing(esc(bad.error));
    if (!web() && !ai() && (meta.chips || []).some((c) => c.level !== "page"))
      return empty(
        `Only page filters work with ${name}`,
        '<button class="lk" style="margin:0" id="nf">Remove the others</button>',
      );
  }
  // two filters side by side
  const pair = () => K.compare.show({ metrics: ms(), columns: ms(), skip: out, onNote: noteBox });
  async function main(me) {
    RK = null;
    if (K.compare.on()) return (C = null), pair();
    let c, k;
    ["plot", "kp"].forEach((x) => $(x).classList.add("old"));
    try {
      [c, k] = await Promise.all([
        sapi(`${src}chart/`),
        sapi("markers/", { source: bing ? "bing" : "google" }).catch(() => ({})),
      ]);
    } catch (e) {
      if (me === run) {
        C = null;
        blank("");
        K.failed($("plot"), e, all);
      }
      return;
    }
    if (me === run && c.unavailable) {
      C = null;
      return blank(empty(esc(c.unavailable.message)));
    }
    if (me !== run) return;
    C = c;
    MK = k;
    $("plot").classList.remove("old");
    note(C);
    const t = C.totals,
      off = !had(C),
      none = (k) => (bare() && k === "clicks" ? '<span class="dl flat">no earlier data</span>' : "");
    kpis(
      $("kp"),
      ms().map((k) => [
        M[k].l,
        M[k].s(t.cur[k]),
        off ? none(k) : delta(t.cur[k], (t.prev && t.prev[k]) || (k === "clicks" || k === "impressions" ? 0 : null), k),
        k === "position" ? "Average position, 1 is best" : "",
      ]),
    );
    draw();
    if (INSIDE[type()]) share().then((html) => me === run && tell(html));
  }
  const INSIDE = { web: ["ai", "AI answers"], discover: ["ai_disc", "AI in Discover"] };
  // AI clicks already in these
  async function share() {
    const [kind, name] = INSIDE[type()];
    if (bing || !meta.search_types.some((t) => t.id === kind && t.has_data)) return "";
    const g = C.range.granularity;
    const r = await sapi("chart/", { type: kind, cmp: "off", range: "custom", start: C.range.start, end: C.range.end, g }).catch(
      () => ({}),
    );
    if (!r.series) return "";
    const at = new Map(r.buckets.map((b, i) => [`${b.start} ${b.end}`, r.series.cur.clicks[i]])),
      all = C.buckets.map((b, i) => ({ b, whole: C.series.cur.clicks[i], ai: at.get(`${b.start} ${b.end}`) }));
    let both = all.filter((x) => x.ai != null && x.whole != null);
    // its first month is not whole
    if (g === "month" && both.length > 1 && r.warnings.some((w) => /^Data starts/.test(w))) both = both.slice(1);
    const sum = (k) => both.reduce((a, x) => a + x[k], 0),
      pct = (100 * sum("ai")) / sum("whole");
    if (!sum("ai") || !sum("whole")) return "";
    const from = both[0].b.start,
      late = all.some((x) => x.whole != null && x.b.start < from),
      to = new URLSearchParams(qs);
    to.set("type", kind);
    return `<a href="?${esc(to)}" data-t="${kind}">${ico("bot")}${pct < 1 ? "<1" : Math.min(100, Math.round(pct))}% of clicks from ${name}${
      late ? ` since ${day(from)}` : ""
    }${ico("chevronRight")}</a>`;
  }
  // one quiet line above the numbers
  function tell(html) {
    const el = $("aw");
    el.innerHTML = html;
    el.hidden = !html;
    const a = el.querySelector("a");
    if (a)
      a.onclick = (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        set({ type: a.dataset.t });
      };
  }
  function line() {
    if (ai()) {
      const { why } = K.HIDES[type()];
      return tell(
        gone.length ? `${gone.length > 1 ? `${gone.length} filters` : `Filter "${esc(gone[0])}"`} removed. ${why}.` : why,
      );
    }
    const a = $("aw").querySelector("a");
    if (a && a.dataset.t === (INSIDE[type()] || [])[0]) return;
    tell("");
  }
  const key = (c, l) => `<span style="--c:${c}"><i></i>${l}</span>`,
    versus = () => (had(C) ? `<span class="n"><i class="d"></i>${span(C.compare)}</span>` : "");
  const grain = (r) =>
    $("gr")
      .querySelectorAll("button")
      .forEach((b) => b.setAttribute("aria-pressed", b.dataset.k === r.range.granularity));
  function draw() {
    if (!C) return;
    grain(C);
    const on = metricsOn(ms()),
      k = on.find((x) => x === "clicks" || x === "impressions"),
      ranked = web() && k && qs.get("v") === "rank";
    if (web())
      seg(
        $("vw"),
        [
          ["total", "Total"],
          ["rank", "By position", !k],
        ],
        ranked ? "rank" : "total",
        (v) => set({ v: v === "rank" ? v : null }),
      );
    else {
      $("vw").innerHTML = "";
      $("vw").className = "";
    }
    if (!C.totals.cur.impressions && !(C.totals.prev && C.totals.prev.impressions)) {
      $("lg").innerHTML = "";
      $("plot").innerHTML = qs.getAll("f").length ? K.nothing() : empty("No data in these dates");
      return tools($("cc"), "Chart");
    }
    if (ranked) return byRank(k);
    chart($("plot"), {
      buckets: C.buckets,
      prevBuckets: C.prev_buckets,
      cur: C.series.cur,
      prev: had(C) ? C.series.prev : null,
      metrics: on,
      updates: MK.updates,
      notes: MK.notes,
      changes: MK.changes,
      own: MK.own_site,
      onNote: noteBox,
    });
    $("lg").innerHTML = on.map((k) => key(M[k].c, M[k].l)).join("") + versus();
    changesKey($("lg"), MK.changes, draw);
    tools($("cc"), "Chart", () =>
      save(
        `${site}-chart.csv`,
        [["date"].concat(ms())].concat(C.buckets.map((b, i) => [b.start].concat(ms().map((k) => C.series.cur[k][i])))),
      ),
    );
  }
  // each rank group is a difference
  const ranks = async () => {
    const all = await Promise.all(
        ["pos:top3", "pos:top10", "pos:top20", "query:regex:."].map((f) => sapi(`${src}chart/`, { f })),
      ),
      bad = all.find((r) => r.unavailable);
    if (bad) throw new Error(bad.unavailable.message);
    return all.concat(
      all[3].range.granularity === C.range.granularity
        ? C
        : await sapi(`${src}chart/`, { g: all[3].range.granularity }),
    );
  };
  async function byRank(k) {
    const el = $("plot"),
      mine = (RK = RK || ranks());
    let r;
    $("lg").innerHTML = key(M[k].c, M[k].l) + versus();
    changesKey($("lg"), MK.changes, draw);
    el.classList.add("old");
    try {
      r = await mine;
    } catch (e) {
      if (mine === RK) {
        RK = null;
        el.classList.remove("old");
        K.failed(el, e, () => byRank(k));
      }
      return;
    }
    if (mine !== RK || qs.get("v") !== "rank" || !metricsOn(ms()).includes(k)) return;
    el.classList.remove("old");
    const less = (a, b) => (a == null ? null : Math.max(0, a - (b || 0))),
      part = (get) =>
        r.map((x, i) => {
          const a = get(x),
            b = i && get(r[i - 1]);
          return Array.isArray(a) ? a.map((v, j) => less(v, b && b[j])) : less(a, b);
        }),
      off = !had(C),
      cur = part((x) => x.series.cur[k]),
      prev = off ? null : part((x) => x.series.prev[k]),
      t = part((x) => x.totals.cur[k]),
      p = off ? null : part((x) => x.totals.prev[k]);
    const G = ["1 to 3", "4 to 10", "11 to 20", "21+"].map((l, i) => ({ l, c: RC[i], i })),
      sum = (a) => a[0].map((v, j) => (v == null ? null : G.reduce((x, g) => x + (a[g.i][j] || 0), 0))),
      known = G.reduce((x, g) => x + (t[g.i] || 0), 0),
      hid = t[4] || 0,
      pct = (v, all) => (v && v / all < 0.01 ? "<1%" : `${Math.round((100 * v) / all)}%`),
      B = r[4].buckets,
      PB = r[4].prev_buckets,
      word = M[k].l.toLowerCase(),
      why = `${bing ? "Bing" : "Google"} hides the queries behind`;
    grain(r[4]);
    if (!known) return (el.innerHTML = empty(`${why} these ${word}, so their position is not known`));
    if (only != null && !t[only]) only = null;
    const on = G.filter((g) => only == null || g.i === only),
      now = only == null ? sum(cur) : cur[only],
      old = off ? null : only == null ? sum(prev) : prev[only];
    el.innerHTML = `<div class="rk"><div class="ps">${G.map(
      (g) =>
        `<button type="button" data-i="${g.i}" aria-pressed="${only === g.i}"${t[g.i] ? "" : " disabled"} style="--c:${g.c};--n:${t[g.i] / known}"><span class="l"><i></i>Position ${g.l}<em>${pct(t[g.i], known)}</em></span><span class="v"><strong>${short(t[g.i])}</strong>${off ? "" : delta(t[g.i], p[g.i], "pct")}</span></button>`,
    ).join("")}</div><div class="plot"></div>${hid ? `<p class="nt0">${why} ${num(hid)} ${word} (${pct(hid, hid + known)}). They are not in this chart</p>` : ""}</div>`;
    el.querySelectorAll(".ps button").forEach(
      (b) =>
        (b.onclick = () => {
          only = only === +b.dataset.i ? null : +b.dataset.i;
          byRank(k).then(() => {
            const again = el.querySelector(`.ps [data-i="${b.dataset.i}"]`);
            if (again) again.focus({ preventScroll: true });
          });
        }),
    );
    M.rank = { l: M[k].l, c: only == null ? RC[0] : `var(--p700)`, f: num, s: short, k: "pct" };
    const box = el.querySelector(".plot"),
      parts = on.map((g) => ({ c: g.c, v: cur[g.i] })),
      tip = (i) => {
        const q = !off && PB && PB[i],
          row = (c, l, v, w) => K.line({ c, l, f: num, k: "pct" }, v, w, !off, B[i].partial);
        return K.card({
          title: K.when(B[i]),
          tag: B[i].partial && "Not final",
          vs: q && q.start && `vs ${K.when(q, 1)}`,
          rows: on
            .map((g) => row(g.c, `Position ${g.l}`, cur[g.i][i], off ? 0 : prev[g.i][i]))
            .concat(on.length > 1 ? { ...row(null, "Together", now[i], off ? 0 : old[i]), sum: 1 } : []),
        });
      };
    chart(box, {
      parts,
      tip,
      buckets: B,
      prevBuckets: PB,
      cur: { rank: now },
      prev: off ? null : { rank: old },
      metrics: ["rank"],
      updates: MK.updates,
      notes: MK.notes,
      changes: MK.changes,
      own: MK.own_site,
      onNote: noteBox,
    });
    if (now.length > 3) stack(box.firstChild, now, parts, tip);
    tools($("cc"), "Chart", () =>
      save(
        `${site}-${k}-by-position.csv`,
        [["date"].concat(G.map((g) => `Position ${g.l}`), "Hidden", "Total")].concat(
          B.map((b, j) => {
            const row = cur.map((a) => a[j]);
            return [b.start].concat(row, row.every((v) => v == null) ? null : row.reduce((x, v) => x + (v || 0), 0));
          }),
        ),
      ),
    );
  }
  // filled bands under the total line
  function stack(svg, now, bands, tip) {
    const n = now.length,
      g = svg.querySelector("line"),
      at = (a) => +g.getAttribute(a),
      x1 = at("x1"),
      x2 = at("x2"),
      y0 = at("y1"),
      X = (i) => (n > 1 ? x1 + (i * (x2 - x1)) / (n - 1) : (x1 + x2) / 2),
      line = [...svg.children].filter((e) => e.getAttribute("stroke-width") === "2"),
      top = Math.min(...line.flatMap((e) => (e.getAttribute("d").match(/ [\d.]+/g) || []).map(Number))),
      mx = Math.max(...now, 0);
    if (!mx) return;
    const Y = (v) => y0 - (v / mx) * (y0 - top),
      runs = [];
    now.forEach((v, i) => {
      if (v == null) return;
      const l = runs[runs.length - 1];
      if (l && l[l.length - 1] === i - 1) l.push(i);
      else runs.push([i]);
    });
    let h = "";
    runs.forEach((a) => {
      const P =
          a.length > 1
            ? a.map((i) => [X(i), i])
            : [
                [X(a[0]) - (n > 1 ? 3 : 40), a[0]],
                [X(a[0]) + (n > 1 ? 3 : 40), a[0]],
              ],
        base = {};
      bands.forEach((b) => {
        const lo = P.map(([x, i]) => `${x.toFixed(1)} ${Y(base[i] || 0).toFixed(1)}`);
        a.forEach((i) => (base[i] = (base[i] || 0) + (b.v[i] || 0)));
        h += `<path d="M${P.map(([x, i]) => `${x.toFixed(1)} ${Y(base[i]).toFixed(1)}`)
          .concat(lo.reverse())
          .join("L")}Z" fill="${b.c}" stroke="#fff" stroke-width=".75"/>`;
      });
    });
    const first = svg.querySelector(":scope > path");
    first.insertAdjacentHTML("beforebegin", h);
    if ((first.getAttribute("fill") || "").startsWith("url")) first.remove();
    const move = svg.onpointermove;
    svg.onpointermove = (e) => {
      move(e);
      if (e.target.closest("[data-tip]")) return;
      const r = svg.getBoundingClientRect(),
        i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - x1) / (x2 - x1 || 1)) * (n - 1))));
      K.showTip(tip(i), r.left + X(i), r.top + 10, 1);
    };
  }
  function noteBox(n) {
    const d = dialog(
      "nd",
      "sm",
      `<form class="fm"><h3 style="margin:0">${n ? "Edit note" : "Add note"}</h3><label>Date<input class="in" type="date" name="date" required value="${n ? n.date : meta.range.end}"></label><label>What changed<input class="in" name="title" required maxlength="120" value="${esc(n ? n.title : "")}" autocomplete="off"></label><label>Details<textarea class="in" name="description" rows="3">${esc(n ? n.description : "")}</textarea></label><div class="end">${n ? '<button type="button" class="dk" id="nx">Delete</button>' : ""}<button type="button" class="pill" data-close>Cancel</button><button class="go">${n ? "Save" : "Add"}</button></div></form>`,
    );
    const done = (t) => {
        d.close();
        toast(t);
        main(run);
      },
      bad = (e) => toast(e.message, 1);
    d.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      const f = e.target,
        body = { date: f.date.value, title: f.title.value.trim(), description: f.description.value.trim() };
      sapi(`notes/${n ? `${n.id}/` : ""}`, {}, { method: n ? "PATCH" : "POST", body, state: false }).then(
        () => done("Saved"),
        bad,
      );
    };
    if (n)
      $("nx").onclick = () =>
        sapi(`notes/${n.id}/`, {}, { method: "DELETE", state: false }).then(() => done("Deleted"), bad);
  }
  $("an").onclick = () => noteBox();
  const fig = async (id, title, tip, tabs, on, pick, load) => {
    const el = $(id),
      me = (el._n = (el._n || 0) + 1),
      late = {},
      get = async (p, x) => {
        const r = await sapi(p, x);
        if (me !== el._n) throw late;
        if (r.unavailable) throw Object.assign(new Error(r.unavailable.message), r.unavailable);
        return r;
      };
    if (!el.querySelector(".ch"))
      el.innerHTML = `<div class="ch"><h3>${title}</h3>${info(tip)}<span class="sp"></span><div role="group" aria-label="${title}"></div></div><div class="bd">${K.skel(6)}</div>`;
    seg(el.querySelector("[role=group]"), tabs, on, pick);
    const bd = el.querySelector(".bd");
    bd.classList.add("old");
    try {
      await load(bd, el, get);
    } catch (e) {
      if (e === late) return;
      bd.innerHTML =
        e.code === "no_brand"
          ? empty("No brand words yet", more("Add brand words", "settings/brand/"))
          : empty(esc(e.message));
    }
    bd.classList.remove("old");
  };
  const ks = (A) =>
    `<div class="ks">${A.map(([l, v, d, c]) => `<div style="--c:${c}"><div class="l"><i></i>${l}</div><div class="v"><strong>${v}</strong>${d}</div></div>`).join("")}</div>`;
  // Bing weeks can start before the range
  const weeks = (r) => {
    const w = meta.week,
      DAY = 864e5,
      iso = (n) => new Date(n).toISOString().slice(0, 10);
    if (!bing || !w || !w.last) return "";
    let f = Date.parse(w.last),
      n = 1;
    while (f > Date.parse(r.range.end)) f -= 7 * DAY;
    while (f - 7 * n * DAY >= Date.parse(r.range.start)) n++;
    return `<p class="nt0">Bing gives queries by week. These numbers are for ${span({ start: iso(f - 7 * n * DAY), end: iso(f - DAY) })}</p>`;
  };
  function branded() {
    return fig(
      "branded",
      "Branded and other",
      `Hidden: queries ${bing ? "Bing" : "Google"} does not name`,
      [
        ["clicks", "Clicks"],
        ["impressions", "Impressions"],
      ],
      tk.b,
      (k) => {
        tk.b = k;
        branded();
      },
      async (bd, el, get) => {
        const r = await get(`${src}branded/`, { sm: tk.b }),
          G = [
            ["branded", "Branded"],
            ["non_branded", "Other"],
            ["anonymized", "Hidden"],
            ["other", "Hidden"],
          ].filter(([k]) => r.series.cur[k]),
          c = ["var(--p700)", "var(--p400)", "var(--p-grey)"],
          p = r.totals.prev;
        bd.innerHTML = `${ks(G.map(([k, l], i) => [l, short(r.totals.cur[k]), p && had(r) ? delta(r.totals.cur[k], p[k], "pct") : "", c[i]]))}<div class="fg"><div class="fig"></div>${ends(r.buckets)}</div>${weeks(r)}`;
        cols(
          bd.querySelector(".fig"),
          r.buckets.map((_, i) => G.map(([k]) => r.series.cur[k][i])),
          c,
          (i) => K.card({ title: K.when(r.buckets[i]), rows: G.map(([k, l], j) => ({ c: c[j], l, n: r.series.cur[k][i] })) }),
        );
        tools(el, "Branded", () =>
          save(
            `${site}-branded.csv`,
            [["date"].concat(G.map((g) => g[1]))].concat(
              r.buckets.map((b, i) => [b.start].concat(G.map(([k]) => r.series.cur[k][i]))),
            ),
          ),
        );
      },
    );
  }
  function counting() {
    return fig(
      "counting",
      "Queries by position",
      `Average number of queries seen ${bing ? "each week" : "each day"}`,
      [
        ["rank", "By position"],
        ["total", "Total"],
      ],
      tk.c,
      (k) => {
        tk.c = k;
        counting();
      },
      async (bd, el, get) => {
        const r = await get(`${src}counting/`),
          G = ["1-3", "4-10", "11-20", "21+"],
          to = (k) => k.replace("-", " to "),
          off = !had(r),
          d = (k) => (off ? "" : delta(r.avg.cur[k], r.avg.prev && r.avg.prev[k], "pct"));
        if (tk.c === "rank") {
          bd.innerHTML = `${ks(G.map((k, i) => [to(k), short(r.avg.cur[k]), d(k), RC[i]]))}<div class="fg"><div class="fig"></div>${ends(r.buckets)}</div>`;
          cols(
            bd.querySelector(".fig"),
            r.buckets.map((_, i) => G.map((k) => r.series.cur[k][i])),
            RC,
            (i) => K.card({ title: K.when(r.buckets[i]), rows: G.map((k, j) => ({ c: RC[j], l: `Position ${to(k)}`, n: r.series.cur[k][i] })) }),
          );
        } else {
          M.queries = { l: "Queries", c: "var(--p)", f: num, s: short, k: "pct" };
          bd.innerHTML = `${ks([["All queries", num(r.avg.cur.total), d("total"), "var(--p)"]])}<div class="plot" style="padding-top:0"></div>`;
          chart(bd.querySelector(".plot"), {
            buckets: r.buckets,
            prevBuckets: r.prev_buckets,
            cur: { queries: r.series.cur.total },
            prev: off ? null : { queries: r.series.prev.total },
            metrics: ["queries"],
            h: 226,
          });
        }
        tools(el, "Queries by position", () =>
          save(
            `${site}-queries-by-position.csv`,
            [["date"].concat(G.map(to))].concat(r.buckets.map((b, i) => [b.start].concat(G.map((k) => r.series.cur[k][i])))),
          ),
        );
      },
    );
  }
  const pl = (r) => (r.url ? (path(r.url) === "/" ? "Home page" : path(r.url)) : r.label),
    more = (t, h) => `<a class="lk" href="${go(h)}" style="display:inline-flex;align-items:center;margin:0">${t}</a>`;
  // rows without the change
  const now = (o) => (bare() ? { label: (q) => ((q.prev = null), o.label ? o.label(q) : q.label) } : {});
  // the server says why
  const cause = (r) =>
    r.notice ||
    (r.unavailable && r.unavailable.message) ||
    (r.warnings || []).find((w) => /first day of data|^Data starts on/.test(w)) ||
    "No earlier data to compare with";
  const L = (id, title, o = {}) =>
    list(
      id,
      Object.assign({ title, section: id, src, metrics: ms() }, o, now(o), {
        after: (r, el) => {
          const u = r.unavailable,
            bd = el.querySelector(".bd");
          // lost rows need no change
          if (bare() && r.rows && r.tab !== "all" && id !== "lost") {
            bd.innerHTML = empty(esc(cause(r)));
            el.querySelector(".ct").textContent = "";
            el.querySelector(".cf .lk").hidden = true;
            tools(el, title);
          } else if (r.notice || (u && u.code === "no_comparison")) 
            bd.innerHTML = empty(meta.state.cmp === "off" ? "Pick dates to compare with" : esc(cause(r)));
          else if (u && u.code === "no_clusters") bd.innerHTML = empty(o.empty, o.add);
          else if (o.add && r.rows && !r.rows.length && qs.has("f")) bd.innerHTML = empty("No matches");
          else if (o.after) o.after(r, el);
        },
      }),
    );
  const NONE = "No data in the dates you compare with",
    KIND = {
      tabs: [
        ["queries", "Queries"],
        ["pages", "Pages"],
      ],
      tabKey: "kind",
      fixed: ["impressions", "clicks"],
      rank: 1,
      expand: false,
      section: "new",
    },
    wide = (r, el, open) => {
      const b = el.querySelector(".cf .lk");
      b.hidden = r.unavailable || r.total_rows <= r.rows.length;
      b.onclick = open;
    };
  function fresh() {
    const o = Object.assign(
      { params: { sm: "impressions" }, label: pl, info: "Not seen in the dates you compare with" },
      KIND,
    );
    return L(
      "new",
      "New rankings",
      Object.assign(o, {
        after: (r, el) => {
          if (!had(meta) && r.rows) {
            el.querySelector(".bd").innerHTML = empty(NONE);
            el.querySelector(".ct").textContent = "";
            tools(el, "New rankings");
            return;
          }
          wide(r, el, () =>
            K.full(Object.assign({}, o, { title: "New rankings", src, section: `new_${r.kind}` }), r.kind, [
              "impressions",
              "clicks",
            ]),
          );
        },
      }),
    );
  }
  // Bing counts whole weeks
  async function before() {
    const r = meta.range,
      c = meta.compare,
      DAY = 864e5,
      t = (s) => Date.parse(s),
      iso = (n) => new Date(n).toISOString().slice(0, 10),
      weeks = (a, b) => {
        let n = 0;
        for (let d = t(a); d <= t(b); d += DAY) n += new Date(d).getUTCDay() === 5;
        return iso(t(b) - DAY * (7 * Math.max(1, n) - 1));
      };
    if (!bing) return c;
    const s = weeks(r.start, r.end);
    if (c.mode !== "custom")
      return (await sapi("bing/meta/", { range: "custom", start: s, end: r.end, g: "day" })).compare;
    const a = iso(t(c.start) + t(s) - t(r.start));
    return { start: weeks(a, c.end), end: c.end };
  }
  // new rankings with the dates swapped
  async function lost() {
    const me = run,
      r = meta.range,
      c = meta.compare,
      dates = c && span(c),
      bd = $("lost").querySelector(".bd");
    let p = null;
    if (bd) bd.classList.add("old");
    if (c) {
      try {
        p = await before();
      } catch (e) {
        p = c;
      }
      if (me !== run) return;
    }
    const o = Object.assign(
      {
        info: "Seen in the dates you compare with, not in these dates",
        params: { sm: "impressions" },
        label: (q) => {
          q.prev = null;
          return pl(q);
        },
        onRow: (q) =>
          K.detail(
            Object.assign({}, q, { cur: { clicks: 0, impressions: 0, ctr: null, position: null }, prev: q.cur }),
            { src, metrics: MS, label: pl },
          ),
      },
      KIND,
    );
    if (p)
      Object.assign(o.params, {
        range: "custom",
        start: p.start,
        end: p.end,
        cmp: "custom",
        cstart: r.start,
        cend: r.end,
        g: "day",
      });
    const file = (kind) => `${site}-${src.replace("/", "-")}lost-${kind}.csv`,
      top = ["name", "clicks_before", "impressions_before", "ctr_before", "position_before"];
    L(
      "lost",
      "Lost rankings",
      Object.assign(o, {
        after: (q, el) => {
          if (q.rows && !q.rows.length)
            el.querySelector(".bd").innerHTML = empty(had({ compare: c }) ? "Nothing lost" : bare() ? esc(cause(q)) : NONE);
          if (q.rows && q.rows.length) {
            el.querySelector(".ct").textContent += `, ${dates}`;
            tools(el, "Lost rankings", () =>
              save(file(q.kind), [top].concat(q.rows.map((x) => [x.url || x.label].concat(MS.map((k) => x.cur[k]))))),
            );
          }
          wide(q, el, () => {
            const d = K.full(
                Object.assign({}, o, { title: `Lost rankings, ${dates}`, src, section: `new_${q.kind}` }),
                q.kind,
                ["impressions", "clicks"],
              ),
              a = d.querySelector("#kf-c"),
              heads = top.concat(["clicks_now", "impressions_now", "ctr_now", "position_now"]).join(",");
            a.dataset.head = heads;
            a.onclick = async (e) => {
              e.preventDefault();
              try {
                const x = await fetch(a.href),
                  text = await x.text();
                if (!x.ok) throw new Error("Could not make the file");
                const u = document.createElement("a");
                u.href = URL.createObjectURL(
                  new Blob(
                    [
                      text.replace(/^.*/, heads),
                    ],
                    { type: "text/csv" },
                  ),
                );
                u.download = file(q.kind);
                u.click();
              } catch (x) {
                toast(x.message, 1);
              }
            };
          });
        },
      }),
    );
  }
  // share bars, then every number
  async function devices() {
    const el = $("devices"),
      me = (el._n = (el._n || 0) + 1),
      tone = ["var(--p700)", "var(--p400)", "var(--p200)"];
    el.classList.add("card");
    if (!el.querySelector(".ch"))
      el.innerHTML = `<div class="ch"><h3>Devices</h3></div><div class="bd">${K.skel(10)}</div><div class="cf"><span class="ct"></span></div>`;
    const bd = el.querySelector(".bd");
    bd.classList.add("old");
    let r;
    try {
      r = await sapi("devices/", { sm: "clicks", limit: 10 });
      if (r.unavailable) throw new Error(r.unavailable.message);
    } catch (e) {
      if (me === el._n) {
        bd.classList.remove("old");
        bd.innerHTML = empty(esc(e.message));
      }
      return;
    }
    if (me !== el._n) return;
    bd.classList.remove("old");
    const rows = r.rows,
      off = !had(meta);
    if (!rows.length) {
      bd.innerHTML = empty(qs.has("f") ? "No matches" : "No data in these dates");
      return;
    }
    if (bare()) rows.forEach((q) => (q.prev = null));
    const some = ms().filter((k) => k !== "impressions"),
      icon = (q) => ico((q.code || q.key || "").toLowerCase()),
      sum = (k) => rows.reduce((a, q) => a + (q.cur[k] || 0), 0),
      pct = (q, k) => (sum(k) ? (100 * q.cur[k]) / sum(k) : 0),
      say = (v) => (v && v < 1 ? "<1%" : `${Math.round(v)}%`),
      strip = (k) =>
        `<div class="sh"><div class="l"><span>${M[k].l}</span><b>${short(sum(k))}</b></div><div class="sb">${rows
          .map(
            (q, i) =>
              `<i style="flex-grow:${pct(q, k)};background:${tone[i % 3]}" data-tip="${esc(q.label)} ${say(pct(q, k))}"></i>`,
          )
          .join("")}</div></div>`,
      cell = (q, k) =>
        `<span class="vv">${M[k].s(q.cur[k])}${off || !q.prev ? "" : delta(q.cur[k], q.prev[k], k)}</span>`;
    bd.innerHTML = `<div class="dv">${strip("clicks")}${strip("impressions")}<div class="dt"><div class="hd"><span></span><span>Share</span>${some.map((k) => `<span>${M[k].l}</span>`).join("")}</div>${rows
      .map(
        (q, i) =>
          `<button class="rw" data-i="${i}"><span class="dn"><i style="background:${tone[i % 3]}"></i>${icon(q)}<span class="t">${esc(
            q.label,
          )}</span></span><span class="vv">${say(pct(q, "clicks"))}</span>${some.map((k) => cell(q, k)).join("")}</button>`,
      )
      .join("")}</div></div>`;
    el.querySelector(".ct").textContent = `${rows.length} of ${num(r.total_rows)}`;
    el.querySelectorAll(".rw").forEach((b) => (b.onclick = () => K.detail(rows[b.dataset.i], { src, metrics: ms() })));
    tools(el, "Devices", () =>
      save(
        `${site}-devices.csv`,
        [["name"].concat(ms())].concat(rows.map((q) => [q.label].concat(ms().map((k) => q.cur[k])))),
      ),
    );
  }
  function lists() {
    // no hole beside the other one
    const pair = flat() && meta.groups.length > 5,
      lone = !out("countries") && out("devices");
    $("clusters").hidden = !web() || !meta.clusters.length;
    $("groups").hidden = !meta.groups.length;
    $("groups").classList.toggle("full", $("clusters").hidden && !pair);
    $("pages").classList.toggle("full", flat() && !pair && !lone);
    $("countries").classList.toggle("full", pair && lone);
    $("clusters").classList.toggle("full", $("groups").hidden);
    if (meta.groups.length) L("groups", "Sections");
    L("pages", "Pages", { label: pl });
    if (web() && meta.clusters.length) L("clusters", "Topics");
    if (web()) L("queries", "Queries", { rank: 1 });
    if (!out("countries")) L("countries", "Countries", { icon: K.flag });
    if (!out("devices")) devices();
    if (!web()) return;
    moves();
  }
  const RISE = [
    ["all", "All"],
    ["up", "Up"],
    ["down", "Down"],
  ];
  // every tracked keyword, biggest moves first
  async function moves() {
    const el = $("tracked"),
      me = (el._n = (el._n || 0) + 1),
      get = (page) => sapi(`${src}expand/tracked/`, { per: 500, page });
    el.classList.add("card");
    if (!el.querySelector(".ch"))
      el.innerHTML = `<div class="ch"><h3>Tracked keywords</h3><span class="sp"></span><div role="group" aria-label="Tracked keywords"></div></div><div class="bd">${K.skel(10)}</div><div class="cf"><a class="lk" href="${go("keywords/")}">All tracked keywords</a><span class="ct"></span></div>`;
    const bd = el.querySelector(".bd");
    bd.classList.add("old");
    let rows;
    try {
      const r = await get(1);
      if (r.unavailable) throw new Error(r.unavailable.message);
      const rest = await Promise.all(Array.from({ length: r.pages - 1 }, (_, i) => get(i + 2)));
      rows = [r, ...rest].flatMap((x) => x.rows);
    } catch (e) {
      if (me === el._n) {
        bd.classList.remove("old");
        bd.innerHTML = empty(esc(e.message));
      }
      return;
    }
    if (me !== el._n) return;
    bd.classList.remove("old");
    const off = !had(meta),
      at = (m) => (m && m.position != null ? m.position : null);
    rows = rows.map((q) => {
      const now = at(q.cur),
        was = off ? null : at(q.prev);
      return { q, now, was, up: now != null && was != null ? was - now : null };
    });
    const size = (x) => (x.up == null ? -1 : Math.abs(x.up));
    rows.sort((a, b) => size(b) - size(a) || (b.q.cur.clicks || 0) - (a.q.cur.clicks || 0));
    const pos = (v) => (v == null ? "-" : v.toFixed(1)),
      move = (x) => delta(x.now, x.was, "pos") || "-",
      show = () => {
        const mine = rows.filter((x) => tk.t === "all" || (tk.t === "up" ? x.up >= 0.05 : x.up <= -0.05)),
          top = mine.slice(0, 10);
        el.querySelector("[role=group]").hidden = off;
        seg(el.querySelector("[role=group]"), RISE, tk.t, (k) => {
          tk.t = k;
          show();
        });
        bd.innerHTML = !rows.length
          ? empty(
              qs.has("f") ? "No matches" : "No tracked keywords",
              qs.has("f") ? "" : more("Add keywords", "keywords/"),
            )
          : !top.length
            ? empty(tk.t === "up" ? "No keyword went up" : "No keyword went down")
            : `<div class="ls mv${off ? " now" : ""}"><div class="hd"><span></span><span>Position</span>${off ? "" : "<span>Before</span><span>Change</span>"}<span>Clicks</span></div>${top
                .map(
                  (x, i) =>
                    `<button class="rw" data-i="${i}"><span class="nm" title="${esc(x.q.label)}"><span class="t">${esc(
                      x.q.label,
                    )}</span>${x.q.group ? `<span class="tg t">${esc(x.q.group)}</span>` : ""}</span><span class="vv">${pos(
                      x.now,
                    )}</span>${
                      off ? "" : `<span class="vv was">${pos(x.was)}</span><span class="vv">${move(x)}</span>`
                    }<span class="vv">${num(x.q.cur.clicks || 0)}</span></button>`,
                )
                .join("")}</div>`;
        el.querySelector(".ct").textContent = top.length ? `${top.length} of ${num(mine.length)}` : "";
        el.querySelectorAll(".rw").forEach(
          (b) => (b.onclick = () => K.detail(top[b.dataset.i].q, { src, metrics: MS })),
        );
        tools(
          el,
          "Tracked keywords",
          rows.length
            ? () =>
                save(
                  `${site}-tracked-moves.csv`,
                  [["keyword", "position_now", "position_before", "change", "clicks"]].concat(
                    mine.map((x) => [
                      x.q.label,
                      x.now,
                      x.was,
                      x.up == null ? null : +x.up.toFixed(1),
                      x.q.cur.clicks || 0,
                    ]),
                  ),
                )
            : null,
        );
      };
    if (off) tk.t = "all";
    show();
  }
  async function all() {
    const me = ++run,
      two = K.compare.start();
    $("plot").classList.add("old");
    try {
      await head(me);
    } catch (e) {
      if (me === run) {
        C = null;
        blank("");
        K.failed($("plot"), e, all);
        tell("");
        CARDS.forEach((id) => ($(id).hidden = true));
      }
      return;
    }
    if (me !== run) return;
    const stop = why();
    document.body.classList.toggle("np", flat());
    CARDS.forEach((id) => ($(id).hidden = !!stop || out(id)));
    if (stop) tell("");
    else line();
    if (stop) {
      if (two) K.compare.end(1);
      C = null;
      $("wn").hidden = true;
      blank(stop);
      if ($("nf")) $("nf").onclick = () => set({ f: qs.getAll("f").filter((f) => /^(page|group):/.test(f)) });
      return;
    }
    main(me);
    if (two) return;
    lists();
    if (web()) {
      branded();
      counting();
      fresh();
      lost();
    }
  }
  // same shape before the data
  $("kp").innerHTML = ms()
    .map(
      (k) =>
        `<div class="k"><div class="l">${M[k].l}</div><div class="v"><span class="sk" style="width:96px"></span></div></div>`,
    )
    .join("");
  if (flat()) {
    $("kp").classList.remove("four");
    CARDS.forEach((id) => ($(id).hidden = out(id)));
  }
  $("plot").innerHTML = K.skel(0, "chart");
  K.hold(["clusters", "groups"], 2);
  K.hold(["branded", "counting"], 282, "chart");
  K.hold(CARDS.filter((id) => !bing || (id !== "countries" && id !== "devices")));
  K.fresh();
  K.on((ch) => {
    const only = Object.keys(ch).join();
    if (meta && only === "m" && K.compare.on()) return bar(), K.compare.draw();
    if (!meta || !C || (only !== "m" && only !== "v")) return all();
    if (only === "m") {
      bar();
      lists();
    }
    draw();
  });
  all();
  K.resize(() => {
    draw();
    if (C && web()) {
      branded();
      counting();
    }
  });
})();
