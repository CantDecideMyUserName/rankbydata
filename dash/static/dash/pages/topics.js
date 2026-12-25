(function () {
  const { $, esc, num, short, pc, ico, info, delta, mid, path, site, qs, sapi, go, tools, save, toast, skel, empty } = K;
  const { KINDS, say, send, base, undoToast, sure, edit, assign, bad } = window.TRULES;
  const AI = window.TAI;
  const MINE = ["open", "q", "p", "s", "d", "oq", "op", "os", "every"],
    PER = 20,
    LINES = ["var(--ic-blue)", "var(--ic-violet)", "var(--ic-teal)", "var(--ic-orange)"],
    TABS = [
      { id: "topics", l: "Topics" },
      { id: "sections", l: "Sections" },
      { id: "gaps", l: "Gaps" },
      { id: "suggested", l: "Suggested" },
    ],
    GAP = "Queries your site shows for, below page one, that none of your pages is about";
  const cap = (s) => s[0].toUpperCase() + s.slice(1),
    one = (n, a) => `${num(n)} ${a[n === 1 ? 0 : 1]}`,
    P = (k, d) => qs.get(k) || d || "",
    put = (o) => K.set(o),
    tab = () => (TABS.find((t) => t.id === P("show")) || TABS[0]).id,
    kind = () => (tab() === "sections" ? "sections" : "topics"),
    R = () => KINDS[kind()],
    pos = K.M.position.f,
    flat = (s) => s.toLowerCase().replace(/[-_/]+/g, " ").trim(),
    // the home page has no words
    named = (label) => (label === "/" ? '<span class="t">Home page</span>' : mid(label)),
    // same path on two hosts
    tag = (p, all) => (all.some((x) => x !== p && x.label === p.label) ? mid(p.key) : named(p.label)),
    perf = (f) => go(`google/?${new URLSearchParams({ f })}`);
  // filters belong to Performance
  if (qs.has("f")) {
    qs.delete("f");
    K.address(`?${qs}`);
  }
  let meta,
    marks = {},
    D = {},
    out = null,
    run = 0,
    met = "clicks",
    lines = null,
    picked = new Set(),
    tasks = null,
    sugg = null;

  // tabs, back button works
  const link = (id) => {
    const x = K.state();
    if (id !== "topics") x.append("show", id);
    const s = x.toString();
    return location.pathname + (s ? `?${s}` : "");
  };
  function drawTabs() {
    const T = D.topics,
      n = {
        topics: T && T.items && T.items.length,
        sections: D.sections && D.sections.items && !D.sections.auto ? D.sections.items.length : null,
        gaps: T && T.gaps && T.gaps.length,
        suggested: T && T.suggested && T.suggested.length,
      };
    $("tb").innerHTML = TABS.map(
      (t) =>
        `<a href="${esc(link(t.id))}" data-t="${t.id}"${t.id === tab() ? ' aria-current="page"' : ""}>${t.l}${n[t.id] == null ? "" : ` <small>${num(n[t.id])}</small>`}</a>`,
    ).join("");
    $("tb").scrollLeft = $("tb").querySelector("[aria-current]").offsetLeft - 40;
    cta();
  }
  const reread = () => {
    [...qs.keys()].forEach((k) => qs.delete(k));
    new URLSearchParams(location.search).forEach((v, k) => qs.append(k, v));
  };
  $("tb").onclick = (e) => {
    const a = e.target.closest("a");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    if (a.hasAttribute("aria-current")) return;
    K.address(a.href, 1);
    reread();
    turn();
  };
  K.onBack(() => {
    const old = K.state().toString();
    reread();
    old === K.state().toString() ? turn() : all();
  });
  const turn = () => {
    out = null;
    picked = new Set();
    lines = null;
    drawTabs();
    D[kind()] ? draw() : all();
  };

  // the one green button
  function cta() {
    const b = $("cta"),
      on = sugg ? sugg.filter((s) => s.on) : [],
      none = tab() === "topics" && D.topics && D.topics.items && !D.topics.items.length,
      adding = (tab() === "suggested" || none) && on.length;
    b.innerHTML = `${ico("plus")}<span>${adding ? `Add ${one(on.length, ["topic", "topics"])}` : `New ${R().one}`}</span>`;
    b.onclick = adding ? () => addAll(on, b) : () => edit(R(), { saved });
  }
  const saved = (item, was) => {
    if (was) {
      toast("Saved");
      return all();
    }
    added(`${item.name} added`, () => send(`${base(R()) + item.id}/`, "DELETE"));
  };
  const added = (text, back) => {
    const P0 = R();
    undoToast(text, async () => {
      await back();
      toast("Undone");
      if (P0 === R()) all();
    });
    picked = new Set();
    all();
  };

  const why = () => {
    if (!meta.site.gsc || !meta.earliest) return K.nodata("google", meta.site.gsc);
  };
  const stop = (h) => {
    $("kp").hidden = true;
    $("wr").classList.remove("old");
    $("wr").innerHTML = `<section class="card full">${h}</section>`;
  };
  const board = (k) => sapi("topics/", { kind: k });
  // no earlier data, no change
  const whole = (b) => {
    const c = meta.compare;
    if (c && c.end && meta.earliest && c.end < meta.earliest)
      [b.total, b.inside, b.outside, ...(b.items || [])].forEach((x) => x && (x.prev = null));
    return b;
  };

  async function all() {
    const n = ++run,
      k = kind(),
      other = k === "topics" ? "sections" : "topics";
    out = null;
    drawTabs();
    document.querySelectorAll("#wr, #kp").forEach((x) => x.classList.toggle("old", !!D[k]));
    let m, b;
    try {
      [m, b] = await Promise.all([sapi("meta/"), board(k)]);
    } catch (e) {
      if (n !== run) return;
      D = {};
      stop(empty(esc(e.message), '<button class="pill" id="again" type="button">Try again</button>'));
      $("again").onclick = all;
      return;
    }
    if (n !== run) return;
    meta = m;
    D = { [k]: whole(b) };
    sugg = quick = null;
    K.bar(meta, { filters: false });
    K.note(b);
    $("sub").textContent = K.dates(b.range);
    document.querySelectorAll("#wr, #kp").forEach((x) => x.classList.remove("old"));
    draw();
    if (why()) return;
    ideasOnce();
    board(other)
      .then((r) => {
        if (n !== run) return;
        D[other] = whole(r);
        drawTabs();
      })
      .catch(() => {});
    const c = b.range;
    sapi("markers/", { start: c.start, end: c.end }, { state: false })
      .then((k) => {
        if (n !== run) return;
        marks = k;
        plot();
      })
      .catch(() => {});
  }

  // suggestions made by AI earlier
  let looked = 0;
  const ideasOnce = () => {
    if (looked) return;
    looked = 1;
    AI.load()
      .then(() => tab() === "suggested" && AI.wanted() && draw())
      .catch(() => (looked = 0));
  };
  AI.on((more, show) => {
    if (show && tab() !== "suggested") {
      K.address(link("suggested"), 1);
      reread();
    }
    if (show) scrollTo(0, 0);
    if (more) return all();
    if (D[kind()]) draw();
  });
  const askAi = (what) => {
    const b = document.createElement("button");
    b.className = "pill";
    b.type = "button";
    b.innerHTML = `${ico("bot")}Suggest with AI`;
    b.onclick = () => AI.ask(what);
    return b;
  };

  function draw() {
    drawTabs();
    const no = why(),
      B = D[kind()];
    if (no) return stop(no);
    if (B.unavailable) return stop(empty(esc(B.unavailable.message)));
    if (!sugg && D.topics) sugg = D.topics.suggested.map((s) => Object.assign({ on: true }, s));
    cta();
    numbers(B);
    $("wr").className = "wrap tw";
    if (tab() === "gaps") return shell(["c-gaps"]), gaps();
    if (tab() === "suggested") {
      shell((AI.wanted() ? ["c-ai"] : []).concat("c-sugg", "c-fold"));
      if ($("c-ai")) AI.draw($("c-ai"));
      suggested($("c-sugg"));
      return folders($("c-fold"));
    }
    if (!B.items.length) {
      shell(["c-none", "c-sugg", "c-out"]);
      nothing($("c-none"));
      suggested($("c-sugg"));
      return outside();
    }
    shell(["c-line", "c-share", "c-list"].concat(B.auto ? [] : "c-out"));
    chart();
    list();
    outside();
  }
  const WIDE = { "c-line": "w8", "c-share": "w4" };
  const shell = (ids) =>
    ($("wr").innerHTML = ids.map((i) => `<section class="card tl ${WIDE[i] || "full"}" id="${i}"></section>`).join(""));

  const of = (a, b) => (a && b ? `<span class="of">${pc(a / b)}${tab() === "topics" ? "" : " of all"}</span>` : "");
  function numbers(B) {
    const t = tab(),
      ch = (x, m) => (x.prev ? delta(x.cur[m], x.prev[m], m) : "");
    $("kp").hidden = t === "suggested";
    if (t === "suggested") return;
    if (t === "gaps") {
      const sum = (k) => B.gaps.reduce((n, g) => n + g[k], 0);
      return K.kpis($("kp"), [
        ["Gaps", num(B.gaps.length), "", GAP],
        ["Queries", num(sum("count"))],
        ["Impressions", short(sum("impressions"))],
        ["Clicks now", num(sum("clicks"))],
      ]);
    }
    const all = B.total.cur.clicks;
    if (B.auto)
      return K.kpis($("kp"), [
        ["Clicks", num(all), ch(B.total, "clicks")],
        ["Impressions", short(B.total.cur.impressions), ch(B.total, "impressions")],
        ["Pages", num(B.total.count)],
        ["Sections", num(B.items.length), "", "Made from the folders of your site. Make your own to replace them"],
      ]);
    K.kpis(
      $("kp"),
      [
        [
          `Clicks in ${R().many}`,
          num(B.inside.cur.clicks),
          ch(B.inside, "clicks") + of(B.inside.cur.clicks, all),
          t === "topics" ? "Share of the clicks where Google names the query. Google hides rare queries" : "",
        ],
        [`Clicks in no ${R().one}`, num(B.outside.cur.clicks), ch(B.outside, "clicks")],
      ].concat(
        t === "topics"
          ? [
              ["Queries in no topic", num(B.outside.count)],
              ["Gaps", num(B.gaps.length), B.gaps.length ? '<button class="lk" data-gaps>See them</button>' : "", GAP],
            ]
          : [
              ["Pages in no section", num(B.outside.count)],
              ["Sections", num(B.items.length)],
            ],
      ),
    );
    const b = $("kp").querySelector("[data-gaps]");
    if (b) b.onclick = () => $("tb").querySelector('[data-t="gaps"]').click();
  }

  const card = (el, title, tip, right) => {
    el.innerHTML = `<div class="ch"><h3>${title}</h3>${tip ? info(tip) : ""}<span class="sp"></span>${right || ""}<span class="tools"></span></div><div class="bd"></div><div class="cf" hidden><span class="ct"></span><span class="pg"></span></div>`;
    return el.querySelector(".bd");
  };
  const pager = (el, total, per, key, words) => {
    const pages = Math.max(1, Math.ceil(total / per)),
      page = Math.min(pages, Math.max(1, +P(key, 1) || 1));
    el.querySelector(".cf").hidden = !total;
    el.querySelector(".ct").textContent =
      pages > 1 ? `${num((page - 1) * per + 1)} to ${num(Math.min(total, page * per))} of ${num(total)}` : one(total, words);
    el.querySelector(".pg").innerHTML =
      pages > 1
        ? `<button class="pill"${page < 2 ? " disabled" : ""}>Back</button><button class="pill"${page >= pages ? " disabled" : ""}>Next</button>`
        : "";
    el.querySelectorAll(".pg button").forEach(
      (b, i) =>
        (b.onclick = () => {
          put({ [key]: page + (i ? 1 : -1), open: null });
          el.scrollIntoView({ block: "start" });
        }),
    );
    return (page - 1) * per;
  };
  const th = (cols, sort, dir) =>
    `<thead><tr>${cols
      .map(
        (c) =>
          `<th scope="col" class="${c.c || ""}"${c.w ? ` style="width:${c.w}px"` : ""}${c.k && sort === c.k ? ` aria-sort="${dir > 0 ? "ascending" : "descending"}"` : ""}>${
            c.k
              ? `<button data-s="${c.k}" aria-pressed="${sort === c.k}">${c.l}${sort === c.k ? (dir > 0 ? " ↑" : " ↓") : ""}</button>`
              : c.l || (c.sr ? `<span class="sr">${c.sr}</span>` : "")
          }${c.t ? info(c.t) : ""}</th>`,
      )
      .join("")}</tr></thead>`;
  // open row spans the columns on screen
  const wide = () =>
    document.querySelectorAll(".tk0 tr.det > td").forEach((d) => {
      d.colSpan = [...d.closest("table").querySelectorAll(":scope > thead th")].filter((h) => h.offsetWidth).length;
    });
  const search = (id, key, text) => {
    const q = $(id);
    q.placeholder = text;
    q.setAttribute("aria-label", text);
    if (q.value.trim() !== P(key) && (!q.t || document.activeElement !== q)) q.value = P(key);
    q.oninput = () => {
      clearTimeout(q.t);
      q.t = setTimeout(() => ((q.t = 0), put(Object.assign({ [key]: q.value.trim() || null }, key === "oq" ? { op: null } : { p: null, open: null }))), 250);
    };
  };
  const box = (id) => `<input class="in ex0" type="search" id="${id}" autocomplete="off">`;

  // lines and shares
  const best = (k) => D[kind()].items.slice().sort((a, b) => (b.cur[k] || 0) - (a.cur[k] || 0));
  function chart() {
    const pick = `<div role="group" aria-label="Chart shows" id="mt"></div>`,
      bd = card($("c-line"), `<span id="ln-t"></span>`, "", pick);
    $("c-line").querySelector(".cf").remove();
    bd.innerHTML = `<div class="lgr"><div class="lg" id="lg"></div><details class="dd" id="pk"></details></div><div id="plot"></div>`;
    card($("c-share"), `Share of <span id="sh-t"></span>`, "One query can be in two topics").innerHTML = `<div class="cvl" id="cv"></div>`;
    $("c-share").querySelector(".cf").remove();
    if (kind() === "sections") $("c-share").querySelector(".ch .q").remove();
    if (!lines) lines = best("clicks").slice(0, 4).map((i) => i.id);
    plot();
  }
  function plot() {
    if (!$("plot")) return;
    const B = D[kind()],
      m = K.M[met],
      on = B.items.filter((i) => lines.includes(i.id) && i.series).sort((a, b) => lines.indexOf(a.id) - lines.indexOf(b.id));
    $("ln-t").textContent = `${m.l} by ${R().one}`;
    K.seg($("mt"), ["clicks", "impressions", "position"].map((k) => [k, K.M[k].l]), met, (k) => {
      met = k;
      plot();
    });
    const S = on.map((i, n) => ({ n: i.name, c: LINES[n], v: i.series[met] }));
    $("lg").innerHTML = S.map((s) => `<span><i style="background:${s.c}"></i><b title="${esc(s.n)}">${esc(s.n)}</b></span>`).join("");
    const pk = $("pk"),
      open = pk.open;
    pk.hidden = B.items.length < 2;
    pk.innerHTML = `<summary class="pill">Choose ${R().many}${ico("chevronDown")}</summary><div class="pop pick">${best("clicks")
      .map(
        (i) =>
          `<label><input type="checkbox" value="${esc(i.id)}"${lines.includes(i.id) ? " checked" : ""}${!lines.includes(i.id) && lines.length > 3 ? " disabled" : ""}><span class="t">${esc(i.name)}</span></label>`,
      )
      .join("")}</div>`;
    pk.open = open;
    pk.querySelectorAll("input").forEach(
      (x) =>
        (x.onchange = () => {
          const id = B.items.find((i) => String(i.id) === x.value).id;
          lines = x.checked ? lines.concat(id) : lines.filter((y) => y !== id);
          plot();
        }),
    );
    const any = S.some((s) => s.v.some((v) => v != null));
    if (any) window.TLINES($("plot"), B.buckets, S, m, marks);
    else $("plot").innerHTML = empty(S.length ? "No numbers in these dates" : `Choose a ${R().one} to see its line`);
    tools($("c-line"), `${m.l} by ${R().one}`, () =>
      save(
        `${site}-${R().many}-${met}.csv`,
        [["date"].concat(S.map((s) => s.n))].concat(B.buckets.map((b, i) => [b.start].concat(S.map((s) => s.v[i])))),
      ),
    );
    shares(met === "position" ? "clicks" : met, B);
  }
  function shares(k, B) {
    const whole = B.total.cur[k] || 0,
      rows = best(k)
        .slice(0, 8)
        .map((i) => ({ n: i.name, v: i.cur[k], id: i.id })),
      rest = B.auto ? [] : { n: `No ${R().one}`, v: B.outside.cur[k], none: 1 };
    $("sh-t").textContent = K.M[k].l.toLowerCase();
    $("cv").innerHTML = rows
      .concat(rest)
      .map(
        (r) =>
          `<button type="button" class="bar0${r.none ? " none" : ""}" data-id="${r.none ? "" : esc(r.id)}"><span class="t">${esc(r.n)}</span><b>${num(r.v)}</b><small>${whole ? pc(r.v / whole) : "-"}</small><i style="--w:${whole ? ((100 * r.v) / whole).toFixed(1) : 0}%"></i></button>`,
      )
      .join("");
    if (rows.length < 6 && !B.auto) ideas(6 - rows.length);
    $("cv").querySelectorAll(".bar0").forEach(
      (b) =>
        (b.onclick = () => {
          if (!b.dataset.id) return $("c-out").scrollIntoView({ block: "start", behavior: "smooth" });
          put({ open: b.dataset.id, q: null, p: null });
          $("c-list").scrollIntoView({ block: "start", behavior: "smooth" });
        }),
    );
  }

  async function ideas(n) {
    const T = kind() === "topics",
      L = (T ? sugg || [] : await folderIdeas().catch(() => [])).slice(0, n);
    if (!L.length || !$("cv") || T !== (kind() === "topics") || $("cv").querySelector(".sg0")) return;
    $("cv").insertAdjacentHTML(
      "beforeend",
      `<div class="sg0"><h4>Suggested</h4>${L.map((x, i) => `<div><span class="t">${esc(x.name)}</span><small>${T ? `${short(x.cur.impressions)} impressions` : one(x.matches, ["page", "pages"])}</small><button class="pill" type="button" data-g="${i}">${ico("plus")}Add</button></div>`).join("")}</div>`,
    );
    $("cv").querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => addAll([L[b.dataset.g]], b)));
  }

  // one row for each topic
  const VAL = {
    name: (i) => i.name.toLowerCase(),
    order: (i) => D[kind()].items.indexOf(i),
    clicks: (i) => i.cur.clicks,
    impressions: (i) => i.cur.impressions,
    position: (i) => i.cur.position,
    pages: (i) => i.page_count,
    queries: (i) => i.queries,
    gaps: (i) => i.gap_count,
  };
  function rowsNow() {
    const s = VAL[P("s")] ? P("s") : "clicks",
      up = P("d") ? P("d") === "asc" : s === "name" || s === "order",
      w = flat(P("q")),
      L = D[kind()].items.filter((i) => !w || flat(`${i.name} ${i.main ? path(i.main) : ""}`).includes(w));
    L.sort((a, b) => {
      const x = VAL[s](a),
        y = VAL[s](b);
      return x == null || y == null ? (x == null) - (y == null) : (x < y ? -1 : x > y ? 1 : 0) * (up ? 1 : -1);
    });
    return [L, s, up ? 1 : -1];
  }
  const SORTS = [
    ["clicks", "Clicks"],
    ["impressions", "Impressions"],
    ["position", "Position"],
    ["name", "Name"],
    ["order", "Own order"],
  ];
  function list() {
    const el = $("c-list"),
      B = D[kind()],
      T = kind() === "topics",
      auto = B.auto;
    if (!el.querySelector(".bd")) {
      card(
        el,
        cap(R().many),
        T ? "The hub is the page named after the topic. Open a row to see the map" : "Open a row to see the pages",
        `${auto ? `<button class="pill ex" id="keep" type="button">${ico("folder")}Save these sections</button>` : ""}<details id="srt"></details>${box("iq")}`,
      );
      if (auto) $("keep").onclick = () => keepFolders($("keep"));
    }
    const [L, s, dir] = rowsNow(),
      bd = el.querySelector(".bd");
    K.menu($("srt"), "sort", SORTS.find((x) => x[0] === s) ? `Sort: ${SORTS.find((x) => x[0] === s)[1]}` : "Sort", SORTS.filter((x) => !auto || x[0] !== "order"), s, (k) =>
      put({ s: k === "clicks" ? null : k, d: null, p: null }),
    );
    search("iq", "q", `Search ${R().many}`);
    if (!L.length) {
      bd.innerHTML = empty(`No ${R().one} has these words`);
      el.querySelector(".cf").hidden = true;
      return;
    }
    const id = P("open");
    if (id && !qs.has("p")) {
      const at = L.findIndex((i) => String(i.id) === id);
      if (at >= PER) qs.set("p", Math.floor(at / PER) + 1);
    }
    const from = pager(el, L.length, PER, "p", [R().one, R().many]),
      rows = L.slice(from, from + PER),
      // the strongest one starts open
      open = id === "none" ? "" : id || (P("q") || from ? "" : String(rows[0].id)),
      mx = Math.max(...L.map((i) => i.cur.clicks), 1),
      cols = [
        { w: 48, sr: "Star", c: "w" },
        { k: "name", l: cap(R().one), c: "nc" },
        { l: "Trend", w: 132, c: "p1" },
        { k: "clicks", l: "Clicks", w: 128, c: "x" },
        { k: "impressions", l: "Impressions", w: 142, c: "p2" },
        { k: "position", l: "Position", w: 118, c: "p2" },
        { k: "pages", l: "Pages", w: 76, c: "p1" },
        T ? { k: "gaps", l: "Gaps", w: 86, c: "p1", t: GAP } : { k: "queries", l: "Queries", w: 96, c: "p1" },
        { w: 44, sr: "More", c: "w" },
        { w: 40, sr: "Open", c: "e" },
      ],
      cell = (i, k) => `${K.M[k].s(i.cur[k])}${i.prev ? delta(i.cur[k], i.prev[k], k) : ""}`;
    bd.innerHTML = `<table class="gr tk0">${th(cols, s, dir)}<tbody>${rows
      .map((i, n) => {
        const on = String(i.id) === open;
        return `<tr data-i="${n}" class="${on ? "on" : ""}"><td class="w">${auto ? "" : `<button class="ib str" data-a="star" aria-pressed="${i.priority}" aria-label="Star ${esc(i.name)}" data-tip="${i.priority ? "Starred. Counts more in Opportunities" : "Star it to count it more in Opportunities"}">${ico("star")}</button>`}</td><td class="nc"><button class="nm" aria-expanded="${on}" style="--w:${((100 * i.cur.clicks) / mx).toFixed(1)}%"><span class="t">${esc(i.name)}</span></button><span class="ds" title="${i.main ? esc(i.main) : ""}">${i.main ? `<span>${T ? "Hub" : "Top page"}</span>${named(path(i.main))}` : "No page shows for it yet"}</span></td><td class="p1">${i.series ? K.spark(i.series.clicks, 108, 26, "var(--p)") : ""}</td><td class="x">${cell(i, "clicks")}</td><td class="p2">${cell(i, "impressions")}</td><td class="p2">${cell(i, "position")}</td><td class="p1">${num(i.page_count)}</td><td class="p1">${T ? num(i.gap_count) : num(i.queries)}</td><td class="w"><details class="dd mo0"><summary class="ib" aria-label="More for ${esc(i.name)}">${ico("more")}</summary><div class="pop r">${moves(i, L, s, dir, auto)}</div></details></td><td class="e">${ico("chevronDown")}</td></tr>${on ? `<tr class="det"><td colspan="10"><div class="dt0" id="det"></div></td></tr>` : ""}`;
      })
      .join("")}</tbody></table>`;
    wide();
    bd.querySelectorAll("[data-s]").forEach(
      (b) => (b.onclick = () => put({ s: b.dataset.s, d: s === b.dataset.s ? (dir < 0 ? "asc" : "desc") : null, p: null, open: null })),
    );
    bd.querySelectorAll("tr[data-i]").forEach((r) => {
      const i = rows[r.dataset.i];
      r.onclick = (e) => {
        const a = e.target.closest("[data-a]");
        if (a) return act[a.dataset.a](i, a, L);
        if (e.target.closest(".dd, a")) return;
        put({ open: String(i.id) === open ? "none" : i.id });
      };
    });
    tools(el, cap(R().many), () =>
      save(
        `${site}-${R().many}.csv`,
        [[R().one, "clicks", "clicks before", "impressions", "impressions before", "position", "pages", "queries", T ? "hub page" : "top page"]].concat(
          L.map((i) => [i.name, i.cur.clicks, i.prev && i.prev.clicks, i.cur.impressions, i.prev && i.prev.impressions, i.cur.position, i.page_count, i.queries, i.main]),
        ),
      ),
    );
    const x = rows.find((i) => String(i.id) === open);
    if (x) detail($("det"), x);
  }
  const moves = (i, L, s, dir, auto) =>
    auto
      ? `<a href="${esc(perf(i.filter))}">${ico("analytics")}<span class="t">See in Performance</span></a>`
      : `<button class="o" data-a="edit">${ico("edit")}<span class="t">Edit</span></button><a href="${esc(perf(i.filter))}">${ico("analytics")}<span class="t">See in Performance</span></a>${
          s === "order" && dir > 0 && !P("q")
            ? `<button class="o" data-a="up"${L[0] === i ? " disabled" : ""}>${ico("arrowUpRight")}<span class="t">Move up</span></button><button class="o" data-a="down"${L[L.length - 1] === i ? " disabled" : ""}>${ico("arrowDownRight")}<span class="t">Move down</span></button>`
            : ""
        }<hr><button class="o" data-a="drop">${ico("trash")}<span class="t">Delete</span></button>`;
  const drop = (i, after) =>
    sure(`Delete ${esc(i.name)}?`, `Your pages and numbers stay. Only the ${R().one} goes.`, "Delete", async (d) => {
      await send(`${base(R()) + i.id}/`, "DELETE");
      d.close();
      if (after) after();
      if (P("open") === String(i.id)) qs.delete("open"), K.address(`?${qs}`);
      toast("Deleted");
      all();
    });
  const shift = async (i, L, by) => {
    const a = D[kind()].items,
      n = a.indexOf(i);
    [a[n], a[n + by]] = [a[n + by], a[n]];
    list();
    try {
      await send(`${base(R())}order/`, "POST", { ids: a.map((x) => x.id) });
    } catch (e) {
      bad(e);
      all();
    }
  };
  const act = {
    edit: (i) => edit(R(), { item: i, saved, drop }),
    drop: (i) => drop(i),
    up: (i, b, L) => shift(i, L, -1),
    down: (i, b, L) => shift(i, L, 1),
    star: async (i, b) => {
      b.disabled = true;
      try {
        const r = await send(`${base(R()) + i.id}/`, "PATCH", { priority: !i.priority });
        i.priority = r.item.priority;
        tasks = null;
        list();
      } catch (e) {
        bad(e);
        b.disabled = false;
      }
    },
  };

  // hub in the middle
  const NODES = 7;
  function detail(el, i) {
    const T = kind() === "topics",
      pages = i.pages.filter((p) => p.key !== i.main),
      hub = i.pages.find((p) => p.key === i.main),
      seen = i.pages.slice().sort((a, b) => b.impressions - a.impressions)[0],
      gaps = T ? i.gaps : [],
      node = (p) =>
        `<a class="nd" href="${esc(perf(`page:equals:${p.key}`))}" title="${esc(p.key)}" data-c="${p.clicks}" data-page="${esc(p.key)}"><span class="n1">${tag(p, i.pages)}</span><span class="n2">${p.top_query ? `<span class="t">${esc(p.top_query)}</span>` : ""}</span><b>${short(p.clicks)}</b><small>${pos(p.position)}</small></a>`;
    el.innerHTML = `${
      hub
        ? `<div class="map${gaps.length ? "" : " no"}"><svg class="ln" aria-hidden="true"></svg>${
            gaps.length
              ? `<div class="mg g"><h4>No page answers these<span>Impressions, position</span></h4>${gaps
                  .slice(0, NODES - 1)
                  .map(
                    (g) =>
                      `<button type="button" class="nd gp" data-gap="${esc(g.query)}"><span class="n1"><span class="t">${esc(g.query)}</span></span><span class="n2"><span class="t">${g.count > 1 ? `and ${one(g.count - 1, ["query", "queries"])} like it` : "1 query"}</span></span><b>${short(g.impressions)}</b><small>${pos(g.position)}</small></button>`,
                  )
                  .join("")}</div>`
              : ""
          }<div class="mg h"><h4>${T ? "Hub page" : "Top page"}</h4><div class="hb" data-page="${esc(hub.key)}"><a class="n1" href="${esc(hub.key)}" target="_blank" rel="noopener" title="${esc(hub.key)}">${tag(hub, i.pages)}${ico("external")}</a><div class="h3"><span><b>${num(hub.clicks)}</b> clicks</span><span><b>${short(hub.impressions)}</b> impressions</span><span><b>${pos(hub.position)}</b> position</span></div>${hub.top_query ? `<p>Best query: ${esc(hub.top_query)}</p>` : ""}${
            T && seen.key !== hub.key && seen.impressions > 1.5 * hub.impressions
              ? `<p class="hint">Google shows ${esc(seen.label)} more often, ${short(seen.impressions)} impressions. Link it to the hub.</p>`
              : ""
          }</div></div><div class="mg p"><h4>${T ? "Other pages in this topic" : "Other pages in this section"}${pages.length ? "<span>Clicks, position</span>" : ""}</h4>${
            pages.slice(0, NODES).map(node).join("") || `<p class="n3">Only this page shows for these queries.</p>`
          }${i.page_count - 1 > NODES ? `<p class="n3"><a href="${esc(perf(i.filter))}">See all ${num(i.page_count)} pages</a></p>` : ""}</div></div>`
        : empty(`No page of yours shows for this ${R().one} in these dates`)
    }
      <div class="bt0"><section><h4 class="qh">Top queries</h4><div id="d-q">${skel(5)}</div></section><section><h4 class="qh">To do on these pages</h4><div id="d-t">${skel(3)}</div></section></div>
      <div class="end0">${i.rules ? `<button class="pill" type="button" data-e="edit">${ico("edit")}Edit rules</button>` : ""}<a class="pill" href="${esc(perf(i.filter))}">${ico("analytics")}See in Performance</a>${i.rules ? `<span class="rl0"><span class="t" title="${esc(`${cap(R().f)} ${say(i.rules, R().f)}`)}">${cap(R().f)} ${esc(say(i.rules, R().f))}</span></span>` : ""}</div>`;
    const b = el.querySelector("[data-e]");
    if (b) b.onclick = () => act.edit(i);
    el.querySelectorAll("[data-gap]").forEach(
      (g) =>
        (g.onclick = () => {
          K.address(link("gaps"), 1);
          reread();
          qs.set("open", g.dataset.gap);
          K.address(`?${qs}`);
          turn();
          scrollTo(0, 0);
        }),
    );
    wires(el);
    topQueries(i);
    todo(i);
  }
  function wires(el) {
    const m = el.querySelector(".map"),
      s = m && m.querySelector(".ln");
    if (!s || !s.getClientRects().length) return;
    const r = m.getBoundingClientRect(),
      h = m.querySelector(".hb").getBoundingClientRect(),
      at = h.top - r.top + h.height / 2,
      nodes = [...m.querySelectorAll(".nd")],
      most = Math.max(...nodes.map((n) => +n.dataset.c || 0), 1);
    s.setAttribute("width", r.width);
    s.setAttribute("height", r.height);
    s.innerHTML = nodes
      .map((n) => {
        const b = n.getBoundingClientRect(),
          y = b.top - r.top + b.height / 2,
          gap = n.classList.contains("gp"),
          x1 = (gap ? h.left : h.right) - r.left,
          x2 = (gap ? b.right : b.left) - r.left,
          c = (x1 + x2) / 2,
          w = gap ? 1.5 : 1.5 + 4 * Math.sqrt((+n.dataset.c || 0) / most);
        return `<path d="M${x1} ${at}C${c} ${at} ${c} ${y} ${x2} ${y}" fill="none" stroke="var(--${gap ? "faint" : "p300"})" stroke-width="${w.toFixed(1)}"${gap ? ' stroke-dasharray="3 5"' : ""} stroke-linecap="round"/>`;
      })
      .join("");
  }
  async function topQueries(i) {
    let r;
    try {
      r = await sapi("queries/", { limit: 6, f: i.filter });
    } catch (e) {
      if ($("d-q")) $("d-q").innerHTML = empty(esc(e.message));
      return;
    }
    if (!$("d-q") || P("open", String(i.id)) !== String(i.id)) return;
    $("d-q").innerHTML = (r.rows || []).length
      ? `<table class="qt"><thead><tr><th scope="col">Query</th><th scope="col" class="c4">Clicks</th><th scope="col" class="c4 p2">Impressions</th><th scope="col" class="c4">Position</th></tr></thead><tbody>${r.rows
          .map(
            (q) =>
              `<tr><td><a class="t" href="${esc(go(`keyword/?${new URLSearchParams({ q: q.label })}`))}" title="${esc(q.label)}">${esc(q.label)}</a></td><td>${num(q.cur.clicks)}</td><td class="p2">${num(q.cur.impressions)}</td><td>${pos(q.cur.position)}</td></tr>`,
          )
          .join("")}</tbody></table>${r.total_rows > r.rows.length ? `<a class="lk" href="${esc(perf(i.filter))}">See all ${num(r.total_rows)} queries</a>` : ""}`
      : empty("No queries in these dates");
  }
  // same tasks as Opportunities
  async function todo(i) {
    try {
      tasks = tasks || (await sapi("opps/action/")).items || [];
    } catch (e) {
      if ($("d-t")) $("d-t").innerHTML = empty(esc(e.message));
      return;
    }
    if (!$("d-t")) return;
    const mine = new Set(i.pages.map((p) => p.key)),
      L = tasks.filter((t) => t.page && !t.new_page && mine.has(t.page.key)).sort((a, b) => b.impact - a.impact),
      at = (k) => go(`opportunities/?${new URLSearchParams({ task: k })}`);
    $("d-t").innerHTML = L.length
      ? `<ul class="td0">${L.slice(0, 5)
          .map(
            (t) =>
              `<li><a href="${esc(at(t.key))}"><span class="n1">${named(t.page.label)}</span><span class="n2">${esc(t.steps[0].title)}</span><b>${t.impact ? `+${num(t.impact)}` : ""}</b></a></li>`,
          )
          .join("")}</ul><p class="n3">Likely extra clicks in 28 days</p>`
      : empty("Nothing to do on these pages now");
  }

  // queries with no topic
  async function outside(again) {
    const el = $("c-out");
    if (!el) return;
    const T = kind() === "topics",
      n = run,
      k = kind();
    if (!el.querySelector(".bd")) {
      card(
        el,
        T ? "Queries in no topic" : "Pages in no section",
        "",
        `<span class="sel0" id="o-s"></span><details id="o-r"></details>${box("oq")}`,
      ).innerHTML = skel(8);
    } else if (again) el.querySelector(".bd").classList.add("old");
    K.menu($("o-r"), "sort", P("os") === "clicks" ? "Sort: Clicks" : "Sort: Impressions", [["impressions", "Impressions"], ["clicks", "Clicks"]], P("os", "impressions"), (v) =>
      put({ os: v === "clicks" ? v : null, op: null }),
    );
    search("oq", "oq", T ? "Search queries" : "Search pages");
    const ask = JSON.stringify([k, P("oq"), P("op"), P("os"), P("every")]);
    let r = out && out.ask === ask && out;
    if (!r) {
      try {
        r = await sapi("topics/outside/", { kind: k, search: P("oq"), sort: P("os", "impressions"), page: P("op", 1), per: 12, every: P("every") ? 1 : null });
      } catch (e) {
        if (n === run && $("c-out") === el) {
          el.querySelector(".bd").innerHTML = empty(esc(e.message), '<button class="pill" type="button">Try again</button>');
          el.querySelector(".bd .pill").onclick = () => outside(1);
        }
        return;
      }
      if (n !== run || $("c-out") !== el || ask !== JSON.stringify([kind(), P("oq"), P("op"), P("os"), P("every")])) return;
      out = Object.assign(r, { ask });
    }
    const bd = el.querySelector(".bd"),
      total = r.pagination ? r.pagination.total : 0;
    bd.classList.remove("old");
    if (r.unavailable || !total) {
      bd.innerHTML = empty(
        r.unavailable ? esc(r.unavailable.message) : P("oq") ? "Nothing has these words" : T ? "Every query is in a topic" : "Every page is in a section",
      );
      el.querySelector(".cf").hidden = true;
      return select();
    }
    pager(el, total, r.pagination.per, "op", R().u);
    if (r.hidden)
      el.querySelector(".ct").insertAdjacentHTML(
        "beforeend",
        ` <button class="lk" id="o-e" data-tip="Brand names, past years and other noise">Show ${num(r.hidden)} left out</button>`,
      );
    else if (P("every")) el.querySelector(".ct").insertAdjacentHTML("beforeend", ' <button class="lk" id="o-e">Hide brand names and noise</button>');
    if ($("o-e")) $("o-e").onclick = () => put({ every: P("every") ? null : 1, op: null });
    const mx = Math.max(...r.rows.map((x) => x[P("os", "impressions")]), 1);
    bd.innerHTML = `<table class="gr ot"><thead><tr><th scope="col" class="w" style="width:44px"><input type="checkbox" id="o-a" aria-label="Pick all on this page"></th><th scope="col" class="nc">${cap(R().f)}</th><th scope="col" class="c4">Clicks</th><th scope="col" class="c4">Impressions</th><th scope="col" class="c4 p2">Position</th></tr></thead><tbody>${r.rows
      .map(
        (x, i) =>
          `<tr data-i="${i}"><td class="w"><input type="checkbox" value="${esc(x.key)}"${picked.has(x.key) ? " checked" : ""} aria-label="Pick ${esc(x.label)}"></td><td class="nc"><span class="nm" style="--w:${((100 * x[P("os", "impressions")]) / mx).toFixed(1)}%" title="${esc(x.key)}">${named(x.label)}</span></td><td>${num(x.clicks)}</td><td>${num(x.impressions)}</td><td class="p2">${pos(x.position)}</td></tr>`,
      )
      .join("")}</tbody></table>`;
    const boxes = [...bd.querySelectorAll("tbody input")],
      sync = () => {
        $("o-a").checked = boxes.every((b) => b.checked);
        $("o-a").indeterminate = !$("o-a").checked && boxes.some((b) => b.checked);
        select();
      },
      flip = (b, on) => {
        b.checked = on;
        on ? picked.add(b.value) : picked.delete(b.value);
      };
    bd.querySelectorAll("tr[data-i]").forEach(
      (tr) =>
        (tr.onclick = (e) => {
          const b = tr.querySelector("input");
          flip(b, e.target === b ? b.checked : !b.checked);
          sync();
        }),
    );
    $("o-a").onclick = (e) => {
      boxes.forEach((b) => flip(b, e.target.checked));
      sync();
    };
    sync();
    tools(el, T ? "Queries in no topic" : "Pages in no section", async () => {
      const x = await sapi("topics/outside/", { kind: k, search: P("oq"), sort: P("os", "impressions"), per: 200, every: P("every") ? 1 : null });
      save(`${site}-no-${R().one}.csv`, [[R().f, "clicks", "impressions", "position"]].concat(x.rows.map((y) => [y.key, y.clicks, y.impressions, y.position])));
    });
  }
  function select() {
    const s = $("o-s");
    if (!s) return;
    s.innerHTML = picked.size
      ? `<button class="pill on0" type="button">${ico("plus")}Add ${num(picked.size)} to a ${R().one}</button>`
      : "";
    if (picked.size)
      s.firstChild.onclick = () =>
        assign(R(), {
          picked: [...picked],
          items: D[kind()].auto ? [] : D[kind()].items,
          pool: (out && out.rows ? out.rows : []).map((r) => r.label.toLowerCase()),
          saved: added,
        });
  }

  // no page is about these
  function gaps() {
    const el = $("c-gaps"),
      B = D.topics;
    if (!el.querySelector(".bd")) card(el, "Queries with no page", GAP, box("iq"));
    search("iq", "q", "Search gaps");
    const bd = el.querySelector(".bd"),
      w = flat(P("q")),
      name = (id) => (B.items.find((i) => i.id === id) || {}).name,
      VALS = { impressions: (g) => g.impressions, position: (g) => g.position, queries: (g) => g.count },
      s = VALS[P("s")] ? P("s") : "impressions",
      dir = P("d") === "asc" ? 1 : -1,
      L = B.gaps
        .filter((g) => !w || g.queries.some((q) => flat(q.query).includes(w)))
        .sort((a, b) => (VALS[s](a) - VALS[s](b)) * dir);
    if (!L.length) {
      bd.innerHTML = empty(w ? "No gap has these words" : "No gaps in these dates", w ? "" : "<span>Your pages cover the queries your site shows for.</span>");
      el.querySelector(".cf").hidden = true;
      return;
    }
    if (P("open") && !qs.has("p")) {
      const at = L.findIndex((g) => g.query === P("open"));
      if (at >= PER) qs.set("p", Math.floor(at / PER) + 1);
    }
    const from = pager(el, L.length, PER, "p", ["gap", "gaps"]),
      rows = L.slice(from, from + PER),
      open = P("open") === "none" ? "" : P("open") || (w || from ? "" : rows[0].query),
      mx = Math.max(...L.map((g) => g.impressions), 1),
      any = L.some((g) => g.topics.length),
      cols = [
        { l: "Query", c: "nc" },
        any && { l: "Topic", w: 170, c: "p1 tx" },
        { l: "Closest page", w: 250, c: "p1 tx", t: "The page with the most words in common" },
        { k: "queries", l: "Queries", w: 90, c: "p2" },
        { k: "impressions", l: "Impressions", w: 122, c: "x" },
        { k: "position", l: "Position", w: 92, c: "p2" },
        { w: 44, sr: "Open", c: "e" },
      ].filter(Boolean);
    bd.innerHTML = `<table class="gr tk0">${th(cols, s, dir)}<tbody>${rows
      .map((g, n) => {
        const on = g.query === open,
          t = g.topics.map(name).filter(Boolean);
        return `<tr data-i="${n}" class="${on ? "on" : ""}"><td class="nc"><button class="nm" aria-expanded="${on}" style="--w:${((100 * g.impressions) / mx).toFixed(1)}%" title="${esc(g.query)}"><span class="t">${esc(g.query)}</span></button><span class="t ds">${g.count > 1 ? `${esc(g.queries[1].query)}${g.count > 2 ? ` and ${num(g.count - 2)} more` : ""}` : "1 query"}</span></td>${any ? `<td class="p1 tx">${t.length ? `<span class="lb p"><span class="t">${esc(t.join(", "))}</span></span>` : '<span class="z">-</span>'}</td>` : ""}<td class="p1 tx"><span class="cl0" title="${g.closest ? esc(g.closest.key) : ""}">${g.closest ? named(g.closest.label) : "-"}</span></td><td class="p2">${num(g.count)}</td><td class="x">${num(g.impressions)}</td><td class="p2">${pos(g.position)}</td><td class="e">${ico("chevronDown")}</td></tr>${on ? `<tr class="det"><td colspan="7"><div class="dt0" id="det"></div></td></tr>` : ""}`;
      })
      .join("")}</tbody></table>`;
    wide();
    bd.querySelectorAll("[data-s]").forEach(
      (b) => (b.onclick = () => put({ s: b.dataset.s, d: s === b.dataset.s && dir < 0 ? "asc" : null, p: null, open: null })),
    );
    bd.querySelectorAll("tr[data-i]").forEach(
      (r) => (r.onclick = () => put({ open: rows[r.dataset.i].query === open ? "none" : rows[r.dataset.i].query })),
    );
    tools(el, "Queries with no page", () =>
      save(
        `${site}-gaps.csv`,
        [["group", "query", "impressions", "clicks", "position", "closest page"]].concat(
          L.flatMap((g) => g.queries.map((q) => [g.query, q.query, q.impressions, q.clicks, q.position, g.closest && g.closest.key])),
        ),
      ),
    );
    const g = rows.find((x) => x.query === open);
    if (g) gap($("det"), g);
  }
  function gap(el, g) {
    const c = g.closest;
    el.innerHTML = `<div class="two0"><div class="todo"><h4>What to do</h4><ol><li><b>Check the query</b><p>Look at what ranks for "${esc(g.query)}" and what kind of page people get.</p></li><li><b>${c ? "Add it to the closest page, or write a new one" : "Write a page about it"}</b><p>${c ? `${esc(c.label)} is the closest. If it can answer this in one section, add it there. If not, write a page and link to it from there.` : "None of your pages comes close."}</p></li></ol></div><section><h4 class="qh n0">Queries in this gap</h4><table class="qt"><thead><tr><th scope="col">Query</th><th scope="col" class="c4">Impressions</th><th scope="col" class="c4">Position</th></tr></thead><tbody>${g.queries
      .map(
        (q) =>
          `<tr><td><a class="t" href="${esc(go(`keyword/?${new URLSearchParams({ q: q.query })}`))}" title="${esc(q.query)}">${esc(q.query)}</a></td><td>${num(q.impressions)}</td><td>${pos(q.position)}</td></tr>`,
      )
      .join("")}</tbody></table></section></div>
      <div class="end0"><a class="pill" href="https://www.google.com/search?q=${encodeURIComponent(g.query)}&pws=0" target="_blank" rel="noopener">${ico("external")}See on Google</a>${c ? `<a class="pill" href="${esc(c.key)}" target="_blank" rel="noopener">${ico("page")}Open closest page</a>` : ""}<button class="pill" type="button" data-e>${ico("plus")}Add to a topic</button></div>`;
    el.querySelector("[data-e]").onclick = () =>
      assign(KINDS.topics, {
        picked: g.queries.map((q) => q.query).slice(0, 10),
        items: D.topics.items,
        pool: g.queries.map((q) => q.query.toLowerCase()),
        saved: added,
      });
  }

  // ready to tick and add
  function nothing(el) {
    el.className = "full note0";
    el.innerHTML = `<h2>${sugg && sugg.length ? "Start with these topics" : "No topics yet"}</h2><p>A topic is a group of queries about one thing. Add some to see which pages carry each one, and what is missing.</p>`;
  }
  function suggested(el) {
    const L = sugg || [];
    card(el, "Suggested topics", "Words people search for that your site has a page about");
    el.querySelector(".ch .tools").before(askAi("clusters"));
    const bd = el.querySelector(".bd");
    if (!L.length) {
      bd.innerHTML = empty("Nothing to suggest now", "<span>Suggestions come from your pages and the queries they show for.</span>");
      return;
    }
    const mx = Math.max(...L.map((s) => s.cur.impressions), 1);
    bd.innerHTML = `<table class="gr tk0 sg"><thead><tr><th scope="col" class="w" style="width:44px"><input type="checkbox" id="s-a" aria-label="Pick all"></th><th scope="col" class="nc">Topic</th><th scope="col" class="p1 tx" style="width:290px">Hub page</th><th scope="col" class="p1" style="width:80px">Pages</th><th scope="col" class="p2" style="width:90px">Queries</th><th scope="col" class="x" style="width:124px">Impressions</th><th scope="col" class="p2" style="width:112px">Clicks</th><th scope="col" style="width:92px"><span class="sr">Change</span></th></tr></thead><tbody>${L.map(
      (s, i) =>
        `<tr data-i="${i}" class="${s.on ? "" : "off"}"><td class="w"><input type="checkbox"${s.on ? " checked" : ""} aria-label="Pick ${esc(s.name)}"></td><td class="nc"><span class="nm" style="--w:${((100 * s.cur.impressions) / mx).toFixed(1)}%"><span class="t">${esc(s.name)}</span></span><span class="t ds" title="${esc(s.examples.join("\n"))}">${esc(s.examples.join(", "))}</span></td><td class="p1 tx"><span class="cl0" title="${s.main ? esc(s.main.key) : ""}">${s.main ? named(s.main.label) : "-"}</span></td><td class="p1">${num(s.page_count)}</td><td class="p2">${num(s.queries)}</td><td class="x">${short(s.cur.impressions)}</td><td class="p2">${num(s.cur.clicks)}${s.prev ? delta(s.cur.clicks, s.prev.clicks, "clicks") : ""}</td><td><button class="pill" type="button" data-e>Change</button></td></tr>`,
    ).join("")}</tbody></table>`;
    const boxes = [...bd.querySelectorAll("tbody input")],
      sync = () => {
        $("s-a").checked = L.every((s) => s.on);
        $("s-a").indeterminate = !$("s-a").checked && L.some((s) => s.on);
        const o = el.querySelector("[data-own]");
        if (o) o.hidden = !L.some((s) => s.on);
        cta();
      },
      flip = (i, on) => {
        L[i].on = boxes[i].checked = on;
        boxes[i].closest("tr").classList.toggle("off", !on);
      };
    bd.querySelectorAll("tr[data-i]").forEach(
      (tr) =>
        (tr.onclick = (e) => {
          const s = L[tr.dataset.i];
          if (e.target.closest("[data-e]"))
            return edit(KINDS.topics, {
              from: s,
              use: (b) => {
                Object.assign(s, b, { on: true });
                suggested(el);
              },
            });
          flip(+tr.dataset.i, !s.on);
          sync();
        }),
    );
    $("s-a").onclick = (e) => {
      L.forEach((s, i) => flip(i, e.target.checked));
      sync();
    };
    sync();
    const own = document.createElement("button");
    own.className = "pill";
    own.type = "button";
    own.innerHTML = `${ico("plus")}New topic`;
    own.dataset.own = "";
    own.hidden = !L.some((s) => s.on);
    own.onclick = () => edit(KINDS.topics, { saved });
    el.querySelector(".ch .tools").before(own);
  }
  let quick = null;
  const folderIdeas = () =>
    (quick =
      quick ||
      sapi("ai/quick/", {}, { state: false })
        .then((r) => r.output.groups.filter((g) => !g.exists && g.matches > 0))
        .catch((e) => {
          quick = null;
          throw e;
        }));
  async function addAll(L, b) {
    const to = base(R()),
      words = [R().one, R().many],
      back = kind();
    if (!L.length) return toast("Tick at least one", 1);
    b.disabled = true;
    const made = [];
    let fail;
    for (const s of L) {
      try {
        made.push((await send(to, "POST", { name: s.name, priority: false, rules: s.rules })).item);
      } catch (e) {
        fail = e;
      }
    }
    b.disabled = false;
    if (fail) toast(fail.message, 1);
    if (!made.length) return;
    if (tab() !== back) {
      K.address(link(back), 1);
      reread();
      scrollTo(0, 0);
    }
    added(`${made.length === 1 ? made[0].name : one(made.length, words)} added`, () =>
      Promise.all(made.map((x) => send(`${to + x.id}/`, "DELETE"))),
    );
  }
  // folders of the site
  async function folders(el) {
    const bd = card(el, "Suggested sections", "Folders of your site with three or more pages");
    el.querySelector(".ch .tools").before(askAi("groups"));
    bd.innerHTML = skel(4);
    let L;
    try {
      L = await folderIdeas();
    } catch (e) {
      bd.innerHTML = empty(esc(e.message));
      return;
    }
    if (!bd.isConnected) return;
    if (!L.length) return el.remove();
    bd.innerHTML = `<ul class="fo">${L.map(
      (g, i) =>
        `<li><span class="t">${esc(g.name)}</span><small class="t">${esc(g.rules[0].value)}</small><span class="v">${one(g.matches, ["page", "pages"])}</span><button class="pill" type="button" data-i="${i}">${ico("plus")}Add</button></li>`,
    ).join("")}</ul>`;
    bd.querySelectorAll("[data-i]").forEach(
      (b) =>
        (b.onclick = async () => {
          b.disabled = true;
          const g = L[b.dataset.i];
          try {
            const r = await send("settings/groups/", "POST", { name: g.name, priority: false, rules: g.rules });
            b.closest("li").remove();
            quick = null;
            delete D.sections;
            undoToast(`${r.item.name} added`, async () => {
              await send(`settings/groups/${r.item.id}/`, "DELETE");
              toast("Undone");
              if ($("c-fold")) folders($("c-fold"));
            });
          } catch (e) {
            bad(e);
            b.disabled = false;
          }
        }),
    );
  }
  async function keepFolders(b) {
    b.disabled = true;
    const L = D.sections.items.filter((i) => i.label !== "/"),
      made = [];
    try {
      for (const i of L) {
        const word = i.label.replace(/^\/|\/$/g, "").replace(/[-_]/g, " ");
        made.push(
          (
            await send("settings/groups/", "POST", {
              name: cap(word || "Home"),
              priority: false,
              rules: [{ field: "page", op: "contains", value: i.label }],
            })
          ).item,
        );
      }
    } catch (e) {
      bad(e);
    }
    if (!made.length) return (b.disabled = false);
    added(`${one(made.length, ["section", "sections"])} added`, () =>
      Promise.all(made.map((x) => send(`settings/groups/${x.id}/`, "DELETE"))),
    );
  }

  K.on((ch) => {
    const k = Object.keys(ch);
    if (!k.length) return;
    if (!D[kind()] || !k.every((x) => MINE.includes(x))) return all();
    if (k.some((x) => ["oq", "op", "os", "every"].includes(x))) return outside(1);
    tab() === "gaps" ? gaps() : $("c-list") && list();
  });
  K.resize(() => {
    if (!D[kind()] || !D[kind()].items) return;
    plot();
    wide();
    if ($("det")) wires($("det"));
  });
  drawTabs();
  $("kp").className = "kp four";
  $("kp").innerHTML = skel(4, "kpi");
  if (["topics", "sections"].includes(tab())) {
    K.hold(["c-line", "c-share"], 300, "chart");
    K.hold(["c-list"], 6);
  } else {
    $("c-line").remove();
    $("c-share").remove();
    K.hold(["c-list"], 10);
  }
  K.fresh();
  all();
})();
