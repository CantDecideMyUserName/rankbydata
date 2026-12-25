(function () {
  const {
    $,
    esc,
    num,
    day,
    path,
    ico,
    seg,
    menu,
    tools,
    save,
    toast,
    drawer,
    empty,
    skel,
    site,
    qs,
    set,
    api,
    sapi,
    go,
    showTip,
    hideTip,
  } = K;
  const RANGE = [
    ["7d", "Last 7 days"],
    ["28d", "Last 28 days"],
    ["3m", "Last 3 months"],
    ["6m", "Last 6 months"],
    ["12m", "Last 12 months"],
    ["all", "All time"],
  ];
  const ST = {
      indexed: ["On Google", "Indexed", "var(--p)"],
      crawled: ["Read, not listed", "Crawled, currently not indexed", "var(--ic-orange)"],
      discovered: ["Found, not read yet", "Discovered, currently not indexed", "var(--ic-iris)"],
      unknown: ["Unknown to Google", "URL is unknown to Google", "var(--ic-gold)"],
      excluded: ["Left out", "Excluded", "var(--faint)"],
      error: ["Error", "Error", "var(--ic-pink)"],
      pending: ["Not checked yet", "Not checked yet", "var(--ring)"],
    },
    ORDER = Object.keys(ST),
    NOT = ["crawled", "discovered", "unknown", "error"];
  const TABLE = ["st", "reason", "q", "recent", "risk", "priority", "group", "sort", "dir", "p"];
  // days of checks before a chart
  const ENOUGH = 7;
  let sum,
    R = null,
    C = null,
    mk = [],
    pages = null,
    groups = [],
    auto = null,
    n = { p: 0, m: 0, c: 0 };
  const v = (k, d) => qs.get(k) || d || "",
    get = (p, x) => sapi(`indexing/${p}`, x, { state: false }),
    send = (p, method, body) => sapi(`indexing/${p}`, {}, { method, body, state: false });
  const plain = (t) => String(t || "").replace(/\s*[\u2013\u2014]\s*|\s+-\s+/g, ", ");
  const why = (r) => plain(r.coverage_state) || ST[r.status][1],
    dot = (s) => `<i class="dot" style="--c:${(ST[s] || ST.pending)[2]}"></i>`;
  const named = (s) => (s === "/" ? "Home page" : K.mid(s));
  // stamps are UTC, show local day
  const loc = (s) => (s ? new Date(s).toLocaleDateString("sv-SE") : ""),
    when = (s) => {
      const d = s && s.length > 10 ? loc(s) : s;
      return d ? day(d, d.slice(0, 4) !== String(new Date().getFullYear())) : "-";
    };
  const ago = (s) => {
    const d = Math.round((new Date(new Date().toLocaleDateString("sv-SE")) - new Date(loc(s))) / 864e5);
    return d < 1 ? "today" : d === 1 ? "yesterday" : `${num(d)} days ago`;
  };
  // other pages reject "all"
  const given = () => (v("all") ? "all" : RANGE.some(([k]) => k === v("range")) ? v("range") : ""),
    range = () => given() || auto || "28d",
    hide = () => v("hide").split(",").filter(Boolean);
  const fail = (e) => empty(esc(e.message)),
    bad = (e) => toast(e.message.replace(/\.$/, ""), 1);
  $("kp").innerHTML = skel(4, "kpi");
  $("plot").innerHTML = skel($("bar").hidden ? 112 : 268, "chart");
  if (!$("bar").hidden) dates();
  document.querySelectorAll("#on .bd").forEach((b) => (b.innerHTML = skel(4)));

  function dates() {
    menu(
      $("b-date"),
      "calendar",
      RANGE.find(([k]) => k === range())[1],
      RANGE.map(([k, l]) => [k, l]),
      range(),
      (k) => set({ range: k === "all" ? null : k, all: k === "all" ? "1" : null, start: null, end: null, mp: null }),
    );
  }
  function closed(title, act) {
    $("bar").hidden = $("kp").hidden = $("on").hidden = true;
    $("off").hidden = false;
    $("off").innerHTML = `<section class="card full">${empty(title, act)}</section>`;
  }
  const many = (k, one, more) => `${num(k)} ${k === 1 ? one : more}`;
  async function start() {
    try {
      [sum, R] = await Promise.all([get("summary/"), get("reasons/")]);
    } catch (e) {
      closed(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = () => location.reload();
      return;
    }
    const s = sum,
      c = s.counts,
      w = [];
    if (s.unavailable && s.unavailable.code === "not_connected")
      return closed(
        "<b>Search Console is not connected</b>Connect it to see which pages are on Google.",
        `<a class="pill" href="${go("settings/data/")}">Connect</a>`,
      );
    if (s.unavailable) {
      closed(
        "<b>Indexing checks are off</b>When they are on, Google is asked about each page in your sitemaps.",
        '<button class="go" type="button" id="turn">Turn on</button>',
      );
      $("turn").onclick = () => {
        $("turn").disabled = true;
        send("settings/", "PUT", { enabled: true }).then(
          () => location.reload(),
          (e) => {
            $("turn").disabled = false;
            bad(e);
          },
        );
      };
      return;
    }
    if (!s.pages.active) {
      closed(
        s.discovered_at
          ? "<b>No pages found in the sitemaps</b>Read them again, or add the address of yours in Settings."
          : "<b>No data yet</b>The first check has not run yet.",
        '<button class="pill" type="button" id="rd">Read the sitemaps now</button>',
      );
      $("rd").onclick = () => refresh($("rd"));
      return;
    }
    if (s.sitemap_errors.length) w.push(`${many(s.sitemap_errors.length, "sitemap", "sitemaps")} could not be read.`);
    if (s.pages.capped)
      w.push(
        `The sitemaps list more than ${num(s.pages.max_pages)} pages. The first ${num(s.pages.max_pages)} are checked.`,
      );
    if (s.last_error) w.push(plain(s.last_error));
    $("wn").textContent = w.join(" ");
    $("wn").hidden = !w.length;
    $("sub").textContent = s.last_run ? `Last checked ${day(loc(s.last_run), 1)}` : "Not checked yet";
    const no = NOT.reduce((a, k) => a + c[k], 0),
      done = s.progress.inspected,
      mu = (t) => `<span class="muted">${t}</span>`;
    K.kpis($("kp"), [
      ["Pages in sitemaps", num(s.pages.active), mu(`in ${many(s.pages.sitemaps, "sitemap", "sitemaps")}`)],
      ["On Google", num(c.indexed), mu(`of ${num(done)} checked`), s.index_pct == null ? "" : `${s.index_pct}% of the pages checked`],
      [
        "Not on Google",
        num(no),
        mu(`of ${num(done)} checked`),
        "Pages Google left out on request, such as redirects, are counted on their own",
      ],
      [
        "Checked",
        num(done),
        mu(`${s.progress.pct}% of pages`),
        `Each page is checked ${s.cadence_days > 1 ? `every ${s.cadence_days} days` : "every day"}|${num(
          s.quota.left,
        )} of ${num(s.quota.limit)} checks left today`,
      ],
    ]);
    const long = R.days >= ENOUGH;
    $("bar").hidden = !long;
    $("cc").classList.toggle("cc", long);
    $("cc-t").hidden = long;
    $("lg").hidden = !long;
    if (long) chart();
    else split();
    reasons();
    // one check has nothing to compare
    $("mv").hidden = R.days < 2;
    $("sm").classList.toggle("full", R.days < 2);
    if (R.days > 1) moves();
    sitemaps();
    table();
    sapi("tracking/meta/", {}, { state: false }).then(
      (r) => {
        groups = r.groups;
        filters();
      },
      () => {},
    );
  }
  const show = (st, reason) => {
    set({ st, reason: reason || null, p: null });
    $("pg").scrollIntoView({ block: "start", behavior: "smooth" });
  };

  // one bar until there are days
  function split() {
    const c = sum.counts,
      all = sum.pages.active,
      on = ORDER.filter((k) => c[k]);
    $("plot").classList.add("spl");
    $("plot").innerHTML =
      `<div class="sbar" role="img" aria-label="${esc(on.map((k) => `${ST[k][0]} ${num(c[k])}`).join(", "))}">${on
        .map(
          (k) =>
            `<i style="flex:${c[k]} 1 0;background:${ST[k][2]}" data-tip="${esc(`${ST[k][0]}: ${many(c[k], "page", "pages")}`)}"></i>`,
        )
        .join("")}</div><div class="skey">${on
        .map(
          (k) =>
            `<button type="button" data-s="${k}">${dot(k)}<span>${ST[k][0]}</span><b>${num(c[k])}</b><span class="muted">${((100 * c[k]) / all).toFixed(1).replace(/\.0$/, "")}%</span></button>`,
        )
        .join("")}</div><p class="muted snote">${
        R.days
          ? `${many(R.days, "day", "days")} of checks so far. The chart by day starts after ${ENOUGH}.`
          : "The chart by day starts after the first week of checks."
      }${c.pending ? ` ${many(c.pending, "page is", "pages are")} waiting for a check. Up to ${num(sum.quota.limit)} are checked a day.` : ""}</p>`;
    $("plot")
      .querySelectorAll("[data-s]")
      .forEach((b) => (b.onclick = () => show(b.dataset.s)));
    tools($("cc"), "Pages by status", () =>
      save(`${site}-pages-by-status.csv`, [["status", "pages"]].concat(on.map((k) => [ST[k][0], c[k]]))),
    );
  }

  function reasons() {
    const el = $("why"),
      bd = el.querySelector(".bd"),
      rows = R.rows;
    el.querySelector(".cf").hidden = !rows.length;
    if (!rows.length) {
      bd.innerHTML = empty(sum.progress.inspected ? "<b>Every checked page is on Google</b>" : "<b>No data yet</b>Shows after the first check.");
      return;
    }
    const item = (r, i) =>
      `<li><span class="rn"><b>${dot(r.status)}${esc(r.title)}</b><span class="muted">${esc(why(r))}</span></span><span class="rm"><span>${esc(r.means)}</span><span>${esc(r.todo)}</span></span><button class="pill" type="button" data-i="${i}">See ${many(r.count, "page", "pages")}</button></li>`;
    const fix = rows.filter((r) => !r.planned),
      ok = rows.filter((r) => r.planned);
    bd.innerHTML =
      `<ul class="rs">${fix.map((r) => item(r, rows.indexOf(r))).join("")}</ul>` +
      (ok.length
        ? `<h4>Often on purpose</h4><ul class="rs">${ok.map((r) => item(r, rows.indexOf(r))).join("")}</ul>`
        : "");
    bd.querySelectorAll("[data-i]").forEach((b) => {
      b.onclick = () => show(rows[b.dataset.i].status, rows[b.dataset.i].coverage_state);
    });
    el.querySelector(".ct").textContent = `${num(sum.progress.inspected)} of ${num(sum.pages.active)} pages checked`;
    tools(el, "Reasons", () =>
      save(
        `${site}-reasons.csv`,
        [["reason", "google says", "pages", "what to do"]].concat(
          rows.map((r) => [r.title, plain(r.coverage_state), r.count, r.todo]),
        ),
      ),
    );
  }

  async function chart() {
    const me = ++n.c;
    dates();
    $("plot").classList.add("old");
    let r;
    try {
      r = await get("chart/", { range: range() });
      if (!r.days.length && !given() && !auto) {
        auto = "all";
        dates();
        r = await get("chart/", { range: "all" });
        moves();
      }
    } catch (e) {
      $("plot").classList.remove("old");
      $("plot").innerHTML = fail(e);
      return;
    }
    if (me !== n.c) return;
    C = r;
    mk = [];
    $("plot").classList.remove("old");
    draw();
    const x = { start: r.range.start, end: r.range.end },
      [u, t] = await Promise.all([
        api(K.url("google-updates/", x, false)).catch(() => null),
        sapi("notes/", x, { state: false }).catch(() => null),
      ]);
    if (me !== n.c) return;
    mk = (u ? u.items : [])
      .map((i) => ({ d: i.start, i: "refresh", t: i.name }))
      .concat((t ? t.items : []).map((i) => ({ d: i.date, i: "note", t: i.title })));
    draw();
  }
  function draw() {
    if (!C) return;
    const el = $("plot"),
      off = hide(),
      used = ORDER.filter((k) => C.days.some((d) => d.counts[k])),
      on = used.filter((k) => !off.includes(k));
    $("lg").innerHTML = used
      .map((k) => `<button aria-pressed="${on.includes(k)}" data-k="${k}">${dot(k)}${ST[k][0]}</button>`)
      .join("");
    $("lg")
      .querySelectorAll("button")
      .forEach(
        (b) =>
          (b.onclick = () => {
            const k = b.dataset.k;
            set({ hide: (off.includes(k) ? off.filter((z) => z !== k) : off.concat(k)).join(",") || null });
            const f = $("lg").querySelector(`[data-k="${k}"]`);
            if (f) f.focus();
          }),
      );
    if (!C.days.length) {
      el.innerHTML = empty("<b>No checks in these dates</b>Pick longer dates to look further back.");
      tools($("cc"), "Pages over time");
      return;
    }
    const by = Object.fromEntries(C.days.map((d) => [d.date, d.counts])),
      D = [];
    for (const d = new Date(C.range.start), e = new Date(C.range.end); d <= e; d.setUTCDate(d.getUTCDate() + 1))
      D.push(d.toISOString().slice(0, 10));
    const W = el.clientWidth - 32,
      H = 268,
      L = 38,
      T = 10,
      B = 28,
      tot = (d) => (by[d] ? on.reduce((a, k) => a + (by[d][k] || 0), 0) : 0),
      hi = Math.max(1, ...D.map(tot)),
      p = 10 ** Math.floor(Math.log10(hi / 4)),
      st = Math.max(
        1,
        Math.ceil([1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((z) => z * p).find((z) => z >= hi / 4 - 1e-9)),
      ),
      y = (q) => H - B - (q / (st * 4)) * (H - T - B),
      sl = (W - L) / D.length,
      bw = Math.max(1, Math.min(34, sl * (sl > 5 ? 0.78 : 1))),
      x = (i) => L + sl * (i + 0.5);
    let g = [0, 1, 2, 3, 4]
      .map(
        (z) =>
          `<line x1="${L}" x2="${W}" y1="${y(z * st)}" y2="${y(z * st)}" stroke="var(--line)"/><text x="${L - 10}" y="${y(z * st) + 4}" text-anchor="end" fill="var(--muted)">${num(z * st)}</text>`,
      )
      .join("");
    D.forEach((d, i) => {
      if (!tot(d)) return;
      const c = `x${i}`;
      let b = 0;
      g += `<clipPath id="${c}"><rect x="${x(i) - bw / 2}" y="${y(tot(d))}" width="${bw}" height="${H - B - y(tot(d)) + 4}" rx="${Math.min(3, bw / 3)}"/></clipPath><g clip-path="url(#${c})">${on
        .map((k) => {
          const q = by[d][k] || 0;
          if (!q) return "";
          b += q;
          return `<rect x="${x(i) - bw / 2}" y="${y(b)}" width="${bw}" height="${y(b - q) - y(b)}" fill="${ST[k][2]}"/>`;
        })
        .join("")}</g>`;
    });
    const tn = Math.min(W < 420 ? 3 : 5, D.length);
    for (let t = 0; t < tn; t++) {
      const i = tn > 1 ? Math.round((t * (D.length - 1)) / (tn - 1)) : 0;
      g += `<text x="${tn === 1 ? x(0) : t === 0 ? L : t === tn - 1 ? W : x(i)}" y="${H - 6}" text-anchor="${tn === 1 ? "middle" : t === 0 ? "start" : t === tn - 1 ? "end" : "middle"}" fill="var(--muted)">${day(D[i])}</text>`;
    }
    const end = C.days[C.days.length - 1].date,
      le = D.indexOf(end),
      gap = W - x(le) - bw / 2;
    if (gap > 200)
      g += `<text x="${W - gap / 2}" y="${T + (H - T - B) / 2 - 8}" text-anchor="middle" fill="var(--muted)" stroke="#fff" stroke-width="6" paint-order="stroke">No checks since ${day(end)}</text>`;
    mk.forEach((m) => {
      const i = D.indexOf(m.d);
      if (i < 0) return;
      g += `<line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${H - B}" stroke="${m.i === "note" ? "var(--p)" : "var(--faint)"}" stroke-dasharray="2 3"/><g data-tip="${esc(`${m.t}|${day(m.d)}`)}"><circle cx="${x(i)}" cy="${H - B}" r="11" fill="#fff" stroke="var(--ring)"/><svg x="${x(i) - 6.5}" y="${H - B - 6.5}" width="13" height="13" style="color:var(--ic-${m.i === "note" ? "amber" : "blue"})">${ICONS[m.i].replace("<svg", '<svg width="13" height="13"')}</svg></g>`;
    });
    const last = C.days[C.days.length - 1];
    el.innerHTML = `<svg data-live width="${W}" height="${H}" role="img" aria-label="${esc(`Pages by status. ${day(last.date, 1)}: ${used.map((k) => `${ST[k][0]} ${num(last.counts[k])}`).join(", ")}`)}"><rect width="${W}" height="${H}" fill="transparent"/>${g}</svg>`;
    const s = el.firstChild;
    s.onpointermove = (e) => {
      if (e.target.closest("[data-tip]")) return;
      const r = s.getBoundingClientRect(),
        i = Math.max(0, Math.min(D.length - 1, Math.floor((e.clientX - r.left - L) / sl))),
        d = by[D[i]];
      showTip(
        K.card({
          title: K.when({ start: D[i] }),
          vs: "Pages",
          rows: d
            ? on
                .slice()
                .reverse()
                .filter((k) => d[k])
                .map((k) => ({ c: ST[k][2], l: ST[k][0], v: num(d[k]) }))
                .concat({ l: "Total", v: num(tot(D[i])), sum: 1 })
            : [],
          none: "No check this day",
        }),
        r.left + x(i),
        r.top + 10,
        Math.max(1, bw / 2),
      );
    };
    s.onpointerleave = hideTip;
    tools($("cc"), "Pages over time", () =>
      save(
        `${site}-indexing-by-day.csv`,
        [["date"].concat(used.map((k) => ST[k][0]))].concat(
          C.days.map((d) => [d.date].concat(used.map((k) => d.counts[k] || 0))),
        ),
      ),
    );
  }

  // the server gives 500 at most
  const first = async (p, x, want) => {
    const r = await get(p, { ...x, per: Math.min(500, want), page: 1 });
    for (let k = 2; r.rows.length < Math.min(want, r.pagination.total); k++) {
      const z = await get(p, { ...x, per: 500, page: k });
      if (!z.rows.length) break;
      r.rows.push(...z.rows);
    }
    r.rows.length = Math.min(want, r.rows.length);
    return r;
  };
  const pager = (cf, r, key, unit) => {
    const all = r.pagination.total,
      n = r.rows.length,
      more = n < all;
    cf.innerHTML = `<span class="ct">${all ? (more ? `${num(n)} of ` : "") + many(all, unit, `${unit}s`) : ""}</span>${more ? '<button class="lk" type="button">Show more</button>' : ""}`;
    if (more) cf.querySelector("button").onclick = () => set({ [key]: +v(key, "1") + 1 });
  };
  async function moves() {
    const me = ++n.m,
      el = $("mv"),
      bd = el.querySelector(".bd"),
      crit = v("crit", "1");
    seg(
      $("mvs"),
      [
        ["1", "In and out"],
        ["0", "All changes"],
      ],
      crit,
      (k) => set({ crit: k === "1" ? null : k, mp: null }),
    );
    bd.classList.add("old");
    let r;
    try {
      r = await first("movements/", { range: range(), critical: crit }, 8 * v("mp", "1"));
    } catch (e) {
      bd.classList.remove("old");
      bd.innerHTML = fail(e);
      return;
    }
    if (me !== n.m) return;
    bd.classList.remove("old");
    bd.innerHTML = r.rows.length
      ? `<div class="ls">${r.rows.map((m, i) => `<button class="mv" data-i="${i}"><span class="lb${m.critical && !m.lost ? " p" : ""}">${!m.critical ? "Changed" : m.lost ? "Out" : "In"}</span><span class="t"><b title="${esc(m.url)}">${named(m.label)}</b><span class="muted">${esc(m.before_label === m.after_label && m.changes.length ? m.changes.join(", ") : `${plain(m.before_label)} → ${plain(m.after_label)}`)}</span></span><span class="muted">${when(m.date)}</span></button>`).join("")}</div>`
      : empty(crit === "1" ? "<b>No page came in or dropped out</b>Pick longer dates to look further back." : "<b>No changes in these dates</b>Pick longer dates to look further back.");
    bd.querySelectorAll(".mv").forEach((b) => (b.onclick = () => panel(r.rows[b.dataset.i].url)));
    pager(el.querySelector(".cf"), r, "mp", "change");
    tools(
      el,
      "Came in and dropped out",
      r.rows.length
        ? async () => {
            const all = await get("movements/", { range: range(), critical: crit, per: 500 }).catch(bad);
            if (all)
              save(
                `${site}-index-changes.csv`,
                [["date", "page", "before", "after"]].concat(
                  all.rows.map((m) => [m.date, m.url, plain(m.before_label), plain(m.after_label)]),
                ),
              );
          }
        : null,
    );
  }

  async function sitemaps() {
    const el = $("sm"),
      bd = el.querySelector(".bd");
    let r;
    try {
      r = await get("sitemaps/");
    } catch (e) {
      bd.innerHTML = fail(e);
      return;
    }
    K.form.maps(el, r, sitemaps);
  }
  function refresh(b) {
    b.disabled = true;
    b.classList.add("wait");
    send("sitemaps/refresh/", "POST", {}).then(
      (r) => {
        const e = (r.errors || []).find((x) => x.url === "Search Console sitemaps");
        if (!e) {
          toast("Sitemaps read");
          return location.reload();
        }
        bad(new Error(`Search Console: ${e.error}`));
        setTimeout(() => location.reload(), 4000);
      },
      (e) => {
        b.disabled = false;
        b.classList.remove("wait");
        bad(e);
      },
    );
  }
  $("sm-r").onclick = () => refresh($("sm-r"));
  $("sm-a").onclick = () => K.form.addMaps(sitemaps);

  const COLS = [
      ["url", "Page", "l"],
      ["status", "Status", "l hs"],
      ["last_crawl", "Last crawl", "l hs"],
      ["rich", "Rich results", "l md"],
      ["inspected", "Last checked", "l md"],
      ["clicks", "Clicks", "hs"],
      ["impressions", "Impressions", ""],
    ],
    DESC = ["last_crawl", "inspected", "clicks", "impressions"],
    RICH = { PASS: "Valid", FAIL: "Not valid", PARTIAL: "Some issues", NEUTRAL: "None" };
  const rich = (r) =>
    r && r.verdict
      ? (RICH[r.verdict] || esc(r.verdict)) +
        ((r.types || []).length ? `, ${esc(r.types.join(", ").toLowerCase())}` : "")
      : "-";
  const query = () => {
    const x = {};
    TABLE.forEach((k) => {
      if (k !== "p" && qs.get(k)) x[k] = qs.get(k);
    });
    return x;
  };
  async function table() {
    const me = ++n.p,
      el = $("pg"),
      bd = el.querySelector(".bd");
    bd.classList.add("old");
    let r;
    try {
      r = await first("pages/", query(), 25 * v("p", "1"));
    } catch (e) {
      bd.classList.remove("old");
      bd.innerHTML = fail(e);
      return;
    }
    if (me !== n.p) return;
    bd.classList.remove("old");
    pages = r;
    filters();
    const had = document.activeElement && document.activeElement.dataset.sort;
    $("pn").textContent = num(r.pagination.total);
    bd.innerHTML = r.rows.length
      ? `<table class="tb"><thead><tr>${COLS.map(([k, l, c]) => `<th scope="col" class="${c || ""}"${r.sort === k ? ` aria-sort="${r.dir === "asc" ? "ascending" : "descending"}"` : ""}><button data-sort="${k}" aria-pressed="${r.sort === k}">${l}${r.sort === k ? (r.dir === "asc" ? " ↑" : " ↓") : ""}</button></th>`).join("")}</tr></thead><tbody>${r.rows
          .map((q, i) => {
            const c = [
              `<div><button class="nb" title="${esc(q.url)}">${named(q.label)}</button>${q.priority ? `<span class="mk0" data-tip="In a starred section">${ico("star")}</span>` : ""}${q.recent ? '<span class="lb hs" data-tip="Added in the last 30 days, not on Google yet">New</span>' : ""}${q.at_risk ? '<span class="lb hs" data-tip="On Google, not crawled for 90 days or more">Old crawl</span>' : ""}</div><span class="sx mst">${dot(q.status)}${ST[q.status][0]}</span>`,
              `<span class="sx${q.status === "pending" ? " muted" : ""}">${dot(q.status)}${ST[q.status][0]}</span>`,
              when(q.last_crawl),
              rich(q.rich_results),
              when(q.last_inspected),
              num(q.clicks),
              num(q.impressions),
            ];
            return `<tr data-i="${i}">${c.map((h, k) => `<td class="${k ? COLS[k][2] || "" : "pg"}">${h}</td>`).join("")}</tr>`;
          })
          .join("")}</tbody></table>`
      : empty("<b>No pages match</b>Try other words or a wider filter.", '<button class="lk" id="p-y" style="margin:0">Clear</button>');
    if ($("p-y")) $("p-y").onclick = clear;
    bd.querySelectorAll("[data-sort]").forEach((b) => {
      b.onclick = () => {
        const k = b.dataset.sort;
        set({
          sort: k,
          dir: k === r.sort ? (r.dir === "asc" ? "desc" : "asc") : DESC.includes(k) ? "desc" : "asc",
          p: null,
        });
      };
      if (had === b.dataset.sort) b.focus();
    });
    bd.querySelectorAll("tbody tr").forEach(
      (t) => (t.onclick = () => panel(r.rows[t.dataset.i].url, r.rows[t.dataset.i])),
    );
    pager(el.querySelector(".cf"), r, "p", "page");
    tools(el, "Pages", `${K.boot.base}api/${K.url(`s/${site}/indexing/pages/export.csv`, query(), false)}`);
  }
  function clear() {
    $("pgq").value = "";
    set({ st: null, reason: null, q: null, recent: null, risk: null, priority: null, group: null, p: null });
  }
  function filters() {
    const c = pages && pages.counts,
      s = v("st", "all"),
      why0 = v("reason") && R && R.rows.find((x) => x.coverage_state === v("reason")),
      name = why0
        ? why0.title
        : s === "all"
          ? "All statuses"
          : s === "not_indexed"
            ? "Not on Google"
            : (ST[s] || [s])[0];
    menu(
      $("p-st"),
      "indexing",
      esc(name),
      [
        ["all", "All statuses", c ? num(c.all) : ""],
        ["not_indexed", "Not on Google", c ? num(c.not_indexed) : ""],
        null,
      ].concat(ORDER.map((k) => [k, ST[k][0], c ? num(c.status[k]) : "", c && !c.status[k] && s !== k])),
      s,
      (k) => set({ st: k === "all" ? null : k, reason: null, p: null }),
      { active: s !== "all" },
    );
    const F = [
        ["recent", "New, not on Google", c && c.recent],
        ["risk", "Not crawled for 90 days", c && c.risk],
        ["priority", "In starred sections", c && c.priority],
      ],
      g = v("group"),
      cnt = F.filter(([k]) => v(k)).length + (g ? 1 : 0);
    menu(
      $("p-f"),
      "filter",
      `Filter${cnt ? ` ${cnt}` : ""}`,
      F.map(([k, l, q]) => [k, l, q == null ? "" : num(q)]).concat(
        groups.length ? [null] : [],
        groups.map((q) => [`g${q.id}`, esc(q.name), "section"]),
      ),
      "",
      (k) => {
        if (F.some(([f]) => f === k)) set({ [k]: v(k) ? null : "1", p: null });
        else set({ group: g === k.slice(1) ? null : k.slice(1), p: null });
      },
      { active: cnt },
    );
    $("p-f")
      .querySelectorAll(".o")
      .forEach((b) =>
        b.setAttribute(
          "aria-pressed",
          !!(b.dataset.k === `g${g}` || (F.some(([f]) => f === b.dataset.k) && v(b.dataset.k))),
        ),
      );
    $("p-st").querySelector(".pop").classList.add("r");
    $("p-f").querySelector(".pop").classList.add("r");
    $("p-x").hidden = !(cnt || s !== "all" || v("q") || v("reason"));
    $("p-x").onclick = clear;
  }
  let qt;
  $("pgq").value = v("q");
  $("pgq").oninput = () => {
    clearTimeout(qt);
    qt = setTimeout(() => set({ q: $("pgq").value.trim() || null, p: null }), 250);
  };

  const word = (t) => (t && !/UNSPECIFIED$/.test(t) ? t[0] + t.slice(1).toLowerCase().replace(/_/g, " ") : "");
  async function panel(url, row) {
    const d = drawer(path(url) === "/" ? "Home page" : path(url), skel(7)),
      body = d.querySelector(".db"),
      tag = (d._u = url + Date.now());
    let h;
    try {
      const [a, b] = await Promise.all([
        get("history/", { url }),
        row ? null : get("pages/", { q: url, per: 50 }).catch(() => null),
      ]);
      h = a;
      row = row || (b && b.rows.find((r) => r.url === url));
    } catch (e) {
      body.innerHTML = fail(e);
      return;
    }
    if (d._u !== tag) return;
    const now = h.rows[0],
      span = (r) => {
        const a = loc(r.from),
          b = loc(r.to);
        return (
          (a === b ? day(a, 1) : `${day(a, a.slice(0, 4) !== b.slice(0, 4))} to ${day(b, 1)}`) +
          (r.checks > 1 ? `, ${num(r.checks)} checks` : "")
        );
      };
    const facts = (r) =>
      [
        ["Last crawl", r.last_crawl ? `${day(loc(r.last_crawl), 1)}, ${ago(r.last_crawl)}` : "Not crawled yet"],
        [
          "Google's verdict",
          { PASS: "Pass", FAIL: "Fail", PARTIAL: "Partial", NEUTRAL: "Neutral" }[r.verdict] || word(r.verdict),
        ],
        ["Indexing", word(r.indexing_state).replace(/^Indexing a/, "A")],
        ["robots.txt", word(r.robots_state)],
        ["Page fetch", word(r.page_fetch_state)],
        ["Google canonical", r.google_canonical],
        ["Your canonical", r.user_canonical],
        ["Rich results", r.rich_results && r.rich_results.verdict ? rich(r.rich_results) : ""],
      ]
        .filter((f) => f[1])
        .map(([k, t]) => `<dt>${k}</dt><dd>${/^Rich/.test(k) ? t : esc(t)}</dd>`)
        .join("");
    body.innerHTML =
      `<div class="dg">${K.stat("Status", `<span style="font-size:16px;white-space:normal;letter-spacing:0">${ST[h.status][0]}</span>`)}${K.stat("Last checked", `<span style="font-size:16px;letter-spacing:0">${now ? when(now.to) : "Not yet"}</span>`)}${K.stat("Clicks, 28 days", row ? num(row.clicks) : "-")}${K.stat("Impressions, 28 days", row ? num(row.impressions) : "-")}</div><div class="ac"><button class="pill" id="pc">${ico("refresh")}Check now</button><a class="pill" href="${esc(h.url)}" target="_blank" rel="noopener">${ico("external")}Open page</a>` +
      `<a class="pill" href="${go(`google/?f=${encodeURIComponent(`page:equals:${h.url}`)}`)}">${ico("analytics")}Search data</a>${h.inspect_url ? `<a class="pill" href="${esc(h.inspect_url)}" target="_blank" rel="noopener">${ico("search")}Request indexing</a>` : ""}</div><p class="sb" style="margin:0">${h.active ? "In the sitemap since " : "No longer in the sitemap. First seen "}${day(loc(h.first_seen), 1)}</p>${h.advice ? `<div class="todo"><b>${esc(h.advice.title)}</b><p>${esc(h.advice.means)}</p><p>${esc(h.advice.todo)}</p></div>` : ""}<h4>History</h4>${h.rows.length ? `<ol class="tl">${h.rows.map((r) => `<li>${dot(r.status)}<b>${esc(why(r))}</b><p>${span(r)}</p><dl>${facts(r)}</dl></li>`).join("")}</ol>` : empty("<b>Not checked yet</b>")}`;
    $("pc").onclick = () => {
      $("pc").disabled = true;
      $("pc").lastChild.textContent = "Asking Google";
      send("inspect/", "POST", { url: h.url }).then(
        () => {
          toast("Checked");
          start();
          panel(url);
        },
        (e) => {
          $("pc").disabled = false;
          $("pc").lastChild.textContent = "Check now";
          bad(e);
        },
      );
    };
  }

  K.on((ch) => {
    const k = Object.keys(ch);
    if (k.includes("range")) {
      chart();
      moves();
    } else if (k.some((z) => z === "crit" || z === "mp")) moves();
    if (k.includes("hide")) draw();
    if (k.includes("q") && $("pgq").value.trim() !== v("q")) $("pgq").value = v("q");
    if (k.some((z) => TABLE.includes(z))) table();
  });
  K.resize(() => !$("on").hidden && R && R.days >= ENOUGH && draw());
  start();
})();
