(function () {
  const { $, esc, num, day, ico, sapi, empty, failed, skel, delta, info } = K,
    D = K.data;
  Object.assign(K.M, {
    domains: { l: "Linking sites", i: "sites", c: "var(--p)", f: num, s: K.short, k: "pct" },
    links: { l: "Links", i: "link", c: "var(--ic-violet)", f: num, s: K.short, k: "pct" },
  });
  const PARTS = {
      summary: ["Totals", "How many links and sites, and the score"],
      trend: ["Trend", "The same totals over the last year"],
      domains: ["Linking sites", "Every site that links to you"],
      links: ["Links", "Each link, its page and words"],
      new: ["New links", "Found lately"],
      lost: ["Lost links", "Gone lately"],
      broken: ["Links to broken pages", "Links that arrive at a page that is gone"],
      anchors: ["Anchor texts", "The words people link with"],
    },
    LISTS = ["domains", "links", "new", "lost", "anchors"],
    dash = '<span class="z">-</span>',
    n0 = (v) => (v == null ? dash : num(v)),
    when = (d) => (d ? day(d, 1) : "-"),
    bare = (u) => (u || "").replace(/^https?:\/\/(www\.)?/, ""),
    path = (u) => {
      try {
        const x = new URL(u);
        return x.pathname === "/" && !x.search ? "Home page" : x.pathname + x.search;
      } catch (e) {
        return u;
      }
    },
    out = (u, t) => (/^https?:/.test(u || "") ? `<a class="t" href="${esc(u)}" target="_blank" rel="noopener" title="${esc(u)}">${esc(t)}</a>` : `<span class="t">${esc(t)}</span>`),
    many = (n, one) => `${num(n)} ${one}${n === 1 ? "" : "s"}`;
  let R = null,
    run = 0,
    off = () => {},
    on = "domains",
    got = {};
  const kept = {};

  async function load() {
    const n = ++run;
    let r;
    try {
      r = await sapi("backlink-data/", {}, { state: false });
    } catch (e) {
      if (n === run) failed($("wr"), e, load);
      return;
    }
    if (n !== run) return;
    R = r;
    got = {};
    if (!R.parts[on]) on = LISTS.find((p) => R.parts[p]) || "domains";
    draw();
  }

  const can = () => R.keys.spend && R.keys.tools.backlinks;
  function ask(first) {
    const t = R.keys.tools.backlinks,
      all = Object.keys(PARTS).filter((p) => t.parts.includes(p)),
      have = Object.keys(R.parts).concat(R.totals ? "summary" : [], R.trend.length ? "trend" : []),
      tick = (p) => (first ? first.includes(p) : have.length ? have.includes(p) : ["summary", "trend", "domains", "links", "broken"].includes(p));
    D.ask({
      title: "Get backlinks",
      text: `Links from other sites to ${esc(K.site)}.`,
      job: "backlinks",
      yes: "Get backlinks",
      fields: `<div class="pts">${all.map((p) => `<label class="ckl"><input type="checkbox" name="part" value="${p}"${tick(p) ? " checked" : ""}><span data-tip="${PARTS[p][1]}">${PARTS[p][0]}</span></label>`).join("")}</div><label>Rows in each list<select class="in" name="limit">${R.limits.map((n) => `<option value="${n}"${n === 100 ? " selected" : ""}>Up to ${num(n)}</option>`).join("")}</select></label>`,
      body: (f) => ({ parts: [...f.querySelectorAll("[name=part]:checked")].map((x) => x.value), limit: +f.limit.value }),
      done: (j) => {
        free();
        if (!j) return load();
        R.jobs = [j];
        progress();
      },
    });
  }
  // some tools give the score free
  async function free() {
    if (R.score || !R.keys.tools.authority) return;
    try {
      const q = await D.post("data-quote/", { job: "authority" });
      if (q.ask && !q.cost) await D.post("data-jobs/", { job: "authority", price: 0 });
    } catch (e) {
      // the page works without it
    }
  }
  const score = () =>
    D.ask({ title: "Get the domain score", text: `One number for ${esc(K.site)} from ${esc(R.keys.tools.authority.tool)}.`, job: "authority", yes: "Get score", body: () => ({}), done: (j) => (j ? ((R.jobs = [j]), progress()) : load()) });
  function progress() {
    off();
    const el = $("rw"),
      j = R.jobs[0];
    if (!el) return;
    el.hidden = !j;
    // one message at a time
    if ($("na")) $("na").hidden = !!j && j.state !== "failed";
    if (j) off = D.watch(el, j, (end) => end.state !== "failed" && load());
  }

  function numbers() {
    const t = R.totals,
      s = R.score,
      kp = $("kp");
    kp.hidden = !t && !s;
    if (kp.hidden) return;
    const T = R.trend,
      old = T.length > 1 ? T[T.length - 2] : null,
      from = (k) => (old && old[k] != null && t && t[k] != null ? delta(t[k], old[k], "abs") : "");
    K.kpis(
      kp,
      [
        t && t.domains != null && ["Linking sites", n0(t.domains), from("domains"), old ? `Change since ${when(old.date)}` : ""],
        t && ["Links", n0(t.links), from("links"), old ? `Change since ${when(old.date)}` : ""],
        t && t.follow != null && ["Followed", num(t.follow), t.links ? `<span class="muted">${Math.round((100 * t.follow) / t.links)}%</span>` : "", "Google can pass value through these. The others are marked nofollow"],
        t && (t.new != null || t.lost != null) && ["New and lost", `${n0(t.new)}<small class="muted"> / ${n0(t.lost)}</small>`, "", "Links found and links gone lately"],
        t && t.broken != null && !(t.new != null || t.lost != null) && ["Broken", num(t.broken), "", "Links that arrive at a page that is gone"],
        s
          ? [s.link ? `<a href="${esc(s.link)}" target="_blank" rel="noopener">${esc(s.name)}</a>` : esc(s.name || "Domain score"), `${+(+s.score).toFixed(1)}<small class="muted"> of ${num(s.max || 100)}</small>`, "", "How strong the links to the whole site are, by this tool's own count"]
          : R.keys.spend && R.keys.tools.authority && ["Domain score", '<button class="lk at0" type="button" id="sc">Get it</button>'],
      ].filter(Boolean),
    );
    if ($("sc")) $("sc").onclick = score;
  }
  function trend() {
    const el = $("tr"),
      T = R.trend.filter((x) => x.date);
    if (!el) return;
    const on = ["domains", "links"].filter((k) => T.some((x) => x[k] != null));
    el.innerHTML = `<div class="ch"><h3>Backlinks over time</h3><span class="sp"></span><span class="lgd">${on.map((k) => `<span style="--c:${K.M[k].c}"><i></i>${K.M[k].l}</span>`).join("")}</span><span class="tools"></span></div><div class="plt"></div>`;
    K.chart(el.querySelector(".plt"), { buckets: T.map((x) => ({ start: x.date, end: x.date })), cur: Object.fromEntries(on.map((k) => [k, T.map((x) => x[k])])), metrics: on, h: 250 });
    K.tools(el, "Backlinks over time", () => K.save(`${K.site}-backlinks-trend.csv`, [["date", "linking sites", "links"]].concat(T.map((x) => [x.date, x.domains, x.links]))));
  }

  const fixes = () =>
    `<section class="card full" id="fx"><div class="ch"><h3>Links to pages that are gone or moved</h3>${info("Other sites link to these pages of yours. Rank by Data knows from its own checks and from Google that they do not work")}<span class="muted">${num(R.fix.length)}</span></div><p class="why0">Redirect each address that is gone to the closest page that works, so these links count again.</p>${R.fix
      .slice(0, 50)
      .map(
        (f) =>
          `<div class="fx"><div class="t0"><div class="a0">${out(f.url, path(f.url))}<span class="lb${f.state === "broken" ? "" : " p"}">${esc(f.why)}</span></div>${f.state === "broken" ? "" : `<p>${f.to ? `Goes to ${esc(path(f.to))}` : "Goes to another page"}</p>`}</div><div class="n0"><b>${many(f.links, "link")}</b> <span class="muted">from ${many(f.sites, "site")}</span></div><details><summary>Who links here${ico("chevronDown")}</summary><ul>${f.from
            .map((x) => `<li>${D.mark(bare(x.url).split("/")[0])}${out(x.url, x.title || bare(x.url))}<span class="muted hs">${esc(bare(x.url).split("/")[0])}</span>${x.score == null ? "" : `<span class="lb" data-tip="How strong this page is">${num(x.score)}</span>`}</li>`)
            .join("")}</ul></details></div>`,
      )
      .join("")}</section>`;

  const site = (d, t) => `<span class="t0">${D.mark(d)}${out(`https://${d}/`, t || d)}</span>`,
    follow = (v) => (v == null ? dash : v ? '<span class="lb p">Followed</span>' : '<span class="lb">Nofollow</span>');
  const COLS = {
    domains: {
      words: (r) => r.domain, by: "score",
      cols: (L) => [
        { k: "domain", l: "Site", c: "nc", up: 1, v: (r) => r.domain, h: (r) => site(r.domain) },
        L.some((r) => r.score != null) && { k: "score", l: "Score", w: 92, c: "x m1", v: (r) => r.score, h: (r) => n0(r.score), t: "How strong the site is, by this tool's count" },
        { k: "links", l: "Links to you", w: 122, c: "p2", v: (r) => r.links, h: (r) => n0(r.links) },
        L.some((r) => r.follow != null) && { k: "follow", l: "Followed", w: 104, c: "p1", v: (r) => r.follow, h: (r) => n0(r.follow) },
        { k: "first", l: "First seen", w: 126, c: "p2", v: (r) => r.first_seen, h: (r) => when(r.first_seen) },
      ],
      csv: [["site", "score", "links", "followed", "first seen"], (r) => [r.domain, r.score, r.links, r.follow, r.first_seen]],
    },
    links: {
      words: (r) => `${r.from} ${r.title} ${r.to} ${r.anchor}`, by: "score",
      cols: (L) => [
        { k: "from", l: "Page that links", c: "nc", up: 1, v: (r) => bare(r.from), h: (r) => `<span class="t0">${out(r.from, r.title || bare(r.from))}</span><span class="ds"><span class="t">${esc(bare(r.from))}</span></span>` },
        { k: "to", l: "Your page", w: 190, c: "p1 tx", up: 1, v: (r) => r.to, h: (r) => `${out(r.to, path(r.to))}${r.page ? `<span class="s0">${esc(r.page)}</span>` : ""}` },
        { k: "anchor", l: "Link text", w: 170, c: "p1 tx", up: 1, v: (r) => r.anchor, h: (r) => (r.anchor ? `<span class="t" title="${esc(r.anchor)}">${esc(r.anchor)}</span>` : `<span class="z">${r.image ? "Image" : "No text"}</span>`) },
        L.some((r) => r.follow != null) && { k: "follow", l: "Kind", w: 108, c: "p2", v: (r) => (r.follow ? 1 : 0), h: (r) => follow(r.follow) },
        L.some((r) => r.score != null) && { k: "score", l: "Score", w: 86, c: "x m1", v: (r) => r.score, h: (r) => n0(r.score), t: "How strong the page or site is, by this tool's count" },
        L.some((r) => r.first_seen) && { k: "first", l: "First seen", w: 124, c: "p2", v: (r) => r.first_seen, h: (r) => when(r.first_seen) },
      ],
      csv: [["from", "title", "to", "your page", "link text", "followed", "score", "first seen", "last seen"], (r) => [r.from, r.title, r.to, r.page, r.anchor, r.follow == null ? "" : r.follow ? "yes" : "no", r.score, r.first_seen, r.last_seen]],
    },
    anchors: {
      words: (r) => r.anchor, by: "domains",
      cols: () => [
        { k: "anchor", l: "Link text", c: "nc", up: 1, v: (r) => r.anchor, h: (r) => (r.anchor ? `<span class="t0"><span class="t">${esc(r.anchor)}</span></span>` : '<span class="z">No text</span>') },
        { k: "domains", l: "Sites", w: 110, c: "x m1", v: (r) => r.domains, h: (r) => n0(r.domains) },
        { k: "links", l: "Links", w: 110, c: "p2", v: (r) => r.links, h: (r) => n0(r.links) },
      ],
      csv: [["link text", "sites", "links"], (r) => [r.anchor, r.domains, r.links]],
    },
  };
  COLS.new = COLS.lost = COLS.links;
  async function lists() {
    const el = $("ls");
    if (!el) return;
    const part = on,
      c = COLS[part];
    K.seg(
      $("lt"),
      LISTS.map((p) => [p, `${PARTS[p][0]}${R.parts[p] ? ` <small class="muted">${num(R.parts[p].total != null ? R.parts[p].total : R.parts[p].rows)}</small>` : ""}`]),
      part,
      (p) => {
        on = p;
        lists();
      },
    );
    if (!R.parts[part]) {
      const has = R.keys.tools.backlinks && R.keys.tools.backlinks.parts.includes(part);
      el.innerHTML = empty(
        has || !R.keys.tools.backlinks ? `${PARTS[part][0]} not asked for yet` : `${esc(R.keys.tools.backlinks.tool)} does not give this`,
        has && can() ? `<button class="pill" type="button" id="lg">${ico("plus")}Get them</button>` : "",
      );
      if ($("lg")) $("lg").onclick = () => ask([part]);
      return;
    }
    if (!got[part]) {
      el.innerHTML = skel(8);
      try {
        got[part] = await sapi("backlink-data/", { part }, { state: false });
      } catch (e) {
        return failed(el, e, lists);
      }
      if (on !== part) return;
    }
    const L = got[part].rows,
      n = R.parts[part];
    D.grid(el, {
      title: PARTS[part][0],
      sub: `${n.total != null && n.total > n.rows ? `${num(n.rows)} of ${num(n.total)}, ` : ""}from ${esc(R.tool)}, ${day(n.got.slice(0, 10))}`,
      rows: L,
      state: kept[part] || (kept[part] = {}),
      cls: "blt",
      find: "Search",
      words: c.words,
      by: c.cols(L).some((x) => x && x.k === c.by) ? c.by : "links",
      cols: c.cols(L),
      csv: [`backlinks-${part}`, c.csv[0], c.csv[1]],
      empty: part === "lost" ? "No links lost" : part === "new" ? "No new links" : "None found",
    });
  }

  // from Google Analytics, no key needed
  function own() {
    const o = R.own;
    D.grid($("or"), {
      title: "Sites that send you visits",
      note: "From Analytics, last 3 months. Search engines and AI chats are left out",
      rows: o.referrals,
      state: kept.own || (kept.own = {}),
      per: 10,
      cls: "blt",
      find: "Search sites",
      words: (r) => r.site,
      by: "visits",
      empty: o.analytics ? "No visits from links in the last 3 months" : "Analytics is not connected for this site",
      next: o.analytics ? "" : `<a class="pill" href="${esc(K.go("settings/data/"))}">Connect Analytics</a>`,
      cols: [
        { k: "site", l: "Site", c: "nc", up: 1, v: (r) => r.site, h: (r) => site(r.site) },
        { k: "visits", l: "Visits", w: 104, c: "x m1", v: (r) => r.visits, h: (r) => num(r.visits) },
        { k: "change", l: "Change", w: 104, c: "p2", v: (r) => r.visits - r.before, h: (r) => delta(r.visits, r.before || null, "pct"), t: "Against the 3 months before" },
        { k: "last", l: "Last visit", w: 124, c: "p2", v: (r) => r.last, h: (r) => when(r.last) },
      ],
      csv: ["referring-sites", ["site", "visits", "visits before", "last visit"], (r) => [r.site, r.visits, r.before, r.last]],
    });
    if (!$("ol")) return;
    D.grid($("ol"), {
      title: "Broken addresses people arrive at",
      note: "Visits that landed on a page not found, with the site they came from. From Analytics, last 3 months",
      rows: o.lost,
      state: kept.lost0 || (kept.lost0 = {}),
      per: 10,
      cls: "blt",
      words: (r) => `${r.path} ${r.from}`,
      by: "visits",
      cols: [
        { k: "path", l: "Address", c: "nc", up: 1, v: (r) => r.path, h: (r) => `<span class="t0">${out(`https://${K.site}${r.path}`, r.path)}</span><span class="ds"><span class="t">from ${esc(r.from)}</span></span>` },
        { k: "visits", l: "Visits", w: 104, c: "x m1", v: (r) => r.visits, h: (r) => num(r.visits) },
      ],
      csv: ["broken-addresses", ["address", "from", "visits"], (r) => [r.path, r.from, r.visits]],
    });
  }

  function draw() {
    const tool = R.keys.tools.backlinks,
      some = !!R.tool;
    const c = $("cta");
    c.hidden = !can() || !some;
    c.onclick = () => ask();
    $("sub").textContent = some ? `From ${R.tool}, ${day(R.got.slice(0, 10), 1)}` : "";
    numbers();
    $("wr").innerHTML =
      (tool || some ? "" : `<section class="card full">${D.none(R.keys, "See who links to you, new and lost links, and links to pages that are gone")}</section>`) +
      '<div class="full" id="rw" hidden></div>' +
      (tool && !some
        ? `<section class="card full" id="na">${empty(tool.error && !R.jobs.length ? esc(tool.error) : `Ready to ask ${esc(tool.tool)} who links to you`, can() ? `<button class="go" type="button" id="bg">${ico("refresh")}Get backlinks</button>` : "<span>Only people who can change this site can ask.</span>")}</section>`
        : "") +
      (R.fix.length ? fixes() : some && (R.parts.links || R.parts.broken) ? `<section class="card full"><div class="no1">${ico("check")}<div><b>No links arrive at broken pages</b><p>The links were compared with the pages of yours that are gone or moved.</p></div></div></section>` : "") +
      (R.trend.length > 1 ? '<section class="card full" id="tr"></section>' : "") +
      (some ? '<div class="full lnh"><div id="lt" role="group" aria-label="Lists"></div></div><section class="card tl full" id="ls"></section>' : "") +
      `<section class="card tl ${R.own.lost.length ? "" : "full"}" id="or"></section>${R.own.lost.length ? '<section class="card tl" id="ol"></section>' : ""}`;
    if ($("bg")) $("bg").onclick = () => ask();
    trend();
    lists();
    own();
    progress();
  }
  K.resize(() => R && trend());
  $("wr").innerHTML = `<section class="card full">${skel(10)}</section>`;
  load();
})();
