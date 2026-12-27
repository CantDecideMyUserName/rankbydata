// queries and pages under the tasks
(function () {
  const { $, esc, num, short, day, ico, info, pc, M, delta, mid, site, qs, sapi, go, seg, menu, chart } = K;
  const { tools, save, toast, skel, empty, showTip, hideTip, set } = K;
  const HEAT = ["hm", "hn", "hg", "hp", "hs", "ht"],
    OWN = "sort dir search page pmin pmax share mi level mc status tab dim brand noise lp ls lk".split(" ").concat(HEAT),
    ALONE = HEAT.concat("page", "lp", "ls", "lk"),
    PER = 25,
    LINES = ["var(--ic-blue)", "var(--ic-violet)", "var(--ic-teal)", "var(--ic-orange)"],
    LV = { high: "High", medium: "Medium", low: "Low" },
    ST = { critical: "Critical", warning: "Warning" },
    SUG = { improve: "Improve page", redirect: "Redirect", remove: "Remove page" };
  const P = (k, d) => qs.get(k) || d || "",
    put = (o) => set(Object.assign(Object.keys(o).some((k) => !ALONE.includes(k)) ? { page: null } : {}, o)),
    clean = (o) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== "" && v != null)),
    csvUrl = (p, x) => `${K.boot.base}api/${K.url(`s/${site}/opps/${p}/export.csv`, x)}`,
    perf = (f) => go(`google/?${new URLSearchParams({ f })}`),
    topOf = (r) => (r.pages && r.pages[0]) || null,
    bad = (r) => r.unavailable && (r.unavailable.message || "Not available here");
  const home = (s) => (s === "/" ? '<span class="t">Home page</span>' : mid(s));
  const span = (a, b, y) => (a === b ? day(b, y) : `${day(a)} to ${day(b, y)}`),
    pos = (v) => (v == null ? "-" : v.toFixed(1)),
    plus = (n) => (n == null ? "-" : n ? `+${num(n)}` : "0"),
    sgn = (v) =>
      v == null
        ? '<span class="z">-</span>'
        : `<span class="dl solo ${v > 0 ? "up" : v < 0 ? "down" : "flat"}">${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(Math.abs(v) < 10 ? 1 : 0)}%</span>`;
  const mk = (i, t) => `<span class="mk2" role="img" aria-label="${t}" data-tip="${t}">${ico(i)}</span>`,
    star = (r) => (r.priority ? mk("star", "In a starred topic or section") : ""),
    tags = (r) =>
      star(r) +
      (r.tracked ? mk("target", "Tracked keyword") : "") +
      (r.branded ? '<span class="lb">Branded</span>' : "");
  let D = null,
    H = null,
    now = "",
    ticks = {};
  const open = new Set();

  const card = (id, title, tip, right) => {
    let el = $(id);
    if (el) return el;
    el = document.createElement("section");
    el.id = id;
    el.className = "card full tl";
    el.innerHTML = `<div class="ch"><h3>${title}</h3>${tip ? info(tip) : ""}<span class="sp"></span>${right || ""}<span class="tools"></span></div><div class="fr0" hidden></div><div class="bd">${skel(8)}</div><div class="cf" hidden><span class="ct"></span><span class="pg"></span></div>`;
    $("wr").append(el);
    return el;
  };
  const busy = (id, on) => {
    const b = $(id) && $(id).querySelector(".bd");
    if (b) b.classList.toggle("old", on);
  };
  const find = (el, key, label) => {
      const i = el.querySelector("input[data-q]");
      i.placeholder = label;
      i.setAttribute("aria-label", label);
      if (document.activeElement !== i) i.value = P(key);
      let t;
      i.oninput = () => {
        clearTimeout(t);
        t = setTimeout(() => put({ [key]: i.value.trim() || null }), 300);
      };
    },
    qIn = '<input class="in" type="search" data-q autocomplete="off">';
  const pager = (el, pg, go2) => {
    const c = el.querySelector(".ct"),
      b = el.querySelector(".pg");
    el.querySelector(".cf").hidden = !pg.total;
    c.textContent =
      pg.total > pg.per
        ? `${num((pg.page - 1) * pg.per + 1)} to ${num(Math.min(pg.total, pg.page * pg.per))} of ${num(pg.total)}`
        : num(pg.total) + (pg.total === 1 ? " row" : " rows");
    b.innerHTML =
      pg.total > pg.per
        ? `<button class="pill"${pg.page <= 1 ? " disabled" : ""}>Back</button><button class="pill"${pg.page >= pg.pages ? " disabled" : ""}>Next</button>`
        : "";
    const z = b.querySelectorAll("button");
    if (z[0]) {
      z[0].onclick = () => {
        go2(pg.page - 1);
        el.scrollIntoView({ block: "start" });
      };
      z[1].onclick = () => {
        go2(pg.page + 1);
        el.scrollIntoView({ block: "start" });
      };
    }
  };
  // c: k, l, w, c class, s sort, t tip
  const heads = (cols, sort, dir) =>
    `<thead><tr>${cols
      .map((c) => {
        const lab = c.s
            ? `<button data-s="${c.k}" aria-pressed="${sort === c.k}">${c.l}${sort === c.k ? (dir === "asc" ? " ↑" : " ↓") : ""}</button>`
            : c.l || `<span class="sr">${c.sr || ""}</span>`,
          h = c.nc
            ? `<div class="nq"><span>${lab}</span></div>`
            : lab + (c.t ? info(c.t) : "");
        return `<th scope="col" class="${c.c || ""}${c.nc ? " nc" : ""}"${c.w ? ` style="width:${c.w}px"` : ""}${sort === c.k ? ` aria-sort="${dir === "asc" ? "ascending" : "descending"}"` : ""}>${h}</th>`;
      })
      .join("")}</tr></thead>`;
  const name = (label, title, w, extra, i) =>
    `<td class="nc pn"><div class="nq"><button class="nm" data-o="${i}" style="--w:${(w * 100).toFixed(1)}%;--m:${w ? 3 : 0}px" title="${esc(title || label)}">${home(label)}${extra || ""}</button></div></td>`;
  const cells = (cols, a) => a.map((v, i) => `<td class="${cols[i].c || ""}">${v}</td>`).join("");
  function wire(el, rows, o) {
    el.querySelectorAll("thead [data-s]").forEach(
      (b) =>
        (b.onclick = () => {
          const k = b.dataset.s;
          put({
            sort: k,
            dir:
              o.sort === k
                ? o.dir === "asc"
                  ? "desc"
                  : "asc"
                : (o.asc || ["label", "position"]).includes(k)
                  ? "asc"
                  : "desc",
          });
        }),
    );
    el.querySelectorAll("tr[data-i]").forEach(
      (r) =>
        (r.onclick = (e) => {
          if (!e.target.closest("a, [data-stop]")) o.open(rows[r.dataset.i]);
        }),
    );
    el.querySelectorAll("[data-x]").forEach(
      (b) =>
        (b.onclick = () => {
          const r = rows[b.dataset.x],
            on = !open.has(r.key);
          on ? open.add(r.key) : open.delete(r.key);
          b.setAttribute("aria-expanded", on);
          el.querySelectorAll(`[data-of="${b.dataset.x}"]`).forEach((k) => (k.hidden = !on));
        }),
    );
  }
  const exBtn = (r, i, l) =>
    `<td class="w" data-stop><button class="xx" data-x="${i}" aria-expanded="${open.has(r.key)}" aria-label="${l} ${esc(r.label)}">${ico("chevronRight")}</button></td>`;
  const spans = () =>
    document.querySelectorAll(".gr").forEach((t) => {
      const n = [...t.querySelectorAll("thead th")].filter((h) => h.offsetWidth).length;
      t.querySelectorAll("td[data-sp]").forEach((d) => (d.colSpan = n - d.dataset.sp));
    });
  const paint = (el, html) => {
      const b = el.querySelector(".bd");
      b.classList.remove("old");
      b.innerHTML = html;
      spans();
    },
    none = (el, t, act) => {
      paint(el, empty(t, act));
      el.querySelector(".cf").hidden = true;
    };
  // buttons under a card title
  const bar0 = (el, parts) => {
    const b = el.querySelector(".fr0");
    b.hidden = false;
    b.innerHTML = parts.map((p) => p.html).join("");
    parts.forEach((p) => p.run && p.run(b));
  };
  const level = (key, items, on) => ({
    html: `<div data-lv role="group" aria-label="Show"></div>`,
    run: (b) =>
      seg(
        b.querySelector("[data-lv]"),
        items.map(([k, l, n, t]) => [k, `${l} <small>${num(n)}</small>`, 0, t]),
        on,
        (k) => put({ [key]: k === items[0][0] ? null : k }),
      ),
  });
  const pick = (id, icon, label, items, on, fn, more) => ({
    html: `<details id="${id}"></details>`,
    run: () => {
      menu($(id), icon, label, items, on, fn, more);
      const f = $(id).querySelector("form");
      if (f && more.go)
        f.onsubmit = (e) => {
          e.preventDefault();
          more.go(f);
        };
    },
  });
  const least = (key, icon, unit, def, steps) => {
    const v = P(key, def);
    return pick(
      `o-${key}`,
      icon,
      `${num(+v)} ${unit} or more`,
      steps.map((x) => [x, x]),
      v,
      (k) => put({ [key]: k === def ? null : k }),
    );
  };
  const between = (def, steps) => {
    const [d1, d2] = def.split("-"),
      a = P("pmin", d1),
      b = P("pmax", d2),
      go1 = (x, y) => put({ pmin: String(x) === d1 ? null : x, pmax: String(y) === d2 ? null : y });
    return pick(
      "o-pos",
      "position",
      `Position ${esc(a)} to ${esc(b)}`,
      steps.map((x) => [x, x.replace("-", " to ")]),
      `${a}-${b}`,
      (k) => go1(...k.split("-")),
      {
        html: `<hr><form class="form two"><label>From<input class="in" type="number" name="a" min="1" max="100" required value="${esc(a)}"></label><label>To<input class="in" type="number" name="b" min="1" max="100" required value="${esc(b)}"></label><button class="pill wide">Use these positions</button></form>`,
        go: (f) => go1(Math.min(+f.a.value, +f.b.value), Math.max(+f.a.value, +f.b.value)),
      },
    );
  };
  const hidden = (d) => {
    const on = P("noise") === "1",
      n = d.hidden ? d.hidden.total : 0;
    return {
      html: on || n ? `<span class="sp"></span><button class="lk" data-noise>${on ? "Leave noise out" : `Show ${num(n)} left out`}</button>` : "",
      run: (b) => {
        const x = b.querySelector("[data-noise]");
        if (!x) return;
        x.dataset.tip = on ? "Past years, single words and names" : d.hidden.reasons.map((r) => `${r.label}: ${num(r.count)}`).join("|");
        x.onclick = () => put({ noise: on ? null : 1 });
      },
    };
  };
  const barBy = (d, def) => {
    const k = ["clicks", "impressions", "impact", "lost", "missed", "pages"].includes(d.sort) ? d.sort : def,
      v = (r) => (k === "pages" ? r.page_count || r.pages.length : r[k] != null ? r[k] : r.cur ? r.cur[k] : 0) || 0,
      mx = Math.max(...d.rows.map(v), 1);
    return (r) => v(r) / mx;
  };
  const chg = (r) => {
    const a = r.cur.clicks,
      b = r.prev ? r.prev.clicks : 0;
    return a || b ? delta(a, b, "clicks").replace('class="dl', 'class="solo dl') : '<span class="z">0</span>';
  };
  const kidRow = (r, i, a, b, cols) =>
    `<tr class="kid" data-of="${i}"${open.has(r.key) ? "" : " hidden"}><td class="w"></td>${b ? `<td class="nc"><div class="nq">${a}</div></td>${cells(cols.slice(2), b)}` : `<td class="nc" data-sp="1"><div class="nq">${a}</div></td>`}</tr>`;
  const pageLink = (p, note) =>
    `<a class="t" href="${esc(p.url)}" target="_blank" rel="noopener" title="${esc(p.url)}">${esc(p.label)}</a>${star(p)}${note ? `<small class="t p2">best for ${esc(p.top_query)}</small>` : ""}`;

  const kinds = {
    striking: {
      title: "Every query close to the top",
      tip: "Open a row to see the pages that rank",
      find: "Search queries",
      params: ["pmin", "pmax"],
      none: "No queries at these positions",
      facts: (d) => [
        [`Positions ${d.params.pmin} to ${d.params.pmax}`, num(d.totals.queries), '<span class="of">queries</span>'],
        ["Their impressions", num(d.totals.impressions), `<span class="of">${num(d.totals.clicks)} clicks</span>`],
      ],
      bar: "impressions",
      filters: (d) => [between("3-10", ["3-10", "3-20", "5-20", "10-20"]), hidden(d)],
      cols: (d, cmp) => [
        { w: 44, sr: "Show pages", c: "w" },
        { nc: 1, k: "label", l: "Query", s: 1 },
        { k: "position", l: "Position", s: 1, w: 96 },
        { k: "impressions", l: "Impressions", s: 1, w: 116, c: "p3" },
        { k: "clicks", l: "Clicks", s: 1, w: 84, c: "p2" },
        cmp && { k: "change", l: "Change", s: 1, w: 92, c: "p2" },
        { k: "ctr", l: "CTR", s: 1, w: 84, c: "lo" },
        { k: "pages", l: "Pages", s: 1, w: 84, c: "lo" },
      ],
      row: (r, d, cmp) =>
        [pos(r.cur.position), num(r.cur.impressions), num(r.cur.clicks)].concat(
          cmp ? [chg(r)] : [],
          [pc(r.cur.ctr), num(r.page_count)],
        ),
      name: (r) => [r.label, "", tags(r)],
      kids: (r, i, cols, d, cmp) =>
        r.pages
          .map((p) =>
            kidRow(
              r,
              i,
              pageLink(p, p.top_query && !p.top_is_this),
              [pos(p.cur.position), num(p.cur.impressions), num(p.cur.clicks)].concat(cmp ? [""] : [], [pc(p.cur.ctr), ""]),
              cols,
            ),
          )
          .join("") + (r.more_pages ? kidRow(r, i, `<small>${num(r.more_pages)} more with fewer clicks</small>`) : ""),
      open: (r) => queryPanel(r, "striking"),
    },
    cannibal: {
      title: "Every query with two or more pages",
      tip: "Open a row to see the pages that compete",
      find: "Search queries",
      params: ["share", "mi", "level"],
      none: "No pages compete in these dates",
      facts: (d) => [
        ["Competing queries", num(d.counts.all), "", "Two or more of your pages show for them"],
        ["High level", num(d.counts.high), '<span class="of">queries</span>'],
      ],
      bar: "impact",
      filters: (d) => [
        level(
          "level",
          [
            ["all", "All", d.counts.all],
            [
              "high",
              "High",
              d.counts.high,
              "High: starred, or a big query where the second page gets 30% or more.|Medium: a big query, or a second page with 30% or more.|Low: the rest.",
            ],
            ["medium", "Medium", d.counts.medium],
            ["low", "Low", d.counts.low],
          ],
          P("level", "all"),
        ),
        pick(
          "o-sh",
          "layers",
          `Second page has ${esc(P("share", "10"))}% or more`,
          ["5", "10", "20", "30", "50"].map((v) => [v, `${v}% of impressions`]),
          P("share", "10"),
          (k) => put({ share: k === "10" ? null : k }),
        ),
        least("mi", "impressions", "impressions", "10", ["0", "10", "50", "100", "500"]),
        hidden(d),
      ],
      cols: () => [
        { w: 44, sr: "Show pages", c: "w" },
        { nc: 1, k: "label", l: "Query", s: 1 },
        { k: "pages", l: "Pages", s: 1, w: 76 },
        { k: "split", l: "Second page", s: 1, w: 124, c: "lo", t: "Share of impressions the second page gets" },
        { l: "Position", w: 78, c: "lo" },
        { k: "impressions", l: "Impressions", s: 1, w: 106, c: "p2" },
        { k: "clicks", l: "Clicks", s: 1, w: 116, c: "p2" },
        { k: "level", l: "Level", s: 1, w: 86, c: "p3" },
      ],
      row: (r) => [
        r.pages.length,
        `${Math.round(r.split * 100)}%`,
        pos(r.cur.position),
        num(r.cur.impressions),
        num(r.cur.clicks) + (r.prev ? delta(r.cur.clicks, r.prev.clicks, "clicks") : ""),
        `<span class="lb${r.level === "high" ? " p" : ""}">${LV[r.level]}</span>`,
      ],
      name: (r) => [r.label, "", tags(r)],
      kids: (r, i, cols) =>
        r.pages
          .map((p) =>
            kidRow(
              r,
              i,
              pageLink(p, p.top_query && p.top_query !== r.key),
              [`${Math.round(p.share * 100)}%`, "", pos(p.cur.position), num(p.cur.impressions), num(p.cur.clicks), ""],
              cols,
            ),
          )
          .join(""),
      open: (r) => cannPanel(r),
    },
    decay: {
      title: "Every page that lost clicks",
      tip: "The last 2 months against the 2 months before. Open a row to see its queries",
      find: "Search pages",
      params: ["mc", "status"],
      none: "No pages are losing clicks",
      facts: (d) => [
        ["Pages losing clicks", num(d.counts.all), `<span class="of">${num(d.counts.critical)} critical</span>`],
        [
          "Clicks lost",
          num(d.lost_clicks),
          `<span class="of">${span(d.windows.last.start, d.windows.last.end)}</span>`,
          `Against ${span(d.windows.before.start, d.windows.before.end, 1)}`,
        ],
      ],
      bar: "lost",
      asc: ["label", "d2", "yoy", "top10"],
      filters: (d) => [
        level(
          "status",
          [
            ["all", "All", d.counts.all],
            [
              "critical",
              "Critical",
              d.counts.critical,
              "Critical: clicks down 50% or more, or down 30% or more on both the 2 months before and last year.|Warning: down 20% or more, or down 30% or more on last year.",
            ],
            ["warning", "Warning", d.counts.warning],
          ],
          P("status", "all"),
        ),
        least("mc", "clicks", "clicks before", "10", ["0", "5", "10", "25", "50", "100"]),
      ],
      cols: (d) => [
        { w: 44, sr: "Show queries", c: "w" },
        { nc: 1, k: "label", l: "Page", s: 1 },
        { l: "Before", w: 84, c: "p2", t: "Clicks in the 2 months before" },
        { k: "clicks", l: "Now", s: 1, w: 76, c: "p2", t: "Clicks in the last 2 months" },
        { k: "lost", l: "Lost", s: 1, w: 76, c: "p3" },
        { k: "d2", l: "Change", s: 1, w: 88 },
        d.has_yoy && { k: "yoy", l: "On last year", s: 1, w: 116, c: "lo" },
        {
          l: "Searches",
          w: 110,
          c: "lo",
          t: "How often people search the same queries now, against the 2 months before",
        },
        { k: "status", l: "Status", s: 1, w: 96, c: "p3" },
      ],
      row: (r, d) =>
        [num(r.before), num(r.clicks), num(r.lost), sgn(r.d2)].concat(
          d.has_yoy ? [sgn(r.yoy)] : [],
          [sgn(r.searches), `<span class="lb${r.status === "critical" ? " p" : ""}">${ST[r.status]}</span>`],
        ),
      name: (r) => [r.label, r.url, star(r)],
      kids: (r, i, cols, d) =>
        r.top_queries.length
          ? r.top_queries
              .map((q) =>
                kidRow(
                  r,
                  i,
                  `<a class="t" target="_blank" rel="noopener" href="${serpOf(q.query)}">${esc(q.query)}</a>`,
                  [num(q.before), num(q.clicks), num(Math.max(0, q.before - q.clicks)), sgn(q.change)].concat(
                    d.has_yoy ? [""] : [],
                    ["", ""],
                  ),
                  cols,
                ),
              )
              .join("")
          : kidRow(r, i, "<small>Google shows no queries for this page</small>"),
      open: (r) => pagePanel(r),
    },
    ctr: {
      title: "CTR of every query",
      tip: "Your CTR next to the usual one at the same position",
      params: ["pmin", "pmax", "mi", "tab", "dim", "brand"],
      none: "Nothing in this position range",
      facts: (d) => [
        ["Below usual", num(d.counts.below), `<span class="of">of ${num(d.counts.all)} queries</span>`, "CTR below the usual one at that position"],
        ["Missed clicks", d.summary ? num(d.summary.missed) : "-", "", "Clicks you would gain at the usual CTR"],
      ],
      bar: "missed",
      filters: (d) => {
        const br = d.brand,
          off = br.filter || !br.set,
          on = P("brand") !== "include" && !off;
        return [
          level(
            "tab",
            [
              ["all", "All", d.counts.all],
              ["below", "Below usual", d.counts.below],
              ["above", "Above usual", d.counts.above],
            ],
            P("tab", "all"),
          ),
          between("1-10", ["1-3", "1-10", "1-20", "4-10", "11-20"]),
          least("mi", "impressions", "impressions", "20", ["0", "10", "20", "50", "100"]),
          {
            html: `<button class="pill" id="o-br" aria-pressed="${on}"${off ? " disabled" : ""}${off ? ` data-tip="${br.filter ? "The brand filter decides this" : "Add your brand words in Settings first"}"` : ""}>${ico("tag")}Leave out branded</button>`,
            run: () => ($("o-br").onclick = () => put({ brand: on ? "include" : null })),
          },
          hidden(d),
        ];
      },
      cols: () => [
        { w: 12, c: "w" },
        { nc: 1, k: "label", l: P("dim") === "pages" ? "Page" : "Query", s: 1 },
        { k: "position", l: "Position", s: 1, w: 82, c: "p2" },
        { k: "impressions", l: "Impressions", s: 1, w: 104, c: "p2" },
        { k: "clicks", l: "Clicks", s: 1, w: 66, c: "lo" },
        { k: "ctr", l: "CTR", s: 1, w: 132, c: "p3" },
        { k: "expected", l: "Usual", s: 1, w: 86, c: "p2" },
        { k: "missed", l: "Missed clicks", s: 1, w: 120, c: "x", t: "Clicks you would gain at the usual CTR" },
      ],
      row: (r) => [
        pos(r.cur.position),
        num(r.cur.impressions),
        num(r.cur.clicks),
        pc(r.cur.ctr) + (r.prev ? delta(r.cur.ctr, r.prev.ctr, "ctr") : ""),
        pc(r.expected),
        r.missed ? `<b>${num(r.missed)}</b>` : '<span class="z">0</span>',
      ],
      name: (r) => [r.label, r.url, tags(r)],
      open: (r) => queryPanel(r, "ctr"),
    },
    noclicks: {
      title: "Queries with no clicks",
      tip: "Google showed your site for these in the chosen dates, and nobody clicked",
      find: "Search queries",
      params: ["pmin", "pmax", "mi", "tab"],
      none: "No query is missing clicks in these dates",
      facts: (d) => [
        ["No clicks", num(d.summary.queries), '<span class="of">queries</span>', `The usual CTR would give ${d.params.least} clicks or more`],
        ["Their impressions", num(d.summary.impressions)],
        ["On page one", num(d.summary.page_one), '<span class="of">queries</span>', "Position 1 to 10"],
        ["Missed clicks", num(d.summary.missed), "", "Clicks at the usual CTR for these positions"],
      ],
      bar: "impressions",
      filters: (d) => [
        level(
          "tab",
          [
            ["improve", "To improve", d.counts.improve],
            ["normal", "Normal so far", d.counts.normal],
          ],
          d.params.tab,
        ),
        between("1-20", ["1-3", "1-10", "1-20", "11-20", "1-100"]),
        least("mi", "impressions", "impressions", "20", ["0", "10", "20", "50", "100"]),
        hidden(d),
        {
          html: `<p class="lh" style="flex:1 0 100%;padding:0">${
            d.params.tab === "normal"
              ? `The usual CTR gives each of these fewer than ${d.params.least} clicks, so no clicks is normal.${d.params.pmax > 20 ? " Past position 20 it is not known." : ""}`
              : `The usual CTR would give each of these ${d.params.least} clicks or more. With fewer, no clicks is normal.`
          }</p>`,
        },
      ],
      cols: () => [
        { w: 12, c: "w" },
        { nc: 1, k: "label", l: "Query", s: 1 },
        { l: "Page", w: 224, c: "nc p2" },
        { k: "impressions", l: "Impressions", s: 1, w: 128, c: "x" },
        { k: "position", l: "Position", s: 1, w: 84, c: "p3" },
        { l: "What to do", w: 122, c: "p3" },
      ],
      row: (r) => [
        r.page ? `<div class="nq" title="${esc(r.page.key)}">${home(r.page.label)}</div>` : '<span class="z">-</span>',
        num(r.cur.impressions) + (r.prev ? `<span class="pt2">${delta(r.cur.impressions, r.prev.impressions, "impressions")}</span>` : ""),
        pos(r.cur.position),
        r.todo.label,
      ],
      name: (r) => [r.label, "", tags(r)],
      open: (r) => queryPanel(r, "noclicks"),
    },
    gems: {
      title: "Queries that no page is made for",
      tip: "They gained impressions against the compared dates. Queries on the same topic share a row",
      find: "Search queries",
      params: ["pmin", "pmax", "mi"],
      none: "No query without a page gained impressions",
      facts: (d) => [
        ["Without a page", num(d.totals.queries), '<span class="of">queries</span>'],
        ["Impressions gained", plus(d.totals.gained)],
        ["Their impressions", num(d.totals.impressions), delta(d.totals.impressions, d.totals.before, "impressions")],
        ["New queries", num(d.totals.new), "", "No impressions in the compared dates"],
      ],
      bar: "gained",
      filters: (d) => [
        between("10-100", ["10-20", "10-50", "20-50", "50-100"]),
        least("mi", "impressions", "impressions", "20", ["10", "20", "50", "100", "500"]),
        hidden(d),
      ],
      cols: () => [
        { w: 44, sr: "Show queries", c: "w" },
        { nc: 1, k: "label", l: "Query", s: 1 },
        { k: "impressions", l: "Impressions", s: 1, w: 108, c: "p3" },
        { k: "before", l: "Before", s: 1, w: 82, c: "lo", t: "Impressions in the compared dates" },
        { k: "gained", l: "Change", s: 1, w: 126, t: "Impressions gained" },
        { k: "clicks", l: "Clicks", s: 1, w: 70, c: "lo" },
        { k: "position", l: "Position", s: 1, w: 84, c: "p2" },
        { l: "Closest page", w: 220, c: "nc p1" },
      ],
      row: (r) => [
        num(r.cur.impressions),
        num(r.prev.impressions),
        plus(r.gained) + delta(r.cur.impressions, r.prev.impressions, "impressions"),
        num(r.cur.clicks),
        pos(r.cur.position),
        r.closest
          ? `<a class="t cl" href="${esc(r.closest.key)}" target="_blank" rel="noopener" title="${esc(r.closest.key)}">${home(r.closest.label)}</a>`
          : '<span class="z">No page answers it</span>',
      ],
      name: (r) => [r.label, "", (r.query_count > 1 ? `<span class="lb hs">${num(r.query_count)} queries</span>` : "") + tags(r)],
      kids: (r, i, cols) =>
        r.query_count < 2
          ? ""
          : r.queries
              .map((q) =>
                kidRow(
                  r,
                  i,
                  `<a class="t" target="_blank" rel="noopener" href="${serpOf(q.label)}">${esc(q.label)}</a>${tags(q)}`,
                  kinds.gems.row(q),
                  cols,
                ),
              )
              .join("") + (r.more_queries ? kidRow(r, i, `<small>${num(r.more_queries)} more with fewer impressions</small>`) : ""),
      open: (r) => queryPanel(Object.assign({}, r, r.queries[0], { topic: r }), "gems"),
      panel: {
        chip: "Write a page",
        why: (r) =>
          K.social ? "No post answers it. Make one about it." : `No page answers it. Write one, and link to it from ${r.closest ? `${r.closest.label === "/" ? "the home page" : r.closest.label}, the closest page you have` : "your related pages"}.`,
        nums: (r) => [
          ["Before", num(r.prev.impressions)],
          ["Gained", plus(r.gained)],
        ],
        more: (r) => topicList(r.topic),
      },
    },
  };

  async function list(kind) {
    const o = kinds[kind],
      n = (ticks.list = (ticks.list || 0) + 1),
      el = card("list", o.title, o.tip, `${kind === "ctr" ? '<div id="c-d" role="group" aria-label="Rows"></div>' : ""}${qIn}`),
      x = clean(
        Object.assign(
          { sort: P("sort"), dir: P("dir"), search: P("search"), page: P("page"), per: PER, noise: P("noise") },
          Object.fromEntries(o.params.map((k) => [k, P(k)])),
        ),
      );
    if (kind === "ctr") {
      seg(
        $("c-d"),
        [
          ["queries", "Queries"],
          ["pages", "Pages"],
        ],
        P("dim", "queries"),
        (k) => put({ dim: k === "pages" ? k : null, search: null }),
      );
      el.querySelector("h3").textContent = `CTR of every ${P("dim") === "pages" ? "page" : "query"}`;
    }
    find(el, "search", o.find || (P("dim") === "pages" ? "Search pages" : "Search queries"));
    busy("list", true);
    let d;
    try {
      d = await sapi(`opps/${kind}/`, x);
    } catch (e) {
      if (n === ticks.list) {
        window.OPPS.facts(kind);
        none(el, esc(e.message));
      }
      return;
    }
    if (n !== ticks.list || !$("list") || now !== kind) return;
    D = d;
    if (bad(d)) {
      window.OPPS.facts(kind);
      return none(el, esc(bad(d)));
    }
    window.OPPS.facts(kind, o.facts(d), d.windows);
    bar0(el, o.filters(d));
    if (kind === "ctr") drawCurve();
    if (!d.rows.length) return none(el, P("search") || o.params.some((k) => qs.has(k)) ? "No matches" : o.none);
    const cmp = d.compare && d.compare.mode !== "off",
      cols = o.cols(d, cmp).filter(Boolean),
      size = barBy(d, o.bar);
    paint(
      el,
      `<table class="gr">${heads(cols, d.sort, d.dir)}<tbody>${d.rows
        .map((r, i) => {
          const [label, title, extra] = o.name(r),
            first = !o.kids || r.query_count === 1 || (r.pages && !r.pages.length) ? '<td class="w"></td>' : exBtn(r, i, "Open");
          return `<tr data-i="${i}">${first}${name(label, title, size(r), extra, i)}${cells(cols.slice(2), o.row(r, d, cmp))}</tr>${o.kids ? o.kids(r, i, cols, d, cmp) : ""}`;
        })
        .join("")}</tbody></table>`,
    );
    wire(el, d.rows, { sort: d.sort, dir: d.dir, asc: o.asc, open: o.open });
    pager(el, d.pagination, (p) => put({ page: p > 1 ? p : null }));
    const all = Object.assign({}, x);
    delete all.page;
    delete all.per;
    tools(el, o.title, csvUrl(kind, all));
  }
  const ctrDo = (r) =>
    r.status === "below"
      ? r.cur.position < 3.5
        ? "Rewrite title"
        : r.cur.position < 10.5
          ? "Test new title"
          : "Rank higher"
      : r.cur.position < 3.5
        ? "Keep title"
        : "Rank higher";
  let hk = null,
    htick = 0;
  async function heat() {
    const el = card(
      "heat",
      "Clicks by month",
      "",
      `<div id="h-m" role="group" aria-label="Shade by"></div><div id="h-n" role="group" aria-label="Months"></div><div id="h-g" role="group" aria-label="Columns"></div>`,
    );
    const x = clean({ hm: P("hm"), hn: P("hn"), hg: P("hg"), hs: P("hs"), hp: P("hp"), mc: P("mc") }),
      k = JSON.stringify(x) + K.state();
    const sg = (id, key, def, items) =>
      seg($(id), items, P(key, def), (v) => put({ [key]: v === def ? null : v, hp: null }));
    sg("h-m", "hm", "clicks", [
      ["clicks", "Clicks"],
      ["impressions", "Impressions"],
    ]);
    sg("h-n", "hn", "16", [
      ["3", "3m"],
      ["6", "6m"],
      ["12", "12m"],
      ["16", "16m"],
    ]);
    sg("h-g", "hg", "month", [
      ["month", "Monthly"],
      ["week", "Weekly"],
    ]);
    el.querySelector("h3").textContent =
      (P("hm") === "impressions" ? "Impressions" : "Clicks") + (P("hg") === "week" ? " by week" : " by month");
    if (H && hk === k) return drawHeat();
    busy("heat", true);
    const n = ++htick;
    let d;
    try {
      d = await sapi("opps/decay/heatmap/", x);
    } catch (e) {
      if (n === htick) none(el, esc(e.message));
      return;
    }
    if (n !== htick || !$("heat")) return;
    if (bad(d)) return none(el, esc(bad(d)));
    H = d;
    hk = k;
    drawHeat();
    tools(el, el.querySelector("h3").textContent, csvUrl("decay", Object.assign({ part: "heatmap" }, clean(Object.assign({}, x, { hp: "" })))));
    pager(el, d.pagination, (p) => put({ hp: p > 1 ? p : null }));
  }
  const LO = [230, 237, 254],
    MD = [79, 125, 240],
    HI = [26, 67, 184],
    mix = (t) =>
      (t < 0.5 ? LO.map((v, i) => v + (MD[i] - v) * t * 2) : MD.map((v, i) => v + (HI[i] - v) * (t - 0.5) * 2)).map(
        Math.round,
      ),
    shade = (v, ht) => {
      if (!v) return "background:var(--side);color:var(--faint)";
      const t = Math.min(1, v / Math.max(1, ht));
      return `background:rgb(${mix(t)});color:${t > 0.48 ? "#fff" : "var(--p900)"}`;
    };
  const unit = (m, v) => (m === "impressions" ? "impression" : "click") + (v === 1 ? "" : "s"),
    toP = (v, mx) => (mx <= 1 ? 1000 : Math.round((1000 * Math.log(Math.max(1, v))) / Math.log(mx))),
    fromP = (p, mx) => (mx <= 1 ? 1 : Math.max(1, Math.round(Math.exp((Math.log(mx) * p) / 1000))));
  function drawHeat() {
    const el = $("heat"),
      d = H,
      m = d.params.hm,
      ht = +P("ht") > 0 ? +P("ht") : d.params.auto_ht,
      mx = Math.max(d.max || 1, ht, 1),
      B = d.buckets,
      de = B.length > 20,
      keep = document.activeElement === el.querySelector(".hb .in");
    if (!el.querySelector(".hb")) {
      el.querySelector(".bd").insertAdjacentHTML(
        "beforebegin",
        `<div class="hb"><label for="h-t">Darkest at</label><input type="range" id="h-t" min="0" max="1000" step="1"><output id="h-o" for="h-t"></output><button class="lk" id="h-a">Auto</button><span class="sp"></span>${qIn}</div>`,
      );
      find(el, "hs", "Search pages");
    }
    if (!keep) el.querySelector(".hb .in").value = P("hs");
    $("h-a").hidden = !(+P("ht") > 0);
    $("h-a").onclick = () => put({ ht: null });
    $("h-t").value = toP(ht, mx);
    $("h-o").textContent = `${num(ht)} ${unit(m, ht)}`;
    if (!d.rows.length) {
      paint(el, empty(P("hs") ? "No matches" : "No clicks in these months"));
      return;
    }
    const lab = (b, i) =>
      de
        ? b.start.slice(5, 7) !== (B[i - 1] ? B[i - 1].start.slice(5, 7) : "") &&
          (i === 0 || +b.start.slice(5, 7) % 2 === 1)
          ? `<span>${b.start.slice(0, 0)}${esc(day(b.start).split(" ")[1])}</span>`
          : ""
        : esc(day(b.start).split(" ")[1]) + (i === 0 || b.start.slice(5, 7) === "01" ? ` ${b.start.slice(2, 4)}` : "");
    paint(
      el,
      `<div class="hw" data-live><table class="hm${de ? " de" : ""}" aria-label="${m === "clicks" ? "Clicks" : "Impressions"} for each page over time"><thead><tr><th scope="col" class="pc">Page</th>${B.map((b, i) => `<th scope="col">${lab(b, i)}</th>`).join("")}<th scope="col" class="tt">Total</th></tr></thead><tbody>${d.rows.map((r, ri) => `<tr><td class="pc"><button data-p="${ri}" title="${esc(r.url)}">${r.decaying ? `<span class="dt${r.status === "critical" ? " f" : ""}" role="img" aria-label="${ST[r.status]}"></span>` : ""}${home(r.label)}${r.priority ? ico("star") : ""}</button></td>${r.values.map((v, i) => `<td class="c" tabindex="${ri || i ? -1 : 0}" data-r="${ri}" data-c="${i}" data-v="${v}" style="${shade(v, ht)}">${de ? `<span class="sr">${v}</span>` : v ? short(v) : "0"}</td>`).join("")}<td class="tt">${short(r.total)}</td></tr>`).join("")}</tbody></table></div><div class="hl"><span>0<i class="rm"></i><span id="h-x"></span></span><span><i class="dt f"></i>Critical</span><span><i class="dt"></i>Warning</span></div>`,
    );
    $("h-x").textContent = `${num(ht)} or more`;
    const g = el.querySelector(".hm"),
      at = (r, c) => g.querySelector(`td.c[data-r="${r}"][data-c="${c}"]`);
    const tipOf = (c) => {
      const r = d.rows[c.dataset.r],
        i = +c.dataset.c,
        b = B[i],
        v = r.values[i],
        p = i ? r.values[i - 1] : 0,
        z = c.getBoundingClientRect();
      showTip(
        K.card({
          title: r.label === "/" ? "Home page" : r.label,
          rows: [
            { l: P("hg") === "week" || b.partial ? K.when(b) : b.title, v: num(v), d: i && !b.partial && !B[i - 1].partial ? K.change(v, p, "pct") : null },
            i && { l: P("hg") === "week" || B[i - 1].partial ? K.when(B[i - 1]) : B[i - 1].title, v: num(p), z: 1 },
          ].filter(Boolean),
        }),
        z.left + z.width / 2,
        z.top,
      );
    };
    const openCell = (c) => {
      const i = +c.dataset.c;
      hideTip();
      pagePanel(null, d.rows[c.dataset.r], i === B.length - 1 ? null : B[i]);
    };
    g.onpointerover = (e) => {
      const c = e.target.closest("td.c");
      c ? tipOf(c) : hideTip();
    };
    g.onpointerleave = hideTip;
    g.addEventListener("focusin", (e) => {
      const c = e.target.closest("td.c");
      if (c) tipOf(c);
    });
    g.onclick = (e) => {
      const c = e.target.closest("td.c"),
        b = e.target.closest("[data-p]");
      if (c) openCell(c);
      else if (b) pagePanel(null, d.rows[b.dataset.p]);
    };
    g.onkeydown = (e) => {
      const c = e.target.closest("td.c");
      if (!c) return;
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        return openCell(c);
      }
      const s = { ArrowRight: [0, 1], ArrowLeft: [0, -1], ArrowDown: [1, 0], ArrowUp: [-1, 0] }[e.key];
      if (!s) return;
      e.preventDefault();
      const n = at(+c.dataset.r + s[0], +c.dataset.c + s[1]);
      if (n) {
        c.tabIndex = -1;
        n.tabIndex = 0;
        n.focus();
      }
    };
    $("h-t").oninput = (e) => {
      const v = fromP(+e.target.value, mx);
      $("h-o").textContent = `${num(v)} ${unit(m, v)}`;
      $("h-x").textContent = `${num(v)} or more`;
      g.querySelectorAll("td.c").forEach((c) => c.setAttribute("style", shade(+c.dataset.v, v)));
    };
    $("h-t").onchange = (e) => put({ ht: fromP(+e.target.value, mx) });
    const w = el.querySelector(".hw");
    w.scrollLeft = w.scrollWidth;
  }
  const CS = { above: "var(--p)", in_line: "var(--off)", below: "var(--ic-orange)" },
    SN = { above: "Above usual", in_line: "Usual", below: "Below usual" };
  function drawCurve() {
    const d = D;
    if (!d || !d.curve || !d.summary) return;
    if (!d.summary.rows) {
      if ($("curve")) $("curve").hidden = true;
      return;
    }
    if (!$("curve")) {
      const c = card("curve", "CTR by position", "", '<div class="lg" id="c-l"></div>');
      c.classList.remove("tl");
      c.querySelector(".bd").innerHTML = '<div class="plot cv" id="c-p"></div>';
      $("list").before(c);
    }
    $("curve").hidden = false;
    const box = $("c-p");
    const W = box.clientWidth - 32,
      sm = W < 560,
      Ht = sm ? 250 : 330,
      L = 46,
      R1 = 12,
      T1 = 10,
      B1 = 40,
      lo = d.params.pmin,
      hi = d.params.pmax,
      x = (p) => L + ((p - lo + 0.5) / (hi - lo + 1)) * (W - L - R1),
      inR = (n) => n >= lo && n <= hi,
      tab = P("tab", "all"),
      pg = d.params.dim === "pages";
    const pts = d.points.filter((p) => tab === "all" || p[3] === tab),
      ex = d.benchmark.curve.filter((c) => inR(c[0])),
      br = d.points.some((p) => p[5]) ? d.benchmark.branded_curve.filter((c) => inR(c[0])) : [],
      me = d.curve.filter((c) => inR(c.position) && c.ctr != null),
      top =
        [0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1].find(
          (v) => v >= Math.max(0.01, ...pts.map((p) => p[1]), ...ex.map((c) => c[1]), ...me.map((c) => c.ctr)),
        ) || 1,
      y = (v) => Ht - B1 - Math.sqrt(Math.min(v, top) / top) * (Ht - T1 - B1);
    let g = "",
      ly = 1e9;
    [0, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1]
      .filter((v) => v < top)
      .concat(top)
      .forEach((v) => {
        if (ly - y(v) < 18) return;
        ly = y(v);
        g += `<line x1="${L}" x2="${W - R1}" y1="${ly}" y2="${ly}" stroke="var(--line)"/><text x="${L - 10}" y="${ly + 4}" text-anchor="end" fill="var(--muted)">${Math.round(100 * v)}%</text>`;
      });
    for (let n = lo; n <= hi; n++)
      g += `<text x="${x(n)}" y="${Ht - B1 + 18}" text-anchor="middle" fill="var(--muted)">${n}</text>`;
    g += `<text x="${L + (W - L - R1) / 2}" y="${Ht - 4}" text-anchor="middle" fill="var(--muted)">Position</text>`;
    const im = Math.max(1, ...d.points.map((p) => p[2])),
      K1 = pts.map((p) => ({ p, X: x(p[0]), Y: y(p[1]), r: 2.6 + 6 * Math.sqrt(p[2] / im) })),
      ln = (a, c, w, da) =>
        `<path d="${a.map((q, i) => `${(i ? "L" : "M") + x(q[0]).toFixed(1)} ${y(q[1]).toFixed(1)}`).join("")}" fill="none" stroke="${c}" stroke-width="${w}" stroke-linejoin="round"${da ? ` stroke-dasharray="${da}"` : ""}/>`;
    ["in_line", "below", "above"].forEach(
      (s) =>
        (g += `<g fill="${CS[s]}" fill-opacity="${s === "in_line" ? 0.7 : 0.38}">${K1.filter((m) => m.p[3] === s)
          .map((m) => `<circle cx="${m.X.toFixed(1)}" cy="${m.Y.toFixed(1)}" r="${m.r.toFixed(1)}"/>`)
          .join("")}</g>`),
    );
    if (br.length) g += ln(br, "var(--muted)", 1.5, "1 4");
    g +=
      ln(ex, "var(--ic-teal)", 2, "5 4") +
      ln(
        me.map((c) => [c.position, c.ctr]),
        "var(--p700)",
        2.5,
      ) +
      me
        .map(
          (c) =>
            `<circle cx="${x(c.position)}" cy="${y(c.ctr)}" r="4.5" fill="var(--p700)" stroke="#fff" stroke-width="2"/>`,
        )
        .join("");
    box.innerHTML = `<svg data-live width="${W}" height="${Ht}" role="img" aria-label="Your CTR at each position next to the usual CTR">${g}<circle id="c-r" r="0" fill="none" stroke="var(--ink)" stroke-width="1.5"/></svg>`;
    const v = box.firstChild,
      ring = $("c-r"),
      sw = (da, c) =>
        `<svg viewBox="0 0 18 10" aria-hidden="true"><path d="M1 5h16" stroke="${c}" stroke-width="2.5"${da ? ' stroke-dasharray="4 3"' : ""}/></svg>`;
    $("c-l").innerHTML =
      `<span>${sw(0, "var(--p700)")}${d.basis === "non_branded" ? "Your average without branded" : "Your average"}</span><span>${sw(1, "var(--ic-teal)")}Usual</span>${["above", "in_line", "below"].map((s) => `<span class="g" style="--c:${CS[s]}"><i></i>${SN[s]}</span>`).join("")}`;
    const near = (e) => {
      const b = v.getBoundingClientRect(),
        px = e.clientX - b.left,
        py = e.clientY - b.top;
      let z = null,
        bd = 12;
      K1.forEach((m) => {
        const q = Math.hypot(m.X - px, m.Y - py) - m.r;
        if (q < bd) {
          bd = q;
          z = m;
        }
      });
      me.forEach((c) => {
        const q = Math.hypot(x(c.position) - px, y(c.ctr) - py) - 6;
        if (q < bd) {
          bd = q;
          z = { c, X: x(c.position), Y: y(c.ctr), r: 5 };
        }
      });
      return z && Object.assign(z, { b });
    };
    v.onpointermove = (e) => {
      const z = near(e);
      if (!z) {
        hideTip();
        ring.setAttribute("r", 0);
        v.style.cursor = "";
        return;
      }
      ring.setAttribute("cx", z.X);
      ring.setAttribute("cy", z.Y);
      ring.setAttribute("r", z.r + 3);
      v.style.cursor = z.p ? "pointer" : "";
      const e2 = z.p
          ? (z.p[5] ? d.benchmark.branded_curve : d.benchmark.curve)[Math.max(1, Math.floor(z.p[0] + 0.5)) - 1]
          : null,
        A = z.p
          ? [
              ["CTR", pc(z.p[1])],
              ["Usual", e2 ? pc(e2[1]) : "-"],
              ["Position", pos(z.p[0])],
              ["Impressions", num(z.p[2])],
            ]
          : [
              ["Your CTR", pc(z.c.ctr)],
              ["Usual", pc(z.c.expected)],
              [pg ? "Pages" : "Queries", num(z.c.queries)],
              ["Impressions", num(z.c.impressions)],
            ];
      showTip(
        K.card({ title: z.p ? z.p[4] : `Position ${z.c.position}`, rows: A.map(([l, v]) => ({ l, v })) }),
        z.b.left + z.X,
        z.b.top + z.Y - z.r,
      );
    };
    v.onpointerleave = () => {
      hideTip();
      ring.setAttribute("r", 0);
    };
    v.onclick = async (e) => {
      const z = near(e);
      if (!z || !z.p) return;
      hideTip();
      try {
        const r = await sapi(
            "opps/ctr/",
            clean({
              pmin: P("pmin"),
              pmax: P("pmax"),
              mi: P("mi"),
              dim: P("dim"),
              brand: P("brand"),
              search: z.p[4],
              per: 100,
            }),
          ),
          q = r.rows.find((a) => a.label === z.p[4]);
        if (q) queryPanel(q, "ctr");
      } catch (x2) {
        toast(x2.message, 1);
      }
    };
    const el = $("curve");
    el.querySelector(".cf").hidden = false;
    el.querySelector(".ct").innerHTML =
      `Usual CTR: <a class="lk" style="display:inline;margin:0;padding:0;height:auto" target="_blank" rel="noopener" href="${esc(d.benchmark.url)}" title="${esc(d.benchmark.note)}">${esc(d.benchmark.name)}</a>, ${esc(d.benchmark.published)}`;
    tools(el, "CTR by position", () =>
      save(
        `${site}-click-rate.csv`,
        [["position", "your ctr", "usual ctr", "queries", "clicks", "impressions"]].concat(
          d.curve.map((c) => [c.position, c.ctr, c.expected, c.queries, c.clicks, c.impressions]),
        ),
      ),
    );
  }
  // right panel
  const box6 = (a) => `<div class="dg six">${a.map(([l, v, d2]) => K.stat(l, v, d2)).join("")}</div>`,
    links = (o) =>
      `<div class="ac">${[
        o.serp && ["external", "See on Google", o.serp, 1],
        o.page && ["page", "Open page", o.page, 1],
        o.filter && ["analytics", "See in Performance", perf(o.filter)],
      ]
        .filter(Boolean)
        .map(
          ([i, t, h, x]) =>
            `<a class="pill" href="${esc(h)}"${x ? ' target="_blank" rel="noopener"' : ""}>${ico(i)}${t}</a>`,
        )
        .join("")}</div>`;
  const serpOf = (q) => `https://www.google.com/search?q=${encodeURIComponent(q)}&pws=0`,
    say2 = (chip, text, more) =>
      `<div class="tk"><div class="r"><span class="lb p">${chip}</span>${(more || [])
        .filter(Boolean)
        .map((m) => `<span class="lb">${m}</span>`)
        .join("")}</div>${text ? `<p>${esc(text)}</p>` : ""}</div>`;
  function drawer(title, html) {
    const d = K.drawer(title === "/" ? "Home page" : title, html);
    d.querySelector(".db").scrollTop = 0;
    return (d._n = (d._n || 0) + 1);
  }
  const live = (n) => $("k-dr") && $("k-dr").open && $("k-dr")._n === n,
    sect = (id, t, tip, g) =>
      `<section id="${id}"><div class="sh"><h4>${t}</h4>${tip ? info(tip) : ""}<span class="sp"></span>${g ? `<div role="group" aria-label="${t}"></div>` : ""}</div><div class="in2">${skel(5)}</div></section>`;
  async function trend(id, filter, n, over, first) {
    const el = $(id),
      p = el.querySelector(".in2"),
      gone = () => (n ? !live(n) : !el.isConnected);
    p.className = "in2 plot";
    let m = first || "clicks",
      c;
    try {
      c = await sapi("chart/", Object.assign({ f: qs.getAll("f").concat(filter) }, over || {}));
    } catch (e) {
      if (!gone()) p.innerHTML = empty(esc(e.message));
      return;
    }
    if (gone()) return;
    const dr = () => {
      seg(
        el.querySelector("[role=group]"),
        ["clicks", "impressions", "ctr", "position"].map((k) => [k, M[k].l]),
        m,
        (k) => {
          m = k;
          dr();
        },
      );
      chart(p, {
        buckets: c.buckets,
        prevBuckets: c.prev_buckets,
        cur: c.series.cur,
        prev: !c.compare || c.compare.mode === "off" ? null : c.series.prev,
        metrics: [m],
        h: 200,
      });
    };
    dr();
  }
  const pageList = (pages, key) =>
    `<div class="pt"><table><thead><tr><th scope="col">Page</th><th scope="col" style="width:70px">Position</th><th scope="col" style="width:88px" class="hs">Impressions</th><th scope="col" style="width:58px">Clicks</th></tr></thead><tbody>${pages
      .map((p) => {
        const t = p.top_query && p.top_query !== key;
        return `<tr><td class="${t ? "two" : ""}"><span class="l1"><a class="t" href="${esc(p.url)}" target="_blank" rel="noopener" title="${esc(p.url)}">${esc(p.label)}</a>${p.priority ? ico("star") : ""}</span>${t ? `<small class="l2">best for ${esc(p.top_query)}</small>` : ""}</td><td>${pos(p.cur.position)}</td><td class="hs">${num(p.cur.impressions)}</td><td>${num(p.cur.clicks)}</td></tr>`;
      })
      .join("")}</tbody></table></div>`;

  // queries that share a row
  const topicList = (r) =>
    r.query_count < 2
      ? ""
      : `<section><div class="sh"><h4>Queries on the same topic</h4></div><div class="pt"><table><thead><tr><th scope="col">Query</th><th scope="col" style="width:66px" class="hs">Position</th><th scope="col" style="width:66px">Before</th><th scope="col" style="width:92px">Impressions</th></tr></thead><tbody><tr><td><b>All ${num(r.query_count)} queries</b></td><td class="hs">${pos(r.cur.position)}</td><td>${num(r.prev.impressions)}</td><td>${num(r.cur.impressions)}</td></tr>${r.queries
          .map(
            (q) =>
              `<tr><td><a class="t l2" href="${serpOf(q.label)}" target="_blank" rel="noopener" title="${esc(q.label)}">${esc(q.label)}</a></td><td class="hs">${pos(q.cur.position)}</td><td>${num(q.prev.impressions)}</td><td>${num(q.cur.impressions)}</td></tr>`,
          )
          .join("")}</tbody></table>${r.more_queries ? `<div class="mr">${num(r.more_queries)} more with fewer impressions</div>` : ""}</div></section>`;

  // query or page row, from anywhere
  async function queryPanel(r, kind) {
    const own = (kinds[kind] || {}).panel,
      pg = r.url && !r.serp,
      { label, filter, cur: c } = r,
      ct = c.ctr != null ? c.ctr : c.impressions ? c.clicks / c.impressions : null,
      d = (k) => (r.prev ? delta(r.cur[k], r.prev[k], k) : ""),
      page = ((r.page || r.closest) && (r.page || r.closest).key) || (topOf(r) && topOf(r).url) || (pg && r.url);
    const nums = [
        ["Position", pos(c.position), d("position")],
        ["Impressions", num(c.impressions), d("impressions")],
        ["Clicks", num(c.clicks), d("clicks")],
        ["CTR", pc(ct), d("ctr")],
      ].concat(
        kind !== "striking"
          ? [
              ["Usual CTR", pc(r.expected)],
              ["Missed clicks", num(r.missed)],
            ]
          : own
            ? own.nums(r)
            : [
                ["Pages", num(r.page_count)],
                ["Clicks before", r.prev ? num(r.prev.clicks) : "-"],
              ],
      ),
      top = topOf(r),
      why = r.todo
        ? r.todo.text
        : kind === "ctr"
          ? r.hint
          : own
            ? own.why(r)
            : K.social
            ? "Use its words in the title and the text of the post."
            : top && top.top_query && !top.top_is_this
            ? `Its page ranks best for "${top.top_query}". Give this query its own heading there, or its own page.`
            : "Answer it under its own heading, and link to the page from related pages.";
    const n = drawer(
      label,
      say2(r.todo ? r.todo.label : kind === "ctr" ? ctrDo(r) : own ? own.chip : "Rank higher", why, [
        r.tracked && "Tracked",
        r.branded && "Branded",
        r.priority && "Starred",
      ]) +
        box6(nums) +
        links({ serp: r.serp, page, filter }) +
        sect("d-c", "Over time", "", 1) +
        (own ? own.more(r) : "") +
        (pg ? "" : sect("d-p", "Pages")),
    );
    trend("d-c", filter, n, null, { ctr: "ctr", noclicks: "impressions", gems: "impressions" }[kind] || "clicks");
    if (pg) return;
    let pages = r.pages;
    if (!pages) {
      try {
        const x = await sapi("opps/striking/", { search: label, pmin: 1, pmax: 100, per: 100, noise: 1 }),
          q = x.rows.find((a) => a.key === r.key);
        pages = q ? q.pages : [];
      } catch (e) {
        if (live(n)) $("d-p").querySelector(".in2").innerHTML = empty(esc(e.message));
        return;
      }
    }
    if (live(n))
      $("d-p").querySelector(".in2").innerHTML = pages.length
        ? pageList(pages, label)
        : empty("No pages in these dates");
  }
  async function cannPanel(row) {
    const { label, filter, cur } = row,
      d = (k) => (row.prev ? delta(cur[k], row.prev[k], k) : ""),
      n = drawer(
        label,
        say2("Pick one page", "Link the other pages to the one you keep, and take this query out of their titles.", [
          `${LV[row.level]} level`,
          row.tracked && "Tracked",
          row.branded && "Branded",
          row.priority && "Starred",
        ]) +
          box6([
            ["Position", pos(cur.position), d("position")],
            ["Impressions", num(cur.impressions), d("impressions")],
            ["Clicks", num(cur.clicks), d("clicks")],
            ["Pages", num(row.pages.length)],
            ["Second page", `${Math.round(row.split * 100)}%`],
            ["CTR", pc(cur.ctr), d("ctr")],
          ]) +
          links({ serp: serpOf(label), filter }) +
          sect("d-c", "Pages over time", "", 1) +
          sect("d-p", "Side by side"),
      );
    let t;
    try {
      t = await sapi("opps/cannibal/", clean({ trend: label, share: P("share") }));
    } catch (e) {
      if (live(n)) $("d-c").querySelector(".in2").innerHTML = empty(esc(e.message));
      if (live(n)) $("d-p").hidden = true;
      return;
    }
    if (!live(n)) return;
    const tp = t.pages || [];
    let m = "position";
    const p = $("d-c").querySelector(".in2");
    p.className = "in2 plot";
    const dr = () => {
      seg(
        $("d-c").querySelector("[role=group]"),
        ["position", "clicks", "impressions"].map((k) => [k, M[k].l]),
        m,
        (k) => {
          m = k;
          dr();
        },
      );
      if (!tp.length) {
        p.innerHTML = empty(esc(bad(t) || "No data in these dates"));
        return;
      }
      many(
        p,
        t.buckets,
        t.series.map((s, i) => ({ l: tp[i].label, v: s[m] })),
        m,
      );
    };
    dr();
    const list = row.pages,
      best = list.slice().sort((a, b) => b.cur.clicks - a.cur.clicks || b.cur.impressions - a.cur.impressions)[0];
    $("d-p").querySelector(".in2").innerHTML = list.length
      ? `<div class="pt"><table><thead><tr><th scope="col">Page</th><th scope="col" style="width:52px">Share</th><th scope="col" style="width:66px">Position</th><th scope="col" style="width:84px" class="hs">Impressions</th><th scope="col" style="width:52px">Clicks</th><th scope="col" style="width:62px" class="hs">CTR</th></tr></thead><tbody>${list
          .map((q) => {
            const i = tp.findIndex((a) => a.key === q.key);
            return `<tr><td class="two"><span class="l1">${i < 0 ? "" : `<i class="sw2${i > 3 ? " d" : ""}" style="--c:${LINES[i % 4]}"></i>`}<a class="t" href="${esc(q.url)}" target="_blank" rel="noopener" title="${esc(q.url)}">${esc(q.label)}</a>${q.priority ? ico("star") : ""}</span><small class="l2">${q === best && q.cur.clicks ? "Most clicks. " : ""}${q.top_query ? `Best for ${q.top_query === label ? "this query" : esc(q.top_query)}` : ""}</small></td><td>${Math.round(q.share * 100)}%</td><td>${pos(q.cur.position)}</td><td class="hs">${num(q.cur.impressions)}</td><td>${num(q.cur.clicks)}</td><td class="hs">${pc(q.cur.ctr)}</td></tr>`;
          })
          .join("")}</tbody></table></div>`
      : empty("No data in these dates");
  }
  // one shared scale
  function many(el, B, S, m) {
    const W = el.clientWidth - 32,
      Ht = 210,
      L = 40,
      T1 = 10,
      B1 = 26,
      n = B.length,
      flip = m === "position",
      al = S.flatMap((s) => s.v).filter((v) => v != null),
      hi0 = Math.max(...al, 1),
      step =
        [
          1, 2, 3, 5, 8, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200, 250, 300, 400, 500, 750, 1000, 1500, 2000, 3000,
          5000, 1e4,
        ].find((q) => q * 4 >= hi0 - (flip ? 1 : 0)) || Math.ceil(hi0 / 4),
      lo = flip ? 1 : 0,
      hi = lo + step * 4,
      x = (i) => L + (n > 1 ? (i * (W - L - 8)) / (n - 1) : 0),
      y = (v) =>
        flip ? T1 + ((v - lo) / (hi - lo)) * (Ht - T1 - B1) : Ht - B1 - ((v - lo) / (hi - lo)) * (Ht - T1 - B1);
    let g = "";
    for (let i = 0; i < 5; i++)
      g += `<line x1="${L}" x2="${W - 8}" y1="${y(lo + i * step)}" y2="${y(lo + i * step)}" stroke="var(--line)"/><text x="${L - 10}" y="${y(lo + i * step) + 4}" text-anchor="end" fill="var(--muted)">${short(lo + i * step)}</text>`;
    [0, Math.round((n - 1) / 2), n - 1]
      .filter((v, i, a) => a.indexOf(v) === i)
      .forEach(
        (i) =>
          (g += `<text x="${x(i)}" y="${Ht - 5}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}" fill="var(--muted)">${day(B[i].start)}</text>`),
      );
    S.map((s, i) => i)
      .reverse()
      .forEach((i) => {
        let p = "",
          on = 0;
        S[i].v.forEach((v, k) => {
          if (v == null) {
            on = 0;
            return;
          }
          p += `${(on ? "L" : "M") + x(k).toFixed(1)} ${y(v).toFixed(1)}`;
          on = 1;
        });
        g += `<path d="${p}" fill="none" stroke="${LINES[i % 4]}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"${i > 3 ? ' stroke-dasharray="1 5"' : ""}/>`;
        S[i].v.forEach((v, k) => {
          if (v != null && S[i].v[k - 1] == null && S[i].v[k + 1] == null)
            g += `<circle cx="${x(k)}" cy="${y(v)}" r="2.5" fill="${LINES[i % 4]}"/>`;
        });
      });
    el.innerHTML = `<svg data-live width="${W}" height="${Ht}" role="img" aria-label="${M[m].l} of each page over time">${g}<line class="cu" y1="${T1}" y2="${Ht - B1}" stroke="var(--ink-2)" stroke-opacity="0"/></svg>`;
    const v = el.firstChild,
      c = v.querySelector(".cu");
    v.onpointermove = (e) => {
      const r = v.getBoundingClientRect(),
        i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - L) / (W - L - 8 || 1)) * (n - 1))));
      c.setAttribute("x1", x(i));
      c.setAttribute("x2", x(i));
      c.setAttribute("stroke-opacity", ".45");
      showTip(
        K.card({ title: K.when(B[i]), vs: M[m].l, rows: S.map((s, k) => ({ c: LINES[k % 4], l: s.l, v: M[m].f(s.v[i]) })) }),
        r.left + x(i),
        r.top + 10,
        1,
      );
    };
    v.onpointerleave = () => {
      hideTip();
      c.setAttribute("stroke-opacity", 0);
    };
  }
  async function pagePanel(row, hr, cell) {
    const id = row || hr,
      key = id.key;
    let base = D && now === "decay" ? D : null;
    if (!row && base) row = base.rows.find((r) => r.key === key) || null;
    const frame = (r) =>
      say2(
        r ? "Update page" : "Page",
        r ? "Check the facts and dates, and add what newer pages cover." : "",
        r ? [ST[r.status], r.priority && "Starred"] : [],
      ) +
      (r
        ? box6([
            ["Last 2 months", num(r.clicks), sgn(r.d2)],
            ["2 months before", num(r.before)],
            ["Clicks lost", num(r.lost)],
            ["Searches", sgn(r.searches)],
            ["On last year", sgn(r.yoy)],
            ["Position", pos(r.position)],
          ])
        : "") +
      links({ page: key, filter: id.filter }) +
      sect("d-c", "Over time", "", 1) +
      sect("d-p", "Queries", "Google hides some queries, so these add up to less than the page");
    let n = drawer(id.label, frame(row));
    if (!row && !base) {
      try {
        base = await sapi("opps/decay/", { search: id.label, per: 500 });
        row = base.rows && base.rows.find((r) => r.key === key);
      } catch (e) {
        /* queries still load */
      }
      if (!live(n)) return;
      if (row) n = drawer(id.label, frame(row));
    }
    const w = base && base.windows;
    if (w)
      trend("d-c", id.filter, n, {
        range: "custom",
        start: w.before.start,
        end: w.last.end,
        g: "week",
        cmp: "off",
        cstart: null,
        cend: null,
        f: [id.filter],
      });
    let vs = cell ? "cell" : "2mo";
    const el = $("d-p"),
      opts = [["2mo", "2 months before"]].concat(
        base && base.has_yoy ? [["yoy", "Last year"]] : [],
        cell ? [["cell", esc(cell.title.replace(" (partial)", ""))]] : [],
      );
    el.querySelector(".sh").insertAdjacentHTML("beforeend", '<div role="group" aria-label="Compare with"></div>');
    let k = 0;
    const ld = async () => {
      const me = ++k,
        b = el.querySelector(".in2");
      seg(el.querySelector("[role=group]"), opts, vs, (z) => {
        vs = z;
        ld();
      });
      b.innerHTML = skel(6);
      let q;
      try {
        q = await sapi(
          "opps/decay/queries/",
          Object.assign({ url: key, vs, limit: 100 }, vs === "cell" ? { cs: cell.start, ce: cell.end } : {}),
        );
      } catch (e) {
        if (live(n)) b.innerHTML = empty(esc(e.message));
        return;
      }
      if (!live(n) || me !== k) return;
      if (bad(q) || !q.rows.length) {
        b.innerHTML = empty(esc(bad(q) || "No queries shown for this page"));
        return;
      }
      b.innerHTML =
        `<div class="pt"><table><thead><tr><th scope="col">${span(q.windows.prev.start, q.windows.prev.end)}, and since` +
        `</th><th scope="col" style="width:58px">Before</th><th scope="col" style="width:48px">Now</th><th scope="col" style="width:72px" class="hs">Change</th><th scope="col" style="width:104px">Position</th></tr></thead><tbody><tr><td><b>All shown</b></td><td>${num(q.totals.prev.clicks)}</td><td>${num(q.totals.cur.clicks)}</td><td class="hs">${delta(q.totals.cur.clicks, q.totals.prev.clicks, "clicks")}</td><td>${pos(q.totals.prev.position)} to ${pos(q.totals.cur.position)}</td></tr>${q.rows.map((r) => `<tr><td><a class="t l2" href="${esc(r.serp)}" target="_blank" rel="noopener" title="${esc(r.label)}">${esc(r.label)}</a></td><td>${num(r.prev.clicks)}</td><td>${num(r.cur.clicks)}</td><td class="hs">${delta(r.cur.clicks, r.prev.clicks, "clicks")}</td><td>${pos(r.prev.position)} to ${pos(r.cur.position)}</td></tr>`).join("")}</tbody></table>${q.more ? `<div class="mr">${num(q.more)} more with smaller changes</div>` : ""}</div>`;
    };
    ld();
  }
  function lowPanel(p, w) {
    const n = drawer(
      p.label,
      say2(
        SUG[p.suggest],
        p.suggest === "redirect" && p.target
          ? `Redirect it to ${p.target.label}, which gets the clicks for the same queries.`
          : p.suggest === "remove"
            ? "Few people see it. Merge it into another page, or take it out of Google."
            : "People see it but do not click. Rewrite the title and add what is missing.",
      ) +
        `<div class="dg six">${[
          ["Clicks", num(p.clicks)],
          ["Impressions", num(p.impressions)],
          ["Position", pos(p.position)],
        ]
          .map(([l, v]) => K.stat(l, v))
          .join("")}</div>` +
        links({ page: p.key, filter: p.filter }) +
        sect("d-c", "Over time", "", 1),
    );
    const o = { range: "custom", start: w.start, end: w.end, g: "week", cmp: "off", cstart: null, cend: null };
    trend("d-c", p.filter, n, Object.assign(o, { f: [p.filter] }), "impressions");
  }

  // pages almost nobody clicks
  async function low(act) {
    const n = (ticks.low = (ticks.low || 0) + 1),
      el = card(
        "low",
        "Pages with almost no clicks",
        "5 clicks or fewer in 6 months",
        '<input class="in" type="search" data-q autocomplete="off">',
      );
    find(el, "ls", "Search pages");
    busy("low", true);
    let r;
    try {
      r = low.r || (await sapi("opps/action/lowvalue/", { per: 500 }));
    } catch (e) {
      if (n === ticks.low) none(el, esc(e.message));
      return;
    }
    if (n !== ticks.low || !$("low")) return;
    low.r = r;
    if (bad(r)) return none(el, esc(bad(r)));
    const flat = r.groups.flatMap((g) => g.pages.map((p) => Object.assign(p, { g: g.name }))),
      k = SUG[P("lk")] ? P("lk") : "all",
      word = P("ls").toLowerCase();
    if (!flat.length) return none(el, "Every page gets clicks");
    bar0(el, K.social ? [] : [
      level(
        "lk",
        [["all", "All", r.total]].concat(
          Object.keys(SUG).map((s) => [s, SUG[s], flat.filter((p) => p.suggest === s).length]),
        ),
        k,
      ),
    ]);
    const hit = flat.filter((p) => (k === "all" || p.suggest === k) && p.label.toLowerCase().includes(word));
    if (!hit.length) return none(el, "No matches");
    const pages = Math.ceil(hit.length / PER),
      page = Math.min(pages, Math.max(1, +P("lp", 1) || 1)),
      rows = hit.slice((page - 1) * PER, page * PER),
      mx = Math.max(...rows.map((p) => p.impressions), 1),
      cols = [
        { w: 48, sr: "Mark as done", c: "w" },
        { nc: 1, l: "Page" },
        { l: "What to do", w: 220, c: "p2 le" },
        { l: "Position", w: 92, c: "p2" },
        { l: "Impressions", w: 112 },
        { l: "Clicks", w: 74, c: "p3" },
        { w: 56, sr: "Skip", c: "p3" },
      ];
    paint(
      el,
      `<table class="gr">${heads(cols)}<tbody>${rows
        .map(
          (p, i) =>
            `<tr data-i="${i}"><td class="w" data-stop><button class="ck" data-a="done" data-n="${i}" data-tip="Mark as done" aria-label="Mark as done: ${esc(p.label)}">${ico("check")}</button></td>${name(p.label, p.key, p.impressions / mx, "", i)}${cells(cols.slice(2), [`<span class="t">${SUG[p.suggest]}${p.target ? ` <span class="muted">to ${esc(p.target.label)}</span>` : ""}</span>`, pos(p.position), num(p.impressions), num(p.clicks)])}<td class="p3" data-stop><button class="ib" style="margin-left:auto" data-a="dismissed" data-n="${i}" data-tip="Skip" aria-label="Skip: ${esc(p.label)}">${ico("close")}</button></td></tr>`,
        )
        .join("")}</tbody></table>`,
    );
    wire(el, rows, { open: (p) => lowPanel(p, r.window) });
    el.querySelectorAll("[data-a]").forEach(
      (b) =>
        (b.onclick = () => {
          const p = rows[b.dataset.n];
          b.disabled = true;
          act({ kind: "lowvalue", key: p.key, title: SUG[p.suggest], page: { key: p.key, label: p.label } }, b.dataset.a);
        }),
    );
    pager(el, { page, per: PER, pages, total: hit.length }, (p) => put({ lp: p > 1 ? p : null }));
    tools(el, "Pages with almost no clicks", csvUrl("action", { part: "lowvalue" }));
  }

  K.resize(() => {
    spans();
    if (now === "ctr" && $("curve")) drawCurve();
  });
  window.OPPS = {
    OWN,
    P,
    pos,
    home,
    plus,
    span,
    perf,
    serpOf,
    trend: (el, filter, over) => trend(el, filter, 0, over),
    clear: () => {
      ["list", "heat", "curve", "low"].forEach((id) => $(id) && $(id).remove());
      open.clear();
      D = H = null;
      low.r = null;
      now = "";
    },
    // keys that changed, all when empty
    draw: (kind, keys, act) => {
      const all = !keys || !$("list") || now !== kind,
        any = (f) => all || keys.some(f);
      now = kind;
      if (!all && keys.some((k) => !OWN.includes(k))) low.r = H = null;
      if (any((k) => !HEAT.includes(k) && !/^l[pks]$/.test(k))) list(kind);
      if (kind !== "decay") return;
      if (any((k) => HEAT.includes(k) || k === "mc" || !OWN.includes(k))) heat();
      if (any((k) => /^l[pks]$/.test(k) || !OWN.includes(k))) low(act);
    },
    low,
  };
})();
