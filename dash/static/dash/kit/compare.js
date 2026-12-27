(function () {
  const { $, M, chart, changesKey, delta, dialog, drawer, empty, esc, ico, info, metricsOn, mid, num, qs } = K;
  const { rule, sapi, save, seg, set, site, skel, toast, tools } = K;
  const SIDES = ["a", "b"],
    KEY = { a: "f1", b: "f2" },
    SRC = { bing: "bing/", ga4: "ga4/" }[K.source] || "",
    // most rows the server sends
    MOST = 500,
    device = (r) => ico(["mobile", "tablet"].includes(String(r.code).toLowerCase()) ? r.code.toLowerCase() : "desktop"),
    COUNTRIES = ["countries", "Countries", K.flag],
    DEVICES = ["devices", "Devices", device],
    CARDS = {
      google: [["queries", "Queries"], ["pages", "Pages"], COUNTRIES, DEVICES],
      bing: [["queries", "Queries"], ["pages", "Pages"]],
      ga4: [["pages", "Landing pages"], ["sources", "Sources"], COUNTRIES, DEVICES],
    }[K.source],
    TONE = ["var(--p700)", "var(--p400)", "var(--p200)"];
  let S = null,
    R = null,
    marks = {},
    run = 0,
    meta = {},
    C = null,
    D = null;
  const T = {},
    hid = new Set(),
    // words from the server
    said = new Map();
  const on = () => qs.has("f1") || qs.has("f2"),
    sides = () => ({ a: qs.getAll("f1"), b: qs.getAll("f2") }),
    two = () => ({ f1: qs.getAll("f1"), f2: qs.getAll("f2") }),
    same = (f) => [...f.a].sort().join("|") === [...f.b].sort().join("|"),
    ln = (s) => `<i class="ln ${s}"></i>`,
    lineCss = (s, c) => (s === "a" ? c : `repeating-linear-gradient(${c} 0 4px, transparent 4px 7px)`);

  // names for both sides
  const MANY = { query: "Queries", page: "Pages", source: "Sources", medium: "Mediums", channel: "Channels" },
    HOW = { contains: "with", not_contains: "without", regex: "matching", not_regex: "not matching", any: "with", not_any: "without" },
    FIXED = { "brand:only": "Branded", "brand:exclude": "Not branded", "pos:11to20": "Position 11 to 20" };
  const kept = (s) => new URLSearchParams(s.params).getAll("f"),
    // saved filters are private
    plain = (F) => [
      ...new Set(
        F.flatMap((x) => {
          const s = /^saved:/.test(x) && (meta.saved_filters || []).find((z) => `saved:${z.id}` === x);
          return s ? kept(s) : x;
        }),
      ),
    ],
    savedAs = (F) => (meta.saved_filters || []).find((s) => F.length && same({ a: kept(s), b: F }));
  const listed = (raw) => {
    for (const [d, L] of Object.entries((C && C.opt) || {})) {
      const x = L.find(([v]) => (String(v)[0] === "=" ? String(v).slice(1) : `${d}:${v}`) === raw);
      if (x) return x[1];
    }
  };
  function name(raw) {
    const [d, op, ...rest] = raw.split(":"),
      v = rest.join(":"),
      saved = d === "saved" && (meta.saved_filters || []).find((s) => String(s.id) === op),
      own = FIXED[raw] || (saved && saved.name) || listed(raw);
    if (own) return own;
    if (op === "exclude") {
      const x = listed(raw.replace(":exclude:", ":include:"));
      if (x) return `Not ${x}`;
    }
    if (MANY[d] && v) {
      const short = (t) => (d === "page" ? (K.path(t) === "/" ? "Home page" : K.path(t)) : t),
        L = v.split("\n");
      if (/equals$/.test(op)) return `${op === "equals" ? "" : "Not "}${short(v)}`;
      if (HOW[op]) return `${MANY[d]} ${HOW[op]} ${L.length > 2 ? `any of ${L.length}` : L.map(short).join(" or ")}`;
    }
    const told = said.get(raw);
    if (told && /^(country|device)$/.test(d)) return told.replace(/^\w+ is(n't| not) /, "Not ").replace(/^\w+ is /, "");
    return told || (/^(cluster|group|saved):/.test(raw) && C && C.N[d]) || raw;
  }
  // what differs comes first
  function names(f) {
    const out = {},
      words = (A) => A.map(name).join(", ");
    f = f || sides();
    SIDES.forEach((s) => {
      const other = f[s === "a" ? "b" : "a"],
        mine = f[s].filter((x) => !other.includes(x)),
        both = f[s].filter((x) => other.includes(x)),
        own = savedAs(f[s]);
      out[s] = {
        full: own ? own.name : words(mine.concat(both)),
        short: own ? own.name : words(mine.length ? mine : both),
        raw: mine,
      };
    });
    // a topic and a section
    if (out.a.short === out.b.short && !same(f))
      SIDES.forEach((s) => {
        const d = (out[s].raw[0] || "").split(":")[0],
          kind = C && C.N[d];
        if (kind) ["full", "short"].forEach((k) => (out[s][k] += `, ${kind.toLowerCase()}`));
      });
    return out;
  }

  // first side against second
  const lead = (a, b, k) => {
      if (M[k].k !== "pct") return a == null || b == null ? "" : delta(a, b, k);
      if (a == null && b == null) return "";
      const v = (a || 0) - (b || 0);
      return `<span class="dl ${v > 0 ? "up" : v < 0 ? "down" : "flat"}">${v > 0 ? "+" : v < 0 ? "−" : ""}${M[k].s(Math.abs(v))}</span>`;
    },
    // extreme percentages say nothing
    gap = (a, b, k) =>
      a == null || b == null ? "" : M[k].k === "pct" && (b < 5 || a > b * 10.99) ? lead(a, b, k) : delta(a, b, k),
    has = (t) => !!t && !!(t.impressions || t.sessions),
    TIP = { position: "Average position, 1 is best" };
  const tiles = (r, ms, N) =>
    ms
      .map(
        (k) =>
          `<div class="k"><div class="l">${ico(M[k].i)}${M[k].l}${TIP[k] ? info(TIP[k]) : ""}</div>${SIDES.map((s) => {
            const t = r[s];
            return `<div class="v">${ln(s)}<strong data-tip="${esc(N[s].full)}">${t ? M[k].s(t[k]) : "-"}</strong>${
              s === "a" && r.a && r.b ? gap(r.a[k], r.b[k], k) : ""
            }</div>`;
          }).join("")}</div>`,
      )
      .join("");
  const klass = (n) => `kp duo-k${n === 4 ? " four" : n === 5 ? " five" : ""}`;

  // line above the numbers
  function line() {
    let el = $("duo");
    if (!el) {
      el = document.createElement("section");
      el.id = "duo";
      el.setAttribute("aria-label", "Two filters side by side");
      $("kp").before(el);
    }
    const N = names(),
      f = sides(),
      side = (s) =>
        `<span class="sd" title="${esc(N[s].full)}">${ln(s)}<b class="t">${
          C ? esc(N[s].full) || "Nothing chosen" : '<span class="sk" style="width:120px"></span>'
        }</b></span>`;
    el.innerHTML = `${side("a")}<span class="muted">vs</span>${side("b")}<span class="sp"></span><span class="ac0"><button class="pill" type="button" data-a="edit">${ico(
      "edit",
    )}Edit</button><button class="pill" type="button" data-a="swap">${ico("swap")}Swap</button><button class="pill" type="button" data-a="stop">${ico(
      "close",
    )}Stop</button></span>`;
    el.onclick = (e) => {
      const b = e.target.closest("[data-a]");
      if (!b) return;
      if (b.dataset.a === "edit") open();
      if (b.dataset.a === "swap") set({ f1: f.b, f2: f.a });
      if (b.dataset.a === "stop") set({ f1: null, f2: null });
    };
  }
  const wrap = () => document.querySelector(".wrap"),
    card = (id) => $(`duo-${id}`);
  // the page's own cards wait
  const hide = () =>
    [...wrap().children].forEach((x) => {
      if (x.id === "cc" || x.classList.contains("duo-t") || x.hidden) return;
      hid.add(x);
      x.hidden = true;
    });
  // one device each says nothing
  const told = { devices: /^device:include:[^,]+$/, countries: /^country:include:[^,]+$/ };
  function cards(skip) {
    const f = sides(),
      on = CARDS.filter(
        ([id]) => !(skip && skip(id)) && !(told[id] && SIDES.every((s) => f[s].concat(qs.getAll("f")).some((x) => told[id].test(x)))),
      );
    CARDS.forEach((c) => {
      if (on.includes(c)) return;
      if (card(c[0])) card(c[0]).remove();
      delete T[c[0]];
    });
    on.forEach(([id, title], i) => {
      frame(id, title);
      // fill the last row
      card(id).classList.toggle("full", i === on.length - 1 && on.length % 2 === 1);
    });
    return on;
  }
  // called before every load
  function start() {
    if (!on()) {
      end();
      return false;
    }
    document.body.classList.add("duo");
    document.body.classList.remove("duo-x");
    line();
    hide();
    if (!R) {
      $("kp").className = klass(K.source === "ga4" ? 5 : 4);
      $("kp").innerHTML = skel(K.source === "ga4" ? 5 : 4, "kpi");
      cards(S && S.skip);
    }
    return true;
  }
  function end(keep) {
    run++;
    R = null;
    CARDS.forEach(([id]) => {
      if (card(id)) card(id).remove();
      delete T[id];
    });
    if (keep) return line();
    document.body.classList.remove("duo", "duo-x");
    if ($("duo")) {
      $("duo").remove();
      $("wn").hidden = true;
    }
    hid.forEach((x) => (x.hidden = false));
    hid.clear();
  }
  // one message instead
  function only(text, side) {
    R = null;
    document.body.classList.add("duo-x");
    $("wn").hidden = true;
    $("plot").classList.remove("old");
    $("plot").innerHTML = empty(esc(text), '<button class="pill" type="button" data-edit>Change the two sides</button>');
    $("plot").querySelector("[data-edit]").onclick = () => open(side);
  }

  // o: metrics, columns, skip, label, onNote
  async function show(o) {
    const me = ++run,
      f = sides(),
      N = names();
    S = o;
    line();
    hide();
    if (!f.a.length || !f.b.length) return only("Choose a filter for each side");
    if (same(f)) return only("Both sides are the same");
    ["kp", "plot"].forEach((x) => $(x).classList.add("old"));
    cards(S.skip).forEach(([id]) => rows(id, me));
    let r, k;
    try {
      [r, k] = await Promise.all([
        sapi(`${SRC}compare/`, two()),
        sapi("markers/", { source: K.source }).catch(() => ({})),
      ]);
    } catch (e) {
      if (me !== run) return;
      if (e.side || e.status === 400) return only(e.message, e);
      R = null;
      ["kp", "plot"].forEach((x) => $(x).classList.remove("old"));
      $("kp").className = klass(S.metrics.length);
      $("kp").innerHTML = tiles({}, S.metrics, N);
      $("lg").innerHTML = "";
      return K.failed($("plot"), e, () => show(S));
    }
    if (me !== run) return;
    R = r;
    marks = k;
    SIDES.forEach((s) => r.chips[s].forEach((c) => said.set(c.f, c.label)));
    line();
    ["kp", "plot"].forEach((x) => $(x).classList.remove("old"));
    warn();
    draw();
  }
  const drawn = () =>
    metricsOn(S.metrics).filter((k) => SIDES.some((s) => R.series[s] && R.series[s][k].some((v) => v != null)));
  function warn() {
    const N = names(),
      U = R.unavailable,
      gone = SIDES.every((s) => U[s]),
      W = gone
        ? []
        : SIDES.map((s) =>
            U[s] ? `${N[s].short}: ${U[s].message}` : has(R.totals[s]) || !SIDES.some((x) => has(R.totals[x])) ? "" : `No data for ${N[s].short} in these dates.`,
          ).filter(Boolean),
      late = R.warnings.filter((w) => !/^Users /.test(w) || drawn().length);
    $("wn").textContent = W.concat(late).join(" ");
    $("wn").hidden = !$("wn").textContent;
  }

  // one chart
  function plot(el, r, ms, o) {
    const N = names(),
      A = r.series.a,
      B = r.series.b,
      at = (x, k, i) => (x ? x[k][i] : null);
    chart(el, {
      buckets: r.buckets,
      cur: A || {},
      prev: B,
      pair: !!B,
      metrics: ms,
      tip: (i) =>
        K.card({
          title: K.when(r.buckets[i]),
          tag: r.buckets[i].partial && "Not final",
          rows: ms.flatMap((k, n) =>
            SIDES.map((s) => ({
              c: lineCss(s, M[k].c),
              l: ms.length > 1 ? `${M[k].l}, ${N[s].short}` : N[s].short,
              v: M[k].f(at(r.series[s], k, i)),
              d: s === "a" ? gap(at(A, k, i), at(B, k, i), k) : "",
              sum: n && s === "a",
            })),
          ),
        }),
      ...o,
    });
  }
  function draw() {
    if (!R || !on()) return;
    const N = names(),
      gone = SIDES.every((s) => R.unavailable[s]),
      ms = drawn(),
      el = $("plot"),
      grid = ms.length > 2;
    $("kp").className = klass(S.metrics.length);
    $("kp").innerHTML = tiles(R.totals, S.metrics, N);
    $("gr")
      .querySelectorAll("button")
      .forEach((b) => b.setAttribute("aria-pressed", b.dataset.k === R.range.granularity));
    $("lg").innerHTML =
      (grid ? "" : ms.map((k) => `<span style="--c:${M[k].c}"><i></i>${M[k].l}</span>`).join("")) +
      (ms.length ? SIDES.map((s) => `<span class="n">${ln(s)}<em class="t">${esc(N[s].short)}</em></span>`).join("") : "");
    CARDS.forEach(([id]) => card(id) && column(id));
    if (gone || !SIDES.some((s) => has(R.totals[s]))) {
      el.innerHTML = gone
        ? empty(esc(R.unavailable.a.message))
        : qs.has("f")
          ? K.nothing()
          : empty("No data in these dates");
      $("lg").innerHTML = "";
      return tools($("cc"), "Chart");
    }
    if (!ms.length) {
      const by = R.range.granularity !== "day";
      el.innerHTML = empty(
        by ? "Users are counted by day" : "No daily users with these filters",
        by ? '<button class="pill" type="button" data-day>Show days</button>' : "",
      );
      if (by) el.querySelector("[data-day]").onclick = () => set({ g: "day" });
      return tools($("cc"), "Chart");
    }
    if (grid) {
      el.innerHTML = `<div class="duo-g">${ms
        .map((k) => `<div><div class="l">${ico(M[k].i)}${M[k].l}</div><div class="plot"></div></div>`)
        .join("")}</div>`;
      const boxes = el.querySelectorAll(".plot");
      ms.forEach((k, i) => plot(boxes[i], R, [k], { h: 210 }));
    } else {
      plot(el, R, ms, { updates: marks.updates, notes: marks.notes, changes: marks.changes, own: marks.own_site, onNote: S.onNote });
      changesKey($("lg"), marks.changes, draw);
    }
    tools($("cc"), "Chart", () =>
      save(`${site}-compare-chart.csv`, [
        ["date"].concat(S.metrics.flatMap((k) => SIDES.map((s) => `${M[k].l}: ${N[s].full}`))),
        ...R.buckets.map((b, i) =>
          [b.start].concat(S.metrics.flatMap((k) => SIDES.map((s) => (R.series[s] ? R.series[s][k][i] : null)))),
        ),
      ]),
    );
  }

  // tables with both sides
  const at = (q, s, k) => (q[s] ? q[s][k] : null),
    far = (q, k) => {
      const a = at(q, "a", k),
        b = at(q, "b", k);
      if (M[k].k === "pct") return (a || 0) - (b || 0);
      return a == null || b == null ? null : M[k].flip ? b - a : a - b;
    },
    pickable = () => {
      const on = metricsOn(S.metrics).filter((k) => S.columns.includes(k));
      return on.length ? on : [S.columns[0]];
    },
    label = (q) => (S.label ? S.label(q) : q.label);
  // empty values stay last
  function sorted(t) {
    if (!t.sort) return t.r.rows;
    const get = (q) => (t.sort === "d" ? far(q, t.k) : at(q, t.sort, t.k));
    return t.r.rows
      .map((q) => [q, get(q)])
      .sort(([, x], [, y]) => (x == null) - (y == null) || (t.dir === "asc" ? x - y : y - x))
      .map((x) => x[0]);
  }
  function turn(t, s) {
    const low = s !== "d" && M[t.k].flip ? "asc" : "desc";
    t.dir = t.sort === s ? (t.dir === "asc" ? "desc" : "asc") : low;
    t.sort = s;
  }
  const arrow = (t, s) => (t.sort === s ? (t.dir === "asc" ? " ↑" : " ↓") : ""),
    heads = (t, N, cell) =>
      [["a", N.a.short, N.a.full], ["b", N.b.short, N.b.full], ["d", "Difference", "The first side against the second"]]
        .map(([s, l, tip]) =>
          cell(
            `<button type="button" aria-pressed="${t.sort === s}" data-s="${s}" title="${esc(tip)}">${s === "d" ? "" : ln(s)}<span class="t">${esc(
              l,
            )}</span>${arrow(t, s)}</button>`,
          ),
        )
        .join("");
  function frame(id, title) {
    if (card(id)) return;
    const el = document.createElement("section");
    el.id = `duo-${id}`;
    el.className = "card duo-t";
    el.innerHTML = `<div class="ch"><h3>${title}</h3><span class="sp"></span><div role="group" aria-label="${title}, number"></div></div><div class="bd">${skel(
      10,
    )}</div><div class="cf"><button class="lk" type="button" hidden>Show all</button><span class="ct"></span><span class="sp"></span></div>`;
    wrap().append(el);
  }
  // the numbers picked on top
  function column(id) {
    const t = T[id],
      P = pickable();
    if (!t) return;
    if (P.includes(t.k)) return t.r && list(id);
    t.sort = null;
    rows(id, run);
  }
  async function rows(id, me, k) {
    const t = (T[id] = T[id] || {}),
      el = card(id),
      P = pickable(),
      want = (t.n = (t.n || 0) + 1),
      bd = el.querySelector(".bd");
    t.k = k || (P.includes(t.k) ? t.k : P[0]);
    bd.classList.add("old");
    try {
      const r = await sapi(`${SRC}compare/${id}/`, { ...two(), sm: t.k, limit: MOST });
      if (me !== run || want !== t.n) return;
      t.r = r;
    } catch (e) {
      if (me !== run || want !== t.n) return;
      t.r = null;
      bd.classList.remove("old");
      return K.failed(bd, e, () => rows(id, run));
    }
    list(id);
  }
  function list(id) {
    const t = T[id],
      el = card(id),
      bd = el.querySelector(".bd"),
      [, title, icon] = CARDS.find((x) => x[0] === id),
      N = names(),
      u = t.r.unavailable,
      all = u ? [] : sorted(t),
      top = all.slice(0, 10),
      k = t.k,
      P = pickable(),
      ct = el.querySelector(".ct"),
      more = el.querySelector(".cf .lk"),
      sg = el.querySelector(".ch [role=group]");
    bd.classList.remove("old");
    sg.hidden = P.length < 2;
    if (!sg.hidden)
      seg(
        sg,
        P.map((x) => [x, M[x].l]),
        k,
        (x) => {
          t.sort = null;
          rows(id, run, x);
        },
      );
    ct.textContent = top.length ? `${num(top.length)} of ${num(t.r.total_rows)}` : "";
    more.hidden = !top.length || t.r.total_rows <= top.length;
    more.onclick = () => full(id);
    tools(el, title, top.length ? () => file(id, all) : null);
    if (!top.length) {
      bd.innerHTML = u
        ? empty(esc(`${u.side ? `${N[u.side].short}: ` : ""}${u.message}`))
        : qs.has("f")
          ? K.nothing()
          : empty("No data in these dates");
      return;
    }
    // both sides share one bar
    const part = (q, s) => (M[k].flip ? 0 : at(q, s, k) || 0),
      sum = (q) => part(q, "a") + part(q, "b"),
      mx = Math.max(...all.map(sum), 1e-9),
      wide = (v, of) => ((100 * v) / (of || 1)).toFixed(1);
    bd.innerHTML = `${id === "devices" ? mix(t.r.rows, N) : ""}<div class="ls"><div class="hd"><span></span>${heads(t, N, (x) => x)}</div>${top
      .map(
        (q, i) =>
          `<button class="rw" type="button" data-i="${i}"><span class="nm" title="${esc(q.url || label(q))}" style="--w:${wide(sum(q), mx)}%;--v:${wide(part(q, "a"), sum(q))}%">${
            icon ? icon(q) : ""
          }${mid(label(q))}</span>${SIDES.map((s) => `<span class="vv">${q[s] ? M[k].s(at(q, s, k)) : "-"}</span>`).join("")}<span class="vv">${lead(
            at(q, "a", k),
            at(q, "b", k),
            k,
          )}</span></button>`,
      )
      .join("")}</div>`;
    bd.querySelectorAll("[data-s]").forEach(
      (b) =>
        (b.onclick = () => {
          turn(t, b.dataset.s);
          list(id);
          bd.querySelector(`[data-s="${b.dataset.s}"]`).focus({ preventScroll: true });
        }),
    );
    bd.querySelectorAll(".rw").forEach((b) => (b.onclick = () => one(top[b.dataset.i])));
  }
  // device shares per side
  function mix(L, N) {
    const k = S.columns[0],
      sum = (s) => L.reduce((n, q) => n + (at(q, s, k) || 0), 0),
      say = (v) => (v && v < 1 ? "<1%" : `${Math.round(v)}%`);
    return `<div class="duo-m">${SIDES.map((s) => {
      const all = sum(s);
      return `<div><div class="l">${ln(s)}<span class="t">${esc(N[s].short)}</span><b>${M[k].s(all)} ${M[k].l.toLowerCase()}</b></div><div class="sb">${L.map(
        (q, i) => {
          const v = all ? (100 * (at(q, s, k) || 0)) / all : 0;
          return v ? `<i style="flex-grow:${v};background:${TONE[i % 3]}" data-tip="${esc(`${label(q)} ${say(v)}`)}"></i>` : "";
        },
      ).join("")}</div></div>`;
    }).join("")}</div>`;
  }
  const file = (id, L) => {
    const N = names();
    return save(`${site}-compare-${id}.csv`, [
      ["name"].concat(S.columns.flatMap((k) => SIDES.map((s) => `${M[k].l}: ${N[s].full}`))),
      ...L.map((q) => [q.url || q.label].concat(S.columns.flatMap((k) => SIDES.map((s) => at(q, s, k))))),
    ]);
  };
  // sorted and searched here
  function full(id) {
    const [, title] = CARDS.find((x) => x[0] === id),
      t = { ...T[id] },
      N = names(),
      d = dialog(
        "duo-full",
        "big",
        `<div class="fw"><div class="fb"><h3>${title}</h3><span class="muted" data-n></span><span class="sp"></span><div role="group" aria-label="Number"></div><input class="in" placeholder="Search" aria-label="Search" autocomplete="off"><button class="pill hs" type="button" data-f="csv">${ico(
          "download",
        )}CSV</button><button class="pill hs" type="button" data-f="xlsx">${ico(
          "download",
        )}Excel</button><button class="ib" type="button" data-close aria-label="Close">${ico(
          "close",
        )}</button></div><div class="fs"><table><thead></thead><tbody></tbody></table></div><div class="cf"></div></div>`,
      ),
      q = d.querySelector(".in"),
      body = d.querySelector("tbody");
    let shown = [],
      n = 0;
    const paint = () => {
      const w = q.value.trim().toLowerCase();
      shown = sorted(t).filter((x) => !w || `${label(x)} ${x.url || ""}`.toLowerCase().includes(w));
      seg(
        d.querySelector(".fb [role=group]"),
        S.columns.map((k) => [k, M[k].l]),
        t.k,
        load,
      );
      d.querySelector("[data-n]").textContent = num(t.r.total_rows);
      d.querySelector("thead").innerHTML = `<tr><th scope="col">Name</th>${heads(t, N, (x) => `<th scope="col">${x}</th>`)}</tr>`;
      d.querySelectorAll("[data-s]").forEach(
        (b) =>
          (b.onclick = () => {
            turn(t, b.dataset.s);
            paint();
            d.querySelector(`[data-s="${b.dataset.s}"]`).focus();
          }),
      );
      body.innerHTML =
        shown
          .map(
            (x, i) =>
              `<tr data-i="${i}" tabindex="0"><td class="n1" title="${esc(x.url || label(x))}">${mid(label(x))}</td>${SIDES.map(
                (s) => `<td>${x[s] ? M[t.k].f(at(x, s, t.k)) : "-"}</td>`,
              ).join("")}<td>${lead(at(x, "a", t.k), at(x, "b", t.k), t.k)}</td></tr>`,
          )
          .join("") || '<tr><td colspan="4" class="muted">No matches</td></tr>';
      const cut = t.r.total_rows > t.r.rows.length,
        by = M[M[t.k].flip ? "impressions" : t.k].l.toLowerCase();
      d.querySelector(".cf").textContent = `${num(shown.length)} of ${num(t.r.total_rows)}${
        cut ? `. This table holds the ${num(t.r.rows.length)} with the most ${by} on either side` : ""
      }`;
    };
    const load = async (k) => {
      const me = ++n;
      body.classList.add("old");
      try {
        const r = await sapi(`${SRC}compare/${id}/`, { ...two(), sm: k, limit: MOST });
        if (me !== n) return;
        Object.assign(t, { r, k, sort: null });
        paint();
      } catch (e) {
        if (me === n) toast(e.message, 1);
      }
      body.classList.remove("old");
    };
    d.onclick = (e) => {
      const f = e.target.closest("[data-f]"),
        x = e.target.closest("tr[data-i]");
      if (f) {
        K.asSheet = f.dataset.f === "xlsx";
        Promise.resolve(file(id, shown)).catch((z) => toast(z.message, 1));
      }
      if (x) one(shown[x.dataset.i]);
    };
    d.onkeydown = (e) => e.key === "Enter" && e.target.matches("tr[data-i]") && one(shown[e.target.dataset.i]);
    q.oninput = paint;
    paint();
  }
  // one row, both sides
  async function one(q) {
    const N = names(),
      u = q.serp || q.url || "",
      F = qs.getAll("f");
    const d = drawer(
      label(q),
      `<div class="${klass(S.columns.length)}">${tiles(q, S.columns, N)}</div><div class="lg">${SIDES.map(
        (s) => `<span class="n">${ln(s)}<em class="t">${esc(N[s].full)}</em></span>`,
      ).join("")}</div><div class="plot" data-c><div class="sk" style="height:200px"></div></div><div class="ac">${
        q.filter && !F.includes(q.filter) ? `<button class="pill" type="button" data-both>${ico("filter")}Filter both sides by this</button>` : ""
      }${
        /^https?:/.test(u)
          ? `<a class="pill" target="_blank" rel="noopener" href="${esc(u)}">${ico("external")}${
              q.serp ? `See on ${K.source === "bing" ? "Bing" : "Google"}` : "Open page"
            }</a>`
          : ""
      }</div>`,
    );
    const el = d.querySelector("[data-c]"),
      both = d.querySelector("[data-both]");
    if (both)
      both.onclick = () => {
        document.querySelectorAll("dialog[open]").forEach((z) => z.close());
        set({ f: F.concat(q.filter) });
        scrollTo({ top: 0 });
      };
    if (!q.filter) return el.remove();
    try {
      const r = await sapi(`${SRC}compare/`, { ...two(), f: q.filter });
      if (el.isConnected) plot(el, r, [T_k()], { h: 210 });
    } catch (e) {
      if (el.isConnected) K.failed(el, e, () => one(q));
    }
  }
  const T_k = () => pickable()[0];

  // choosing the two sides
  const FIRST = ["cluster", "group", "saved"],
    WORD = { a: "First side", b: "Second side" };
  function open(err) {
    if (!C) return;
    const F = qs.getAll("f"),
      f = on() ? sides() : { a: plain(F), b: [] };
    D = { f, keep: on() ? F : [], bad: { a: "", b: "" }, open: !f.a.length ? "a" : !f.b.length ? "b" : null };
    if (err && err.side) D.bad[err.side] = err.message;
    const d = dialog(
      "duo-d",
      "",
      `<div class="ch"><h3>${ico("split")}Compare two filters</h3><span class="sp"></span><button class="ib" type="button" data-close aria-label="Close">${ico(
        "close",
      )}</button></div>${
        D.keep.length ? `<p class="kpt">On both sides: ${esc(D.keep.map(name).join(", "))}</p>` : ""
      }<div class="duo-2"><section data-side="a" aria-label="First side"></section><button class="ib" type="button" data-swap data-tip="Swap the two sides" aria-label="Swap the two sides">${ico(
        "swap",
      )}</button><section data-side="b" aria-label="Second side"></section></div><div class="end"><span class="muted" role="status"></span><span class="sp"></span><button class="pill" type="button" data-close>Cancel</button><button class="go" type="button" data-go>Compare</button></div>`,
    );
    // clicks outside keep the choices
    d.setAttribute("data-stay", "");
    d.querySelector("[data-swap]").onclick = () => {
      D.f = { a: D.f.b, b: D.f.a };
      D.bad = { a: D.bad.b, b: D.bad.a };
      D.open = !D.f.a.length ? "a" : !D.f.b.length ? "b" : null;
      paint();
    };
    d.querySelector("[data-go]").onclick = go;
    paint();
    check();
  }
  const side = (s) => $("duo-d").querySelector(`[data-side="${s}"]`);
  // server names and checks filters
  const ask = (F) => {
    const p = { f: F, type: qs.get("type") };
    return sapi(`${SRC}meta/`, p, { state: false }).then((r) => {
      r.chips.forEach((c) => said.set(c.f, c.label));
      return r.chips;
    });
  };
  async function check() {
    const mine = D;
    await Promise.all(
      SIDES.map(async (s) => {
        if (!mine.f[s].length || mine.bad[s]) return;
        const bad = (await ask(mine.f[s]).catch(() => [])).find((c) => c.error);
        if (bad && mine === D) D.bad[s] = bad.error;
      }),
    );
    if (mine === D && $("duo-d").open) SIDES.forEach((s) => D.bad[s] && draft(s));
    if (mine === D) ready();
  }
  function ready(text) {
    const d = $("duo-d"),
      full = D.f.a.length && D.f.b.length,
      twin = full && same(D.f);
    d.querySelector("[role=status]").textContent = text || (twin ? "Both sides are the same" : full ? "" : "Choose a filter for each side");
    d.querySelector("[data-go]").disabled = !full || twin || !!text || !!(D.bad.a || D.bad.b);
  }
  const paint = () => {
    SIDES.forEach(draft);
    ready();
    const next = $("duo-d").querySelector(D.open ? `[data-side="${D.open}"] [data-dim]` : "[data-go]");
    if (next) next.focus();
  };
  function draft(s) {
    const el = side(s),
      F = D.f[s],
      show = D.open === s,
      dims = C.dims.concat((meta.saved_filters || []).length ? "saved" : []);
    dims.sort((a, b) => (FIRST.indexOf(b) >= 0) - (FIRST.indexOf(a) >= 0) || (FIRST.includes(a) ? FIRST.indexOf(a) - FIRST.indexOf(b) : 0));
    const word = (d) => (d === "saved" ? "Saved filter" : C.N[d] || d);
    const own = savedAs(F);
    el.innerHTML = `<h4>${ln(s)}${WORD[s]}${own ? `<span class="muted t">${esc(own.name)}</span>` : ""}</h4>${
      F.length
        ? `<div class="chips">${F.map(
            (f, i) =>
              `<span class="cp" title="${esc(name(f))}"><span class="t">${esc(name(f))}</span><button type="button" aria-label="Remove ${esc(
                name(f),
              )}" data-x="${i}">${ico("close")}</button></span>`,
          ).join("")}</div>`
        : ""
    }${
      show
        ? `<div class="pop fp">${`<div class="dm">${dims
            .map((d) => `<button class="o" type="button" data-dim="${d}">${ico(C.PIC[d] || "filter")}<span class="t">${word(d)}</span></button>`)
            .join("")}</div>`}</div>`
        : `<button class="pill" type="button" data-more>${ico("plus")}${F.length ? "Add another filter" : "Choose a filter"}</button>`
    }<p class="bad" role="alert">${esc(D.bad[s])}</p>`;
    el.querySelectorAll("[data-x]").forEach(
      (b) =>
        (b.onclick = () => {
          D.f[s] = F.filter((_, i) => i !== +b.dataset.x);
          D.bad[s] = "";
          if (!D.f[s].length) D.open = s;
          paint();
          check();
        }),
    );
    const more = el.querySelector("[data-more]");
    if (more)
      more.onclick = () => {
        D.open = s;
        paint();
      };
    el.querySelectorAll("[data-dim]").forEach(
      (b) =>
        (b.onclick = () => {
          const d = b.dataset.dim,
            opt = { ...C.opt, saved: (meta.saved_filters || []).map((x) => [x.id, x.name, ico("star")]) };
          rule(
            el.querySelector(".fp"),
            d,
            { ...C, opt, N: { ...C.N, saved: "Saved filter" } },
            () => {
              D.bad[s] = "";
              draft(s);
              ready();
              el.querySelector(`[data-dim="${d}"]`).focus();
            },
            (f) => add(s, f),
          );
        }),
    );
  }
  async function add(s, f) {
    const mine = D,
      F = D.f[s],
      more = plain([f]).filter((x) => !F.includes(x));
    if (more.length) {
      const box = side(s).querySelector(".fp"),
        bad = side(s).querySelector(".bad");
      box.classList.add("old");
      let c;
      try {
        const L = await ask(F.concat(more));
        c = L.find((x) => x.error && more.includes(x.f));
        // the server drops unknown kinds
        if (L.length <= F.length && !L.some((x) => more.includes(x.f))) c = { error: "This filter does not work here" };
      } catch (e) {
        c = { error: e.message };
      }
      if (mine !== D || !box.isConnected) return;
      box.classList.remove("old");
      // keep the text to fix
      if (c && c.error) {
        bad.textContent = c.error;
        const t = box.querySelector("form .in");
        if (t) t.focus();
        return;
      }
      D.f[s] = F.concat(more);
      D.bad[s] = "";
    }
    D.open = SIDES.find((x) => !D.f[x].length) || null;
    paint();
  }
  // same call as the page
  async function go() {
    const mine = D,
      f = D.f,
      p = K.state();
    p.delete("f");
    D.keep.forEach((x) => p.append("f", x));
    SIDES.forEach((s) => f[s].forEach((x) => p.append(KEY[s], x)));
    ready("Comparing");
    try {
      await K.api(`s/${site}/${SRC}compare/?${p}`);
    } catch (e) {
      if (mine !== D || !$("duo-d").open) return;
      if (e.side) {
        D.bad[e.side] = e.message;
        draft(e.side);
      } else toast(e.message, 1);
      return ready();
    }
    if (mine !== D || !$("duo-d").open) return;
    $("duo-d").close();
    set({ f: D.keep.length ? D.keep : null, f1: f.a, f2: f.b });
    scrollTo({ top: 0 });
  }

  const know = (m, c) => {
    meta = m;
    C = c;
  };
  K.compare = { on, start, end, show, draw, open, know };
  K.resize(draw);
})();
