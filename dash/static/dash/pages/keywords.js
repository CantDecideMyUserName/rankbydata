(function () {
  const { $, esc, num, short, day, mid, ico, info, delta, menu, site, qs, sapi, go, cols, ends, tools, save, toast, dialog, skel, empty } = K,
    LV = K.live;
  const MINE = ["show", "t", "group", "only", "q", "s", "d", "p", "iq", "is", "id", "ip"],
    PER = 50,
    IDEAS = 25,
    START = 20,
    TOP = [
      ["1 to 3", "var(--p700)"],
      ["4 to 10", "var(--p500)"],
      ["11 to 20", "var(--p300)"],
      ["21 and lower", "var(--p100)"],
    ],
    ONLY = {
      all: ["All keywords", () => true],
      up: ["Moved up", (k) => move(k) > 0],
      down: ["Moved down", (k) => move(k) < 0],
      top3: ["Top 3", (k) => within(k.cur, 3)],
      top10: ["Top 10", (k) => within(k.cur, 10)],
      none: ["No data", (k) => k.cur.position == null],
    };
  const P = (k, d) => qs.get(k) || d || "",
    put = (o) => K.set(o),
    tab = () => (P("show") === "suggested" || P("t") === "suggestions" ? "suggested" : P("show") === "live" && !K.social ? "live" : "all"),
    one = (n, a) => `${num(n)} ${a[n === 1 ? 0 : 1]}`,
    KW = ["keyword", "keywords"],
    word = (t) => go(`keyword/?${new URLSearchParams({ q: t })}`),
    google = (t) => `https://www.google.com/search?${new URLSearchParams({ q: t, pws: 0 })}`,
    pos = (v) => (v == null ? '<span class="z">-</span>' : v.toFixed(1)),
    within = (m, n) => !!m && m.position != null && m.position <= n,
    move = (k) => (k.cur.position == null || !k.prev || k.prev.position == null ? 0 : +(k.prev.position - k.cur.position).toFixed(1)),
    band = (p) => (p == null ? -1 : p <= 3 ? 0 : p <= 10 ? 1 : p <= 20 ? 2 : 3),
    addr = (p) => (p ? `<a class="t" href="${esc(p.key)}" target="_blank" rel="noopener" title="${esc(p.key)}">${p.label === "/" ? "Home page" : mid(p.label)}</a>` : "");
  // filters belong to Performance
  if (qs.has("f")) {
    qs.delete("f");
    K.address(`?${qs}`);
  }
  let meta,
    B = null,
    ideas = null,
    run = 0,
    sel = new Set(),
    pick = new Set();
  const send = (path, method, body) => sapi(path, {}, { method, body, state: false }),
    bad = (e) => toast(e.message, 1),
    group = (id) => B.groups.find((g) => g.id === id),
    inGroup = () => {
      const g = P("group");
      return B.items.filter((k) => !g || (g === "none" ? !k.group : String(k.group) === g));
    };
  const undoToast = (text, fn) => {
    toast(text);
    const e = [...document.querySelectorAll(".toast")].pop().cloneNode();
    document.querySelectorAll(".toast").forEach((x) => x.remove());
    e.className = "toast un";
    e.innerHTML = `<span>${esc(text)}</span><button type="button">Undo</button>`;
    document.body.append(e);
    const t = setTimeout(() => e.remove(), 9000);
    e.querySelector("button").onclick = async () => {
      clearTimeout(t);
      e.remove();
      try {
        await fn();
        toast("Undone");
        await all();
      } catch (x) {
        bad(x);
      }
    };
  };

  // tabs, back button works
  const link = (id) => {
    const x = K.state();
    if (id !== "all") x.append("show", id);
    const s = x.toString();
    return location.pathname + (s ? `?${s}` : "");
  };
  const reread = () => {
    [...qs.keys()].forEach((k) => qs.delete(k));
    new URLSearchParams(location.search).forEach((v, k) => qs.append(k, v));
  };
  function drawTabs() {
    $("tb").innerHTML = [
      ["all", "Keywords", B && B.items && B.items.length],
      K.social ? 0 : ["live", "Live positions", LV.count()],
      ["suggested", "Suggested", ideas && ideas.length],
    ]
      .filter(Boolean)
      .map(
        ([id, l, n]) =>
          `<a href="${esc(link(id))}" data-t="${id}"${id === tab() ? ' aria-current="page"' : ""}>${l}${n == null ? "" : ` <small>${num(n)}</small>`}</a>`,
      )
      .join("");
    cta();
  }
  const jump = (id) => {
    K.address(link(id), 1);
    reread();
    turn();
  };
  const turn = () => {
    drawTabs();
    B ? draw() : all();
  };
  $("tb").onclick = (e) => {
    const a = e.target.closest("a");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    if (!a.hasAttribute("aria-current")) jump(a.dataset.t);
  };
  K.onBack(() => {
    const old = K.state().toString();
    reread();
    old === K.state().toString() ? turn() : all();
  });

  const choosing = () => tab() === "suggested" || (B && B.items && !B.items.length);
  function cta() {
    const b = $("cta"),
      n = choosing() ? pick.size : 0;
    if (tab() === "live" && LV.spends() && B && B.items && B.items.length) {
      b.innerHTML = `${ico("refresh")}<span>Check<span class="hs"> positions</span> now</span>`;
      b.onclick = () => (P("group") ? LV.check(inGroup(), `Check ${one(inGroup().length, KW)}`) : LV.check());
      return;
    }
    b.innerHTML = `${ico("plus")}<span>Add${n ? ` ${num(n)}` : ""}<span class="hs"> ${n === 1 ? KW[0] : KW[1]}</span></span>`;
    b.onclick = n ? () => track(b) : addBox;
  }

  const why = () => {
    if (!meta.site.gsc || !meta.earliest) return K.nodata("google", meta.site.gsc);
  };
  const stop = (h) => {
    $("kp").hidden = $("bar").hidden = true;
    $("wr").classList.remove("old");
    $("wr").innerHTML = `<section class="card full">${h}</section>`;
  };

  async function all() {
    const n = ++run;
    drawTabs();
    document.querySelectorAll("#wr, #kp").forEach((x) => x.classList.toggle("old", !!B));
    let m, b;
    try {
      [m, b] = await Promise.all([sapi("meta/"), sapi("tracked-keywords/")]);
    } catch (e) {
      if (n !== run) return;
      B = null;
      stop(empty(esc(e.message), '<button class="pill" id="again" type="button">Try again</button>'));
      $("again").onclick = all;
      return;
    }
    if (n !== run) return;
    meta = m;
    B = b;
    const ids = new Set(B.items.map((k) => k.id));
    sel = new Set([...sel].filter((x) => ids.has(x)));
    if (P("group") && P("group") !== "none" && !group(+P("group"))) {
      qs.delete("group");
      K.address(`?${qs}`);
    }
    K.note(b);
    $("sub").textContent = meta.range ? K.dates(meta.range) : "";
    document.querySelectorAll("#wr, #kp").forEach((x) => x.classList.remove("old"));
    if (meta.earliest && meta.site.gsc) lookFor(n);
    draw();
    // slower tools never hold the page
    if (!K.social) LV.load().then(() => n === run && draw());
  }
  async function lookFor(n) {
    let r;
    try {
      r = await sapi("keyword-ideas/", { range: "3m", cmp: "off" }, { state: false });
    } catch (e) {
      if (n === run && $("ideas")) K.failed($("ideas"), e, () => lookFor(run));
      return;
    }
    if (n !== run) return;
    const first = !ideas;
    ideas = r.items;
    pick = new Set([...pick].filter((q) => ideas.some((x) => x.query === q)));
    // a new site starts with some
    if (first && !B.items.length) ideas.slice(0, START).forEach((x) => pick.add(x.query));
    drawTabs();
    if ($("ideas")) ideaList();
  }

  function draw() {
    drawTabs();
    const no = why();
    if (no) return stop(no);
    const some = tab() !== "suggested" && B.items.length;
    $("bar").hidden = $("kp").hidden = !some;
    $("sub").textContent = !some ? "Queries from the last 3 months" : meta.range ? K.dates(meta.range) : "";
    if (!some) {
      $("wr").innerHTML =
        (tab() !== "suggested"
          ? `<section class="full note0"><h2>Start with these keywords</h2><p>These queries already bring people to your site. Add the ones you want to follow, or type your own.</p></section>`
          : "") + `<section class="card tl full" id="ideas"></section>`;
      return ideaList();
    }
    if (tab() === "live") {
      topBar();
      return LV.page(HELP);
    }
    if (!$("words"))
      $("wr").innerHTML =
        '<section class="card tl w8" id="ranks"></section><section class="card tl w4" id="groups"></section><section class="card tl full" id="words"></section>';
    topBar();
    numbers();
    ranks();
    groups();
    table();
  }

  function topBar() {
    K.bar(meta, { filters: false });
    const g = P("group"),
      d = document.createElement("details"),
      n = (f) => num(B.items.filter(f).length);
    $("b-cmp").after(d);
    menu(
      d,
      "folder",
      g === "none" ? "No group" : g ? esc(group(+g).name) : "All groups",
      [["", "All groups", num(B.items.length)]].concat(
        B.groups.length ? [null] : [],
        B.groups.map((x) => [String(x.id), esc(x.name), n((k) => k.group === x.id)]),
        [["none", "No group", n((k) => !k.group)]],
      ),
      g,
      (k) => put({ group: k || null, p: null }),
      { active: !!g },
    );
  }
  function numbers() {
    const L = inGroup(),
      on = B.compare,
      at = (n) => L.filter((k) => within(k.cur, n)).length,
      was = (n) => (on ? delta(at(n), L.filter((k) => within(k.prev, n)).length, "abs") : ""),
      moved = (s) => (on ? num(L.filter((k) => s * move(k) > 0).length) : "-");
    K.kpis($("kp"), [
      ["Keywords", num(L.length)],
      ["In top 3", num(at(3)), was(3)],
      ["In top 10", num(at(10)), was(10)],
      ["Moved up", moved(1), "", "Average position is better than in the dates you compare with"],
      ["Moved down", moved(-1), "", "Average position is worse than in the dates you compare with"],
    ]);
  }

  // stacked columns, one for each day
  function ranks() {
    const el = $("ranks");
    if (!el) return;
    const L = inGroup(),
      BK = B.buckets,
      unit = B.granularity,
      now = TOP.map((_, i) => L.filter((k) => band(k.cur.position) === i).length),
      was = B.compare && TOP.map((_, i) => L.filter((k) => k.prev && band(k.prev.position) === i).length),
      stacks = BK.map((_, i) => {
        const c = [0, 0, 0, 0];
        L.forEach((k) => {
          const b = band(k.series[i]);
          if (b >= 0) c[b]++;
        });
        return c;
      });
    el.innerHTML = `<div class="ch"><h3>Keywords by position</h3>${info(`The numbers are averages for all the dates.|A column counts the keywords people saw that ${unit}`)}<span class="sp"></span><span class="tools"></span></div><div class="ks">${TOP.map(
      ([l, c], i) =>
        `<div style="--c:${c}"><div class="l"><i></i>${l}</div><div class="v"><strong>${num(now[i])}</strong>${was ? delta(now[i], was[i], "abs") : ""}</div></div>`,
    ).join("")}</div><div class="fg"><div class="fig" style="min-height:190px"></div>${ends(BK)}</div>`;
    if (stacks.some((c) => c.some(Boolean)))
      cols(
        el.querySelector(".fig"),
        stacks,
        TOP.map((t) => t[1]),
        (i) =>
          K.card({
            title: K.when(BK[i]),
            vs: "Keywords",
            rows: TOP.map(([l, c], k) => ({ c, l: `Position ${l}`, n: stacks[i][k] })).concat({
              l: "Not seen",
              n: L.length - stacks[i].reduce((a, b) => a + b, 0),
              sum: 1,
            }),
          }),
      );
    else el.querySelector(".fig").innerHTML = empty("Nobody saw these keywords in these dates");
    tools(el, "Keywords by position", () =>
      save(`${site}-keywords-by-position.csv`, [["date"].concat(TOP.map((t) => t[0]))].concat(stacks.map((c, i) => [BK[i].start].concat(c)))),
    );
  }

  function groups() {
    const el = $("groups"),
      on = P("group"),
      row = (id, name, g) => {
        const L = B.items.filter((k) => (g ? k.group === g.id : !k.group)),
          is = on === id;
        return `<div class="${is ? "on" : ""}" data-g="${id}">${g ? `<button class="ib str" type="button" data-star aria-pressed="${g.priority}" aria-label="Star ${esc(name)}" data-tip="${g.priority ? "Starred groups come first" : "Star it to put it first"}">${ico("star")}</button>` : ""}<button class="gn${g ? "" : " no"}" type="button" data-go aria-pressed="${is}" title="${is ? "Show all groups" : "Show only this group"}"><span class="t">${esc(name)}</span>${is ? ico("close") : ""}</button><span><b>${num(L.filter((k) => within(k.cur, 10)).length)}</b> of ${num(L.length)}</span><span>${short(L.reduce((n, k) => n + k.cur.clicks, 0))}</span>${g ? `<button class="ib" type="button" data-edit aria-label="Edit ${esc(name)}" data-tip="Edit">${ico("edit")}</button>` : "<i></i>"}</div>`;
      };
    el.innerHTML = `<div class="ch"><h3>Groups</h3><span class="sp"></span><button class="pill" id="ga" type="button">${ico("plus")}New group</button></div>${
      B.groups.length
        ? `<div class="gp0"><div class="hg"><i></i><i></i><span>In top 10</span><span>Clicks</span><i></i></div>${B.groups.map((g) => row(String(g.id), g.name, g)).join("")}${B.items.some((k) => !k.group) ? row("none", "No group") : ""}</div>`
        : empty("No groups yet", "<span>Group keywords by product, service or place to follow each one alone.</span>")
    }`;
    $("ga").onclick = () => groupBox();
    el.querySelectorAll("[data-g]").forEach((r) => {
      const id = r.dataset.g,
        g = group(+id);
      r.querySelector("[data-go]").onclick = () => put({ group: on === id ? null : id, p: null });
      if (!g) return;
      r.querySelector("[data-star]").onclick = () => keep(() => send(`keyword-groups/${id}/`, "PATCH", { priority: !g.priority }), g.priority ? "Star removed" : "Starred");
      r.querySelector("[data-edit]").onclick = () => groupBox(g);
    });
  }

  const VAL = {
      name: (k) => k.text,
      position: (k) => k.cur.position,
      change: (k) => (k.prev && k.prev.position != null && k.cur.position != null ? move(k) : null),
      best: (k) => k.best,
      clicks: (k) => k.cur.clicks,
      impressions: (k) => k.cur.impressions,
      volume: LV.volume,
      live: (k) => LV.place(LV.row(k)),
      group: (k) => (k.group ? group(k.group).name.toLowerCase() : null),
      query: (x) => x.query,
      worth: (x) => -ideas.indexOf(x),
    },
    UP = ["name", "query", "position", "best", "group", "live"],
    side = (s, d) => (d ? (d === "asc" ? 1 : -1) : UP.includes(s) ? 1 : -1),
    order = (L, s, d, f) => {
      const v = f || VAL[s];
      return L.sort((a, b) => {
        const x = v(a),
          y = v(b);
        if (x == null || y == null) return (x == null) - (y == null) || (a.text || a.query).localeCompare(b.text || b.query);
        return (x < y ? -1 : x > y ? 1 : 0) * d || (b.cur ? b.cur.impressions - a.cur.impressions : 0);
      });
    },
    th = (C, s, d) =>
      `<thead><tr>${C.map(
        (c) =>
          `<th scope="col" class="${c.c || ""}"${c.w ? ` style="width:${c.w}px"` : ""}${c.k && s === c.k ? ` aria-sort="${d > 0 ? "ascending" : "descending"}"` : ""}>${c.k ? `<button type="button" data-s="${c.k}" aria-pressed="${s === c.k}">${c.l}${s === c.k ? (d > 0 ? " ↑" : " ↓") : ""}</button>` : c.l || ""}${c.t ? info(c.t) : ""}</th>`,
      ).join("")}</tr></thead>`,
    sorter = (el, s, d, ks, kd, kp) =>
      el.querySelectorAll("[data-s]").forEach(
        (b) =>
          (b.onclick = () => {
            const n = b.dataset.s,
              flip = s === n ? -d : side(n);
            put({ [ks]: n, [kd]: flip === side(n) ? null : flip > 0 ? "asc" : "desc", [kp]: null });
            const again = document.querySelector(`#${el.id} [data-s="${n}"]`);
            if (again) again.focus();
          }),
      ),
    search = (q, key, page) => {
      if (q.value.trim() !== P(key) && (!q.t || document.activeElement !== q)) q.value = P(key);
      q.oninput = () => {
        clearTimeout(q.t);
        q.t = setTimeout(() => ((q.t = 0), put({ [key]: q.value.trim() || null, [page]: null })), 200);
      };
    },
    pager = (el, total, per, key, words) => {
      const pages = Math.max(1, Math.ceil(total / per)),
        page = Math.min(pages, Math.max(1, +P(key, 1) || 1)),
        f = el.querySelector(".cf");
      f.hidden = !total;
      f.querySelector(".ct").textContent = pages > 1 ? `${num((page - 1) * per + 1)} to ${num(Math.min(total, page * per))} of ${num(total)}` : one(total, words);
      f.querySelector(".pg").innerHTML =
        pages > 1 ? `<button class="pill" type="button"${page < 2 ? " disabled" : ""}>Back</button><button class="pill" type="button"${page >= pages ? " disabled" : ""}>Next</button>` : "";
      f.querySelectorAll(".pg button").forEach(
        (b, i) =>
          (b.onclick = () => {
            put({ [key]: page + (i ? 1 : -1) });
            el.scrollIntoView({ block: "start" });
          }),
      );
      return (page - 1) * per;
    };
  // up means closer to first
  const line = (v) => {
    const p = v.map((y, i) => [i, y]).filter((x) => x[1] != null);
    if (p.length < 2) return "";
    const a = p.map((x) => x[1]),
      lo = Math.min(...a),
      hi = Math.max(...a),
      W = 88,
      H = 26,
      y = (z) => 3 + (hi - lo < 0.05 ? 0.5 : (z - lo) / (hi - lo)) * (H - 6),
      x = (i) => 2 + (i * (W - 6)) / (v.length - 1),
      e = p[p.length - 1];
    return `<svg width="${W}" height="${H}" aria-hidden="true"><path d="${p.map((z, i) => `${(i ? "L" : "M") + x(z[0]).toFixed(1)} ${y(z[1]).toFixed(1)}`).join("")}" fill="none" stroke="var(--p400)" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${x(e[0]).toFixed(1)}" cy="${y(e[1]).toFixed(1)}" r="2.5" fill="var(--p)"/></svg>`;
  };

  const shown = () => {
    const w = P("q").toLowerCase(),
      s = VAL[P("s")] ? P("s") : "clicks",
      d = side(s, P("d")),
      f = (ONLY[P("only")] || ONLY.all)[1];
    return [
      order(
        inGroup().filter((k) => f(k) && (!w || k.text.includes(w) || (k.page && k.page.label.toLowerCase().includes(w)))),
        s,
        d,
      ),
      s,
      d,
    ];
  };
  const pageOf = (L) => {
    const p = Math.min(Math.max(1, Math.ceil(L.length / PER)), Math.max(1, +P("p", 1) || 1));
    return L.slice((p - 1) * PER, p * PER);
  };
  function table() {
    const el = $("words");
    if (!el) return;
    if (!el.querySelector(".bd")) {
      el.innerHTML =
        '<div class="ch"><h3>Keywords</h3><span class="sp"></span><button class="pill ex" type="button" id="tv" data-tip="Get search volume" hidden></button><details id="ts"></details><input class="in" type="search" id="tq" placeholder="Search keywords" aria-label="Search keywords" autocomplete="off"><span class="tools"></span></div><div id="tw0" hidden></div><div class="bd" id="tt"></div><div class="cf" hidden><span class="ct"></span><span class="pg"></span></div><div class="act" id="ta" hidden></div>';
      $("tt").onclick = rowClick;
    }
    search($("tq"), "q", "p");
    $("tv").hidden = !LV.fills();
    $("tv").innerHTML = `${ico("search")}<span class="hs">Get volume</span>`;
    $("tv").onclick = () => LV.fill(P("group") ? inGroup() : null);
    LV.use(HELP);
    LV.progress($("tw0"));
    const L0 = inGroup(),
      only = ONLY[P("only")] ? P("only") : "all";
    menu(
      $("ts"),
      "filter",
      ONLY[only][0],
      Object.entries(ONLY).map(([k, [l, f]]) => [k, l, num(L0.filter(f).length), !B.compare && (k === "up" || k === "down")]),
      only,
      (k) => put({ only: k === "all" ? null : k, p: null }),
      { active: only !== "all" },
    );
    const [L, s, d] = shown(),
      bd = $("tt");
    if (!L.length) {
      bd.innerHTML = empty(P("q") ? "No keyword has these words" : "No keyword fits this choice", '<button class="pill" type="button" id="cl">Show all</button>');
      $("cl").onclick = () => put({ q: null, only: null, p: null });
      el.querySelector(".cf").hidden = true;
      return marks();
    }
    const from = pager(el, L.length, PER, "p", KW),
      V = L.slice(from, from + PER),
      volumes = V.some(LV.asked),
      live = LV.some(),
      mx = Math.max(...L.map((k) => k.cur.clicks), 1),
      o = !!B.compare,
      dl = (k, m) => (o && k.prev ? delta(k.cur[m], k.prev[m], m) : ""),
      C = [
        { c: "w", w: 44, l: '<input type="checkbox" id="tall" aria-label="Tick all on this page">' },
        { k: "name", l: "Keyword", c: "nc" },
        { k: "position", l: "Position", w: 80, c: "x" },
        live && { k: "live", l: "Live", w: 74, c: "p2", t: "One Google search made at the last check. Position is the average of what people saw" },
        { k: "change", l: "Change", w: 74, c: "mv" },
        { k: "best", l: "Best", w: 74, c: live ? "p1 p0" : "p1", t: "Best week in these dates" },
        { l: "Trend", w: 102, c: "p1", t: "Position over these dates, up is better" },
        { k: "clicks", l: "Clicks", w: 94, c: "p2" },
        { k: "impressions", l: "Impressions", w: 112, c: "p2" },
        volumes && { k: "volume", l: "Volume", w: 94, c: "p1", t: LV.tip(V, "Click a number to change it") },
        { k: "group", l: "Group", w: 108, c: "p1 tx" },
        { w: 40, c: "w p2", l: '<span class="sr">More</span>' },
      ].filter(Boolean);
    bd.innerHTML = `<table class="gr tk0 kw0">${th(C, s, d)}<tbody>${V.map((k) => {
      const g = k.group && group(k.group);
      return `<tr data-id="${k.id}"><td class="w"><input type="checkbox" data-c="${k.id}" aria-label="Tick ${esc(k.text)}"></td><td class="nc"><a class="nm" href="${esc(word(k.text))}" style="--w:${((100 * k.cur.clicks) / mx).toFixed(1)}%" title="${esc(k.text)}"><span class="t">${esc(k.text)}</span></a><span class="ds">${addr(k.page) || (k.cur.impressions ? "" : "Nobody saw it in these dates")}</span></td><td class="x">${pos(k.cur.position)}</td>${live ? `<td class="p2">${LV.show(LV.row(k))}</td>` : ""}<td class="mv">${o && k.cur.position != null && k.prev ? delta(k.cur.position, k.prev.position, "pos") : '<span class="z">-</span>'}</td><td class="p1${live ? " p0" : ""}">${pos(k.best)}</td><td class="p1">${line(k.series)}</td><td class="p2">${num(k.cur.clicks)}${dl(k, "clicks")}</td><td class="p2">${num(k.cur.impressions)}${dl(k, "impressions")}</td>${volumes ? `<td class="p1 vc"><input class="vol" data-v="${k.id}" value="${LV.volume(k) == null ? "" : num(LV.volume(k))}" placeholder="-" inputmode="numeric" maxlength="11" autocomplete="off" aria-label="Volume of ${esc(k.text)}">${LV.onBing(k)}</td>` : ""}<td class="p1 tx">${g ? `<span class="lb${g.priority ? " p" : ""}" title="${esc(g.name)}"><span class="t">${esc(g.name)}</span></span>` : '<span class="z">-</span>'}</td><td class="w p2"><details class="dd mo0"><summary class="ib" aria-label="More for ${esc(k.text)}">${ico("more")}</summary><div class="pop r"></div></details></td></tr>`;
    }).join("")}</tbody></table>`;
    sorter(bd, s, d, "s", "d", "p");
    bd.querySelectorAll(".mo0").forEach((x) => (x.ontoggle = () => x.open && more(x)));
    bd.querySelectorAll("[data-c]").forEach((c) => (c.onchange = () => (c.checked ? sel.add(+c.dataset.c) : sel.delete(+c.dataset.c), marks())));
    $("tall").onchange = (e) => {
      V.forEach((k) => (e.target.checked ? sel.add(k.id) : sel.delete(k.id)));
      marks();
    };
    bd.querySelectorAll(".vol").forEach((i) => {
      i.onkeydown = (e) => {
        if (e.key === "Enter") i.blur();
        if (e.key === "Escape") {
          i.value = i.defaultValue;
          i.blur();
        }
      };
      i.onchange = () => volume(+i.dataset.v, i.value, i);
    });
    tools(el, "Keywords", () =>
      save(
        `${site}-keywords.csv`,
        [["keyword", "group", "volume", "volume from", "position", "position before", "live position", "best", "clicks", "clicks before", "impressions", "impressions before", "page"]].concat(
          L.map((k) => {
            const b = k.prev || {};
            return [k.text, k.group ? group(k.group).name : "", LV.volume(k), LV.source(k), k.cur.position, b.position, (LV.row(k) || {}).position, k.best, k.cur.clicks, b.clicks, k.cur.impressions, b.impressions, k.page && k.page.key];
          }),
        ),
      ),
    );
    marks();
  }
  const HELP = { draw: () => draw(), P, put, order, th, sorter, search, pager, side, line, inGroup, word, addr, google };
  const rowClick = (e) => {
    if (e.target.closest("a, input, button, details, th, .w")) return;
    const a = e.target.closest("tr[data-id]");
    if (a && !String(getSelection())) location.href = a.querySelector(".nm").href;
  };
  function more(x) {
    const k = B.items.find((i) => i.id === +x.closest("tr").dataset.id),
      close = (fn) => () => {
        x.open = false;
        fn();
      };
    x.querySelector(".pop").innerHTML =
      `<a href="${esc(google(k.text))}" target="_blank" rel="noopener">${ico("external")}See on Google</a><button class="o" type="button" data-m="group">${ico("folder")}Move to a group</button><button class="o" type="button" data-m="volume">${ico("search")}Set volume</button><hr><button class="o" type="button" data-m="drop">${ico("trash")}Remove</button>`;
    const pop = x.querySelector(".pop");
    pop.removeAttribute("style");
    const low = pop.getBoundingClientRect().bottom > innerHeight - ($("dock") || { offsetHeight: 0 }).offsetHeight - 8;
    if (low) Object.assign(pop.style, { top: "auto", bottom: "calc(100% + 6px)" });
    x.querySelector('[data-m="group"]').onclick = close(() => moveBox([k.id]));
    x.querySelector('[data-m="volume"]').onclick = close(() => volumeBox(k));
    x.querySelector('[data-m="drop"]').onclick = close(() => drop([k.id]));
  }

  function marks() {
    const [L] = shown(),
      V = pageOf(L),
      a = $("ta");
    document.querySelectorAll("#tt [data-c]").forEach((c) => {
      c.checked = sel.has(+c.dataset.c);
      c.closest("tr").classList.toggle("on", c.checked);
    });
    if ($("tall")) {
      const n = V.filter((k) => sel.has(k.id)).length;
      $("tall").checked = !!n && n === V.length;
      $("tall").indeterminate = n > 0 && n < V.length;
    }
    a.hidden = !sel.size;
    if (!sel.size) return;
    a.innerHTML = `<b>${num(sel.size)} ticked</b>${L.some((k) => !sel.has(k.id)) ? `<button class="lk" type="button" id="tm">Tick all ${num(L.length)}</button>` : ""}<span class="sp"></span><button class="pill" type="button" id="mv">${ico("folder")}Move to a group</button><button class="pill" type="button" id="rm">${ico("trash")}Remove</button><button class="ib" type="button" id="tc" aria-label="Clear ticks" data-tip="Clear ticks">${ico("close")}</button>`;
    if ($("tm"))
      $("tm").onclick = () => {
        L.forEach((k) => sel.add(k.id));
        marks();
      };
    $("tc").onclick = () => {
      sel.clear();
      marks();
    };
    $("mv").onclick = () => moveBox([...sel]);
    $("rm").onclick = () => drop([...sel]);
  }

  // saves, then reads the page again
  async function keep(fn, text, back) {
    let r;
    try {
      r = await fn();
    } catch (e) {
      bad(e);
      return null;
    }
    if (back) undoToast(text, () => back(r));
    else toast(text);
    await all();
    return r;
  }
  async function drop(ids) {
    const gone = B.items.filter((k) => ids.includes(k.id)).map((k) => ({ text: k.text, group: k.group, volume: k.volume }));
    const ok = await keep(
      () => send("tracked-keywords/", "DELETE", { ids }),
      gone.length === 1 ? `${gone[0].text} removed` : `${one(gone.length, KW)} removed`,
      () => send("tracked-keywords/", "POST", { items: gone }),
    );
    if (ok) ids.forEach((i) => sel.delete(i));
  }
  const options = (on) =>
      `<option value="">No group</option>${B.groups.map((g) => `<option value="${g.id}"${String(g.id) === String(on) ? " selected" : ""}>${esc(g.name)}</option>`).join("")}<option value="new">New group</option>`,
    chooser = (on) =>
      `<label>Group<select class="in" name="group">${options(on)}</select></label><label data-new hidden>Name of the group<input class="in" name="fresh" maxlength="80" autocomplete="off"></label>`,
    end = (l) => `<div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">${l}</button></div>`,
    wake = (f) => {
      const n = f.querySelector("[data-new]");
      f.group.onchange = () => {
        n.hidden = f.group.value !== "new";
        if (!n.hidden) f.fresh.focus();
      };
    },
    // a new group is made first
    chosen = async (f) => {
      if (f.group.value !== "new") return f.group.value ? +f.group.value : null;
      const name = f.fresh.value.trim(),
        had = B.groups.find((g) => g.name.toLowerCase() === name.toLowerCase());
      if (had) return had.id;
      return (await send("keyword-groups/", "POST", { name })).item.id;
    },
    form = (id, html, act) => {
      const d = dialog(id, "sm", `<form class="fm">${html}</form>`),
        f = d.querySelector("form");
      f.onsubmit = async (e) => {
        e.preventDefault();
        const b = f.querySelector(".end .go, .end .dk");
        b.disabled = true;
        try {
          if ((await act(f)) !== false) d.close();
        } catch (x) {
          bad(x);
        }
        b.disabled = false;
      };
      return f;
    };
  function addBox() {
    const on = B && P("group") !== "none" ? P("group") : "";
    if (!B) return;
    const f = form(
      "kd",
      `<h3>Add keywords</h3><label>One on each line<textarea class="in" name="words" rows="8" placeholder="running shoes"></textarea></label>${chooser(on)}<p class="tip0">Positions come from Google Search Console, so a keyword shows numbers when people have seen your site for it.</p>${end("Add")}`,
      async () => {
        if (!f.words.value.trim()) throw new Error("Type at least one keyword");
        const r = await send("tracked-keywords/", "POST", { keywords: f.words.value, group: await chosen(f) });
        after(r);
      },
    );
    f.words.placeholder = ideas && ideas.length ? ideas.slice(0, 2).map((x) => x.query).join("\n") : f.words.placeholder;
    wake(f);
    f.words.focus();
  }
  const after = (r) => {
    if (!r.added.length) toast(r.had === 1 ? "You track it already" : "You track them already");
    else
      undoToast(`${one(r.added.length, KW)} added${r.had ? `, ${num(r.had)} tracked already` : ""}`, () => send("tracked-keywords/", "DELETE", { ids: r.added }));
    if (tab() === "suggested") {
      K.address(link("all"), 1);
      reread();
      scrollTo(0, 0);
    }
    return all();
  };
  async function track(b) {
    b.disabled = true;
    try {
      const s = $("ig"),
        r = await send("keyword-ideas/", "POST", { action: "track", queries: [...pick], group: s && s.value ? +s.value : null });
      pick.clear();
      await after(r);
    } catch (e) {
      bad(e);
    }
    b.disabled = false;
  }
  function moveBox(ids) {
    const was = B.items.filter((k) => ids.includes(k.id)),
      f = form(
        "kd",
        `<h3>Move ${was.length === 1 ? esc(was[0].text) : one(was.length, KW)}</h3>${chooser(was.length === 1 ? was[0].group : "")}${end("Move")}`,
        async () => {
          const to = await chosen(f);
          await send("tracked-keywords/", "PATCH", { ids, group: to });
          undoToast("Moved", () => {
            const back = {};
            was.forEach((k) => (back[k.group || ""] = (back[k.group || ""] || []).concat(k.id)));
            return Promise.all(Object.entries(back).map(([g, x]) => send("tracked-keywords/", "PATCH", { ids: x, group: g ? +g : null })));
          });
          sel.clear();
          all();
        },
      );
    wake(f);
  }
  async function volume(id, text, i) {
    const k = B.items.find((x) => x.id === id),
      t = text.replace(/[,\s]/g, ""),
      back = () => i && (i.value = i.defaultValue);
    if (t && !/^\d{1,9}$/.test(t)) {
      back();
      return toast("Volume must be a whole number", 1), false;
    }
    if ((t ? +t : null) === k.volume) return back();
    try {
      k.volume = (await send(`tracked-keywords/${id}/`, "PATCH", { volume: t ? +t : null })).volume;
    } catch (e) {
      back();
      return bad(e), false;
    }
    toast("Volume saved");
    table();
  }
  function volumeBox(k) {
    const f = form(
      "kd",
      `<h3>Searches a month</h3><label>${esc(k.text)}<input class="in" name="n" inputmode="numeric" maxlength="11" autocomplete="off" value="${k.volume == null ? "" : k.volume}"></label><p class="tip0">Type a number, or ${LV.fills() ? "use Get volume above the list to fill them all" : `<a class="lk at0" href="${K.all("account/data/")}">add a key from your keyword tool</a> to fill them all`}.</p>${end("Save")}`,
      () => volume(k.id, f.n.value),
    );
    f.n.focus();
  }
  function groupBox(g) {
    const f = form(
      "kd",
      `<h3>${g ? "Edit group" : "New group"}</h3><label>Name<input class="in" name="title" maxlength="80" autocomplete="off" value="${esc(g ? g.name : "")}"></label><label class="ckl"><input type="checkbox" name="star"${g && g.priority ? " checked" : ""}>Star this group, it comes first</label><div class="end">${g ? '<button type="button" class="pill" data-x>Delete group</button><span class="sp"></span>' : ""}<button type="button" class="pill" data-close>Cancel</button><button class="go">${g ? "Save" : "Create"}</button></div>`,
      async () => {
        const body = { name: f.title.value.trim(), priority: f.star.checked };
        if (!body.name) throw new Error("Give the group a name");
        const r = await send(g ? `keyword-groups/${g.id}/` : "keyword-groups/", g ? "PATCH" : "POST", body);
        toast(g ? "Saved" : `${r.item.name} added`);
        all();
      },
    );
    f.title.focus();
    if (g)
      f.querySelector("[data-x]").onclick = () => {
        const ids = B.items.filter((k) => k.group === g.id).map((k) => k.id);
        f.closest("dialog").close();
        keep(
          () => send(`keyword-groups/${g.id}/`, "DELETE"),
          `${g.name} deleted${ids.length ? `, ${one(ids.length, KW)} kept` : ""}`,
          async () => {
            const n = (await send("keyword-groups/", "POST", { name: g.name, priority: g.priority })).item.id;
            if (ids.length) await send("tracked-keywords/", "PATCH", { ids, group: n });
          },
        );
      };
  }

  // searches worth following
  function ideaList() {
    const el = $("ideas");
    if (!ideas) {
      el.innerHTML = `<div class="ch"><h3>Suggested keywords</h3></div>${skel(12)}`;
      return;
    }
    if (!el.querySelector(".bd"))
      el.innerHTML = `<div class="ch"><h3>Suggested keywords</h3>${info("Queries from the last 3 months that you do not track, best first.|Your own name, past years, other spellings and rare queries are left out")}<span class="sp"></span><input class="in" type="search" id="iq" placeholder="Search suggestions" aria-label="Search suggestions" autocomplete="off"><span class="tools"></span></div><div class="bd" id="it"></div><div class="cf" hidden><span class="ct"></span><span class="pg"></span></div><div class="act" id="ia" hidden></div>`;
    search($("iq"), "iq", "ip");
    const w = P("iq").toLowerCase(),
      bd = $("it"),
      s = ["query", "position", "clicks", "impressions"].includes(P("is")) ? P("is") : "worth",
      d = side(s, P("id")),
      f = { position: (x) => x.position, clicks: (x) => x.clicks, impressions: (x) => x.impressions }[s],
      L = order(
        ideas.filter((x) => !w || x.query.includes(w)),
        s,
        d,
        f,
      );
    if (!L.length) {
      bd.innerHTML = w
        ? empty("No suggestion has these words")
        : empty("Nothing to suggest now", "<span>New ones show here when more people search for what your pages are about.</span>");
      el.querySelector(".cf").hidden = true;
      return ideaMarks(L, []);
    }
    const from = pager(el, L.length, IDEAS, "ip", KW),
      V = L.slice(from, from + IDEAS),
      mx = Math.max(...L.map((x) => x.impressions), 1);
    bd.innerHTML = `<table class="gr tk0 kw0">${th(
      [
        { c: "w", w: 44, l: '<input type="checkbox" id="iall" aria-label="Tick all on this page">' },
        { k: "query", l: "Query", c: "nc" },
        { k: "position", l: "Position", w: 110, c: "p2" },
        { k: "clicks", l: "Clicks", w: 100, c: "x" },
        { k: "impressions", l: "Impressions", w: 130, c: "im" },
      ],
      s,
      d,
    )}<tbody>${V.map(
      (x) =>
        `<tr data-id="${esc(x.query)}"><td class="w"><input type="checkbox" data-c="${esc(x.query)}" aria-label="Tick ${esc(x.query)}"></td><td class="nc"><a class="nm" href="${esc(word(x.query))}" style="--w:${((100 * x.impressions) / mx).toFixed(1)}%" title="${esc(x.query)}"><span class="t">${esc(x.query)}</span></a><span class="ds">${addr(x.page)}</span></td><td class="p2">${pos(x.position)}</td><td class="x">${num(x.clicks)}</td><td>${num(x.impressions)}</td></tr>`,
    ).join("")}</tbody></table>`;
    sorter(bd, s, d, "is", "id", "ip");
    bd.onclick = (e) => {
      if (e.target.closest("a, input, button, th")) return;
      const r = e.target.closest("tr[data-id]");
      if (r) r.querySelector("input").click();
    };
    bd.querySelectorAll("[data-c]").forEach((c) => (c.onchange = () => (c.checked ? pick.add(c.dataset.c) : pick.delete(c.dataset.c), ideaMarks(L, V))));
    $("iall").onchange = (e) => {
      V.forEach((x) => (e.target.checked ? pick.add(x.query) : pick.delete(x.query)));
      ideaMarks(L, V);
    };
    tools(el, "Suggested keywords", () =>
      save(`${site}-suggested-keywords.csv`, [["query", "position", "clicks", "impressions", "page"]].concat(L.map((x) => [x.query, x.position, x.clicks, x.impressions, x.page && x.page.key]))),
    );
    ideaMarks(L, V);
  }
  function ideaMarks(L, V) {
    const a = $("ia"),
      was = $("ig") ? $("ig").value : "";
    document.querySelectorAll("#it [data-c]").forEach((c) => {
      c.checked = pick.has(c.dataset.c);
      c.closest("tr").classList.toggle("on", c.checked);
    });
    if ($("iall")) {
      const n = V.filter((x) => pick.has(x.query)).length;
      $("iall").checked = !!n && n === V.length;
      $("iall").indeterminate = n > 0 && n < V.length;
    }
    cta();
    a.hidden = !pick.size;
    if (!pick.size) return;
    a.innerHTML = `<b>${num(pick.size)} ticked</b>${L.some((x) => !pick.has(x.query)) ? `<button class="lk" type="button" id="im">Tick all ${num(L.length)}</button>` : ""}<span class="sp"></span>${
      B.groups.length
        ? `<select class="in" id="ig" aria-label="Group"><option value="">Add to no group</option>${B.groups.map((g) => `<option value="${g.id}"${String(g.id) === was ? " selected" : ""}>Add to ${esc(g.name)}</option>`).join("")}</select>`
        : ""
    }<button class="pill" type="button" id="ix">Hide</button><button class="ib" type="button" id="ic" aria-label="Clear ticks" data-tip="Clear ticks">${ico("close")}</button>`;
    if ($("im"))
      $("im").onclick = () => {
        L.forEach((x) => pick.add(x.query));
        ideaMarks(L, V);
      };
    $("ic").onclick = () => {
      pick.clear();
      ideaMarks(L, V);
    };
    $("ix").onclick = () => {
      const queries = [...pick];
      pick.clear();
      keep(
        () => send("keyword-ideas/", "POST", { action: "hide", queries }),
        `${one(queries.length, ["suggestion", "suggestions"])} hidden`,
        () => send("keyword-ideas/", "POST", { action: "show", queries }),
      );
    };
  }

  K.on((ch) => {
    const k = Object.keys(ch);
    if (!k.length) return;
    if (!B || !k.every((x) => MINE.includes(x))) return all();
    if (k.includes("show") || k.includes("group")) return draw();
    $("ideas") ? ideaList() : tab() === "live" ? LV.table() : table();
  });
  K.resize(() => B && B.buckets && ranks());
  drawTabs();
  if (tab() === "all") {
    $("kp").className = "kp five";
    $("kp").innerHTML = skel(5, "kpi");
    K.hold(["ranks"], 300, "chart");
    K.hold(["groups"], 6);
    K.hold(["words"], 12);
  } else {
    $("bar").hidden = $("kp").hidden = true;
    $("wr").innerHTML = '<section class="card tl full" id="ideas"></section>';
    ideaList();
  }
  K.fresh();
  all();
})();
