(function () {
  const {
    $,
    esc,
    num,
    short,
    day,
    ico,
    fav,
    M,
    delta,
    qs,
    set,
    api,
    url,
    seg,
    kpis,
    toast,
    empty,
    showTip,
    hideTip,
    dialog,
  } = K;
  // ?m is also the kit's metric
  const MV = /^\d+$/.test(qs.get("m") || "") ? qs.get("m") : null,
    PF = !MV && /^\d+$/.test(qs.get("p") || "") ? qs.get("p") : null,
    ONE = MV || PF,
    KIND = MV ? "migrations" : "portfolios";
  const SRC = ["bing", "ga4"].includes(qs.get("src")) ? qs.get("src") : "google",
    G4 = SRC === "ga4",
    SUB = { google: "", bing: "bing/", ga4: "ga4/" }[SRC];
  const MS = G4
      ? ["sessions", "engaged", "eng_rate", "key_events", "revenue"]
      : ["clicks", "impressions", "ctr", "position"],
    AI = () => SRC === "google" && (qs.get("type") || "") in K.HIDES,
    hides = (d) => K.HIDES[qs.get("type")].dims.includes(d),
    // no position, no queries
    flat = () => AI() || (SRC === "google" && qs.get("type") === "discover"),
    ms = () => (flat() ? MS.slice(0, 3) : MS),
    SUM = ["clicks", "impressions", "sessions", "engaged", "key_events", "revenue"],
    DIMS = {
      google: ["query", "page", "country", "device", "pos", "brand", "preset"],
      bing: ["query", "page", "pos", "brand", "preset"],
      ga4: ["page", "country", "device", "source"],
    }[SRC];
  const { PAL, LINE, slot } = K,
    tint = (c) => slot(c)[1],
    admin = K.boot.admin;
  K.always(() => MV && !qs.get("range") && qs.set("range", "6m"));
  $("cta").innerHTML = ONE ? `${ico("edit")}Edit ${MV ? "site move" : "portfolio"}` : `${ico("plus")}New portfolio`;
  $("mo").hidden = !ONE;
  let meta = null,
    V = null,
    item = null,
    X = {},
    seq = 0,
    off = null,
    tabs = {},
    all = { p: [], m: [] };
  const on = () => {
      const v = (qs.get("mt") || "").split(",").filter((k) => ms().includes(k));
      return v.length ? ms().filter((k) => v.includes(k)) : [MS[0]];
    },
    bySite = () => (qs.get("by") ? qs.get("by") === "site" : !!MV);
  const tot = (s, w, k) => {
      const t = s.totals && s.totals[w];
      return t ? (t[k] == null && SUM.includes(k) ? 0 : t[k]) : null;
    },
    plural = (n, a) => `${n} ${a}${n === 1 ? "" : "s"}`;
  function add(L, get) {
    const o = {};
    SUM.forEach((k) => {
      const v = L.map((s) => get(s, k)).filter((x) => x != null);
      o[k] = v.length ? v.reduce((a, b) => a + b, 0) : null;
    });
    o.ctr = o.impressions ? (o.clicks || 0) / o.impressions : null;
    o.eng_rate = o.sessions ? (o.engaged || 0) / o.sessions : null;
    let d = 0,
      n = 0;
    L.forEach((s) => {
      const p = get(s, "position"),
        i = get(s, "impressions");
      if (p != null && i) {
        d += i;
        n += p * i;
      }
    });
    o.position = d ? n / d : null;
    return o;
  }
  const line = (L, w, k, n) =>
    Array.from(
      { length: n },
      (_, i) =>
        add(L, (s, m) => {
          const z = s.series[w];
          return z && z[m] ? z[m][i] : null;
        })[k],
    );

  // stop at the last day every site has
  // site stopped after 14 days
  async function grab(kind, id) {
    const p = `${kind}/${id}/view/`,
      src = SRC === "google" ? null : SRC,
      m = MS.join(",");
    let v = await api(url(p, { source: src, m })),
      x = {},
      near = null;
    const S = v.sites.filter((s) => s.connected && !s.unavailable && s.series && s.through);
    const N = S.find((s) => s.role === "to"),
      far = (s) => N && s !== N && Date.parse(N.through) - Date.parse(s.through) > 14 * 864e5,
      E = S.filter((s) => !far(s))
        .map((s) => s.through)
        .filter((d) => d >= v.range.start)
        .sort()[0];
    if (E && E < v.through) {
      near = await api(url(`s/${S.find((s) => s.through === E).domain}/${SUB}meta/`, { m: MS[0] }));
      const r = near.state.range === "custom" ? near.range : near.presets.find((q) => q.id === near.state.range);
      x = { range: "custom", start: r.start, end: r.end };
      v = await api(url(p, Object.assign({ source: src, m }, x)));
    }
    v.sites.forEach((s) => {
      const w = (s.warnings || [])
          .concat(v.warnings || [])
          .find((q) => /starts before the first day of data|^Data starts on/.test(q)),
        d = w && w.match(/\d+ [A-Z][a-z]{2} \d{4}/);
      s.from = s.comparable === false ? (d ? d[0] : "later") : null;
      s.ok =
        s.connected && !s.unavailable && s.series && s.through && (kind === "migrations" || s.through >= v.range.end);
    });
    v.use = v.sites.filter((s) => s.ok);
    if (kind !== "migrations") v.use.sort((a, b) => tot(b, "cur", MS[0]) - tot(a, "cur", MS[0]));
    return { v, x, near };
  }
  const sums = (v) => {
    const F = v.use.filter((s) => !s.from);
    return {
      A: add(v.use, (s, k) => tot(s, "cur", k)),
      a: add(F, (s, k) => tot(s, "cur", k)),
      b: add(F, (s, k) => tot(s, "prev", k)),
      n: F.length,
      cmp:
        v.compare &&
        F.length &&
        add(F, (s, k) => tot(s, "cur", k))[MS[0]] >= add(v.use, (s, k) => tot(s, "cur", k))[MS[0]] / 2,
    };
  };

  function spark(v, H) {
    const k = MS[0],
      n = v.buckets.length,
      L =
        v.kind === "migration"
          ? v.use.map((s) => [s.series.cur[k], s.role === "from" ? "var(--ic-orange)" : "var(--p)"])
          : [[line(v.use, "cur", k, n), "var(--p)"]],
      pv = v.kind !== "migration" && v.compare && v.use.every((s) => !s.from) ? line(v.use, "prev", k, n) : [],
      hi = Math.max(
        1,
        ...L.flatMap((l) => l[0])
          .concat(pv)
          .map((q) => q || 0),
      ),
      W = 300;
    const d = (z) => {
        let s = "",
          o = 0;
        z.forEach((q, i) => {
          if (q == null) {
            o = 0;
            return;
          }
          s += `${(o ? "L" : "M") + ((W * i) / (n - 1 || 1)).toFixed(1)} ${(H - 5 - ((H - 8) * q) / hi).toFixed(1)}`;
          o = 1;
        });
        return s;
      },
      a = 'vector-effect="non-scaling-stroke" fill="none"';
    return `<svg class="sprk" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:${H}px" aria-hidden="true">${L.length === 1 && !L[0][0].includes(null) ? `<path d="${d(L[0][0])}L${W} ${H}L0 ${H}Z" fill="var(--p)" opacity=".07"/>` : ""}${pv.length ? `<path d="${d(pv)}" ${a} stroke="#C4C7CD" stroke-width="1.25" stroke-dasharray="3 3"/>` : ""}${L.map(([z, c]) => `<path d="${d(z)}" ${a} stroke="${c}" stroke-width="2" stroke-linejoin="round"/>`).join("")}</svg>`;
  }

  // all portfolios and moves
  async function home() {
    $("page").innerHTML = `<div class="wrap gd two">${'<div class="sk hold"></div>'.repeat(2)}</div>`;
    try {
      meta = await api("overview/meta/?range=28d");
      all = { p: meta.portfolios, m: meta.migrations };
    } catch (e) {
      $("page").innerHTML =
        `<div class="wrap"><section class="card full">${empty(esc(e.message), '<button class="pill" data-again>Try again</button>')}</section></div>`;
      return;
    }
    $("sub").textContent = `${plural(all.p.length, "portfolio")}, ${plural(all.m.length, "site move")}`;
    const n = (L) => (L.length === 3 ? "three" : L.length < 5 ? "two" : "");
    const card = (o, t) =>
      `<article class="card st" data-c="${t}${o.id}"><div class="a">${t === "p" ? `<i class="dt" style="--c:${tint(o.color)}"></i>` : ico("split")}<a class="t" href="${K.all(`portfolios/?${t}=${o.id}`)}">${esc(o.name)}</a>${o.shared ? '<span class="lb">Shared</span>' : ""}${o.mine ? "" : `<span class="lb">${esc(o.owner)}</span>`}<button class="ib" data-mo="${t}${o.id}" aria-haspopup="true" aria-label="Actions for ${esc(o.name)}">${ico("more")}</button></div><div class="vw"><div class="sk" style="height:124px"></div></div><div class="f">${
        t === "p"
          ? `<span class="fvs">${o.sites
              .slice(0, 6)
              .map((d) => fav(d))
              .join(
                "",
              )}</span><span class="t">${o.sites.length === 1 ? esc(K.nm(o.sites[0])) : plural(o.sites.length, "site")}</span>`
          : `<span class="fvs">${fav(o.from)}<span class="t">${esc(o.from)}</span>${ico("arrowRight")}${fav(o.to)}<span class="t">${esc(o.to)}</span></span>`
      }</div></article>`;
    $("page").innerHTML =
      `${all.p.length ? `<div class="wrap gd ${n(all.p)}">${all.p.map((o) => card(o, "p")).join("")}</div>` : `<div class="wrap"><section class="card full">${empty("<b>No portfolios yet</b>", `<span>Put sites together to see their numbers as one.</span><button class="pill" type="button" data-new="p">${ico("plus")}New portfolio</button>`)}</section></div>`}<div class="h2"><h2>Site moves</h2><span class="sp"></span>${all.m.length ? `<button class="pill" data-new="m">${ico("plus")}Add site move</button>` : ""}</div>${all.m.length ? `<div class="wrap gd ${n(all.m)}">${all.m.map((o) => card(o, "m")).join("")}</div>` : `<div class="wrap"><section class="card full">${empty("<b>No site moves yet</b>", `<span>Follow the clicks when a site gets a new domain.</span><button class="pill" type="button" data-new="m">${ico("plus")}Add site move</button>`)}</section></div>`}`;
    const fill = async (o, t) => {
      const el = document.querySelector(`[data-c="${t}${o.id}"] .vw`);
      let h;
      try {
        const { v } = await grab(t === "p" ? "portfolios" : "migrations", o.id),
          s = v.use && v.use.length && sums(v),
          k = MS[0];
        h = s
          ? `<div class="b" style="margin-bottom:12px"><strong>${M[k].s(s.A[k])}</strong><span class="muted">clicks</span>${s.cmp ? delta(s.a[k], s.b[k], k) : ""}<span class="sp"></span><span class="muted">${day(v.range.start)} to ${day(v.range.end)}</span></div>${spark(v, 84)}`
          : `<div class="em"><b>${o.sites && !o.sites.length ? "No sites yet" : "No data yet"}</b></div>`;
      } catch (e) {
        h = `<div class="em">${esc(e.message)}</div>`;
      }
      if (el) el.innerHTML = h;
    };
    all.p.forEach((o) => fill(o, "p"));
    all.m.forEach((o) => fill(o, "m"));
  }

  // one portfolio or one move
  const keep = (src) => {
    const o = new URLSearchParams();
    o.set(MV ? "m" : "p", ONE);
    ["range", "start", "end", "cmp", "cstart", "cend", "by"].forEach((k) => qs.get(k) && o.set(k, qs.get(k)));
    if (src !== "google") o.set("src", src);
    return K.all(`portfolios/?${o}`);
  };
  const slink = (d, end, f) => {
    const o = new URLSearchParams(),
      same = end === V.range.end;
    if (same || qs.get("range") === "custom")
      ["range", "start", "end"].forEach((k) => qs.get(k) && o.set(k, qs.get(k)));
    else {
      o.set("range", "custom");
      o.set("start", V.range.start);
      o.set("end", V.range.end);
    }
    ["cmp", "cstart", "cend", "type"].forEach((k) => qs.get(k) && o.set(k, qs.get(k)));
    if (on()[0] !== MS[0]) o.set("m", on().join(","));
    qs.getAll("f")
      .concat(f || [])
      .forEach((x) => o.append("f", x));
    const p = { google: "google/", bing: "bing/", ga4: "analytics/" }[SRC];
    return `${K.all()}${d}/${p}${o.toString() ? `?${o}` : ""}`;
  };
  function frame() {
    $("here").remove();
    $("tabs").hidden = false;
    $("tabs").innerHTML = [
      ["google", "search", "Google"],
      ["bing", "bing", "Bing"],
      ["ga4", "analytics", "Analytics"],
    ]
      .map(([k, i, l]) => `<a href="${esc(keep(k))}"${k === SRC ? ' aria-current="page"' : ""}>${ico(i)}${l}</a>`)
      .join("");
    $("sub").insertAdjacentHTML("beforebegin", '<h1 id="h1">&nbsp;</h1>');
    $("kp").hidden = $("bar").hidden = false;
    $("page").innerHTML =
      `<div class="wrap"><section class="card full cc" id="cc"><div class="ch"><div class="lg" id="lg"></div><span class="sp"></span><div id="by" role="group" aria-label="Lines"></div><div id="gr" role="group" aria-label="Group by"></div><span class="tools"></span></div><div class="plot" id="plot">${K.skel(0, "chart")}</div></section><section class="card full" id="st">${K.skel(4)}</section>${G4 ? "" : `<section class="card" id="queries">${K.skel(8)}</section><section class="card" id="pages">${K.skel(8)}</section>${SRC === "google" ? `<section class="card" id="countries">${K.skel(8)}</section><section class="card" id="devices">${K.skel(8)}</section>` : ""}<section class="card full" id="counting">${K.skel(6)}</section>`}</div>`;
    room();
  }
  function title() {
    $("h1").innerHTML = `<a href="${K.all("portfolios/")}">Portfolios</a><i>/</i><span>${esc(item.name)}</span>`;
    document.title = `${item.name} | Rank by Data`;
  }
  // Google shares no searches here
  function trim(m) {
    if (!AI()) return [];
    const words = hides("device") ? /^(query|pos|brand|preset|device):/ : /^(query|pos|brand|preset):/,
      saved = (f) => (m.saved_filters || []).find((x) => f === `saved:${x.id}`),
      bad = (f) => words.test(f) || (saved(f) && new URLSearchParams(saved(f).params).getAll("f").some((x) => words.test(x))),
      F = qs.getAll("f"),
      names = F.filter(bad).map((f) => (m.chips.find((c) => c.f === f) || { label: f }).label);
    if (!names.length) return [];
    qs.delete("f");
    F.filter((f) => !bad(f)).forEach((f) => qs.append("f", f));
    K.address(`${location.pathname}?${qs}`);
    return names;
  }
  const without = (names) =>
    names.length
      ? [
          `${names.length > 1 ? `${names.length} filters` : `Filter "${names[0]}"`} removed. ${K.HIDES[qs.get("type")].why}.`,
        ]
      : [];
  let gone = [];
  async function load() {
    const me = ++seq;
    $("cc").classList.add("old");
    $("st").classList.add("old");
    try {
      const id = MV ? "migration" : "portfolio",
        about = () => api(url("overview/meta/", { source: SRC === "google" ? null : SRC, m: MS[0], [id]: ONE }));
      let [m, it] = await Promise.all([about(), api(`${KIND}/${ONE}/`)]);
      if (me !== seq) return;
      gone = trim(m);
      if (gone.length) m = await about();
      if (me !== seq) return;
      meta = m;
      item = it.item;
      title();
      $("cta").hidden = !(item.mine || item.can_edit);
      const g = await grab(KIND, ONE);
      if (me !== seq) return;
      V = g.v;
      X = g.x;
      if (g.near) ["presets", "compare_options", "range", "compare", "through"].forEach((k) => (meta[k] = g.near[k]));
      if (!off)
        off = new Set(
          MV
            ? []
            : V.use
                .slice()
                .sort((a, b) => tot(b, "cur", MS[0]) - tot(a, "cur", MS[0]))
                .slice(8)
                .map((s) => s.domain),
        );
      paint();
      draw();
      lists();
    } catch (e) {
      if (me !== seq) return;
      $("cc").classList.remove("old");
      $("st").classList.remove("old");
      $("st").hidden = true;
      const no = empty(
        esc(e.message),
        `${e.status === 404 ? "" : '<button class="pill" data-again>Try again</button> '}<a class="pill" href="${K.all("portfolios/")}">All portfolios</a>`,
      );
      if (item) $("plot").innerHTML = no;
      else {
        $("cta").hidden = $("mo").hidden = $("kp").hidden = $("bar").hidden = $("tabs").hidden = true;
        $("h1").textContent = "Portfolios";
        $("sub").hidden = true;
        $("page").innerHTML = `<div class="wrap"><section class="card full">${no}</section></div>`;
      }
      document.querySelectorAll("[data-again]").forEach((b) => (b.onclick = () => location.reload()));
    }
  }
  // dates asked for, even without data
  const asked = (m) => {
    const st = m.state,
      c = m.compare_options.find((x) => x.id === st.cmp && x.start);
    return m.compare || st.cmp === "off" ? m : { ...m, compare: c || { start: st.cstart, end: st.cend } };
  };
  function paint() {
    K.bar(asked(meta), {
      metrics: ms(),
      types: SRC === "google" && meta.search_types,
      dims: flat() ? DIMS.filter((d) => d === "page" || (AI() && /country|device/.test(d) && !hides(d))) : DIMS,
    });
    const o = on();
    document.body.style.setProperty("--mc", o.length);
    document.body.classList.toggle("mc", o.length > 2);
    K.picks($("ms"), ms(), o, (n) => set({ mt: n.join(","), by: n.length > 1 && bySite() ? "total" : qs.get("by") }));
    if ($("fs"))
      $("fs").onsubmit = async (e) => {
        e.preventDefault();
        const p = new URLSearchParams();
        qs.getAll("f").forEach((x) => p.append("f", x));
        try {
          await api("saved-filters/", {
            body: { name: e.target.name.value.trim(), site: null, source: SRC, params: p.toString() },
          });
          toast("Saved");
          load();
        } catch (x) {
          toast(x.message, 1);
        }
      };
  }
  const role = (s) =>
      s.role ? `<span class="lb${s.role === "to" ? " p" : ""}">${s.role === "to" ? "New" : "Old"}</span>` : "",
    colour = (s) => (MV ? (s.role === "to" ? "var(--p)" : "var(--ic-orange)") : LINE[V.use.indexOf(s) % LINE.length]);
  function draw() {
    $("cc").classList.remove("old");
    $("st").classList.remove("old");
    $("st").hidden = false;
    const c = V.compare,
      U = V.use,
      out = V.sites.filter((s) => !s.ok);
    $("sub").innerHTML =
      `${MV ? `${esc(K.nm(item.from))} to ${esc(K.nm(item.to))}` : plural(V.sites.length, "site")}, ${day(V.range.start, V.range.start.slice(0, 4) !== V.range.end.slice(0, 4))} to ${day(V.range.end, 1)}${X.end ? ` ${K.info(MV ? "Ends on the last day both sites have data" : "Ends on the last day every site in the table has data")}` : ""}`;
    if (!U.length) {
      $("kp").hidden = true;
      $("lg").innerHTML = "";
      $("by").innerHTML = $("gr").innerHTML = "";
      $("cc").querySelector(".tools").innerHTML = "";
      $("plot").innerHTML = empty(
        `<b>${V.sites.length ? "No data yet" : "No sites yet"}</b>`,
        "<span>Numbers show here once a site in it has data.</span>",
      );
      sites();
      $("cc").hidden = !V.sites.length;
      return;
    }
    $("cc").hidden = false;
    const s = sums(V),
      left = U.filter((x) => x.from),
      sm = on(),
      n = V.buckets.length;
    $("kp").hidden = false;
    $("kp").classList.remove("old");
    kpis(
      $("kp"),
      ms().slice(0, 4).map((k) => [
        M[k].l,
        M[k].s(s.A[k]),
        s.cmp
          ? delta(s.a[k], s.b[k], k)
          : left.length && k === MS[0]
            ? '<span class="dl flat">no earlier data</span>'
            : "",
        s.cmp && left.length
          ? `Change counts ${s.n} of ${U.length} ${U.length === 1 ? "site" : "sites"}`
          : k === "position"
            ? "Average rank, 1 is best"
            : "",
      ]),
    );
    const same = left.length > 1 && left.length === U.length && left.every((x) => x.from === left[0].from),
      w = (same ? [`Data starts ${left[0].from}`] : left.map((x) => `${K.nm(x.domain)} data starts ${x.from}`)).concat(
        out.filter((x) => x.through).map((x) => `${K.nm(x.domain)} left out, data ends ${day(x.through, 1)}`),
        MV ? U.filter((x) => x.through < V.range.end).map((x) => `${K.nm(x.domain)} data ends ${day(x.through, 1)}`) : [],
        (V.warnings || []).filter((x) => /currenc/i.test(x) && sm.includes("revenue")),
      );
    $("wn").textContent = without(gone).concat(w.join(", ")).join(" ").trim();
    $("wn").hidden = !$("wn").textContent;
    seg(
      $("by"),
      [
        ["all", MV ? "Both" : "Together"],
        ["site", MV ? "Each" : "By site"],
      ],
      bySite() ? "site" : "all",
      (k) => set({ by: k }),
    );
    K.grain($("gr"), meta, V.range.granularity);
    if (bySite()) {
      const k = sm[0],
        S = U.filter((x) => !off.has(x.domain));
      $("lg").innerHTML = U.map(
        (x) =>
          `<button aria-pressed="${!off.has(x.domain)}" data-lg="${esc(x.domain)}" style="--c:${colour(x)}"><i></i>${esc(K.nm(x.domain))}${MV ? ` <b>${x.role === "to" ? "new" : "old"}</b>` : ""}</button>`,
      ).join("");
      if (S.length)
        lines(
          $("plot"),
          S.map((x) => ({ l: K.nm(x.domain), c: colour(x), v: x.series.cur[k] })),
          k,
        );
      else $("plot").innerHTML = empty("Pick a site above");
    } else {
      const cur = {},
        prev = {},
        full = c && !left.length;
      sm.forEach((k) => {
        cur[k] = line(U, "cur", k, n);
        prev[k] = full ? line(U, "prev", k, n) : [];
      });
      K.chart($("plot"), {
        buckets: V.buckets,
        prevBuckets: V.prev_buckets,
        cur,
        prev: full ? prev : null,
        metrics: sm,
      });
      $("lg").innerHTML =
        sm.map((k) => `<span style="--c:${M[k].c}"><i></i>${M[k].l}</span>`).join("") +
        (full ? `<span class="n"><i class="d"></i>${day(c.start)} to ${day(c.end)}</span>` : "");
    }
    K.tools($("cc"), "Chart", () =>
      K.save(
        `${file()}-chart.csv`,
        [["date"].concat(U.flatMap((x) => ms().map((k) => `${K.nm(x.domain)} ${k}`)))].concat(
          V.buckets.map((b, i) =>
            [b.start].concat(U.flatMap((x) => ms().map((k) => (x.series.cur[k] ? x.series.cur[k][i] : null)))),
          ),
        ),
      ),
    );
    $("cc").querySelector(".tools button").onclick = () => K.copyImage($("cc"), `${file()}-chart`);
    sites();
  }
  const file = () => item.name.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "portfolio";
  function sites() {
    const U = V.use,
      s = sums(V),
      c = V.compare,
      off2 = V.sites.filter((x) => !x.ok),
      own = !MV && item.can_edit,
      hs = (k) => (k === on()[0] ? "" : "hs"),
      cell = (a, b, k, from) =>
        `${M[k].f(a)} ${c && !from ? delta(a, b, k) : from && k === on()[0] ? `<span class="dl flat hs">data starts ${esc(from)}</span>` : ""}`;
    const X1 = (d) =>
        own
          ? `<button class="ib" data-rm="${esc(d)}" aria-label="Remove ${esc(K.nm(d))}" data-tip="Remove">${ico("close")}</button>`
          : "",
      rows = U.length
        ? [
            [
              `<span class="cell">${MV ? "Both sites" : "All sites"}</span>`,
              ...ms().map((k) => `${M[k].f(s.A[k])} ${s.cmp && s.n === U.length ? delta(s.a[k], s.b[k], k) : ""}`),
              "",
            ],
          ].concat(
            U.slice()
              .sort((a, b) => (MV ? 0 : (tot(b, "cur", on()[0]) || 0) - (tot(a, "cur", on()[0]) || 0)))
              .map((x) => [
                `<span class="cell">${fav(x.domain)}<a class="t" href="${esc(slink(x.domain, x.through))}">${esc(K.nm(x.domain))}</a>${role(x)}</span>`,
                ...ms().map((k) => cell(tot(x, "cur", k), tot(x, "prev", k), k, x.from)),
                X1(x.domain),
              ]),
          )
        : [];
    $("st").innerHTML =
      `<div class="ch"><h3>${MV ? "Old and new site" : "Sites"}</h3>${MV ? "" : `<span class="muted">${V.sites.length}</span>`}<span class="sp"></span></div>${rows.length ? `<div class="tw">${K.table([["Site"], ...ms().map((k) => [M[k].l, hs(k)]), ...(own ? [['<span class="sr">Remove</span>', "x1"]] : [])], own ? rows : rows.map((r) => r.slice(0, -1)))}</div>` : ""}${off2.length ? `<div class="wt${off2.length > 6 ? " few" : ""}">${off2.map((x) => `<div>${fav(x.domain)}<a class="t" href="${esc(slink(x.domain, V.range.end))}">${esc(K.nm(x.domain))}</a>${role(x)}<span class="muted nt">${!x.connected ? "Not connected" : x.unavailable ? "Left out" : x.through ? `to ${day(x.through)}` : "No data yet"}</span>${X1(x.domain)}</div>`).join("")}</div>${off2.length > 6 ? `<div class="cf"><button class="lk" id="wm" type="button">Show all ${off2.length} without data</button></div>` : ""}` : rows.length ? "" : empty("<b>No sites yet</b>", own ? '<span>Pick the sites that belong in it.</span><button class="pill" type="button" data-edit>Edit portfolio</button>' : "")}`;
    if ($("wm"))
      $("wm").onclick = () => {
        $("st").querySelector(".wt").classList.remove("few");
        $("wm").parentNode.remove();
      };
  }
  // one scale for every line
  function lines(el, S, k) {
    const m = M[k],
      W = el.clientWidth - 32,
      sm = W < 560,
      H = sm ? 230 : 310,
      B = V.buckets,
      n = B.length,
      L = sm ? 36 : 46,
      R = 8,
      T = 10,
      D = 28,
      few = n < 4,
      band = (W - L - R) / n,
      x = (i) => (few ? L + (i + 0.5) * band : L + (i * (W - L - R)) / (n - 1)),
      q = (v) => {
        const p = 10 ** Math.floor(Math.log10(v || 1));
        return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((z) => z * p).find((z) => z >= v - 1e-12) || v;
      };
    const vals = S.flatMap((s) => s.v || []).filter((v) => v != null),
      top = Math.max(...vals, m.k === "pp" ? 0.0001 : 0.01),
      lo = m.flip ? Math.max(0, Math.floor(Math.min(...vals, top)) - 1) : 0,
      st = q(((m.flip ? Math.ceil(top) : top) - lo) / 4),
      hi = lo + st * 4,
      y = (v) => {
        const t = (v - lo) / (hi - lo);
        return m.flip ? T + t * (H - T - D) : H - D - t * (H - T - D);
      },
      ax = (v) =>
        m.k === "pp"
          ? `${+(100 * v).toFixed(2)}%`
          : v >= 1e6
            ? `${+(v / 1e6).toFixed(2)}M`
            : v >= 1e3
              ? `${+(v / 1e3).toFixed(1)}K`
              : String(+v.toFixed(2));
    let g = [0, 1, 2, 3, 4]
      .map((z) => {
        const v = lo + z * st;
        return `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 10}" y="${y(v) + 4}" text-anchor="end" fill="var(--muted)">${ax(v)}</text>`;
      })
      .join("");
    const tn = Math.min(sm ? 4 : 7, n);
    for (let t = 0; t < tn; t++) {
      const i = tn > 1 ? Math.round((t * (n - 1)) / (tn - 1)) : 0;
      g += `<text x="${x(i)}" y="${H - 6}" text-anchor="${few ? "middle" : t === 0 ? "start" : t === tn - 1 ? "end" : "middle"}" fill="var(--muted)">${few && !sm && B[i].end !== B[i].start ? `${day(B[i].start)} to ${day(B[i].end)}` : day(B[i].start)}</text>`;
    }
    const cut = n > 1 && B[n - 1].partial ? n - 1 : n,
      d = (v, a, b) => {
        let s = "",
          o = 0;
        v.forEach((z, i) => {
          if (z == null || i < a || i > b) {
            o = 0;
            return;
          }
          s += `${(o ? "L" : "M") + x(i).toFixed(1)} ${y(z).toFixed(1)}`;
          o = 1;
        });
        return s;
      };
    const bw = Math.min(48, (band * 0.7) / S.length);
    if (few && !m.flip)
      S.forEach((s, j) =>
        s.v.forEach((z, i) => {
          if (!z) return;
          const w = Math.max(2, bw - 3),
            h = H - D - y(z),
            r = Math.min(4, h, w / 2);
          g += `<path d="M${x(i) + (j - S.length / 2) * bw} ${H - D}v${-(h - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${h - r}z" fill="${s.c}"/>`;
        }),
      );
    (few && !m.flip ? [] : S.slice())
      .reverse()
      .forEach((s) => {
        const a = `fill="none" stroke="${s.c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"`;
        // a lone point has no line
        s.v.forEach((z, i) => {
          if (z != null && s.v[i - 1] == null && s.v[i + 1] == null)
            g += `<circle cx="${x(i)}" cy="${y(z)}" r="4" fill="${s.c}"/>`;
        });
        g += `<path d="${d(s.v, 0, cut - 1)}" ${a}/>${cut < n ? `<path d="${d(s.v, cut - 1, n)}" ${a} stroke-dasharray="1 4"/>` : ""}`;
      });
    el.innerHTML = `<svg data-live width="${W}" height="${H}" role="img" aria-label="${m.l} for each site">${g}<g class="cur" opacity="0">${few ? `<rect x="${-band / 2}" y="${T}" width="${band}" height="${H - T - D}" fill="var(--ink)" opacity=".04"/>` : `<line y1="${T}" y2="${H - D}" stroke="var(--ink-2)" stroke-opacity=".45"/>${S.map((s) => `<circle r="4.5" fill="${s.c}" stroke="#fff" stroke-width="2"/>`).join("")}`}</g></svg>`;
    const v = el.firstChild,
      c = v.querySelector(".cur");
    v.onpointermove = (e) => {
      const r = v.getBoundingClientRect(),
        i = Math.max(0, Math.min(n - 1, few ? Math.floor((e.clientX - r.left - L) / band) : Math.round(((e.clientX - r.left - L) / (W - L - R || 1)) * (n - 1)))),
        b = B[i];
      c.setAttribute("opacity", 1);
      c.setAttribute("transform", `translate(${x(i)} 0)`);
      c.querySelectorAll("circle").forEach((z, j) => z.setAttribute("cy", S[j].v[i] == null ? -99 : y(S[j].v[i])));
      showTip(
        K.card({
          title: K.when(b),
          tag: b.partial && i === n - 1 && "Not final",
          vs: m.l,
          rows: S.map((s) => ({ c: s.c, l: s.l, v: m.f(s.v[i]) })),
        }),
        r.left + x(i),
        r.top + 10,
        1,
      );
    };
    v.onpointerleave = () => {
      hideTip();
      c.setAttribute("opacity", 0);
    };
  }
  const T3 = (k) => [
      ["all", "All"],
      ["growing", "Growing"],
      ["decaying", k === MS[0] ? "Losing clicks" : "Dropping"],
    ],
    head = (t, x) =>
      `<div class="ch"><h3>${t}</h3>${x || ""}<span class="sp"></span><div role="group" aria-label="${t}"></div></div><div class="bd">${K.skel(8)}</div><div class="cf"><button class="lk" type="button" hidden>Show more</button><span class="ct"></span></div>`;
  const part = (id, x) =>
    api(
      url(
        `${KIND}/${ONE}/view/`,
        Object.assign({ source: SRC === "google" ? null : SRC, m: MS[0], section: id }, X, x),
      ),
    );
  const tap = (q) => {
    if (!q.filter) return (location.href = slink(q.site, null, `page:equals:${q.url}`));
    if (!qs.getAll("f").includes(q.filter)) set({ f: qs.getAll("f").concat(q.filter) });
    scrollTo({ top: 0 });
  };
  // the server sends 100 at most
  async function longer(id, name, o, tab, k, b) {
    let r;
    b.disabled = true;
    try {
      r = await part(id, { tab, sm: k, limit: 100 });
    } catch (e) {
      return toast(e.message, 1);
    } finally {
      b.disabled = false;
    }
    const old = V.use.every((s) => !s.from),
      d = dialog(
        "all",
        "big",
        `<div class="fw"><div class="fb"><h3>${name}</h3><span class="muted">${num(r.rows.length)} of ${num(r.total_rows)}</span><span class="sp"></span><button class="ib" data-close aria-label="Close">${ico("close")}</button></div><div class="fs">${K.table(
          [["Name"], ...ms().map((x) => [M[x].l, x === k ? "" : "hs"])],
          r.rows.map((q) => [
            `<span class="cell">${o.icon ? o.icon(q) : ""}${K.mid(o.label ? o.label(q) : q.label)}</span>`,
            ...ms().map((x) => `${M[x].f(q.cur[x])} ${old && q.prev ? delta(q.cur[x], q.prev[x], x) : ""}`),
          ]),
        )}</div></div>`,
      );
    d.querySelectorAll("tbody tr").forEach((t) => {
      t.firstChild.className = "n1";
      t.tabIndex = 0;
      t.onclick = () => {
        d.close();
        tap(r.rows[t.dataset.i]);
      };
      t.onkeydown = (e) => e.key === "Enter" && t.click();
    });
  }
  async function list(id, name, o) {
    const el = $(id);
    if (!el) return;
    const me = (el._n = (el._n || 0) + 1),
      k = on()[0],
      cm = k === MS[1] ? [MS[1], MS[0]] : [k, k === MS[0] ? MS[1] : MS[0]],
      tab = tabs[id] || "all";
    if (!el.querySelector(".ch")) el.innerHTML = head(name);
    seg(el.querySelector("[role=group]"), T3(k), tab, (t) => {
      tabs[id] = t;
      list(id, name, o);
    });
    const bd = el.querySelector(".bd");
    bd.classList.add("old");
    let r;
    try {
      r = await part(id, { tab, sm: k, limit: o.limit || 10 });
    } catch (e) {
      r = { rows: [], err: e.message };
    }
    if (me !== el._n) return;
    bd.classList.remove("old");
    const part0 = V.use.some((s) => s.from),
      early = part0 && tab !== "all",
      rows = (early ? [] : r.rows || []).map((q) => (part0 ? Object.assign(q, { prev: null }) : q)),
      why =
        r.err ||
        (r.unavailable && r.unavailable.message) ||
        r.notice ||
        (early && (r.warnings || []).find((w) => /first day of data|^Data starts on/.test(w)));
    bd.innerHTML = rows.length
      ? `<div class="ls">${K.rowsHtml(rows, cm, o)}</div>`
      : empty(
          esc(
            why ||
              (early && "No earlier data to compare with") ||
              (tab !== "all"
                ? "No matches"
                : qs.getAll("f").length
                  ? "No data with this filter"
                  : "No data in these dates"),
          ),
        );
    el.querySelector(".ct").textContent = rows.length ? `${num(rows.length)} of ${num(r.total_rows)}` : "";
    const more = el.querySelector(".cf .lk");
    more.hidden = !rows.length || rows.length >= r.total_rows;
    more.onclick = () => longer(id, name, o, tab, k, more);
    K.tools(
      el,
      name,
      rows.length
        ? () =>
            K.save(
              `${file()}-${id}.csv`,
              [["name"].concat(ms().flatMap((x) => [x, `${x}_before`]))].concat(
                rows.map((q) => [q.url || q.label].concat(ms().flatMap((x) => [q.cur[x], q.prev && q.prev[x]]))),
              ),
            )
        : null,
    );
    el.querySelector(".tools button").onclick = () => K.copyImage(el, `${file()}-${id}`);
    el.querySelectorAll(".rw").forEach((b) => (b.onclick = () => tap(rows[b.dataset.i])));
  }
  async function counting() {
    const el = $("counting"),
      G = ["1-3", "4-10", "11-20", "21+"],
      C = ["var(--p700)", "var(--p500)", "var(--p300)", "var(--p100)"];
    if (!el) return;
    if (!el.querySelector(".ch"))
      el.innerHTML = head(
        "Queries by position",
        K.info(`Queries seen each ${SRC === "bing" ? "week" : "day"}, a query on two sites counts twice`),
      ).replace(/<div class="cf">.*$/, "");
    const bd = el.querySelector(".bd");
    bd.classList.add("old");
    let r;
    try {
      r = await part("counting");
    } catch (e) {
      bd.classList.remove("old");
      bd.innerHTML = empty(esc(e.message));
      return;
    }
    bd.classList.remove("old");
    if (!r.series || !r.series.cur) {
      bd.innerHTML = empty("No data in these dates");
      return;
    }
    const ok = V.use.every((s) => !s.from);
    bd.innerHTML = `<div class="ks">${G.map((k, i) => `<div style="--c:${C[i]}"><div class="l"><i></i>${k}</div><div class="v"><strong>${short(r.avg.cur[k])}</strong>${r.avg.prev && ok ? delta(r.avg.cur[k], r.avg.prev[k], "pct") : ""}</div></div>`).join("")}</div><div class="fg"><div class="fig"></div>${K.ends(r.buckets)}</div>`;
    K.cols(
      bd.querySelector(".fig"),
      r.buckets.map((_, i) => G.map((k) => r.series.cur[k][i])),
      C,
      (i) => K.card({ title: K.when(r.buckets[i]), rows: G.map((k, j) => ({ c: C[j], l: `Position ${k}`, n: r.series.cur[k][i] })) }),
    );
    K.tools(el, "Queries by position", () =>
      K.save(
        `${file()}-queries-by-rank.csv`,
        [["date"].concat(G)].concat(r.buckets.map((b, i) => [b.start].concat(G.map((k) => r.series.cur[k][i])))),
      ),
    );
    el.querySelector(".tools button").onclick = () => K.copyImage(el, `${file()}-queries-by-rank`);
  }
  // cards these results can fill
  function room() {
    const no = !flat() ? [] : ["queries", "counting"].concat(!AI() ? ["countries", "devices"] : hides("device") ? ["devices"] : []);
    ["queries", "pages", "countries", "devices", "counting"].forEach(
      (i) => $(i) && ($(i).hidden = (V && !V.use.length) || no.includes(i)),
    );
    if ($("pages")) $("pages").classList.toggle("full", flat() && !(AI() && hides("device")));
  }
  function lists() {
    if (G4) return;
    room();
    if (!V.use.length) return;
    if (!flat()) list("queries", "Queries", { rank: 1 });
    list("pages", "Pages", { label: (r) => (K.path(r.url) === "/" ? "Home page" : K.path(r.url)), icon: (r) => fav(r.site) });
    if (flat() && !AI()) return;
    const lone = AI() && hides("device");
    // same height as devices
    list("countries", "Countries", { icon: K.flag, ...(!lone && { limit: 4 }) });
    if (lone) return;
    list("devices", "Devices", { icon: (r) => ico((r.code || "").toLowerCase()).replace('class="i"', 'class="i g"') });
    if (!flat()) counting();
  }

  // add, change, delete
  const need = async () => {
    if (!meta) meta = await api("overview/meta/?range=28d");
    if (!all.sites)
      all.sites = [
        ...new Set(
          (await api("overview/cards/?range=28d&hidden=1")).cards.map((c) => [c.has_data ? 0 : 1, c.domain].join("|")),
        ),
      ]
        .sort()
        .map((x) => x.slice(2));
  };
  async function edit(o, pre) {
    o = o === undefined && PF ? item : o || null;
    try {
      await need();
    } catch (e) {
      return toast(e.message, 1);
    }
    const sel = new Set(o ? o.sites : pre || []),
      U = meta.share_users || [],
      w = new Set((o && o.shared_with) || []),
      col = o ? slot(o.color)[0] : PAL[0][0];
    const d = dialog(
      "ed",
      "sm",
      `<form class="fm" novalidate><h3>${o ? "Edit portfolio" : "New portfolio"}</h3><label>Name<input class="in" name="name" maxlength="60" autocomplete="off" value="${esc(o ? o.name : "")}"></label><div class="form0"><span class="muted" style="font-size:13px">Colour</span><div class="sws" role="radiogroup" aria-label="Colour">${[...new Set([...PAL, slot(col)])].map(([c, v], i) => `<label style="--c:${v}"><input type="radio" name="color" value="${c}" aria-label="Colour ${i + 1}"${c === col ? " checked" : ""}></label>`).join("")}</div></div><div class="form0"><span class="muted r" style="font-size:13px"><span>Sites</span><span id="ec"></span></span><input class="in" type="search" id="eq" placeholder="Find a site" aria-label="Find a site" autocomplete="off"><div class="pick" id="ep">${all.sites
        .slice()
        .sort((a, b) => sel.has(b) - sel.has(a))
        .map(
          (s) =>
            `<label class="ck" data-s="${esc(K.nm(s).toLowerCase())}"><input type="checkbox" name="site" value="${esc(s)}"${sel.has(s) ? " checked" : ""}>${fav(s)}<span class="t">${esc(K.nm(s))}</span></label>`,
        )
        .join(
          "",
        )}<p class="muted" id="e0" style="margin:0;padding:8px" hidden>No site matches</p></div></div>${admin ? `<div class="form0"><span class="muted" style="font-size:13px">Who can see it</span><div id="who"><label class="ck"><input type="checkbox" name="shared"${o && o.shared ? " checked" : ""}><span class="t">All admins</span></label>${U.map((u) => `<label class="ck"><input type="checkbox" name="who" value="${u.id}"${w.has(u.id) ? " checked" : ""}><span class="t">${esc(u.username)}</span></label>`).join("")}</div></div>` : ""}<p class="er" role="alert" hidden></p><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">${o ? "Save" : "Create"}</button></div></form>`,
    );
    const f = d.querySelector("form"),
      cnt = () => ($("ec").textContent = `${f.querySelectorAll("[name=site]:checked").length} chosen`);
    cnt();
    $("ep").onchange = cnt;
    $("eq").oninput = (e) => {
      const q = e.target.value.trim().toLowerCase();
      let n = 0;
      d.querySelectorAll("#ep .ck").forEach((l) => (l.hidden = !!q && !l.dataset.s.includes(q)) || n++);
      $("e0").hidden = n > 0;
    };
    $("eq").onkeydown = (e) => {
      if (e.key === "Enter") e.preventDefault();
    };
    (o && PF ? $("eq") : f.name).focus();
    f.onsubmit = (e) => {
      e.preventDefault();
      const c = f.querySelector("[name=color]:checked").value,
        S = [...f.querySelectorAll("[name=site]:checked")].map((i) => i.value),
        body = { name: f.elements.name.value.trim(), sites: S };
      if (admin) body.shared = f.shared.checked;
      if (!o || c !== col) body.color = c;
      if (U.length) body.shared_with = [...f.querySelectorAll("[name=who]:checked")].map((i) => +i.value);
      if (!body.name) return bad(f, "Type a name");
      if (!o && !S.length) return bad(f, "Pick at least one site");
      send(f, `portfolios/${o ? `${o.id}/` : ""}`, o ? "PATCH" : "POST", body, (r) => {
        d.close();
        toast(o ? "Saved" : "Portfolio created");
        done(r.item, "p", o);
      });
    };
  }
  async function editMove(o) {
    o = o === undefined && MV ? item : o || null;
    try {
      await need();
    } catch (e) {
      return toast(e.message, 1);
    }
    const opt = (v) =>
      `<option value="">Pick a site</option>${all.sites
        .filter((s) => !K.isSocial(s))
        .sort()
        .map((s) => `<option${s === v ? " selected" : ""}>${esc(s)}</option>`)
        .join("")}`;
    const d = dialog(
        "ed",
        "sm",
        `<form class="fm" novalidate><h3>${o ? "Edit site move" : "Add site move"}</h3><label>Name<input class="in" name="name" maxlength="60" autocomplete="off" value="${esc(o ? o.name : "")}"></label><label>Old domain<select class="in" name="from">${opt(o && o.from)}</select></label><label>New domain<select class="in" name="to">${opt(o && o.to)}</select></label>${admin ? `<label class="ck" style="padding:0"><input type="checkbox" name="shared"${o && o.shared ? " checked" : ""}><span class="t">All admins can see it</span></label>` : ""}<p class="er" role="alert" hidden></p><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">${o ? "Save" : "Add"}</button></div></form>`,
      ),
      f = d.querySelector("form");
    f.elements.name.focus();
    f.onsubmit = (e) => {
      e.preventDefault();
      const b = { name: f.elements.name.value.trim(), from: f.from.value, to: f.to.value };
      if (admin) b.shared = f.shared.checked;
      if (!b.name) return bad(f, "Type a name");
      if (!b.from || !b.to || b.from === b.to) return bad(f, "Pick two different sites");
      send(f, `migrations/${o ? `${o.id}/` : ""}`, o ? "PATCH" : "POST", b, (r) => {
        d.close();
        toast(o ? "Saved" : "Site move added");
        done(r.item, "m", o);
      });
    };
  }
  const bad = (f, t) => {
      const e = f.querySelector(".er");
      e.textContent = t;
      e.hidden = false;
    },
    send = async (f, p, method, body, ok) => {
      const b = f.querySelector(".go");
      b.disabled = true;
      try {
        ok(await api(p, { method, body }));
      } catch (e) {
        bad(f, e.message);
      }
      b.disabled = false;
    };
  function done(it, t, old) {
    if (ONE) {
      item = it;
      off = null;
      load();
    } else if (old) home();
    else location.href = K.all(`portfolios/?${t}=${it.id}`);
  }
  function kill(o, t) {
    const d = dialog(
      "ed",
      "sm",
      `<form class="fm"><h3>Delete ${esc(o.name)}?</h3><span class="muted">${t === "p" ? "The sites in it stay." : "Both sites stay."}</span><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="dk" id="dy">Delete</button></div></form>`,
    );
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api(`${(t === "p" ? "portfolios/" : "migrations/") + o.id}/`, { method: "DELETE" });
        d.close();
        if (ONE) {
          K.later(`${o.name} deleted`);
          location.replace(K.all("portfolios/"));
        } else {
          toast("Deleted");
          home();
        }
      } catch (x) {
        toast(x.message, 1);
      }
    };
  }
  let from = null;
  const shutMenu = (back) => {
    if ($("sm")) {
      $("sm").remove();
      if (back && from && from.isConnected) from.focus();
    }
  };
  function menuAt(b, o, t) {
    if ($("sm") && from === b) return shutMenu(1);
    shutMenu();
    from = b;
    const can = t === "p" ? o.can_edit || o.mine : o.mine;
    document.body.insertAdjacentHTML(
      "beforeend",
      `<div class="pop" id="sm" role="menu" style="position:fixed;z-index:90;min-width:220px">${
        can
          ? [
              ["edit", "edit", t === "p" ? "Edit portfolio" : "Edit site move"],
              ...(admin ? [["share", "share", o.shared ? "Make private" : "Share with admins"]] : []),
              ["del", "trash", "Delete"],
            ]
              .map(
                ([k, i, l]) =>
                  `<button class="o" role="menuitem" data-a="${k}">${ico(i)}<span class="t">${l}</span></button>`,
              )
              .join("")
          : `<div class="none">Only ${esc(o.owner)} can change it</div>`
      }</div>`,
    );
    const s = $("sm");
    K.place(s, b);
    if (s.querySelector("button")) s.querySelector("button").focus();
    s.onkeydown = (e) => {
      const B = [...s.querySelectorAll("button")],
        i = B.indexOf(document.activeElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        B[(i + (e.key === "ArrowDown" ? 1 : B.length - 1)) % B.length].focus();
      }
      if (e.key === "Tab") shutMenu();
    };
    s.onclick = async (e) => {
      const x = e.target.closest("button");
      if (!x) return;
      shutMenu();
      if (x.dataset.a === "edit") return t === "p" ? edit(o) : editMove(o);
      if (x.dataset.a === "del") return kill(o, t);
      try {
        const z = await api(`${(t === "p" ? "portfolios/" : "migrations/") + o.id}/`, {
          method: "PATCH",
          body: { shared: !o.shared },
        });
        toast(z.item.shared ? "Shared with admins" : "Private");
        if (ONE) item = z.item;
        else home();
      } catch (y) {
        toast(y.message, 1);
      }
    };
  }
  document.addEventListener("click", async (e) => {
    const t = (s) => e.target.closest(s);
    let x;
    if ((x = t("[data-mo]"))) {
      const k = x.dataset.mo[0],
        o = all[k].find((y) => String(y.id) === x.dataset.mo.slice(1));
      return menuAt(x, o, k);
    }
    if ((x = t("#mo"))) return item && menuAt(x, item, MV ? "m" : "p");
    if (!t("#sm")) shutMenu();
    if (t("[data-again]")) return home();
    if (t("[data-edit]")) return edit();
    if ((x = t("[data-new]"))) return x.dataset.new === "p" ? edit(null) : editMove(null);
    if ((x = t("[data-lg]"))) {
      const d = x.dataset.lg;
      off.has(d) ? off.delete(d) : off.add(d);
      draw();
      const b = document.querySelector(`[data-lg="${CSS.escape(d)}"]`);
      if (b) b.focus();
      return;
    }
    if ((x = t("[data-rm]"))) {
      x.disabled = true;
      try {
        const r = await api(`portfolios/${ONE}/sites/${encodeURIComponent(x.dataset.rm)}/`, { method: "DELETE" });
        toast(`Removed ${x.dataset.rm}`);
        done(r.item, "p", item);
      } catch (y) {
        x.disabled = false;
        toast(y.message, 1);
      }
      return;
    }
    if ((x = t("#st tbody tr")) && !t("a, button")) {
      const a = x.querySelector("a");
      if (a) a.click();
    }
  });
  document.addEventListener("keydown", (e) => e.key === "Escape" && shutMenu(1));
  addEventListener("scroll", () => shutMenu(), { passive: true });
  K.on((ch) => {
    if (Object.keys(ch).every((k) => k === "by" || k === "mt")) {
      if (ch.by === "site" && on().length > 1) return set({ mt: on()[0] });
      paint();
      draw();
      if ("mt" in ch) lists();
    } else load();
  });
  K.resize(() => {
    if (ONE && V) {
      draw();
      if (!flat()) counting();
    }
  });
  $("cta").onclick = () => (MV ? editMove() : PF ? edit() : edit(null));
  if (ONE) {
    frame();
    load();
  } else {
    home().then(() => {
      const n = qs.get("new");
      if (n) {
        K.address(K.all("portfolios/"));
        if (n === "move") editMove(null);
        else edit(null, n === "1" ? [] : [n]);
      }
    });
  }
})();
